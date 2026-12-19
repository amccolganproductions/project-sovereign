"""church_session.py - Physical Church Court (OI-3322(4)): Sunday MODE_COURT sittings,
CHURCH_HELD_KEY hold (N daily passes == N-day jump), guest/captive parity,
Wave 2 annulment/dispensation hook, and morning-after public social echo."""
import datetime
import json

from db import church_court as cc, justice_engine as je, justice_model as jm, moot_session as ms

EVENT_TYPE, EV_PREFIX, CHURCH_HELD_KEY = "church_sitting", "ev_church_", "church_held"
OPEN_HOUR, CLOSE_HOUR, HEARD_CAP = 8, 17, 5
SEAT_SUBCATS = ("Church", "Cathedral")
CASE_KINDS = ("offence", "heresy", "annulment", "dispensation")
PUBLIC_ECHO_DOOMS = ("public_penance", "excommunicate", "heresy_excommunicate", "heresy_exile", "heresy_execution")
INTERCESSION_CLAMP = (-0.25, 0.25)
_DOOM_ALIAS = {"acquit": "acquitted"}
_SUMMONS_SELF = "By order of the church court: you stand accused in the matter of the {word}. Appear before {head} at {where} on Sunday, {day}."
_SUMMONS_KIN = "By order of the church court: {accused} of your house stands accused in the matter of the {word}. The court sits before {head} at {where} on Sunday, {day}."

is_church_ev = lambda ev_id: bool(ev_id) and str(ev_id).startswith(EV_PREFIX)
event_id = lambda county_id, d_ord: f"{EV_PREFIX}{county_id}_{int(d_ord)}"
sitting_window = lambda d_ord: (int(d_ord) * 1440 + OPEN_HOUR * 60, int(d_ord) * 1440 + CLOSE_HOUR * 60)
_open = lambda c: bool(c and c.get("court") == "church" and c.get("state") in je.DOCKET_STATES and not (c.get("detail_obj") or {}).get("doom_applied"))
_name = lambda conn, cid: ((cc._one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid}) or [""])[0] or "") if cid else ""
_loc = lambda conn, cid: ((cc._one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid}) or [""])[0] or "") if cid else ""
_jload = lambda s: (json.loads(s) if s and str(s).lstrip().startswith("{") else {})

def case_kind_of(case):
    k = str(((case or {}).get("detail_obj") or {}).get("case_kind") or "").strip().lower()
    return k if k in CASE_KINDS else ("heresy" if (case or {}).get("crime") == "heresy" else "offence")

def _loc_name(conn, loc_id):
    row = cc._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": loc_id}) if loc_id else None
    return str(row[0] or "").strip() if row else ""

def seat_place_label(conn, seat):
    """Venue label with town name, e.g. 'the Parish Church in Wychhope'."""
    if not isinstance(seat, dict): return "the county church"
    sname = _loc_name(conn, seat.get("structure_id") or "")
    tname = _loc_name(conn, seat.get("settlement_id") or "")
    if sname:
        low = sname.lower()
        no_art = low.startswith(("the ", "st ", "st.", "saint ", "holy ", "our ")) or (tname and low.startswith(tname.lower()))
        lbl = sname if no_art else f"the {sname}"
        return f"{lbl} in {tname}" if (tname and tname.lower() not in low) else lbl
    if tname:
        return f"{'the Cathedral' if seat.get('kind') == 'City' else 'the Parish Church'} in {tname}"
    return "the county church"

def _now(conn):
    from db import drama_engine as de
    return int(de.now_abs(conn))

def _is_captive(conn, cid, d_ord):
    r = cc._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)", {"c": cid}) if cid else None
    if r and int(r[0] or 0) > int(d_ord): return True
    try: from db import dungeon; return bool(cid and dungeon.held(conn, cid))
    except Exception: return False

def _is_kin_or_household(conn, cid, pid):
    if not cid or not pid or cid == pid: return False
    try:
        from db import shire_session as ss, word
        seat = word.seat_of(conn, pid)
        if seat and ss._household_member(conn, cid, seat): return True
    except Exception: pass
    try:
        from db import deeds
        return bool(deeds._kin(conn, pid, cid))
    except Exception: return False

def player_role(conn, case, pid=None):
    pid = pid or je._player_cid(conn)
    if not pid or not case: return "onlooker"
    if case.get("accused_id") == pid: return "accused"
    if pid in (case.get("accuser_id"), case.get("victim_id")): return "accuser"
    return "intercessor" if _is_kin_or_household(conn, case.get("accused_id") or "", pid) else "onlooker"

player_stake = lambda conn, case, pid=None: player_role(conn, case, pid) != "onlooker"

def seat_at_room(conn, room_id):
    chain, cur = [], room_id
    for _ in range(6):
        row = cc._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.blob", {"id": cur}) if cur else None
        if not row:
            break
        chain.append(row)
        cur = (cc._one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur}) or [None])[0]
    town = next((n for n in chain if n[2] in ("Settlement", "Town", "City")), None)
    from db import clergy_gen
    county_id = next((n[0] for n in chain if n[2] == "County"), None) or (clergy_gen._county_above(conn, town[0]) if town else None)
    seat = cc.seat_of(conn, county_id) if (county_id and town) else None
    if not seat or not seat.get("head_id") or not cc._alive(conn, seat["head_id"]): return None
    struct = next((n for n in chain if (seat["structure_id"] and n[0] == seat["structure_id"])
                   or (_jload(n[3]).get("charter_subcategory") in SEAT_SUBCATS)), None)
    if not struct or (seat["structure_id"] and struct[0] != seat["structure_id"]) or (seat["settlement_id"] and town[0] != seat["settlement_id"]):
        return None
    return {"county_id": county_id, "settlement_id": town[0], "town_name": town[1] or "", "structure_id": struct[0],
            "structure_name": struct[1] or "Church", "room_id": chain[0][0], "room_name": chain[0][1] or "Nave",
            "head_id": seat["head_id"], "head_name": _name(conn, seat["head_id"]), "kind": seat.get("kind") or ""}

def sitting_of(conn, ev_id):
    r = cc._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.fort_id, e.room_id, e.room_name, e.abs_minute, e.duration_min, e.state, e.detail", {"id": ev_id}) if ev_id else None
    return None if not r else {"id": r[0], "fort_id": r[1] or "", "room_id": r[2] or "", "room_name": r[3] or "",
                               "abs_minute": int(r[4] or 0), "duration_min": int(r[5] or 0),
                               "ends_abs": int(r[4] or 0) + int(r[5] or 0), "state": r[6] or "", "detail": _jload(r[7])}

def next_sitting_day(conn, now_min, county_id=""):
    now, today = int(now_min), int(now_min) // 1440
    s = sitting_of(conn, event_id(county_id, today)) if (county_id and cc.is_church_day(today)) else None
    if cc.is_church_day(today) and now < sitting_window(today)[1] and (s is None or s["state"] == "scheduled"): return today
    return next((today + k for k in range(1, 8) if cc.is_church_day(today + k)), today + 7)

def hold_case(state, d_ord, case_id):
    if state is not None and case_id:
        h = state.setdefault(CHURCH_HELD_KEY, {}); k = str(int(d_ord))
        h[k] = sorted(set(h.get(k) or []) | {case_id})

def _unhold_case(conn, case_id, state=None):
    st = state if state is not None else je._load_state(conn)
    held = st.get(CHURCH_HELD_KEY) or {}
    new_h = {k: v for k, v in ((k, [c for c in v if c != case_id]) for k, v in held.items()) if v}
    if new_h != held:
        st[CHURCH_HELD_KEY] = new_h
        if state is None: je._save_state(conn, st)

def held_due(conn, d_ord, events, state):
    """Auto-doom unattended Sunday player-stake church cases on Monday+ as of Sunday (`q`)."""
    doomed, held = 0, dict((state or {}).get(CHURCH_HELD_KEY) or {})
    from db import faith_policy
    for key in sorted(held, key=int):
        q = int(key)
        if q >= int(d_ord):
            continue
        for cid in held.pop(key):
            case = je.case_of(conn, cid)
            county = (case or {}).get("county_id") or ""
            head = cc.head_of(conn, county) if _open(case) else None
            if head and faith_policy.church_court_sits(conn, county) and (case.get("crime") != "apostasy" or (case.get("detail_obj") or {}).get("sacrilege") or faith_policy.apostasy_heard(conn, county, case.get("accused_id"))):
                doomed += int(bool(cc.church_doom(conn, case, head, q, events, attended=False).get("kind")))
    if state is not None:
        state[CHURCH_HELD_KEY] = held
    return doomed

def docket(conn, county_id, before_minute=None, pid=None):
    from db import faith_policy
    cases = [c for c in cc.church_docket(conn, county_id, before_minute=before_minute)
             if c.get("crime") != "apostasy" or (c.get("detail_obj") or {}).get("sacrilege") or faith_policy.apostasy_heard(conn, county_id, c.get("accused_id"))]
    return sorted(cases, key=lambda c: (0 if player_stake(conn, c, pid) else 1, -int(jm.classify(c["crime"])["severity"]), int(c.get("minted_minute") or 0), c["id"]))

def _queue_for(conn, case, head_id, pid):
    q = [(head_id, "church_judge")] if head_id and head_id != pid else []
    q += [(case.get(k), r) for k, r in (("accuser_id", "accuser"), ("accused_id", "accused")) if case.get(k) and case.get(k) != pid and cc._alive(conn, case.get(k))]
    return q + [(w, "witness") for w in (ms.case_cast(conn, case).get("witnesses") or ()) if w not in (head_id, pid)]

def _context(conn, rid, player_id, now_min):
    from db import faith_policy
    seat = seat_at_room(conn, rid)
    if not seat or not faith_policy.church_court_sits(conn, seat["county_id"]): return None
    now = _now(conn) if now_min is None else int(now_min)
    d_ord, captive = now // 1440, _is_captive(conn, player_id, now // 1440)
    opens, ends = sitting_window(d_ord)
    cases = docket(conn, seat["county_id"], before_minute=cc.sitting_minute(d_ord), pid=player_id)
    return seat, now, d_ord, opens, ends, captive, ([c for c in cases if c.get("accused_id") == player_id] if captive else cases)

def offer_for(conn, room_id, player_id, state=None, *, now_min=None):
    """Room offer for Sunday church court (lord, guest, intercessor; captive only if accused)."""
    ctx = _context(conn, room_id, player_id, now_min)
    if not ctx: return None
    seat, now, d_ord, opens, ends, captive, cases = ctx
    import parley_session as ps
    fstate = ps.formal_state() if ps.formal_is_court() else {}
    active = bool(is_church_ev(fstate.get("ev_id")) and fstate.get("room_id") == room_id)
    ev_id = (fstate.get("ev_id") or "") if active else event_id(seat["county_id"], d_ord)
    sitting = sitting_of(conn, ev_id)
    if not active and (not cc.is_church_day(d_ord) or now >= ends or (sitting and sitting["state"] != "scheduled")): return None
    called = (ps.court_state() or {}).get("called") if active else ""
    case = (je.case_of(conn, called) if called else None) or (cases[0] if cases else None)
    role = player_role(conn, case, player_id) if case else "onlooker"
    if (not case and not active) or (captive and role != "accused"): return None
    acc_id = (case.get("accused_id") or "") if case else ""
    ck_off = case_kind_of(case) if case else "offence"
    ctitle = (f"Church court: {ck_off}" if ck_off in ("annulment", "dispensation") else f"Church court: {jm.case_word(case['crime'])}") if case else "Church court"
    return {"kind": "church_court", "case_kind": ck_off,
            "case_id": case["id"] if case else "", "title": ctitle,
            "court_room_id": room_id, "chair_id": seat["head_id"], "chair_name": seat["head_name"],
            "accused_id": acc_id, "accused_name": _name(conn, acc_id), "role": role,
            "can_convene": bool(not active and cases and opens <= now < ends), "active": active,
            "ev_id": ev_id, "county_id": seat["county_id"], "town_name": seat["town_name"],
            "room_id": room_id, "room_name": seat["room_name"], "heard": len(cases), "opens_abs": opens, "ends_abs": ends}

def convene(conn, player_id, case_id=None, state=None, *, room_id=None, locations=None, now_min=None):
    """Convene physical Church Court in MODE_COURT; places cast & returns contract payload."""
    import parley_session as ps
    locs = ms._locations() if locations is None else locations
    rid = room_id or locs.get(player_id) or _loc(conn, player_id)
    ctx = _context(conn, rid, player_id, now_min)
    if not ctx: return {"ok": False, "reason": "No church court sits here."}
    seat, now, d_ord, opens, ends, captive, cases = ctx
    ev_id = event_id(seat["county_id"], d_ord)
    if not cc.is_church_day(d_ord) or not (opens <= now < ends): return {"ok": False, "reason": "The church court is not in session now."}
    if ps.formal_live() and ps.formal_state().get("ev_id") != ev_id: return {"ok": False, "reason": "Another sitting is already in session."}
    if case_id:
        want = je.case_of(conn, case_id)
        if not _open(want) or (captive and want.get("accused_id") != player_id): return {"ok": False, "reason": "That matter is not before the church court."}
        cases = [want] + [c for c in cases if c["id"] != want["id"]]
    if not cases: return {"ok": False, "reason": "A captive cannot attend unless summoned as the accused." if captive else "Nothing stands before the church court."}
    heard, head_id = cases[:HEARD_CAP], seat["head_id"]
    heard_ids, primary, cast, seen = [c["id"] for c in heard], heard[0], [], {player_id}
    for cid, role in ([(head_id, "judge")] + [p for c in heard for cc_ in (ms.case_cast(conn, c),)
                      for p in ((cc_["accuser"], "accuser"), (cc_["accused"], "accused"), *((w, "witness") for w in cc_["witnesses"]))]):
        if cid and cid not in seen and cc._alive(conn, cid): seen.add(cid); cast.append({"cid": cid, "name": _name(conn, cid), "role": role})
    outsiders = ms.place_outsiders(conn, "", cast, rid, now, locs)
    try:
        from db import council_session as cs
        cs.summon(conn, "", cast, rid, seat["room_name"], now, locations=locs, minutes=max(cs.MIN_SUMMON_MIN, ends - now))
    except Exception as exc: print(f"[church] summons skipped: {exc}")
    det = {"county_id": seat["county_id"], "d_ord": d_ord, "chair_id": head_id, "chair_name": seat["head_name"],
           "heard": heard_ids, "cast": [m["cid"] for m in cast], "outsiders": outsiders, "flags": {"church_court": True}}
    if not sitting_of(conn, ev_id):
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: $type, fort_id: '', room_id: $r, room_name: $rn, "
            "subject_id: $subj, target_id: '', thread_id: '', template_key: 'church_sitting', state: 'scheduled', "
            "juiciness: 4, is_public: true, abs_minute: $abs, duration_min: $dur, created_date: $day, rumor_t0: 0, detail: $detail})",
            {"id": ev_id, "d": f"The church court sits at {seat_place_label(conn, seat)}.", "type": EVENT_TYPE, "r": str(rid or ""),
             "rn": str(seat["room_name"] or ""), "subj": str(head_id or ""), "abs": int(opens), "dur": int(ends - opens),
             "day": datetime.date.fromordinal(d_ord), "detail": json.dumps(det)})
    else:
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.state = 'scheduled'", {"id": ev_id, "d": json.dumps(det)})
    ps.set_formal(True, chair_id=head_id, ev_id=ev_id, ends_abs=ends, seated=[m["cid"] for m in cast], room_id=rid, mode=ps.MODE_COURT, judge_id=head_id)
    ps.set_court(heard_ids, 0, _queue_for(conn, primary, head_id, player_id), called=primary["id"])
    session = dict(ps.formal_state()); session["seated"] = sorted(session.get("seated") or ())
    return {"ok": True, "session": session, "case_id": primary["id"], "case_kind": case_kind_of(primary),
            "docket": heard_ids, "cast": cast, "chair_id": head_id, "chair_name": seat["head_name"],
            "role": player_role(conn, primary, player_id), "ev_id": ev_id, "room_id": rid, "ends_abs": ends}

def _social_echo(conn, case, head_id, kind, now_min, seated, player_id):
    jdid, county, accused, is_pub = case.get("_judgement_deed") or "", case.get("county_id") or "", case.get("accused_id") or "", kind in PUBLIC_ECHO_DOOMS
    if jdid:
        try:
            from db import deeds
            aud = (set(seated or ()) | ({player_id} if player_id else set()) | (set(cc.parish_of(conn, county)) if is_pub else set())) - {accused, head_id, ""}
            deeds.learn_batch(conn, sorted(aud), jdid, "moot", now_min, queue=is_pub)
        except Exception as exc:
            print(f"[church] judgement echo skipped: {exc}")
    if not is_pub:
        return None
    try:
        from db import word
        seat = word.seat_of(conn, player_id or word._player(conn)) or ""
        fact = f"Proclaimed before the parish by {word.tok(head_id)}: {word.tok(accused)} was sentenced for {jm.case_word(case['crime'])} - {cc._PHRASE.get(kind, kind.replace('_', ' '))}."
        return word.send_word(conn, facts=[fact], subjects=[accused], origin_id=seat or county, scope=word.HOUSEHOLD if seat else word.FAR, kind=cc.EVENT_KIND, sender=head_id, at_minute=now_min, deed_id=jdid or None)
    except Exception as exc:
        print(f"[church] parish announcement skipped: {exc}")
        return None

def doom(conn, player_id, case_id, verdict=None, state=None, *, llm_choice=None,
         intercession=0.0, now_min=None, locations=None, events=None, close_if_done=True):
    """Apply attended church-court verdict (`llm_choice` -> `verdict` -> deterministic fallback)."""
    import parley_session as ps
    case = je.case_of(conn, case_id) if case_id else None
    if not _open(case): return {"ok": False, "case_id": case_id or "", "reason": "No open church matter."}
    fstate = ps.formal_state() if ps.formal_is_court() else {}
    ev_id = fstate.get("ev_id") or ""
    head_id = (ps.formal_judge() if is_church_ev(ev_id) else None) or cc.head_of(conn, case.get("county_id") or "")
    if not head_id: return {"ok": False, "case_id": case_id, "reason": "No church head presides."}
    now, legal = _now(conn) if now_min is None else int(now_min), cc.legal_dooms_for(conn, case, attended=True)
    norm = lambda v: _DOOM_ALIAS.get(str(v or "").strip().lower(), str(v or "").strip().lower())
    lv, rv = norm(llm_choice), norm(verdict)
    chosen, source = (lv, "llm") if (lv and lv in legal) else ((rv, "verdict") if (rv and rv in legal) else (None, "rules"))
    bonus = max(INTERCESSION_CLAMP[0], min(INTERCESSION_CLAMP[1], float(intercession or 0.0)))
    res = cc.church_doom(conn, case, head_id, now // 1440, events, attended=True, forced_doom=chosen, clear_bonus=bonus)
    if not res.get("ok"): return {"ok": False, "case_id": case_id, "reason": res.get("reason") or "Doom refused."}
    _unhold_case(conn, case_id, state=state)
    echo_ev = _social_echo(conn, case, head_id, res.get("kind") or "", now, fstate.get("seated"), player_id)
    risen, next_id = False, ""
    if is_church_ev(ev_id):
        ids = list((ps.court_state() or {}).get("case_ids") or ())
        for idx, cid in enumerate(ids):
            c = je.case_of(conn, cid)
            if _open(c): next_id = cid; ps.set_court(ids, idx, _queue_for(conn, c, head_id, player_id), called=cid); break
        if not next_id and close_if_done: rise(conn, ev_id, now, locations=locations, events=events, close_register=True); risen = True
    _rkind = res.get("kind") or ""
    return {"ok": True, "case_id": case_id, "case_kind": case_kind_of(case), "kind": _rkind,
            "phrase": cc._PHRASE.get(_rkind, _rkind.replace("_", " ")),
            "doom": res, "source": source, "attended": True, "role": player_role(conn, case, player_id),
            "intercession": bonus, "echo_ev": echo_ev, "risen": risen, "next_case_id": next_id}

def rise(conn, sitting, now_min, locations=None, events=None, close_register=True):
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting: return {"ev_id": "", "doomed": [], "released": 0}
    det, doomed = sitting["detail"], []
    d_ord, head_id = int(det.get("d_ord") or sitting["abs_minute"] // 1440), det.get("chair_id") or cc.head_of(conn, det.get("county_id") or "")
    for cid in det.get("heard") or ():
        case = je.case_of(conn, cid)
        if _open(case) and head_id: cc.church_doom(conn, case, head_id, d_ord, events, attended=False); doomed.append(cid)
    ms.close(conn, sitting["id"], {"doomed_at_rise": doomed, "closed_abs": int(now_min), "account": "The church court rose."}, now_min, close_register=close_register)
    released = 0
    try:
        from db import council_session as cs
        released = cs.release_the_hall(conn, sitting["room_id"]) if sitting["room_id"] else 0
    except Exception as exc: print(f"[church] hall release skipped: {exc}")
    ms.send_home(conn, "", det.get("outsiders"), now_min, locations)
    return {"ev_id": sitting["id"], "doomed": doomed, "released": released}

def on_pressed(conn, case_id, *, day=None):
    """Mint sealed `church_summons` when player or household kin is accused. Idempotent."""
    case = je.case_of(conn, case_id) if case_id else None
    pid, accused = je._player_cid(conn), (case or {}).get("accused_id") or ""
    if not _open(case) or not pid or (accused != pid and not _is_kin_or_household(conn, accused, pid)): return None
    det = case.get("detail_obj") or {}
    if det.get("church_summons_sent"): return None
    county, seat = case.get("county_id") or "", cc.seat_of(conn, case.get("county_id") or "") or {}
    d_ord, head = (int(day) if day is not None else next_sitting_day(conn, _now(conn), county)), seat.get("head_id") or ""
    where = seat_place_label(conn, seat)
    d = datetime.date.fromordinal(d_ord)
    fmt = dict(word=jm.case_word(case["crime"]), head=_name(conn, head) or "the church head",
               where=where, day=f"{d.day} {d.strftime('%B')}")
    body = _SUMMONS_SELF.format(**fmt) if accused == pid else _SUMMONS_KIN.format(accused=_name(conn, accused) or "your kin", **fmt)
    lid = None
    try:
        from db import instrument_cover
        lid = instrument_cover.mint_sealed(conn, "church_summons", head or case.get("accuser_id") or "", pid, body, intent="court_summons", drama_ev=case_id)
    except Exception as exc: print(f"[church] summons letter skipped: {exc}")
    det["church_summons_sent"], det["church_summons_for"] = True, d_ord
    case["detail_obj"] = det; je._save_case_detail(conn, case)
    return {"letter": lid, "day": d_ord, "accused_id": accused}
