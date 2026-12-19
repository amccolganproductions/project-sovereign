"""confession.py — Confession, Sacramental Seal & Multi-Faith Atonement (OI-767).
Server-authoritative across all 10 faiths; state lives in `GameState.religion_state` (never `Structure.blob`).
"""
import datetime
from db import church_court, deed_record, deeds, holy_sites, outfit_store, pilgrimage_vows
from db import purse, religion, religion_catalog as catalog, religion_mechanics as rm
from db import town_services, virtues

FAITH_MODES = {"rel_catholic": "cleric_confession", "rel_orthodox": "cleric_fast", "rel_sunni": "law_amends",
               "rel_jewish": "law_amends", "rel_matriarchal": "vigil_offering", "rel_cathar": "consolamentum",
               "rel_norse": "none", "rel_tengri": "none", "rel_slavic": "none", "rel_atheism": "none"}
VALID_PENANCE_KINDS, SEAL_BREACH_REASONS = ("prayer", "fast", "coin", "pilgrimage"), ("bribe", "interrogation", "blackmail")
CONFESSION_PIETY_DAY_CAP, CHAPEL_HOURS, _NPC_ATONE_DAY_CAP = 6, range(7, 20), 3
_rows, _one, _h01 = religion._rows, religion._one, religion.h01
_today_ord, _char_loc = pilgrimage_vows._today_ord, pilgrimage_vows._char_loc
REASON_MESSAGES = {
    "not_holy_place": "Confession must be heard in a chapel or church.", "captive_barred": "You are held captive and cannot freely approach the altar.",
    "faith_no_confession": "Your faith keeps no rite of confession.", "faith_no_atonement": "Your faith keeps no rite of atonement.",
    "not_same_faith_clergy": "Confession must be heard by clergy of your own faith.", "deed_not_eligible": "That sin cannot be confessed or is already absolved.",
    "not_doer": "You may only confess your own sins.", "deed_missing": "That sin could not be found.", "insufficient_coin": "Your purse cannot cover that penance.",
    "no_holy_site": "No holy site of your faith is known for a pilgrimage vow.", "no_victim": "No living wronged party stands to receive amends.",
    "alms_too_small": "That offering is too small for atonement.", "amends_too_small": "That restitution is too small to make amends.",
    "seal_inviolable": "The priest will not break the seal of confession.", "seal_held": "The priest holds firm to the seal of confession.",
    "not_sealed": "That confession was not given under the seal.", "invalid_args": "Confession requires a confessor and a sin to name."}
ENUM_LABELS = {"penance_fast": "a penance fast", "penance_broken": "a broken penance fast", "public_penance": "public penance",
               "guard_sergeant": "Captain of the Guard", "heresy_gaol": "imprisonment for heresy", "heresy_exile": "exile for heresy",
               "heresy_recant": "recantation of heresy", "heresy_excommunicate": "excommunication for heresy"}
_CLERGY_RANK_ORDER = ("bishop", "metropolitan", "grand mufti", "chief rabbi", "high priestess", "high godi", "high volkhv", "great kam",
                      "grand perfect", "abbot", "abbess", "hegumen", "elder sister", "archdeacon", "protopresbyter", "qadi", "av beth din",
                      "court chaplain", "chaplain", "court priest", "priest", "priestess", "imam", "rabbi", "godi", "volkhv", "kam", "elder", "hermit", "monk", "nun")
def humanize_reason(reason, fallback="") -> str:
    k = str(reason or "").strip()
    return (REASON_MESSAGES.get(k.lower()) or ENUM_LABELS.get(k.lower()) or (k.replace("_", " ") if ("_" in k and " " not in k) else k)) if k else fallback
def humanize_enum(key) -> str:
    k = str(key or "").strip(); return ENUM_LABELS.get(k.lower(), k.replace("_", " ")) if k else ""
def format_fast_date(day_ord) -> str:
    if not day_ord: return ""
    try: dt = datetime.date.fromordinal(max(1, int(day_ord))); return f"{dt.day} {dt.strftime('%B %Y')}"
    except Exception: return ""
def format_fast_lines(priest_name, penitent_name, day_ord) -> dict:
    ds, pr, pe = format_fast_date(day_ord), str(priest_name or "the priest").strip() or "the priest", str(penitent_name or "The penitent").strip() or "The penitent"
    until = f"until {ds}" if ds else "as ordered"
    return {"date": ds, "player_line": f"You accept {pr}'s fast {until}.", "npc_line": f"{pe} accepts your fast {until}.", "note": f"fast imposed {until}"}
def clergy_rank_title(conn, cid, roles=None) -> str:
    rlist = list(roles) if roles is not None else (list((_one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": str(cid)}) or [[]])[0] or ()) if (conn and cid) else [])
    by_low = {str(x).strip().lower(): str(x).strip() for x in rlist if x and str(x).strip().lower() not in ("church head", "resident", "household", "player", "liege", "shadow")}
    for want in _CLERGY_RANK_ORDER:
        if want in by_low: return by_low[want]
    faith = _faith_of(conn, cid) if (conn and cid) else "rel_catholic"
    if conn and cid and (loc := _char_loc(conn, str(cid))):
        _, blob, _, sname = town_services._structure_of(conn, loc)
        tag = f"{blob.get('charter_subcategory') or ''} {blob.get('kind') or ''} {sname}".lower()
        if "cathedral" in tag: return catalog.bishop_title(faith) or "Bishop"
        if any(w in tag for w in ("monastery", "abbey", "priory")): return catalog.clergy_title(faith, "monastic") or "Abbot"
    return catalog.clergy_title(faith, "parish") or "Priest"
def in_holy_place(conn, loc_id) -> bool: return bool(conn and loc_id and town_services.alms_place(conn, str(loc_id)))
def holy_place_status(conn, loc_id, *, penitent_id=None, priest_id=None, day=None, locations=None) -> dict:
    if in_holy_place(conn, loc_id): return {"in_holy_place": True, "holy_place_reason": ""}
    if conn and penitent_id and priest_id:
        locs = _live_locations(locations)
        ploc, prloc = _char_loc(conn, str(penitent_id), locations=locs), _char_loc(conn, str(priest_id), locations=locs)
        if _is_captive(conn, str(penitent_id), int(day if day is not None else _today_ord(conn))) and ploc and prloc == ploc: return {"in_holy_place": True, "holy_place_reason": ""}
    return {"in_holy_place": False, "holy_place_reason": REASON_MESSAGES["not_holy_place"]}
_fail = lambda r, **kw: {"ok": False, "reason": r, "message": humanize_reason(r), **kw}

def _now_min(conn, day=None): return int(day) * 1440 + 600 if day is not None else (int(deeds._now(conn) or 0) or _today_ord(conn) * 1440 + 600)
def _faith_of(conn, cid):
    if not conn or not cid: return ""
    pub, sec = religion.religion_of(conn, str(cid))
    return catalog.resolve_id(pub or sec or "") if (pub or sec) else ""
def faith_mode_of(conn, char_id) -> str:
    """Return the atonement mode for `char_id`'s faith across all 10 faiths."""
    return FAITH_MODES.get(_faith_of(conn, char_id), "none")
def _char_meta(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.gender, ''), coalesce(c.is_dead, false), coalesce(c.visible_traits, []), coalesce(c.hidden_traits, [])", {"c": str(cid)})
    return (str(r[0] or ""), str(r[1] or ""), bool(r[2]), set(r[3] or ()) | set(r[4] or ())) if r else ("", "", True, set())
def _county_of_char(conn, cid, fallback_cid=""):
    from db import location_chain
    for who in (cid, fallback_cid):
        for rel in ("LOCATED_IN", "SLEEPS_AT") if who else ():
            r = _one(conn, f"MATCH (c:Character {{id: $c}})-[:{rel}]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(who)})
            if r and r[0]:
                co = location_chain.county_of_location(conn, str(r[0]))
                if co: return str(co)
    return ""
def _is_captive(conn, cid, day_ord):
    try:
        from db import dungeon
        if dungeon.edge_of(conn, str(cid)) is not None: return True
    except Exception: pass
    if outfit_store.has_column(conn, "Character", "gaoled_until_day"):
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)", {"c": str(cid)})
        return bool(r and int(r[0] or 0) > int(day_ord))
    return False
def _st(conn, save=None):
    rm.ensure_schema(conn)
    if save is not None: rm._save_religion_state(conn, save); return save
    st = rm._religion_state(conn)
    return st if isinstance(st, dict) else {}
def _ease_stress(conn, cid, sev, frac=1.0):
    try:
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": str(cid)})
        cur = max(0, int(r[0] or 0)) if r else 0
        drop = min(cur, max(1, int(round((4 + min(9, int(sev or 1)) * 2) * frac)))) if r else 0
        if drop > 0: conn.execute("MATCH (c:Character {id: $c}) SET c.stress = $s", {"c": str(cid), "s": cur - drop})
        return -drop
    except Exception: return 0
def _absolve_reward(conn, pid, did, outcome, sev, kind, day_ord):
    if did: deeds.set_outcome(conn, did, outcome, absolved=True, absolved_by="penance")
    st = _st(conn)
    cp = st.get("confession_piety")
    if not isinstance(cp, dict) or int(cp.get("day") or 0) != int(day_ord): cp = {"day": int(day_ord), "by_char": {}}
    by = cp.setdefault("by_char", {})
    used, want = int(by.get(pid) or 0), min(4, max(2, 1 + int(sev or 1) // 2))
    piety_d = max(0, min(want, CONFESSION_PIETY_DAY_CAP - used))
    if piety_d > 0:
        religion.grant_piety(conn, pid, piety_d, "confession_atonement")
        by[pid] = used + piety_d; st["confession_piety"] = cp; _st(conn, st)
    stress_d, ex_lifted = _ease_stress(conn, pid, sev), False
    if outfit_store.has_column(conn, "Character", "excommunicated"):
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.excommunicated, false)", {"c": str(pid)})
        if r and r[0] and (int(sev or 1) >= 5 or kind in ("pilgrimage", "coin", "fast", "amends", "consolamentum")):
            try: church_court.absolve_on_penance(conn, str(pid))
            except Exception: pass
            conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false, c.excommunicated_day = 0", {"c": str(pid)}); ex_lifted = True
    return piety_d, stress_d, ex_lifted
def _best_site(conn, faith_id):
    cands = sorted((0 if sf == faith_id else 1, str(lid)) for lid, s in (holy_sites.sites_of(conn) or {}).items()
                   for sf in (catalog.resolve_id(s.get("faith") or "") if isinstance(s, dict) else "",)
                   if sf and (sf == faith_id or catalog.tolerance(faith_id, sf) >= catalog.TOL_TOLERATED))
    return cands[0][1] if cands else ""
def _pay_church(conn, payer_id, fee_d, why, priest_id=""):
    fee_d = max(0, int(fee_d or 0))
    if fee_d <= 0: return 0
    if purse.balance(conn, (purse.CHAR, payer_id)) < fee_d: return -1
    cid = _county_of_char(conn, payer_id, priest_id)
    moved = purse.transfer(conn, (purse.CHAR, payer_id), (purse.CHURCH, cid), fee_d, why) if cid else 0
    return moved if (moved > 0 or not priest_id or priest_id == payer_id) else purse.transfer(conn, (purse.CHAR, payer_id), (purse.CHAR, priest_id), fee_d, why)
def _penance_label(k, f=0, d=0):
    return {"prayer": "Prayers of contrition", "fast": f"A {max(1, int(d or 3))}-day fast",
            "coin": f"Penitential alms ({int(f or 0)}d to the church)", "pilgrimage": "A penitential pilgrimage vow"}.get(k, "Prayers of contrition")
def _suggest_penance(conn, mode, faith_id, priest_id, deed):
    sev, tr = max(1, min(9, int((deed or {}).get("severity") or 1))), _char_meta(conn, priest_id)[3]
    soft = "Compassionate" in tr or "Forgiving" in tr
    mult = (1.35 if "Greedy" in tr else 1.0) * (1.15 if "Zealous" in tr else 1.0) * (0.65 if soft else 1.0) * (0.75 if "Generous" in tr else 1.0)
    fee_d, fdays = max(6, int(round(church_court.penance_fee(sev) * mult))), max(3, min(40, sev * 3 + (4 if "Zealous" in tr else -2 if "Compassionate" in tr else 0)))
    if sev >= 7 and not (sev == 7 and soft) and _best_site(conn, faith_id): k, f, d = "pilgrimage", 0, 0
    elif mode == "consolamentum": k, f, d = ("prayer", 0, 0) if sev <= 4 else ("fast", 0, fdays)
    elif mode == "cleric_fast": k, f, d = ("prayer", 0, 0) if (sev <= 2 and soft) else ("fast", 0, fdays)
    elif sev <= 2 and "Greedy" not in tr: k, f, d = "prayer", 0, 0
    else: k, f, d = "coin", fee_d, 0
    return {"kind": k, "fee_d": f, "fast_days": d, "label": _penance_label(k, f, d)}
def _check_doer_deed(conn, aid, did):
    deed = deeds.get(conn, did)
    if not deed or deed.get("absolved"): return None, None, "deed_not_eligible"
    inv = deeds.involved(conn, did)
    return (deed, inv, "") if any(c == aid and r in ("actor", "partner", "turner") for c, r in inv) else (None, None, "not_doer")

def _live_locations(locations=None):
    if isinstance(locations, dict): return locations
    import sys
    m = sys.modules.get("main")
    if m is None:
        try: import mainref; m = mainref.live_main()
        except Exception: m = None
    return locs if isinstance((locs := getattr(m, "character_locations", None) if m else None), dict) else None
def _room_occupants(conn, room_id, locations=None):
    rid, locs = str(room_id or ""), _live_locations(locations)
    if not conn or not rid: return []
    static = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"r": rid}) if r and r[0]}
    ids = sorted(({str(c) for c, l in locs.items() if c and str(l) == rid} | {c for c in static if c not in locs}) if locs else static)
    return _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles ORDER BY c.id", {"ids": ids}) if ids else []

def bystanders_in_earshot(conn, room_id, penitent_id, priest_id, *, locations=None) -> list:
    """Return [{id, name, role}] of living non-clergy bystanders in `room_id` who could overhear."""
    rid, pid, pr = str(room_id or ""), str(penitent_id or ""), str(priest_id or "")
    if not conn or not rid: return []
    faith, out = _faith_of(conn, pid), []
    for cid, nm, roles in _room_occupants(conn, rid, locations=locations):
        if not cid or cid in (pid, pr) or (faith and rm.is_faith_clergy(conn, cid, faith)): continue
        raw_role = next((str(x) for x in (roles or ()) if x), "")
        out.append({"id": str(cid), "name": str(nm or ""), "role": humanize_enum(raw_role) if raw_role.lower() in ENUM_LABELS else raw_role})
    return out

def eligible_sins(conn, actor_id, priest_id=None) -> list:
    """Return unabsolved sinful/shameful deeds (BOTH secret and public) for `actor_id`."""
    if not conn or not actor_id: return []
    aid, fmode, namer, items = str(actor_id), faith_mode_of(conn, actor_id), deeds.viewer_namer(conn, str(actor_id)), []
    for d in deeds.deeds_of(conn, aid, roles=("actor", "partner", "turner"), limit=None, whole=True):
        kind = d.get("kind") or ""
        if d.get("rumour") or d.get("absolved") or (kind != "broken_vow" and (deeds.blameless(d) or not deeds.is_shameful(d))) or deeds._exempt_same_sex_deed(conn, aid, d): continue
        did, inv = d["id"], deeds.involved(conn, d["id"])
        inside, krows = {c for c, _r in inv}, deeds.knowers(conn, did)
        vid, sev = next((c for c, r in inv if r == "victim" and c and c != aid), ""), max(1, min(9, int(d.get("severity") or 1)))
        items.append(((-sev, -int(d.get("minute") or 0), did), {
            "deed_id": did, "kind": kind, "severity": sev, "faith_mode": fmode,
            "label": deed_record.render(d, inv, nm=namer, viewer=aid, secret_ok=True) or d.get("text") or kind.replace("_", " "),
            "secret": bool(deeds.little_known(inside, krows)), "knowers_count": sum(1 for c, _v, _p in krows if c not in inside),
            "victim_id": vid, "victim_name": _char_meta(conn, vid)[0] if vid else "",
        }))
    return [x[1] for x in sorted(items, key=lambda x: x[0])]

def _is_confessor(conn, pr, faith):
    if not pr or not faith: return False
    if rm.is_faith_clergy(conn, pr, faith): return True
    if _faith_of(conn, pr) != faith: return False
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), c.roles", {"c": str(pr)})
    return bool(r and not r[0] and any(str(x).lower() == "hermit" for x in (r[1] or ())))

def start_confession(conn, penitent_id, priest_id, deed_id, *, room_id="", whispering=True, day=None, locations=None) -> dict:
    """Begin confession with same-faith clergy (holy place, or visiting clergy for captives); seals priest's edge."""
    pid, pr, did = str(penitent_id or ""), str(priest_id or ""), str(deed_id or "")
    if not pid or not pr or not did or pid == pr: return _fail("invalid_args")
    faith = _faith_of(conn, pid); mode = FAITH_MODES.get(faith, "none")
    if mode not in ("cleric_confession", "cleric_fast", "consolamentum"): return _fail("faith_no_confession", faith_mode=mode)
    if not _is_confessor(conn, pr, faith): return _fail("not_same_faith_clergy")
    locs = _live_locations(locations)
    day_ord, ploc, prloc = int(day if day is not None else _today_ord(conn)), _char_loc(conn, pid, locations=locs), _char_loc(conn, pr, locations=locs)
    loc = str(room_id or "") or ploc or prloc
    if _is_captive(conn, pid, day_ord):
        if not (ploc and prloc == ploc and (not room_id or room_id == ploc)): return _fail("captive_barred")
        loc = ploc
    elif not in_holy_place(conn, loc): return _fail("not_holy_place")
    deed, _inv, err = _check_doer_deed(conn, pid, did)
    if err: return _fail(err)
    now_min = _now_min(conn, day)
    deeds.learn(conn, pr, did, "confessed", minute=now_min, feel="esteem", queue=False, source=pid, hushed_by=pid, hush_how="seal")
    overheard = []
    for b in (bystanders_in_earshot(conn, loc, pid, pr, locations=locs) if (not whispering and loc) else ()):
        deeds.learn(conn, b["id"], did, "told", minute=now_min, feel=True, queue=True, source=pid); overheard.append(b["id"])
    sugg, st = _suggest_penance(conn, mode, faith, pr, deed), _st(conn)
    st.setdefault("pending_confessions", {})[f"{pid}|{pr}|{did}"] = {"penitent_id": pid, "priest_id": pr, "deed_id": did, "day": day_ord, **sugg}
    _st(conn, st)
    return {"ok": True, "deed_id": did, "priest_id": pr, "faith_mode": mode, "suggested_penance": sugg, "overheard_by": overheard}

def propose_penance(conn, penitent_id, priest_id, deed_id, *, kind=None, fee_d=None, fast_days=None, withhold=False, day=None) -> dict:
    """Validate/clamp priest's penance choice (or withhold) and return DialoguePanel.setOffer payload."""
    pid, pr, did = str(penitent_id or ""), str(priest_id or ""), str(deed_id or "")
    deed = deeds.get(conn, did)
    if not deed: return _fail("deed_missing")
    key, st = f"{pid}|{pr}|{did}", _st(conn)
    pend = st.setdefault("pending_confessions", {})
    if withhold or kind == "withhold":
        pend.pop(key, None); _st(conn, st)
        return {"ok": True, "withhold": True, "deed_id": did, "priest_id": pr, "offer": None, "reason": "absolution_withheld"}
    faith, sev = _faith_of(conn, pid), max(1, min(9, int(deed.get("severity") or 1)))
    mode = FAITH_MODES.get(faith, "none"); sugg = _suggest_penance(conn, mode, faith, pr, deed)
    chosen = kind if kind in VALID_PENANCE_KINDS else sugg["kind"]
    if chosen == "pilgrimage" and not _best_site(conn, faith): chosen = "fast" if mode == "cleric_fast" else "coin"
    base_fee = church_court.penance_fee(sev)
    c_fee = max(6, min(max(60, base_fee * 2), int(fee_d))) if (chosen == "coin" and fee_d is not None) else (sugg["fee_d"] or base_fee if chosen == "coin" else 0)
    c_days = max(1, min(40, int(fast_days))) if (chosen == "fast" and fast_days is not None) else (sugg["fast_days"] or max(3, sev * 3) if chosen == "fast" else 0)
    label, day_ord = _penance_label(chosen, c_fee, c_days), int(day if day is not None else _today_ord(conn))
    pend[key] = {"penitent_id": pid, "priest_id": pr, "deed_id": did, "day": day_ord, "kind": chosen, "fee_d": c_fee, "fast_days": c_days, "label": label}; _st(conn, st)
    pname, pgender, _, _ = _char_meta(conn, pr)
    offer = {"from_cid": pr, "from_name": pname, "from_gender": pgender, "what": "penance", "kind": chosen, "deed_id": did, "amount": c_fee, "fee_d": c_fee,
             "fast_days": c_days, "can_cover": (purse.balance(conn, (purse.CHAR, pid)) >= c_fee) if chosen == "coin" else True, "label": label}
    return {"ok": True, "withhold": False, "deed_id": did, "priest_id": pr, "penance": {"kind": chosen, "fee_d": c_fee, "fast_days": c_days, "label": label}, "offer": offer}

def answer_penance(conn, penitent_id, priest_id, deed_id, accept: bool, *, day=None) -> dict:
    """Execute accepted penance (prayer/coin/fast/pilgrimage) or decline (seal remains intact)."""
    pid, pr, did = str(penitent_id or ""), str(priest_id or ""), str(deed_id or "")
    deed = deeds.get(conn, did)
    if not deed: return _fail("deed_missing")
    day_ord, key, st = int(day if day is not None else _today_ord(conn)), f"{pid}|{pr}|{did}", _st(conn)
    pend = st.setdefault("pending_confessions", {})
    rec = pend.pop(key, None)
    if not accept: _st(conn, st); return {"ok": True, "accepted": False, "absolved": False, "seal_intact": True, "deed_id": did}
    faith, sev = _faith_of(conn, pid), max(1, min(9, int(deed.get("severity") or 1)))
    if not isinstance(rec, dict): rec = _suggest_penance(conn, FAITH_MODES.get(faith, "none"), faith, pr, deed)
    kind = rec.get("kind") or "prayer"
    paid_d, fast_end, vow, absolved, piety_d, stress_d, ex_lifted = 0, 0, None, False, 0, 0, False
    if kind == "coin":
        fee_d = max(1, int(rec.get("fee_d") or church_court.penance_fee(sev)))
        paid_d = _pay_church(conn, pid, fee_d, "confession_penance", priest_id=pr)
        if paid_d < fee_d:
            pend[key] = rec; _st(conn, st)
            return _fail("insufficient_coin", accepted=False, absolved=False, seal_intact=True, fee_d=fee_d)
        absolved = True
    elif kind == "fast":
        fdays = max(1, int(rec.get("fast_days") or max(3, sev * 3)))
        fast_end = day_ord + fdays
        st.setdefault("penance_fasts", {})[f"{pid}|{did}"] = {"penitent_id": pid, "priest_id": pr, "deed_id": did, "start_day": day_ord, "end_day": fast_end, "fast_days": fdays, "severity": sev}
        deeds.set_outcome(conn, did, "penance_fast", absolved=False, absolved_by=""); stress_d = _ease_stress(conn, pid, sev, frac=0.35)
    elif kind == "pilgrimage":
        site = _best_site(conn, faith)
        vr = pilgrimage_vows.swear_vow(conn, pid, site, kind="penitential", style="humble", day_ord=day_ord) if site else _fail("no_holy_site")
        if not vr.get("ok"): _st(conn, st); return _fail(vr.get("reason") or "vow_failed")
        vow, absolved = vr.get("vow"), True
    else: absolved = True
    _st(conn, st)
    if absolved: piety_d, stress_d, ex_lifted = _absolve_reward(conn, pid, did, "penance", sev, kind, day_ord)
    return {"ok": True, "accepted": True, "kind": kind, "absolved": absolved, "paid_d": paid_d, "fast_end_day": fast_end,
            "fast_end_date": format_fast_date(fast_end) if fast_end else "",
            "vow": vow, "piety_delta": piety_d, "stress_delta": stress_d, "excommunication_lifted": ex_lifted, "deed_id": did}

def active_fasts(conn, cid, day=None) -> list:
    if not conn or not cid: return []
    c_s, d_ord = str(cid), int(day if day is not None else _today_ord(conn))
    return [dict(e, key=k) for k, e in sorted((_st(conn).get("penance_fasts") or {}).items())
            if isinstance(e, dict) and str(e.get("penitent_id") or "") == c_s and not e.get("broken") and int(e.get("end_day") or 0) > d_ord]
def fasting_prompt_cue(conn, cid, day=None) -> str:
    """<= 1 compact volatile prompt sentence while `cid` keeps an active penance fast."""
    cur = active_fasts(conn, cid, day=day)
    if not cur: return ""
    d_ord = int(day if day is not None else _today_ord(conn))
    rem = max(1, max(int(e.get("end_day") or d_ord) - d_ord for e in cur))
    import dialogue_dynamic_ext as _ddx_cf
    return _ddx_cf.fill(_ddx_cf.DYN_PENANCE_FAST, rem=rem, unit="day" if rem == 1 else "days")
def break_fast(conn, cid, *, day=None, reason="ate_while_fasting", witnesses=None) -> dict:
    """Void any active penance fast for `cid` when eating/drinking/feasting; mint `broken_vow`."""
    c_s, empty = str(cid or ""), {"ok": True, "broke": False, "count": 0, "deed_ids": [], "voided_sin_ids": []}
    if not conn or not c_s: return empty
    d_ord, st = int(day if day is not None else _today_ord(conn)), _st(conn)
    fasts = st.get("penance_fasts")
    hits = [(k, e) for k, e in sorted(fasts.items()) if isinstance(e, dict) and str(e.get("penitent_id") or "") == c_s and not e.get("broken") and int(e.get("end_day") or 0) > d_ord] if isinstance(fasts, dict) else []
    if not hits: return empty
    now_min, bv_ids, voided, (shows, betrays) = _now_min(conn, d_ord), [], [], virtues.DEED_VIRTUES.get("broken_vow", ((), ("Honest", "Zealous")))
    wlist = [str(w) for w in (witnesses or ()) if w and str(w) != c_s]
    for k, e in hits:
        fasts.pop(k, None)
        if (did := str(e.get("deed_id") or "")): deeds.set_outcome(conn, did, "penance_broken", absolved=False, absolved_by=""); voided.append(did)
        if (bv := deeds.record(conn, "broken_vow", c_s, ref_id=did, facts=["what:a penance fast", f"reason:{reason}"], minute=now_min, deed_id=f"deed_broken_fast_{deeds.h(f'{c_s}|{did}|{d_ord}')}")):
            bv_ids.append(bv)
            for w in wlist: deeds.learn(conn, w, bv, "saw", minute=now_min, feel=False, queue=False); virtues.judge(conn, w, c_s, shows, betrays, virtues.W_FIRSTHAND, "broken_vow", deed_id=bv)
    _st(conn, st); religion.grant_piety(conn, c_s, -4, "broken_fast")
    return {"ok": True, "broke": True, "count": len(hits), "deed_ids": bv_ids, "voided_sin_ids": voided}
def _reward_kept_fast(conn, pid, priest_id, did):
    religion.grant_piety(conn, pid, 2, "penance_fast_kept")
    if priest_id and priest_id != pid and not _char_meta(conn, priest_id)[2]: virtues.judge(conn, priest_id, pid, ("Temperate", "Zealous"), (), virtues.W_SECONDHAND, "penance_fast_kept", deed_id=did or "")
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.visible_traits, [])", {"c": str(pid)})
    vis = [str(t) for t in (r[0] or ()) if t] if r else []; vset = set(vis)
    add = "Temperate" if ("Temperate" not in vset and not (vset & {"Gluttonous", "Drunkard"})) else ("Zealous" if ("Zealous" not in vset and "Cynical" not in vset) else "")
    if add: conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v", {"c": str(pid), "v": vis + [add]})
    return add

def try_break_seal(conn, a1, a2, a3, a4=None, *, reason="bribe", day=None, contested=None) -> dict:
    """Deliberate seal breach. Accepts `(conn, investigator_cid, priest_cid, deed_id, day_ord)` or legacy `(conn, priest_id, deed_id, target_id, *, reason, day)`."""
    if not deeds.has_word_cols(conn): return _fail("seal_inviolable")
    new_sig = (a4 is not None) or (bool(a3) and deeds.get(conn, str(a3)) is not None and deeds.get(conn, str(a2)) is None)
    tg, pr, did, eff_day = (str(a1 or ""), str(a2 or ""), str(a3 or ""), a4 if a4 is not None else day) if new_sig else (str(a3 or ""), str(a1 or ""), str(a2 or ""), day)
    do_contest = bool(new_sig) if contested is None else bool(contested)
    row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN coalesce(r.hushed_by, ''), coalesce(r.hush_how, '')", {"c": pr, "d": did})
    if not row or row[1] != "seal" or not row[0]: return _fail("not_sealed")
    pr_tr = _char_meta(conn, pr)[3]
    if (pr_tr & {"Honest", "Zealous"}) or reason not in SEAL_BREACH_REASONS: return _fail("seal_inviolable")
    weak_ok = do_contest and reason in ("bribe", "blackmail") and bool(pr_tr & {"Greedy", "Craven"})
    if "Deceitful" not in pr_tr and not weak_ok: return _fail("seal_inviolable")
    if do_contest and tg:
        from db import skills as _sk
        d_ord = int(eff_day if eff_day is not None else _today_ord(conn))
        margin = int(_sk.skill_of(conn, tg, "intrigue") or 0) + (3 if "Deceitful" in pr_tr else 0) + (2 if reason == "blackmail" else 0) - int(_sk.skill_of(conn, pr, "learning") or 0)
        if margin < -4 or (margin < 2 and _h01(f"seal_press|{tg}|{pr}|{did}|{d_ord}") >= 0.5 + 0.1 * margin): return _fail("seal_held", priest_id=pr, investigator_id=tg, deed_id=did)
    penitent_id, now_min = str(row[0]), _now_min(conn, eff_day)
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) SET r.hushed_by = '', r.hush_how = 'lapsed:seal'", {"c": pr, "d": did})
    bv_id = f"deed_broken_vow_seal_{deeds.h(f'{pr}|{did}')}"
    rec_did = deeds.record(conn, "broken_vow", pr, victim_id=penitent_id, ref_id=did,
                           facts=["what:the seal of confession", f"reason:{reason}"], minute=now_min, deed_id=bv_id, also=[(pr, "breaker")]) or bv_id
    shows, betrays = virtues.DEED_VIRTUES.get("broken_vow", ((), ("Honest", "Zealous")))
    for w, wronged in ((tg, False), (penitent_id, True)):
        if w and w != pr:
            deeds.learn(conn, w, rec_did, "saw", minute=now_min, feel=False, queue=False)
            virtues.judge(conn, w, pr, shows, betrays, 1.0, "broken_vow", deed_id=rec_did, wronged=wronged)
    religion.grant_piety(conn, pr, -15, "broken_seal")
    case_id = ""
    if tg and tg != pr:
        deeds.learn(conn, tg, did, "told", minute=now_min, feel=True, queue=True, source=pr)
        try:
            from db import justice_engine as je
            county = _county_of_char(conn, pr, tg)
            if county and church_court.head_of(conn, county):
                case_id = je.mint_case(conn, f"seal_breach_{deeds.h(f'{pr}|{did}')}", "apostasy", pr, accuser_id=tg,
                                       county_id=county, minted_minute=now_min, court="church", state="accused",
                                       detail={"sacrilege": True, "reason": "seal_breach", "sealed_deed_id": did}, deed_id=rec_did) or ""
                if case_id:
                    try:
                        from db import church_session as _cs_sb
                        _cs_sb.on_pressed(conn, case_id)
                    except Exception: pass
        except Exception as exc: print(f"[confession] sacrilege case skipped: {exc}")
    return {"ok": True, "breached": True, "deed_id": did, "target_id": tg, "investigator_id": tg, "priest_id": pr, "broken_vow_deed_id": rec_did, "case_id": case_id, "reason": reason}

def perform_noncleric_atonement(conn, actor_id, deed_id, *, mode, victim_id=None, coin_d=0, room_id="", day=None) -> dict:
    """Execute Sunni/Jewish alms & amends, Sisters vigil/offering, or Cathar consolamentum."""
    aid, did, fmode = str(actor_id or ""), str(deed_id or ""), faith_mode_of(conn, actor_id)
    sec_faith = catalog.resolve_id(religion.secret_religion_of(conn, aid) or "")
    if fmode == "none" and not (mode == "consolamentum" and sec_faith == "rel_cathar"): return _fail("faith_no_atonement")
    deed, inv, err = _check_doer_deed(conn, aid, did)
    if err: return _fail(err)
    day_ord, sev, paid_d, vid_out = int(day if day is not None else _today_ord(conn)), max(1, min(9, int(deed.get("severity") or 1))), 0, ""
    if mode == "law_amends":
        _v_guess = str(victim_id or "") or next((c for c, r in inv if r == "victim" and c and c != aid), "")
        mode = "amends" if (_v_guess and _v_guess != aid and not _char_meta(conn, _v_guess)[2]) else "alms"
    if mode in ("alms", "vigil_offering") and _is_captive(conn, aid, day_ord): return _fail("captive_barred")
    if mode == "alms" and fmode == "law_amends":
        min_d = max(12, church_court.penance_fee(sev) // 2); pay = int(coin_d or min_d)
        if pay < min_d: return _fail("alms_too_small", min_d=min_d)
        if purse.balance(conn, (purse.CHAR, aid)) < pay: return _fail("insufficient_coin", needed_d=pay)
        cid = _county_of_char(conn, aid); paid_d = purse.transfer(conn, (purse.CHAR, aid), (purse.FOLK, cid), pay, "atonement_alms") if cid else 0
        if paid_d < pay: return _fail("no_county_purse")
    elif mode == "amends" and fmode == "law_amends":
        vid = str(victim_id or "") or next((c for c, r in inv if r == "victim" and c and c != aid), "")
        if not vid or vid == aid or _char_meta(conn, vid)[2]: return _fail("no_victim")
        min_d, pay = max(6, church_court.penance_fee(sev) // 2), int(coin_d or church_court.penance_fee(sev))
        if pay < min_d: return _fail("amends_too_small", min_d=min_d)
        if purse.balance(conn, (purse.CHAR, aid)) < pay: return _fail("insufficient_coin", needed_d=pay)
        paid_d = purse.transfer(conn, (purse.CHAR, aid), (purse.CHAR, vid), pay, "amends_restitution")
        if paid_d < pay: return _fail("transfer_failed")
        virtues.judge(conn, vid, aid, ("Just", "Honest"), (), 0.8, "amends_restitution", deed_id=did, graced=True); vid_out = vid
    elif mode == "vigil_offering" and fmode == "vigil_offering":
        pay = max(0, int(coin_d or 0))
        if pay > 0 and (paid_d := _pay_church(conn, aid, pay, "moon_vigil_offering")) < pay: return _fail("insufficient_coin", needed_d=pay)
    elif mode == "consolamentum" and (fmode == "consolamentum" or sec_faith == "rel_cathar"): pass
    else: return _fail("invalid_atonement_mode")
    piety_d, stress_d, ex_lifted = _absolve_reward(conn, aid, did, mode, sev, mode, day_ord)
    return {"ok": True, "mode": mode, "absolved": True, "deed_id": did, "paid_d": paid_d, "victim_id": vid_out,
            "piety_delta": piety_d, "stress_delta": stress_d, "excommunication_lifted": ex_lifted}

def daily_tick(conn, day) -> dict:
    """Complete matured Orthodox fasts and run keyed off-screen NPC atonement."""
    day_ord, st = int(day), _st(conn)
    fasts = st.setdefault("penance_fasts", {})
    done = [(k, e.get("penitent_id") or "", int(e.get("severity") or 1), e.get("deed_id") or "", e.get("priest_id") or "")
            for k, e in sorted(fasts.items()) if isinstance(e, dict) and not e.get("broken") and int(e.get("end_day") or 0) <= day_ord]
    for k, *_ in done: fasts.pop(k, None)
    run_npc = int(st.get("confession_last_day") or 0) < day_ord
    if run_npc: st["confession_last_day"] = day_ord
    _st(conn, st)
    for _k, pid, sev, did, pr_id in done:
        _absolve_reward(conn, pid, did, "penance", sev, "fast", day_ord)
        _reward_kept_fast(conn, pid, pr_id, did)
    npc_atoned = 0
    if run_npc:
        for (cid,) in _rows(conn, "MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles AND coalesce(d.absolved, false) = false AND coalesce(d.rumour, false) = false RETURN DISTINCT c.id ORDER BY c.id"):
            if npc_atoned >= _NPC_ATONE_DAY_CAP: break
            if _h01(f"npc_atone|{cid}|{day_ord}") >= 0.08: continue
            fmode = faith_mode_of(conn, cid)
            sins = eligible_sins(conn, cid) if fmode != "none" else []
            if not sins: continue
            s = sins[0]
            if fmode in ("cleric_confession", "cleric_fast"):
                fee = church_court.penance_fee(s["severity"])
                if purse.balance(conn, (purse.CHAR, cid)) >= fee + 12: _pay_church(conn, cid, fee, "npc_confession_penance")
                _absolve_reward(conn, cid, s["deed_id"], "penance", s["severity"], "coin", day_ord); npc_atoned += 1
            elif fmode == "law_amends":
                min_d = max(12, church_court.penance_fee(s["severity"]) // 2)
                if purse.balance(conn, (purse.CHAR, cid)) >= min_d + 12 and perform_noncleric_atonement(conn, cid, s["deed_id"], mode="alms", coin_d=min_d, day=day_ord).get("ok"): npc_atoned += 1
            elif fmode in ("vigil_offering", "consolamentum") and perform_noncleric_atonement(conn, cid, s["deed_id"], mode=fmode, day=day_ord).get("ok"): npc_atoned += 1
    return {"fasts_completed": len(done), "npc_atoned": npc_atoned, "day": day_ord}

def chapel_confession_beat(conn, room_id, day, *, hour=None, locations=None):
    """Stage one eavesdroppable NPC confession beat in a holy room during chaplain hours."""
    rid = str(room_id or "")
    if not rid or not town_services.alms_place(conn, rid) or (int(hour) if hour is not None else (_now_min(conn) % 1440) // 60) not in CHAPEL_HOURS: return None
    day_ord, st = int(day if day is not None else _today_ord(conn)), _st(conn)
    if int(st.setdefault("chapel_beats", {}).get(rid) or 0) >= day_ord: return None
    locs, priests, npcs = _live_locations(locations), [], []
    for cid, nm, roles in _room_occupants(conn, rid, locations=locs):
        faith = _faith_of(conn, cid)
        if FAITH_MODES.get(faith, "none") in ("cleric_confession", "cleric_fast", "consolamentum") and rm.is_faith_clergy(conn, cid, faith): priests.append((cid, str(nm or ""), faith))
        elif "Player" not in (roles or ()): npcs.append((cid, str(nm or ""), faith))
    for pr_id, pr_name, pr_faith in priests:
        for npc_id, npc_name, npc_faith in npcs:
            sins = eligible_sins(conn, npc_id, priest_id=pr_id) if npc_faith == pr_faith else []
            if not sins: continue
            did = sins[0]["deed_id"]; whispering = _h01(f"chapel_whisper|{npc_id}|{did}|{day_ord}") >= 0.25
            res = start_confession(conn, npc_id, pr_id, did, room_id=rid, whispering=whispering, day=day_ord, locations=locs)
            if not res.get("ok"): continue
            answer_penance(conn, npc_id, pr_id, did, True, day=day_ord)
            st2 = _st(conn); st2.setdefault("chapel_beats", {})[rid] = day_ord; _st(conn, st2)
            tone = "in a low whisper" if whispering else "loudly enough to carry across the stone"
            return {"ok": True, "room_id": rid, "penitent_id": npc_id, "penitent_name": npc_name, "priest_id": pr_id, "priest_name": pr_name,
                    "deed_id": did, "whispering": whispering, "overheard_by": res["overheard_by"], "narration": f"{npc_name} kneels before {pr_name} to make confession {tone}."}
    return None
