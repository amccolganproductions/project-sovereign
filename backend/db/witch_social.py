"""Witch social web: initiation, solitary awakening, secret clientele, covens & NPC autonomy (W2A).
Zero-oracle: player summaries & coven checks never read hidden_traits of unknown NPCs; esteem via virtues.judge().
"""
import datetime, json, uuid, world_clock
from db import (conditions, deeds, location_chain, memory_gen, open_country as oc, outfit_store,
                purse, room_items as RI, station_jobs as sj, trade_catalog as tc, virtues, wardrobe,
                witch_craft as wc, witch_law as wl, witch_pois as wp, workplace)

INITIATE_MIN_AGE, INITIATE_MIN_TRUST, INITIATE_MIN_OPINION, INITIATE_MIN_ESTEEM = 14, 40, 45, 10
INITIATE_COMP_OPINION, INITIATE_COMP_FEAR, INITIATE_COERCE_FEAR, INITIATE_COERCE_OPINION = 15, 35, 45, -10
COVEN_MIN, COVEN_MAX = 2, 6
ILLICIT_CRAFTS = frozenset({"slow_poison", "hex_poppet", "loose_tongue_cordial", "moon_tea", "moonlit_divination"})
_KIND_TRAITS = frozenset({"Compassionate", "Kind", "Generous", "Empathetic", "Forbearing", "Humble"})
_DARK_TRAITS = frozenset({"Cruel", "Vengeful", "Deceitful", "Sadistic", "Callous", "Schemer", "Wrathful", "Envious"})
_COMPLICITY_TRAITS = _DARK_TRAITS | frozenset({"Ambitious", "Cynical", "Lustful"})
_CAUTIOUS_TRAITS = frozenset({"Cautious", "Prudent", "Craven", "Timid", "Paranoid", "Temperate", "Patient", "Shrewd"})
_BOLD_TRAITS = frozenset({"Reckless", "Wrathful", "Arrogant", "Brave"})
_rows, _one, _jdict, _h01, _crc, is_witch = wc._rows, wc._one, wc._jdict, wc._h01, wp._crc, wp.is_witch_character

def _now_min(conn, now_min=0):
    if int(now_min or 0) > 0: return int(now_min)
    d, m = world_clock.read_clock(conn)
    return (d.toordinal() * 1440 + int(m or 0)) if d is not None else 0
def _char(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.is_dead, false), coalesce(c.hidden_traits, []), "
                   "coalesce(c.visible_traits, []), coalesce(c.roles, []), c.dob, coalesce(c.gold, 0), coalesce(c.home_id, '')", {"c": str(cid)}) if (cid and conn is not None) else None
    return None if not r else {"id": str(cid), "name": str(r[0] or "someone"), "dead": bool(r[1]), "hidden": [str(x) for x in (r[2] or [])],
                               "vis": {str(x) for x in (r[3] or [])}, "roles": [str(x) for x in (r[4] or [])], "dob": r[5], "gold": int(r[6] or 0), "home_id": str(r[7] or "")}
def _rel(conn, a, b, edge):
    r = _one(conn, f"MATCH (a:Character {{id: $a}})-[e:{edge}]->(b:Character {{id: $b}}) RETURN e.score", {"a": str(a), "b": str(b)})
    return int(r[0] or 0) if r else 0
def _add_witch_trait(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.hidden_traits, [])", {"c": str(cid)})
    ht = [str(x) for x in ((r[0] if r else None) or []) if x]
    if not wp._has_witch(ht): conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $ht", {"c": str(cid), "ht": ht + ["Witch"]})
def _give_item(conn, owner_cid, item_id):
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": str(item_id)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(owner_cid), "i": str(item_id)})
def _county_of(conn, cid, room_id="", county_id=""):
    return str(county_id or (deeds.county_of_place(conn, str(room_id)) if room_id else "") or (deeds._home_county(conn, str(cid)) if cid else "") or "")

def _witch_brew_room(conn, wcid, room_id=""):
    if room_id and wc.is_valid_brew_room(conn, room_id, wcid): return str(room_id)
    for _sid, h in sorted((wc.load_witch_state(conn).get("hideouts") or {}).items()):
        if isinstance(h, dict) and str(h.get("owner_cid") or "") == str(wcid) and h.get("room_id") and wc.is_valid_brew_room(conn, h["room_id"], wcid):
            return str(h["room_id"])
    ch, loc_r = _char(conn, wcid), _one(conn, "MATCH (:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(wcid)})
    for node in (workplace.workplace_of(conn, wcid), ch["home_id"] if ch else "", loc_r[0] if loc_r else ""):
        if not node: continue
        if wc.is_valid_brew_room(conn, node, wcid): return str(node)
        for (rid,) in _rows(conn, "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": str(node)}):
            if wc.is_valid_brew_room(conn, rid, wcid): return str(rid)
        if (fid := location_chain.fort_of_location(conn, str(node))) and (sr := sj.resolve_station_room(conn, fid, "witchcraft")) and wc.is_valid_brew_room(conn, sr, wcid):
            return str(sr)
    return ""

def knows_witch_secret(conn, viewer_cid, target_cid):
    """Zero-oracle: True only if viewer knows target is a witch via KNOWS_DEED or shared initiation."""
    v, t = str(viewer_cid or ""), str(target_cid or "")
    if not v or not t: return False
    if v == t: return is_witch(conn, v)
    lin = wc.load_witch_state(conn).get("lineage") or {}
    if any(isinstance(lin.get(a), dict) and str(lin[a].get("mentor") or "") == b for a, b in ((t, v), (v, t))): return True
    try:
        rows = _rows(conn, "MATCH (v:Character {id: $v})-[:KNOWS_DEED]->(d:Deed)<-[r:INVOLVED_IN]-(t:Character {id: $t}) "
                           "WHERE coalesce(d.rumour, false) = false RETURN d.kind, r.role, coalesce(d.ref_id, ''), coalesce(d.facts, '') ORDER BY d.id", {"v": v, "t": t})
    except Exception: rows = []
    return any((str(k) in ("witch_initiation", "witch_coven") and str(rl) in ("actor", "partner"))
               or (str(k) in ("witch_craft", "witch_patronage", "witch_hex") and str(rl) == "actor")
               or (str(k) == "concealment" and str(rl) == "actor" and (str(ref).strip().lower() == "witch" or "witch" in str(f).lower()))
               for k, rl, ref, f in rows)

def _loc_of(conn, cid):
    r = _one(conn, "MATCH (:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)}) if (cid and conn is not None) else None
    return str(r[0] or "") if r else ""

def _shared_witch_bond(conn, a_id, b_id):
    """True when `a_id` and `b_id` share a non-rumour witch_patronage/witch_craft deed or active plot."""
    if not a_id or not b_id or conn is None: return False
    try:
        if _one(conn, "MATCH (:Character {id: $a})-[:INVOLVED_IN]->(d:Deed)<-[:INVOLVED_IN]-(:Character {id: $b}) "
                      "WHERE d.kind IN ['witch_patronage', 'witch_craft'] AND coalesce(d.rumour, false) = false RETURN d.id ORDER BY d.id LIMIT 1", {"a": a_id, "b": b_id}):
            return True
    except Exception: pass
    try:
        if _one(conn, "MATCH (:Character {id: $a})-[:IN_PLOT]->(pl:PlotNode)<-[:IN_PLOT]-(:Character {id: $b}) "
                      "WHERE pl.state IN ['brewing', 'ripe'] RETURN pl.id ORDER BY pl.id LIMIT 1", {"a": a_id, "b": b_id}):
            return True
    except Exception: pass
    return False

def can_initiate(conn, mentor_cid, pupil_cid):
    """Check whether living witch `mentor_cid` may initiate living mortal `pupil_cid` (devotion or complicity path)."""
    m_id, p_id = str(mentor_cid or ""), str(pupil_cid or "")
    m, p = (_char(conn, m_id), _char(conn, p_id)) if (m_id and p_id and m_id != p_id) else (None, None)
    if not m or m["dead"] or not wp._has_witch(m["hidden"]): return {"ok": False, "reason": "Mentor must be a living witch.", "path": ""}
    if not p or p["dead"]: return {"ok": False, "reason": "Pupil must be living.", "path": ""}
    if wp._has_witch(p["hidden"]): return {"ok": False, "reason": "Pupil is already initiated into the craft.", "path": ""}
    dob = p["dob"]
    age = 20 if dob is None else max(0, ((world_clock.read_clock(conn)[0] or datetime.date(1066, 9, 15)) - (dob.date() if hasattr(dob, "date") else dob)).days // 365)
    if age < INITIATE_MIN_AGE: return {"ok": False, "reason": "Pupil is too young for initiation.", "path": ""}
    # Player mentors hold no outgoing TRUST_OF/OPINION_OF/ESTEEM_OF edges toward NPCs;
    # for a player mentor, check how strongly the pupil trusts, likes, and esteems the mentor.
    _is_player_mentor = "Player" in (m.get("roles") or ())
    _src, _dst = (p_id, m_id) if _is_player_mentor else (m_id, p_id)
    er = virtues.esteem_row(conn, _src, _dst)
    fear = _rel(conn, p_id, m_id, "FEAR_OF")
    sc = {"trust": _rel(conn, _src, _dst, "TRUST_OF"), "opinion": _rel(conn, _src, _dst, "OPINION_OF"),
          "esteem_effective": int(virtues.esteem_effective(er["score"], er["reproach"])), "fear": fear}
    if sc["opinion"] >= INITIATE_MIN_OPINION and sc["trust"] >= INITIATE_MIN_TRUST and sc["esteem_effective"] >= INITIATE_MIN_ESTEEM:
        return {"ok": True, "reason": "", "path": "devotion", **sc}
    has_bond = bool((p["vis"] & _COMPLICITY_TRAITS) or fear >= INITIATE_COMP_FEAR or _shared_witch_bond(conn, m_id, p_id))
    if has_bond and (sc["opinion"] >= INITIATE_COMP_OPINION or (fear >= INITIATE_COERCE_FEAR and sc["opinion"] >= INITIATE_COERCE_OPINION)):
        return {"ok": True, "reason": "", "path": "complicity", **sc}
    for cond, msg in ((sc["trust"] < INITIATE_MIN_TRUST, "Trust is too low for initiation."),
                      (sc["opinion"] < INITIATE_MIN_OPINION, "Opinion is too low for initiation."),
                      (sc["esteem_effective"] < INITIATE_MIN_ESTEEM, "Esteem is too low for initiation.")):
        if cond: return {"ok": False, "reason": msg, "path": "", **sc}
    return {"ok": False, "reason": "Bond is too weak for initiation.", "path": "", **sc}

def perform_initiation(conn, mentor_cid, pupil_cid, room_id="", county_id="", now_min=0):
    """Initiate `pupil_cid` under `mentor_cid`: add Witch trait, record shared Deed & lineage."""
    chk = can_initiate(conn, mentor_cid, pupil_cid)
    if not chk["ok"]: return chk
    m_id, p_id, now_i = str(mentor_cid), str(pupil_cid), _now_min(conn, now_min)
    _add_witch_trait(conn, p_id)
    did = wl.record_witch_deed(conn, "witch_initiation", m_id, partner_cid=p_id, room_id=str(room_id or ""),
                               county_id=_county_of(conn, p_id, room_id, county_id), facts=("witch", "initiation"), now_min=now_i) or ""
    st = wc.load_witch_state(conn)
    st.setdefault("lineage", {})[p_id] = {"mentor": m_id, "at_min": now_i, "method": "mentor", "path": chk.get("path", ""), "deed_id": did}
    wc.save_witch_state(conn, st)
    return {"ok": True, "reason": "", "mentor_cid": m_id, "pupil_cid": p_id, "deed_id": did, "method": "mentor", "path": chk.get("path", "")}

def can_recognize_witch(conn, witch_a, witch_b, *, room_id="", conversing=False):
    """Zero-oracle check for mutual secret-witch recognition (same room/keep or conversing, cordial or shared bond)."""
    a_id, b_id = str(witch_a or ""), str(witch_b or "")
    a, b = (_char(conn, a_id), _char(conn, b_id)) if (a_id and b_id and a_id != b_id) else (None, None)
    if not a or a["dead"] or not wp._has_witch(a["hidden"]):
        return {"ok": False, "recognized": False, "reason": "Only a living witch can give the sign of the craft."}
    if not b or b["dead"]:
        return {"ok": False, "recognized": False, "reason": "They are not among the living."}
    if not conversing:
        la, lb = _loc_of(conn, a_id) or str(room_id or ""), _loc_of(conn, b_id) or str(room_id or "")
        if not (la and lb and (la == lb or bool(location_chain.with_each_other(conn, la, lb)))):
            return {"ok": False, "recognized": False, "reason": "You must be near them to test the sign."}
    no_sign = {"ok": False, "recognized": False, "reason": "They show no sign of the craft."}
    if not wp._has_witch(b["hidden"]): return no_sign
    a_pl, b_pl = "Player" in (a.get("roles") or ()), "Player" in (b.get("roles") or ())
    op_ok = (_rel(conn, b_id, a_id, "OPINION_OF") >= 0 if a_pl else
             _rel(conn, a_id, b_id, "OPINION_OF") >= 0 if b_pl else
             min(_rel(conn, a_id, b_id, "OPINION_OF"), _rel(conn, b_id, a_id, "OPINION_OF")) >= 0)
    if not (op_ok or _shared_witch_bond(conn, a_id, b_id)): return no_sign
    already = knows_witch_secret(conn, a_id, b_id) and knows_witch_secret(conn, b_id, a_id)
    return {"ok": True, "recognized": True, "already_known": already, "reason": ""}

def recognize_fellow_witch(conn, witch_a, witch_b, room_id="", county_id="", now_min=0, *, conversing=False):
    """Zero-oracle mutual recognition between two secret witches; writes shared `witch_coven` deed so both know each other."""
    chk = can_recognize_witch(conn, witch_a, witch_b, room_id=room_id, conversing=conversing)
    if not chk["ok"]: return chk
    if chk.get("already_known"):
        return {"ok": True, "recognized": True, "already_known": True, "deed_id": "", "reason": ""}
    a_id, b_id, now_i = str(witch_a), str(witch_b), _now_min(conn, now_min)
    eff_room = str(room_id or _loc_of(conn, a_id) or "")
    eff_cty = _county_of(conn, a_id, eff_room, county_id) or _county_of(conn, b_id)
    did = wl.record_witch_deed(conn, "witch_coven", a_id, partner_cid=b_id, room_id=eff_room,
                               county_id=eff_cty, facts=("witch", "recognition"), now_min=now_i) or ""
    return {"ok": True, "recognized": True, "already_known": False, "deed_id": did, "reason": ""}

def _sync_study(conn, cid, st):
    rec = dict((st.get("study") or {}).get(cid) or {})
    prog, read_h, lrn = 0, bool(rec.get("read_herbal")), 0
    try:
        from db import books
        prog, read_h = int(books.progress_of(conn, cid).get("book_herbal") or 0), read_h or ("book_herbal" in books.books_read_of(conn, cid))
    except Exception: pass
    try: from db import skills; lrn = int(skills.skill_of(conn, cid, "learning") or 0)
    except Exception: pass
    has_s = bool(rec.get("foraged_simples")) or any(_jdict(r[0]).get("good_key") in wp.WITCH_SIMPLES for r in _rows(
        conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.blob <> '' RETURN i.blob ORDER BY i.id", {"c": str(cid)}))
    rites_n = int(((st.get("rites") or {}).get(cid) or {}).get("count") or 0)
    done_r = bool(rec.get("completed_rite") or rites_n >= 1)
    rec.update(study_ticks=max(int(rec.get("study_ticks") or 0), prog), read_herbal=bool(read_h),
               foraged_simples=has_s, completed_rite=done_r, rites_completed=max(rites_n, 1 if done_r else 0), learning=lrn)
    return rec

def _gaoled_cids(conn, cids, d_ord):
    ids = sorted({str(c) for c in (cids or ()) if c})
    if not ids or conn is None: return set()
    blocked = set()
    cols = conn.__dict__.get("_sov_ws_char_cols")
    if cols is None:
        try: cols = frozenset(r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *"))
        except Exception: cols = frozenset()
        conn.__dict__["_sov_ws_char_cols"] = cols
    if "gaoled_until_day" in cols:
        for (cid,) in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.gaoled_until_day, 0) > $d RETURN c.id", {"ids": ids, "d": int(d_ord or 0)}):
            blocked.add(str(cid))
    try:
        from db import dungeon
        blocked |= set(dungeon.prisoner_cids(conn, [i for i in ids if i not in blocked]))
    except Exception: pass
    return blocked

def record_herbal_study(conn, cid, now_min=0):
    """Record a `book_herbal` study step toward solitary witch awakening."""
    c_id, now_i = str(cid or ""), _now_min(conn, now_min)
    if not c_id or not _char(conn, c_id): return {"ok": False, "reason": "not_found"}
    st = wc.load_witch_state(conn)
    prev = int(((st.get("study") or {}).get(c_id) or {}).get("study_ticks") or 0)
    rec = _sync_study(conn, c_id, st)
    rec["study_ticks"], rec["last_min"] = max(rec["study_ticks"], prev + 1), now_i
    st["study"][c_id] = rec; wc.save_witch_state(conn, st)
    ready = (rec["study_ticks"] >= 2 or (rec["learning"] >= 8 and rec["read_herbal"])) and rec["foraged_simples"] and rec["completed_rite"]
    awakened = False
    if ready and not is_witch(conn, c_id):
        aw = check_solitary_awakening(conn, c_id, now_min=now_i)
        awakened = bool(aw.get("awakened"))
    return {"ok": True, "cid": c_id, "ready": bool(ready), "awakened": awakened, **rec}

def check_solitary_awakening(conn, cid, room_id="", county_id="", now_min=0):
    """Awaken solitary Witch trait once herbal study + wild simples + moonlit rite are met."""
    c_id, now_i = str(cid or ""), _now_min(conn, now_min)
    ch = _char(conn, c_id)
    if not ch or ch["dead"]: return {"ok": False, "awakened": False, "reason": "invalid_soul"}
    if wp._has_witch(ch["hidden"]): return {"ok": True, "awakened": False, "already_witch": True, "reason": "already_witch"}
    st = wc.load_witch_state(conn); rec = _sync_study(conn, c_id, st)
    study_ok = (rec["study_ticks"] >= 2) or (rec["learning"] >= 8 and rec["read_herbal"])
    missing = [k for k, ok in (("herbal_study", study_ok), ("foraged_simples", rec["foraged_simples"]), ("moonlit_rite", rec["completed_rite"])) if not ok]
    if missing:
        st["study"][c_id] = rec; wc.save_witch_state(conn, st)
        return {"ok": True, "awakened": False, "reason": "requirements_unmet", "missing": missing, "study": rec}
    _add_witch_trait(conn, c_id)
    did = wl.record_witch_deed(conn, "witch_initiation", c_id, room_id=str(room_id or ""),
                               county_id=_county_of(conn, c_id, room_id, county_id), facts=("witch", "solitary"), now_min=now_i) or ""
    rec["awakened_min"] = now_i; st["study"][c_id] = rec
    st.setdefault("lineage", {})[c_id] = {"mentor": "", "at_min": now_i, "method": "solitary", "deed_id": did}
    wc.save_witch_state(conn, st)
    memory_gen.write_moment(conn, c_id, "Through quiet herbal study and moonlit vigil, the old craft opened its doors to me.", 7, now_i)
    return {"ok": True, "awakened": True, "reason": "", "cid": c_id, "deed_id": did, "study": rec}

def npc_accepts_craft_offer(conn, client_cid, witch_cid, craft_id, now_min=0):
    """Natural NPC willingness check before taking an NPC client's coin for an offered craft."""
    cl_id, w_id, c_id, now_i = str(client_cid or ""), str(witch_cid or ""), str(craft_id or ""), _now_min(conn, now_min)
    if c_id not in wc.CRAFTS: return False, "unknown_craft"
    cl = _char(conn, cl_id)
    if not cl or cl["dead"] or not wc._actor_can_craft(conn, cl_id, now_i)[0]: return False, "client_unavailable"
    price = int(wc.CRAFTS[c_id].get("value") or 24)
    if cl["gold"] < price: return False, "insufficient_coin"
    op, tr = _rel(conn, cl_id, w_id, "OPINION_OF"), _rel(conn, cl_id, w_id, "TRUST_OF")
    if op < -10 or tr < 0: return False, "client_declined"
    tier, vis = str(wc.CRAFTS[c_id].get("tier") or "white"), cl["vis"]
    if tier == "white":
        d_ord = max(1, now_i // 1440)
        needs_aid = bool(wc.hex_penalty_for(conn, cl_id) < 0)
        if not needs_aid:
            try:
                conditions.configure(conn)
                needs_aid = bool(_rows(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.sick_until_day, 0) > $d OR coalesce(c.temp_traits, '') CONTAINS '\"Ill\"' OR coalesce(c.temp_traits, '') CONTAINS '\"Wounded\"' RETURN c.id", {"c": cl_id, "d": d_ord}))
            except Exception: pass
        return (True, "") if (needs_aid or op >= 20 or tr >= 25) else (False, "client_declined")
    if tier == "grey":
        if "Zealous" in vis and wc.is_strict_faith(conn, cl_id) and tr < 50: return False, "client_declined"
        return (True, "") if (op >= 30 and tr >= 25) else (False, "client_declined")
    if ("Zealous" in vis or ("Honest" in vis and not (vis & _DARK_TRAITS))) and wc.is_strict_faith(conn, cl_id):
        return False, "client_declined"
    has_rival = bool(_rows(conn, "MATCH (:Character {id: $c})-[:IS_RIVAL]-(o:Character) WHERE coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id LIMIT 1", {"c": cl_id}))
    if op >= 40 and tr >= 35 and (bool(vis & _DARK_TRAITS) or has_rival or wp._has_witch(cl["hidden"])):
        return True, ""
    return False, "client_declined"

def commission_craft(conn, client_cid, witch_cid, craft_id, room_id="", county_id="", now_min=0, *, target_cid="", bound_garment_id=""):
    """Client commissions craft from a witch; delivers stock or starts brew + records illicit patronage Deed."""
    cl_id, w_id, c_id, now_i = str(client_cid or ""), str(witch_cid or ""), str(craft_id or ""), _now_min(conn, now_min)
    if c_id not in wc.CRAFTS: return {"ok": False, "reason": "unknown_craft"}
    cl, wt = (_char(conn, cl_id), _char(conn, w_id)) if (cl_id and w_id and cl_id != w_id) else (None, None)
    if not cl or cl["dead"] or not wt or wt["dead"] or not wp._has_witch(wt["hidden"]): return {"ok": False, "reason": "invalid_parties"}
    ok_cl, why_cl = wc._actor_can_craft(conn, cl_id, now_i)
    ok_wt, why_wt = wc._actor_can_craft(conn, w_id, now_i)
    if not ok_cl: return {"ok": False, "reason": why_cl}
    if not ok_wt: return {"ok": False, "reason": why_wt}
    price, d_ord = int(wc.CRAFTS[c_id].get("value") or 24), max(1, now_i // 1440)
    if cl["gold"] < price: return {"ok": False, "reason": "insufficient_coin", "price": price}
    eff_room, mode, item_id, job, div_res = _witch_brew_room(conn, w_id, room_id), "", "", None, None
    pay = lambda: purse.transfer(conn, (purse.CHAR, cl_id), (purse.CHAR, w_id), price, f"witch craft: {c_id}", day_ord=d_ord) >= price  # noqa: E731
    refund = lambda: purse.transfer(conn, (purse.CHAR, w_id), (purse.CHAR, cl_id), price, f"witch craft refund: {c_id}", day_ord=d_ord)  # noqa: E731
    stock_id = "" if (bound_garment_id or c_id == "moonlit_divination") else next(
        (str(i) for i, raw in _rows(conn, "MATCH (:Character {id: $w})-[:OWNS_ITEM]->(i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"witch_item\"' RETURN i.id, i.blob ORDER BY i.id", {"w": w_id})
         if (b := _jdict(raw)).get("kind") == "witch_item" and b.get("craft") == c_id and not b.get("placed") and not b.get("in_station")), "")
    if stock_id:
        if not pay(): return {"ok": False, "reason": "payment_failed", "price": price}
        _give_item(conn, cl_id, stock_id)
        RI._mutate_blob(conn, stock_id, lambda d: d.update(kept=outfit_store.CARRIED, carrier=cl_id))
        mode, item_id = "stock", stock_id
    elif c_id == "moonlit_divination":
        if not target_cid or not _char(conn, target_cid): return {"ok": False, "reason": "missing_target"}
        if not pay(): return {"ok": False, "reason": "payment_failed", "price": price}
        div_res = wc.perform_divination(conn, w_id, target_cid, eff_room or str(room_id or ""), now_i)
        if not (div_res or {}).get("ok"):
            refund(); return div_res or {"ok": False, "reason": "divination_failed"}
        wc._apply_toll(conn, w_id, c_id, now_i)
        memory_gen.write_moment(conn, cl_id, str((div_res or {}).get("clue") or "A dark divination was cast."), 5, now_i, about_id=str(target_cid))
        mode = "divination"
    else:
        if not eff_room: return {"ok": False, "reason": "no_brew_station"}
        moved_bg = False
        if bound_garment_id:
            bgid = str(bound_garment_id)
            if bgid in wardrobe.worn_item_ids(conn, cl_id):
                return {"ok": False, "reason": "garment_is_worn"}
            bg_row = _one(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.blob", {"c": cl_id, "i": bgid})
            if bg_row:
                bg_b = _jdict(bg_row[0])
                if not outfit_store.is_garment(bg_b) or bg_b.get("placed") or bg_b.get("in_station"):
                    return {"ok": False, "reason": "invalid_bound_garment"}
                moved_bg = True
        if not pay(): return {"ok": False, "reason": "payment_failed", "price": price}
        if moved_bg: _give_item(conn, w_id, bound_garment_id)
        res = wc.start_craft(conn, w_id, c_id, eff_room, now_i, bound_garment_id=bound_garment_id or None, target_cid=target_cid or None, deliver_to=cl_id)
        if not res.get("ok"):
            if moved_bg: _give_item(conn, cl_id, bound_garment_id)
            refund()
            return res
        mode, job = "commissioned", res.get("job")
    deed_id = (wl.record_witch_deed(conn, "witch_patronage", w_id, partner_cid=cl_id, victim_cid=str(target_cid or ""),
                                    room_id=eff_room or str(room_id or ""), county_id=_county_of(conn, w_id, eff_room or room_id, county_id),
                                    facts=("witch", "dark", c_id), now_min=now_i) or "") if c_id in ILLICIT_CRAFTS else ""
    st = wc.load_witch_state(conn); cl_list = st.setdefault("clientele", {}).setdefault(w_id, [])
    cl_list.append({"client_cid": cl_id, "craft": c_id, "price": price, "mode": mode, "at_min": now_i, "deed_id": deed_id})
    st["clientele"][w_id] = cl_list[-20:]; wc.save_witch_state(conn, st)
    out = {"ok": True, "reason": "", "craft": c_id, "client_cid": cl_id, "witch_cid": w_id, "price": price, "mode": mode, "item_id": item_id, "job": job, "deed_id": deed_id}
    return {**out, "divination": div_res} if div_res is not None else out

def _live_members(conn, cov): return [str(m) for m in (cov.get("members") or ()) if m and is_witch(conn, m)]
def _find_coven_id(conn, covens, cid, *, live_only=True):
    return next((k for k, v in sorted(covens.items()) if isinstance(v, dict) and cid in (_live_members(conn, v) if live_only else (v.get("members") or ()))), None)

def coven_of(conn, cid):
    """Return the active coven dict containing `cid`, or None."""
    c_id, covens = str(cid or ""), (wc.load_witch_state(conn).get("covens") or {}) if cid else {}
    cov_id = _find_coven_id(conn, covens, c_id) if c_id else None
    return {**covens[cov_id], "id": cov_id, "members": live} if (cov_id and len(live := _live_members(conn, covens[cov_id])) >= COVEN_MIN) else None

def form_or_join_coven(conn, host_cid, guest_cid, county_id="", now_min=0):
    """Form a 2-6 witch coven or admit `guest_cid` into `host_cid`'s coven (mutual witch secret required)."""
    h_id, g_id, now_i = str(host_cid or ""), str(guest_cid or ""), _now_min(conn, now_min)
    if not h_id or not g_id or h_id == g_id: return {"ok": False, "reason": "invalid_members"}
    if not (is_witch(conn, h_id) and is_witch(conn, g_id)): return {"ok": False, "reason": "both_must_be_witches"}
    if not (knows_witch_secret(conn, h_id, g_id) and knows_witch_secret(conn, g_id, h_id)): return {"ok": False, "reason": "mutual_secret_required"}
    st = wc.load_witch_state(conn); covens = st["covens"]
    h_cov, g_cov = _find_coven_id(conn, covens, h_id), _find_coven_id(conn, covens, g_id)
    if h_cov and h_cov == g_cov:
        return {"ok": True, "reason": "", "coven_id": h_cov, "coven": {**covens[h_cov], "id": h_cov}, "already_member": True, "deed_id": ""}
    if g_cov and g_cov != h_cov: return {"ok": False, "reason": "already_in_other_coven"}
    if h_cov:
        live = _live_members(conn, covens[h_cov])
        if len(live) >= COVEN_MAX: return {"ok": False, "reason": "coven_full"}
        live.append(g_id); covens[h_cov]["members"] = live; cov_id = h_cov
    else:
        cid_c = _county_of(conn, h_id, county_id=county_id) or _county_of(conn, g_id)
        cov_id = f"coven_{_crc(f'{min(h_id, g_id)}|{max(h_id, g_id)}|{now_i}'):08x}"
        covens[cov_id] = {"id": cov_id, "county_id": cid_c, "leader_cid": h_id, "members": [h_id, g_id], "created_min": now_i, "last_gather_day": 0}
    did = wl.record_witch_deed(conn, "witch_coven", h_id, partner_cid=g_id, county_id=str(covens[cov_id].get("county_id") or ""), facts=("witch", "coven", cov_id), now_min=now_i) or ""
    wc.save_witch_state(conn, st)
    return {"ok": True, "reason": "", "coven_id": cov_id, "coven": dict(covens[cov_id]), "deed_id": did}

def leave_coven(conn, cid, now_min=0):
    """Remove `cid` from their coven; dissolves coven if fewer than 2 living witches remain."""
    c_id, st = str(cid or ""), wc.load_witch_state(conn); covens = st["covens"]
    cov_id = _find_coven_id(conn, covens, c_id, live_only=False)
    if not cov_id: return {"ok": False, "reason": "not_in_coven"}
    rem = [m for m in _live_members(conn, covens[cov_id]) if m != c_id]
    dissolved = len(rem) < COVEN_MIN
    if dissolved: covens.pop(cov_id, None)
    else:
        covens[cov_id]["members"] = rem
        if covens[cov_id].get("leader_cid") == c_id: covens[cov_id]["leader_cid"] = rem[0]
    wc.save_witch_state(conn, st)
    return {"ok": True, "reason": "", "coven_id": cov_id, "dissolved": dissolved, "remaining": [] if dissolved else rem}

def warn_coven_of_inquiry(conn, county_id, now_min=0):
    """Whisper inquiry warning memory to coven members in `county_id` (deduped per county/day)."""
    cid_c = str(county_id or "")
    if not cid_c or not wl.active_inquiry_in_county(conn, cid_c): return 0
    now_i = _now_min(conn, now_min); d_ord = max(1, now_i // 1440)
    st = wc.load_witch_state(conn); wmap = st.setdefault("inquiry_warnings", {}); wkey = f"{cid_c}|{d_ord}"
    already, warned = set(wmap.get(wkey) or ()), 0
    for _cid, cov in sorted((st.get("covens") or {}).items()):
        if not isinstance(cov, dict) or len(live := _live_members(conn, cov)) < COVEN_MIN: continue
        in_c = str(cov.get("county_id") or "") == cid_c
        for mcid in live:
            if mcid in already or (not in_c and _county_of(conn, mcid) != cid_c): continue
            memory_gen.write_moment(conn, mcid, "Word ran through the circle: an inquiry has opened in this shire, and dark craft must lie still.", 7, now_i)
            already.add(mcid); warned += 1
    if warned:
        wmap[wkey] = sorted(already)
        for old_k in [k for k in list(wmap) if "|" in k and int(k.rsplit("|", 1)[1] or 0) < d_ord - 14]: wmap.pop(old_k, None)
        wc.save_witch_state(conn, st)
    return warned

def player_witch_summary(conn, pid, now_min=0):
    """Zero-oracle summary for `pid`: own nature, own study, own hideouts, own coven, own clientele, moon."""
    p_id, now_i = str(pid or ""), _now_min(conn, now_min)
    st, own_witch = wc.load_witch_state(conn), is_witch(conn, p_id)
    hideouts = [{"struct_id": sid, "room_id": str(h.get("room_id") or ""), "kind": str(h.get("kind") or ""), "claimed_min": int(h.get("claimed_min") or 0)}
                for sid, h in sorted((st.get("hideouts") or {}).items()) if isinstance(h, dict) and str(h.get("owner_cid") or "") == p_id]
    cov = coven_of(conn, p_id)
    if cov:
        nmap = {str(r[0]): str(r[1] or "") for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": cov["members"]})}
        cov = {**cov, "member_names": [{"cid": m, "name": nmap.get(m, "")} for m in cov["members"]]}
    cl_map = st.get("clientele") or {}
    clientele = list(cl_map.get(p_id) or ()) if own_witch else []
    for wid, rows in sorted(cl_map.items()):
        if wid != p_id and isinstance(rows, list):
            clientele.extend({**r, "witch_cid": wid} for r in rows if isinstance(r, dict) and str(r.get("client_cid") or "") == p_id)
    return {"is_witch": own_witch, "study": _sync_study(conn, p_id, st) if p_id else {}, "hideouts": hideouts,
            "coven": cov, "clientele": clientele[-20:], "full_moon": wc.is_full_moon(conn, now_i // 1440 if now_i >= 1440 else None)}

def _restock_swamp_witch(conn, wcid, d_ord):
    wp_sid = workplace.workplace_of(conn, wcid)
    sr = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": wp_sid}) if wp_sid else None
    if not sr or oc.kind_of(oc._blob(sr[1]), sr[0]) != "Swamp Witch's Hut": return False
    owned = [_jdict(r[0]) for r in _rows(conn, "MATCH (:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.blob <> '' RETURN i.blob ORDER BY i.id", {"c": wcid})]
    have_gk, have_cr, added = {b.get("good_key") for b in owned if b.get("good_key")}, {b.get("craft") for b in owned if b.get("kind") == "witch_item" and not b.get("placed")}, False
    for gk in [g for g in wp.WITCH_SIMPLES if g not in have_gk]:
        wp._mint_item(conn, wcid, f"item_sw_{_crc(f'{wcid}|{gk}|{d_ord}'):08x}", tc.good_name(gk), tc.good_price(gk), {"good_key": gk, "prov": {"found": wp_sid, "day": d_ord}}); added = True
    for cid_k, cname, price in [x for x in wp._STARTER_CRAFTS if x[0] not in have_cr]:
        wp._mint_item(conn, wcid, f"item_sw_{_crc(f'{wcid}|{cid_k}|{d_ord}'):08x}", cname, price, {"kind": "witch_item", "craft": cid_k, "maker": wcid, "potency": 1.0, "bound_to": "", "sympathetic": False, "full_moon": False}); added = True
    return added

def _auto_dark_act(conn, wcid, county_id, d_ord, now_i, fm):
    rivals = [str(r[0]) for r in _rows(conn, "MATCH (:Character {id: $w})-[:IS_RIVAL]-(o:Character) WHERE coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id", {"w": wcid})] or [
        str(r[0]) for r in _rows(conn, "MATCH (:Character {id: $w})-[e:OPINION_OF]->(o:Character) WHERE e.score <= -40 AND coalesce(o.is_dead, false) = false RETURN o.id ORDER BY e.score ASC, o.id LIMIT 3", {"w": wcid})]
    if not rivals or _h01(f"witch_dark|{wcid}|{d_ord}") >= (0.35 if fm else 0.18): return False
    rcid, st = rivals[0], wc.load_witch_state(conn)
    bed = _one(conn, "MATCH (:Character {id: $r})-[:SLEEPS_AT]->(rm:LocationNode) RETURN rm.id ORDER BY rm.id LIMIT 1", {"r": rcid})
    if bed and bed[0] and rcid not in (st.get("hex_penalties") or {}) and _h01(f"witch_kind|{wcid}|{rcid}|{d_ord}") < 0.65:
        swiped = next((str(i) for i, raw in _rows(conn, "MATCH (:Character {id: $r})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.blob <> '' RETURN i.id, i.blob ORDER BY i.id", {"r": rcid})
                       if outfit_store.is_garment(b := _jdict(raw)) and (b.get("in_station") or b.get("placed")) and (RI._stain_of(b) or int(b.get("washed_day") or 0) == 0)), "") if _h01(f"witch_swipe|{wcid}|{rcid}|{d_ord}") < 0.55 else ""
        if swiped: RI.destroy_item(conn, swiped)
        symp, iid = bool(swiped), f"witch_{uuid.uuid4().hex[:12]}"
        blob = {"kind": "witch_item", "craft": "hex_poppet", "maker": wcid, "potency": round((2.0 if symp else 1.0) * (1.25 if fm else 1.0), 2), "bound_to": rcid, "sympathetic": symp, "full_moon": fm, "kept": str(bed[0]), "carrier": None}
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: $bn, blob: $b})", {"id": iid, "n": "Wax Hex Poppet", "v": 35, "bn": "hex_poppet", "b": json.dumps(blob, separators=(",", ":"))})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": wcid, "i": iid})
        RI.place_item(conn, iid, str(bed[0]), spot="bedside", by_cid=wcid, now_min=now_i)
        wl.record_witch_deed(conn, "witch_hex", wcid, victim_cid=rcid, room_id=str(bed[0]), county_id=county_id, facts=("witch", "dark", "hex_poppet"), now_min=now_i)
        wc._apply_toll(conn, wcid, "hex_poppet", now_i); return True
    if rcid in (st.get("poisons") or {}): return False
    doom = d_ord + 4 + (_crc(f"npcp|{wcid}|{rcid}|{d_ord}") % 4)
    conditions.add(conn, rcid, "poison", 3, now_i, source="witch_poison", detail="a creeping, bitter sickness", by=wcid, hp_cost=18, doom_day=doom)
    st = wc.load_witch_state(conn); st["poisons"][rcid] = {"maker": wcid, "by": wcid, "item_id": "", "doom_day": doom, "at_min": now_i, "disguised": False}; wc.save_witch_state(conn, st)
    wl.record_witch_deed(conn, "witch_craft", wcid, victim_cid=rcid, county_id=county_id, facts=("witch", "dark", "slow_poison"), now_min=now_i)
    wc._apply_toll(conn, wcid, "slow_poison", now_i); return True

def _auto_kind_act(conn, wcid, county_id, d_ord, now_i):
    if _h01(f"witch_heal|{wcid}|{d_ord}") >= 0.45: return False
    conditions.configure(conn)
    allies = [str(r[0]) for r in _rows(conn, "MATCH (:Character {id: $w})-[:IS_PARENT_OF|MARRIED_TO|IS_FRIEND]-(o:Character) WHERE coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id LIMIT 8", {"w": wcid})] or [
        str(r[0]) for r in _rows(conn, "MATCH (:Character {id: $w})-[e:OPINION_OF]->(o:Character) WHERE e.score >= 20 AND coalesce(o.is_dead, false) = false RETURN o.id ORDER BY e.score DESC, o.id LIMIT 6", {"w": wcid})]
    if not allies: return False
    sick = [str(r[0]) for r in _rows(conn, "MATCH (o:Character) WHERE o.id IN $ids AND (coalesce(o.sick_until_day, 0) > $d OR coalesce(o.temp_traits, '') CONTAINS '\"Ill\"' OR coalesce(o.temp_traits, '') CONTAINS '\"Wounded\"') RETURN o.id ORDER BY o.id LIMIT 1", {"ids": allies, "d": d_ord})]
    if sick:
        conditions.apply_herbal_remedy(conn, sick[0], now_i, cure_bonus=0.25, healer_cid=wcid)
        wl.record_witch_deed(conn, "witch_craft", wcid, victim_cid=sick[0], county_id=county_id, facts=("witch", "white", "herbal_remedy"), now_min=now_i); return True
    if (hx := next((a for a in allies if wc.hex_penalty_for(conn, a) < 0), "")):
        wp._mint_item(conn, hx, f"witch_{uuid.uuid4().hex[:12]}", "Woven Herb Ward", 18, {"kind": "witch_item", "craft": "ward_charm", "maker": wcid, "potency": 1.0, "bound_to": "", "sympathetic": False, "full_moon": False, "active_ward": True, "kept": outfit_store.CARRIED, "carrier": hx})
        wl.record_witch_deed(conn, "witch_craft", wcid, victim_cid=hx, county_id=county_id, facts=("witch", "white", "ward_charm"), now_min=now_i); return True
    return False

def _full_moon_gatherings(conn, d_ord, now_i, inq_cache, gaoled=None):
    st = wc.load_witch_state(conn); covens, gathered = st.get("covens") or {}, 0
    gaol_set = set(gaoled or ())
    for cov_id, cov in sorted(covens.items()):
        if not isinstance(cov, dict) or int(cov.get("last_gather_day") or 0) >= d_ord: continue
        raw_live = [m for m in _live_members(conn, cov) if m not in gaol_set and (ch := _char(conn, m)) and "Player" not in ch["roles"]]
        if gaoled is None and raw_live:
            raw_live = [m for m in raw_live if m not in _gaoled_cids(conn, raw_live, d_ord)]
        cc, live = str(cov.get("county_id") or ""), raw_live
        if inq_cache.get(cc): live = [m for m in live if (ch := _char(conn, m)) and not (ch["vis"] & _CAUTIOUS_TRAITS) and (ch["vis"] & _BOLD_TRAITS)]
        if len(live) < COVEN_MIN: continue
        site = next((str(s[0]) for s in _rows(conn, "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id", {"c": cc}) if oc.kind_of(oc._blob(s[2]), s[1]) in wp.MOONLIT_RITE_KINDS), "") if cc else ""
        eye = [m["id"] for m in wl._county_residents(conn, cc, "") if m["id"] not in live and not is_witch(conn, m["id"])] if (cc and _h01(f"coven_eye|{cov_id}|{d_ord}") < 0.15) else []
        wl.record_witch_deed(conn, "witch_coven", live[0], partner_cid=live[1], witnesses=(eye[0],) if eye else (), room_id=site, county_id=cc, facts=("witch", "coven", "full_moon"), now_min=now_i)
        for m in live: memory_gen.write_moment(conn, m, "We kept a moonlit circle under the full moon with our coven.", 5, now_i)
        cov["last_gather_day"], gathered = d_ord, gathered + 1
    if gathered: wc.save_witch_state(conn, st)
    return gathered

def discover_bedside_poppet(conn, room_id, finder_cid, now_min=0, *, fort_id=""):
    """Zero-oracle bedside Wax Hex Poppet discovery (never reads maker, placed.by_cid, OWNS_ITEM, or hidden_traits)."""
    rid, fcid, now_i = str(room_id or ""), str(finder_cid or ""), _now_min(conn, now_min)
    if not rid or conn is None: return {"ok": False, "found": []}
    d_ord, rrow = max(1, now_i // 1440), _one(conn, "MATCH (l:LocationNode {id: $r}) RETURN coalesce(l.name, '')", {"r": rid})
    rname, eff_fort, cty = (str(rrow[0] or "a bedchamber") if rrow else "a bedchamber"), str(fort_id or location_chain.fort_of_location(conn, rid) or ""), _county_of(conn, fcid, room_id=rid)
    slp = _one(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.name ORDER BY c.id LIMIT 1", {"r": rid})
    (slp_cid, slp_nm), f_nm = ((str(slp[0]), str(slp[1] or "")) if slp else ("", "")), ((_char(conn, fcid) or {}).get("name") if fcid else "A servant")
    st = wc.load_witch_state(conn); disc, found = st.setdefault("discovered_poppets", {}), []
    for iid, raw in _rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"hex_poppet\"' AND coalesce(i.blob, '') CONTAINS '\"placed\"' RETURN i.id, i.blob ORDER BY i.id"):
        b = _jdict(raw); pl = b.get("placed") if isinstance(b.get("placed"), dict) else {}
        if str(pl.get("room") or "") != rid or str(b.get("craft") or "") != "hex_poppet" or str(iid) in disc: continue
        disc[str(iid)] = {"item_id": str(iid), "room_id": rid, "room_name": rname, "fort_id": eff_fort, "county_id": cty, "sleeper_cid": slp_cid, "sleeper_name": slp_nm, "finder_cid": fcid, "finder_name": f_nm or "A servant", "day": d_ord, "resolved": False}
        found.append(dict(disc[str(iid)]))
    if found:
        wc.save_witch_state(conn, st)
        try:
            from db import word
            if (pid_w := word.player_id(conn)) and (eff_fort == word.seat_of(conn, pid_w) or slp_cid == pid_w):
                word.send_word(conn, facts=[f"{word.tok(fcid) if fcid else 'A servant'} uncovered a wax hex poppet by the bed in {rname}; no hand was seen placing it."], subjects=[x for x in (fcid, slp_cid) if x], origin_id=eff_fort or rid, scope=word.HOUSEHOLD, kind="poppet_found", bearer=fcid or None, at_minute=now_i, room_id=rid)
        except Exception: pass
    return {"ok": True, "found": found}
def pending_poppet_matters(conn, pid, day_ord=0):
    """Zero-oracle Matter list for discovered bedside Wax Hex Poppets (never names secret witch)."""
    p_s, forts, cties, out = str(pid or "").strip(), set(), set(), []
    if conn is None or not p_s: return []
    try: from db import sites, word; forts.update([str(s)] if (s := word.seat_of(conn, p_s)) else ()); cties.update(sites.counties_held(conn, p_s) or ())
    except Exception: pass
    for iid, rec in sorted((wc.load_witch_state(conn).get("discovered_poppets") or {}).items()):
        if not isinstance(rec, dict) or rec.get("resolved") or not (rec.get("sleeper_cid") == p_s or (rec.get("fort_id") in forts) or (rec.get("county_id") in cties)) or not _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": str(iid)}): continue
        rnm = str(rec.get("room_name") or "a bedchamber")
        out.append({"id": f"hex_poppet:{iid}", "kind": "hex_poppet", "category": "household", "item_id": str(iid), "room_id": str(rec.get("room_id") or ""), "room_name": rnm, "fort_id": str(rec.get("fort_id") or ""), "county_id": str(rec.get("county_id") or ""), "sleeper_cid": str(rec.get("sleeper_cid") or ""), "finder_cid": str(rec.get("finder_cid") or ""), "raised_day": int(rec.get("day") or day_ord or 0), "about": [rec["finder_cid"]] if rec.get("finder_cid") else [], "title": f"Wax poppet found in {rnm}", "summary": f"{rec.get('finder_name') or 'A servant'} uncovered a wax hex poppet by the bed in {rnm}. No culprit is known.", "choices": [{"id": "burn", "label": "Burn the poppet quietly"}, {"id": "open_inquiry", "label": "Open an inquiry into who planted it"}, {"id": "keep_evidence", "label": "Keep it locked as evidence"}]})
    return out
def resolve_poppet_matter(conn, pid, item_id, choice, *, day_ord=0, now_min=0):
    """Resolve a discovered poppet Matter ('burn' | 'keep_evidence' | 'open_inquiry'); strictly zero-oracle."""
    p_s, iid, ch = str(pid or ""), str(item_id or ""), str(choice or "").strip().lower()
    if ch not in ("burn", "keep_evidence", "open_inquiry") or not p_s or not iid: return {"ok": False, "reason": "invalid_args"}
    st = wc.load_witch_state(conn); rec = (st.get("discovered_poppets") or {}).get(iid)
    if not isinstance(rec, dict) or rec.get("resolved"): return {"ok": False, "reason": "not_found"}
    now_i, d_ord, case_id = _now_min(conn, now_min), int(day_ord or 0) or max(1, _now_min(conn, now_min) // 1440), ""
    if ch == "burn":
        RI.destroy_item(conn, iid)
        if rec.get("sleeper_cid"): (st.get("hex_penalties") or {}).pop(rec["sleeper_cid"], None)
    else:
        RI.unplace_item(conn, iid, kept=outfit_store.CARRIED, carrier=p_s); _give_item(conn, p_s, iid)
        if ch == "open_inquiry":
            from db import justice_engine as je, rumours
            cty, fid, slp = str(rec.get("county_id") or ""), str(rec.get("fort_id") or ""), str(rec.get("sleeper_cid") or "")
            occ = rumours.mint(conn, "witch_hex", [(slp, "victim")] if slp else [], origin="found", by=p_s, minute=now_i, fort_id=fid, facts=["witch", "hex_poppet", "unknown_doer"]) or ""
            crime = "heresy" if wl.county_witch_law(conn, cty) == "strict" else "poison"
            case_id = je.mint_case(conn, f"poppet_inq_{iid}", crime, "", accuser_id=p_s, victim_id=slp, fort_id=fid, county_id=cty, minted_minute=now_i, detail={"witchcraft": True, "evidence_items": [iid], "room_id": rec.get("room_id") or "", "lord_told": now_i or 1, "inquiry": {"of": crime, "by": p_s, "investigator": "", "minute": now_i, "investigators": []}}, court="", state="inquiry", deed_id=occ) or ""
            if case_id: je.add_findings(conn, case_id, [{"k": "witchcraft", "c": [], "r": iid, "by": rec.get("finder_cid") or p_s, "d": d_ord, "t": "Wax Hex Poppet"}])
    rec.update(resolved=True, choice=ch, case_id=case_id); wc.save_witch_state(conn, st)
    return {"ok": True, "choice": ch, "item_id": iid, "case_id": case_id}
def _monthly_npc_witch_step(conn, witches, d_i, now_i, inq_cache):
    st = wc.load_witch_state(conn)
    if d_i - int(st.get("last_monthly_day") or 0) < 30: return 0, 0
    st["last_monthly_day"] = d_i; wc.save_witch_state(conn, st)
    comm, joined, month, by_cty = 0, 0, max(1, d_i // 30), {}
    for w in witches:
        wcid, cc = w["id"], _county_of(conn, w["id"])
        if cc: by_cty.setdefault(cc, []).append(wcid)
        if comm >= 2 or (inq_cache.get(cc) and ((w["vis"] & _CAUTIOUS_TRAITS) or not (w["vis"] & _BOLD_TRAITS))) or _h01(f"witch_mcomm|{wcid}|{month}") >= 0.35: continue
        for (cl_id,) in _rows(conn, "MATCH (cl:Character)-[e:OPINION_OF]->(:Character {id: $w}) WHERE coalesce(cl.is_dead, false) = false AND NOT 'Player' IN coalesce(cl.roles, []) AND e.score >= 20 RETURN cl.id ORDER BY e.score DESC, cl.id LIMIT 4", {"w": wcid}):
            if any(npc_accepts_craft_offer(conn, cl_id, wcid, cr, now_min=now_i)[0] and commission_craft(conn, cl_id, wcid, cr, county_id=cc, now_min=now_i).get("ok") for cr in ("herbal_remedy", "ward_charm", "sleep_draught")): comm += 1; break
    for cc, wids in sorted(by_cty.items()):
        for i, wa in enumerate(wids):
            if joined >= 1: break
            for wb in wids[i + 1:]:
                ca = coven_of(conn, wa)
                if (ca and wb in ca["members"]) or _h01(f"witch_mcov|{wa}|{wb}|{month}") >= 0.30 or not _one(conn, "MATCH (:Character {id: $a})-[:HAS_MET|IS_FRIEND|OPINION_OF]-(:Character {id: $b}) RETURN 1 AS x ORDER BY x LIMIT 1", {"a": wa, "b": wb}): continue
                if recognize_fellow_witch(conn, wa, wb, county_id=cc, now_min=now_i, conversing=True).get("ok") and (fj := form_or_join_coven(conn, wa, wb, county_id=cc, now_min=now_i)).get("ok") and not fj.get("already_member"): joined += 1; break
    return comm, joined

def daily_witch_pass(conn, d_ord, now_min, events_out=None):
    """Idempotent daily NPC witch autonomy pass (warnings, restock, heal, dark craft, full-moon covens)."""
    d_i, now_i = int(d_ord or 0), _now_min(conn, now_min) or (int(d_ord or 1) * 1440 + 360)
    st = wc.load_witch_state(conn)
    if int(st.get("last_auto_day") or 0) >= d_i:
        return {"day": d_i, "skipped": True, "warnings": 0, "healed": 0, "hexed": 0, "gatherings": 0, "restocked": 0}
    st["last_auto_day"] = d_i; wc.save_witch_state(conn, st)
    fm, inq_cache, warnings, healed, hexed, restocked = wc.is_full_moon(conn, d_i), {}, 0, 0, 0, 0
    all_w = [ch for (cid, ht) in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT ('Player' IN coalesce(c.roles, [])) RETURN c.id, coalesce(c.hidden_traits, []) ORDER BY c.id")
             if wp._has_witch(ht) and (ch := _char(conn, cid))]
    gaoled = _gaoled_cids(conn, [w["id"] for w in all_w], d_i)
    witches = [w for w in all_w if w["id"] not in gaoled]
    counties = sorted({c for c in ([_county_of(conn, w["id"]) for w in witches] + [str((v or {}).get("county_id") or "") for v in (st.get("covens") or {}).values()]) if c})
    for cc in counties:
        inq_cache[cc] = wl.active_inquiry_in_county(conn, cc)
        if inq_cache[cc]: warnings += warn_coven_of_inquiry(conn, cc, now_i)
    for w in witches:
        wcid, vis, cc = w["id"], w["vis"], _county_of(conn, w["id"])
        if _restock_swamp_witch(conn, wcid, d_i): restocked += 1
        cautious = bool((vis & _CAUTIOUS_TRAITS) or not (vis & _BOLD_TRAITS))
        if (vis & _DARK_TRAITS) and hexed < 3 and not (inq_cache.get(cc) and cautious):
            if _auto_dark_act(conn, wcid, cc, d_i, now_i, fm): hexed += 1; continue
        if (vis & _KIND_TRAITS) and healed < 4 and _auto_kind_act(conn, wcid, cc, d_i, now_i): healed += 1
    gatherings = _full_moon_gatherings(conn, d_i, now_i, inq_cache, gaoled=gaoled) if fm else 0
    npc_comm, npc_cov, poppets_found = *_monthly_npc_witch_step(conn, witches, d_i, now_i, inq_cache), 0
    try:
        from db import word
        seat_f = word.seat_of(conn, word.player_id(conn) or "") or ""
        maid = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN|SLEEPS_AT]-(c:Character) WHERE coalesce(c.is_dead, false) = false AND ('Chambermaid' IN coalesce(c.roles, []) OR 'Handmaid' IN coalesce(c.roles, []) OR 'Servant' IN coalesce(c.roles, [])) RETURN c.id ORDER BY c.id LIMIT 1", {"f": seat_f}) if seat_f else None
        for iid, raw in (_rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"hex_poppet\"' AND coalesce(i.blob, '') CONTAINS '\"placed\"' RETURN i.id, i.blob ORDER BY i.id") if maid else ()):
            if (rid := str(((_jdict(raw).get("placed") or {}).get("room")) or "")) and location_chain.fort_of_location(conn, rid) == seat_f and _h01(f"poppet_find|{iid}|{d_i}") < 0.35:
                poppets_found += len(discover_bedside_poppet(conn, rid, str(maid[0]), now_i, fort_id=seat_f).get("found") or ())
    except Exception: pass
    surfaced = 0
    try:
        from db import rumours
        p_counties = sorted(rumours._player_counties(conn))
    except Exception:
        p_counties = []
    if p_counties:
        st_s = wc.load_witch_state(conn)
        for cc in p_counties:
            if wl.maybe_surface_local_rumor(conn, cc, d_i, now_i, state=st_s):
                surfaced += 1
        if surfaced:
            wc.save_witch_state(conn, st_s)
    return {"day": d_i, "skipped": False, "full_moon": fm, "warnings": warnings, "healed": healed, "hexed": hexed, "gatherings": gatherings, "restocked": restocked, "surfaced": surfaced, "npc_commissioned": npc_comm, "npc_coven_joined": npc_cov, "poppets_found": poppets_found}
