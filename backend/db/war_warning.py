"""
war_warning.py - War ambition P5 + Spec §6.3: diplomatic warning instrument
("war_warning" / "war_warning_reply") and committed-intel threat queries.
Strictly reads committed realm_knowledge (never raw war_state["ambitions"]).
"""
import datetime, zlib
from db import diplomacy as dp

KIND, REPLY_KIND = "war_warning", "war_warning_reply"
WARN_COOLDOWN_DAYS, BACKDOWN_COOLDOWN_DAYS, SIGN_THREAT_MIN_RATIO = 90, 365, 0.70
_CAUSE_WORDS = {
    "cb_claim": "a claim", "cb_de_jure": "old rights to the land", "cb_succession": "a succession",
    "cb_holy_war": "a holy war", "cb_excommunicated": "an excommunication",
    "cb_demand_fealty": "a demand of fealty", "cb_border_raid": "a border quarrel", "cb_independence": "independence",
}


def h01(key):
    return (zlib.crc32(key.encode("utf-8")) % 100_000) / 100_000.0


def cause_words(cb_id):
    if not cb_id:
        return ""
    if cb_id in _CAUSE_WORDS:
        return _CAUSE_WORDS[cb_id]
    try:
        from db import war_catalog
        if (nm := (war_catalog.CBS.get(cb_id) or {}).get("name") or ""):
            return nm.lower()
    except Exception:
        pass
    return str(cb_id).replace("cb_", "").replace("_", " ").strip()


def _date_words(day):
    from db import finance_model as fm
    try:
        d = datetime.date.fromordinal(int(day))
        return f"{d.day} {fm.MONTH_NAMES[d.month - 1]} {d.year}"
    except Exception:
        return ""


def _title_names(conn, tids):
    ids = sorted({t for t in tids if t})
    if not ids:
        return {}
    from db import war_engine as we
    return {r[0]: (we._strip(r[1] or "") or r[1] or r[0])
            for r in dp._rows(conn, "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN t.id, t.name", {"ids": ids})}


def _protected_map(sv, my_top):
    out = {my_top: "you"} if my_top else {}
    for t in (sv.subtree(my_top) if my_top else ()):
        out.setdefault(t, "you" if t == my_top else "vassal")
    for t in (sv.chain_up(my_top) if my_top else ()):
        out.setdefault(t, "liege")
    return out


def _warning_out_for(conn, s_cid, t_cid, day_ord):
    best = None
    for inst in (dp.load_state(conn).get("instruments") or {}).values():
        if inst.get("kind") != KIND or inst.get("from_cid") != s_cid or inst.get("to_cid") != t_cid:
            continue
        sent = int(inst.get("sent_day") or 0)
        if inst.get("state") == "riding" or int(day_ord) - sent < WARN_COOLDOWN_DAYS:
            arr = int(inst.get("arrive_day") or sent)
            rec = {"id": inst["id"], "state": inst.get("state") or "", "answer": inst.get("answer") or "",
                   "sent_day": sent, "arrive_day": arr, "days_left": max(0, arr - int(day_ord)),
                   "riding": inst.get("state") == "riding"}
            if best is None or sent >= best["sent_day"]:
                best = rec
    return best


warning_out_for = _warning_out_for


def _resolved_intent(conn, viewer_cid, tid, sv, day_ord):
    from db import realm_knowledge as rk
    if (ent := rk.intent_of(conn, viewer_cid, tid, day_ord)):
        return tid, ent
    top = sv.realm_top(tid)
    return (top or tid), (rk.intent_of(conn, viewer_cid, top, day_ord) if (top and top != tid) else None)


def _envoy_info(conn, pid, target_top):
    for e in (dp.load_state(conn).get("envoys") or {}).values():
        if e.get("by") == pid and e.get("to_top") == target_top and e.get("state") == "posted":
            return {"name": dp.label_of(conn, pid, e.get("cid") or ""), "at_court": bool(e.get("at_court"))}
    return None


def warn_why(conn, sender_top, target_top, day_ord):
    """Contract D: (can_warn, why_not). Strictly committed realm_knowledge."""
    from db import realm_knowledge as rk, war_engine as we
    day_ord = int(day_ord)
    if not sender_top or not target_top or sender_top == target_top:
        return False, "no foreign realm named"
    sv = rk.Survey(conn, "", day_ord, graph_only=True)
    s_top, t_top = sv.realm_top(sender_top) or sender_top, sv.realm_top(target_top) or target_top
    if s_top == t_top:
        return False, "you share the same crown"
    s_cid, t_cid = sv.holder.get(sender_top) or sv.holder.get(s_top) or "", sv.holder.get(target_top) or sv.holder.get(t_top) or ""
    if not s_cid or not t_cid or s_cid == t_cid:
        return False, "no living ruler holds that seat"
    att_top, ent = _resolved_intent(conn, s_cid, target_top, sv, day_ord)
    if not ent or ent.get("level") != "sure":
        return False, "you hold no sure word of their war plan"
    prot, aim = _protected_map(sv, sender_top), ent.get("target_top") or ""
    if aim not in prot and sv.realm_top(aim) not in prot:
        return False, "their war is not aimed at your house, liege, or vassals"
    if any(w.get("status") in ("herald", "raging") and {sender_top, att_top} <= {w.get("attacker_title"), w.get("defender_title")} for w in we.active_wars(conn)):
        return False, "you are already at war"
    if we._truce_between(conn, sender_top, att_top, day_ord):
        return False, "a truce already binds your houses"
    return (False, "a warning is already on the road" if wo["riding"] else "you have warned them too lately") if (wo := _warning_out_for(conn, s_cid, t_cid, day_ord)) else (True, "")


def warning_terms(conn, pid, target_top, day_ord):
    """Contract D: preview terms for sending a diplomatic warning."""
    from db import realm_knowledge as rk, war_engine as we
    day_ord, (_p, my_top, _k) = int(day_ord), we._player_war_title(conn)
    sv = rk.Survey(conn, pid or "", day_ord, graph_only=True)
    att_top, ent = _resolved_intent(conn, pid, target_top, sv, day_ord)
    t_cid = sv.holder.get(att_top) or sv.holder.get(target_top) or ""
    ok, why = warn_why(conn, my_top or "", att_top, day_ord) if my_top else (False, "you hold no banner of your own")
    names, env = _title_names(conn, [att_top, (ent or {}).get("target_top") or ""]), (_envoy_info(conn, pid, att_top) if pid else None)
    fl, tl = (dp.where_is(conn, pid), dp.where_is(conn, t_cid)) if (pid and t_cid) else (None, None)
    vias = ["letter"] + (["envoy"] if env and env["at_court"] else []) + (["present"] if (fl and tl and fl == tl) else [])
    eta = int(dp.courier_days(conn, fl, tl) or 0) if (fl and tl) else 0
    return {"ok": ok, "why": why, "target_top": att_top, "target_name": names.get(att_top, att_top),
            "target_ruler_id": t_cid, "target_ruler_name": dp.label_of(conn, pid, t_cid) if t_cid else "",
            "intel_level": (ent or {}).get("level") or "", "target_of_ambition": names.get((ent or {}).get("target_top") or "", "") if ent else "",
            "vias": vias, "envoy": env, "eta_line": f"A rider needs about {eta} day{'s' if eta != 1 else ''} to reach them." if eta else "",
            "warning_out": _warning_out_for(conn, pid, t_cid, day_ord) if (pid and t_cid) else None}


def send_warning(conn, pid, target_top, via, day_ord, *, note="", reply_letter_id=""):
    """Contract D: seal and send a player diplomatic war_warning."""
    from db import realm_knowledge as rk, war_engine as we
    day_ord = int(day_ord)
    if not pid or pid != dp.player_id(conn):
        return {"ok": False, "msg": "only the lord may send this warning", "id": "", "warning_out": None}
    _p, my_top, _k = we._player_war_title(conn)
    if not my_top:
        return {"ok": False, "msg": "you hold no banner of your own", "id": "", "warning_out": None}
    sv = rk.Survey(conn, pid, day_ord, graph_only=True)
    att_top, ent = _resolved_intent(conn, pid, target_top, sv, day_ord)
    ok, why = warn_why(conn, my_top, att_top, day_ord)
    if not ok:
        return {"ok": False, "msg": why, "id": "", "warning_out": None}
    t_cid, via = sv.holder.get(att_top) or sv.holder.get(target_top) or "", (via if via in ("letter", "envoy", "present") else "letter")
    env = _envoy_info(conn, pid, att_top)
    if via == "envoy" and not (env and env["at_court"]):
        return {"ok": False, "msg": "you have no envoy at their court", "id": "", "warning_out": None}
    pl = {"sender_top": my_top, "target_top": att_top, "aim_top": (ent or {}).get("target_top") or "",
          "cause": (ent or {}).get("cause") or "", "via": via, "note": " ".join(str(note or "").split())[:240], "cover": ""}
    imm = via in ("envoy", "present")
    inst = dp.send(conn, KIND, pid, t_cid, pl, day_ord, from_title=my_top, to_title=att_top, immediate=imm)
    descs = [d for d in (inst.get("letters") or [])
             if not (reply_letter_id and isinstance(d, dict) and d.get("deliver") == "out" and d.get("sender") == pid)]
    dp.after_commit(conn, descs)
    wo, ans, tname = _warning_out_for(conn, pid, t_cid, day_ord), inst.get("answer") or "", _title_names(conn, [att_top]).get(att_top, att_top)
    msg = (f"{tname} backs down and sets the war aside." if (imm and ans == "back_down")
           else f"{tname} denies any design for war." if (imm and ans == "deny")
           else f"{tname} defies your warning openly." if (imm and ans == "defy")
           else f"Your warning rides to {tname}.")
    return {"ok": True, "msg": msg, "id": inst["id"], "warning_out": wo, "verdict": ans, "lines": [msg]}


def send_ai_warning(conn, ai_cid, ai_top, pid, player_top, day_ord, *, reason="arming"):
    """Spec §6.3: bordering AI ruler warns the player over sensed war prep."""
    if not (ai_cid and ai_top and pid and player_top):
        return {"ok": False, "id": ""}
    pl = {"sender_top": ai_top, "target_top": player_top, "ai_to_player": True, "reason": reason, "cover": ""}
    inst = dp.send(conn, KIND, ai_cid, pid, pl, int(day_ord), from_title=ai_top, to_title=player_top)
    dp.after_commit(conn, inst.get("letters") or [])
    return {"ok": True, "id": inst["id"]}


def _warning_answers(inst):
    if (inst.get("payload") or {}).get("ai_to_player"):
        return [{"id": "stand_down", "label": "Stand down and pledge a year's truce"},
                {"id": "deny", "label": "Deny any design for war"},
                {"id": "defy", "label": "Defy their warning openly"}]
    return []


def _on_warning_answer(conn, inst, choice, day):
    from db import finance_engine as fe, realm_knowledge as rk, war_engine as we
    p, s_cid, p_cid, day = inst.get("payload") or {}, inst.get("from_cid") or "", inst.get("to_cid") or "", int(day)
    ai_top, p_top, fst = p.get("sender_top") or inst.get("from_title") or "", p.get("target_top") or inst.get("to_title") or "", fe._load_state(conn)
    if choice == "stand_down":
        from db import officer_missions as om
        dirty = False
        if isinstance((m := (fst.get("military") or {}).get(p_top)), dict):
            m["drill"] = "none"
            m.pop("drill_next", None)
            dirty = True
        sv = rk.Survey(conn, p_cid, day, graph_only=True) if (ai_top or s_cid) else None
        targets = ({ai_top} if ai_top else set()) | (set(sv.subtree(ai_top)) if (sv and ai_top) else set())
        if sv and s_cid:
            targets |= {t for t, h in sv.holder.items() if h == s_cid}
        recalled = 0
        for mis in om._missions(fst):
            if (mis.get("owner_pid") == p_cid and mis.get("kind") in ("fabricate_claim", "forge_pretext")
                    and mis.get("state") in om.ACTIVE and mis.get("target_tid") in targets):
                om._turn_home(conn, mis, day)
                recalled += 1
                dirty = True
        if dirty:
            fe._save_state(conn, fst)
        if ai_top and p_top:
            ta, tb, u = (*sorted((ai_top, p_top)), day + 365)
            ex = dp._rows(conn, "MATCH (a:TitleNode {id: $a})-[tr:TRUCE_WITH]->(b:TitleNode {id: $b}) "
                                "WHERE tr.war_id = 'war_warning' RETURN tr.until_day ORDER BY tr.until_day DESC LIMIT 1",
                          {"a": ta, "b": tb})
            if ex:
                if int(ex[0][0] or 0) < u:
                    conn.execute("MATCH (a:TitleNode {id: $a})-[tr:TRUCE_WITH]->(b:TitleNode {id: $b}) "
                                 "WHERE tr.war_id = 'war_warning' AND coalesce(tr.until_day, 0) < $u SET tr.until_day = $u",
                                 {"a": ta, "b": tb, "u": u})
            else:
                conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                             "CREATE (a)-[:TRUCE_WITH {until_day: $u, war_id: 'war_warning'}]->(b)",
                             {"a": ta, "b": tb, "u": u})
        we._bump_opinion(conn, s_cid, p_cid, 10)
        line = ("You stand down your drill, recall your claim-makers, and pledge a year's truce."
                if recalled else "You stand down your drill and pledge a year's truce.")
    else:
        is_defy = choice == "defy"
        we._bump_opinion(conn, s_cid, p_cid, -25 if is_defy else -10)
        rm = fst.setdefault("ruler_ai", {}).setdefault("rulers", {}).setdefault(ai_top, {})
        rm["threat_until"] = max(int(rm.get("threat_until") or 0), day + (180 if is_defy else 90))
        fe._save_state(conn, fst)
        if is_defy:
            rk.record_intent(conn, s_cid, p_top, "sure", reached_day=day, seen_day=day, target_top=ai_top, stage="ready", source="road")
        line = "You defy their warning openly; their court braces for war." if is_defy else "You deny any design for war."
    return [{"line": line}, {"sender": p_cid, "recipient": s_cid, "body": line, "intent": "news", "deliver": "out"}]


def _arrive_warning(conn, inst, day):
    if inst.get("to_cid") == dp.player_id(conn):
        return []
    from db import temperament, war_engine as we
    p, s_cid, t_cid = inst.get("payload") or {}, inst.get("from_cid") or "", inst.get("to_cid") or ""
    s_top, t_top = p.get("sender_top") or inst.get("from_title") or "", p.get("target_top") or inst.get("to_title") or ""
    amb = we.ambition_of(we._load_state(conn), t_top)
    if not amb:
        outcome = "deny"
        we._bump_opinion(conn, t_cid, s_cid, -5)
    else:
        vals, fn_r = (temperament.values_of(conn, t_cid) if t_cid else {}), getattr(we, "judged_ratio_for", None)
        ratio = float(fn_r(conn, t_top, s_top, int(day))) if callable(fn_r) else float(we._judged_ratio(conn, we.WarContext(conn, int(day)), t_top, s_top))
        stage, bold, rat, hon = str(amb.get("stage") or ""), float(vals.get("boldness", 0)) / 100.0, float(vals.get("rationality", 0)) / 100.0, float(vals.get("honour", 0)) / 100.0
        wb = max(0.05, 0.35 + 0.30 * rat - 0.25 * bold + (0.25 if ratio < 1.0 else -0.15 if ratio >= 1.3 else 0.0) - (0.20 if stage == "ready" else 0.0))
        wf = max(0.05, 0.30 + 0.35 * bold + (0.25 if ratio >= 1.15 else -0.15) + (0.25 if stage == "ready" else 0.0))
        wd = max(0.05, 0.35 - 0.30 * hon + (0.15 if stage in ("chest", "friends") else -0.10))
        r = h01(f"war_warn|{inst['id']}|{day}") * (wb + wf + wd)
        outcome = "back_down" if r < wb else ("deny" if r < wb + wd else "defy")
        we._bump_opinion(conn, t_cid, s_cid, -5 if outcome == "back_down" else (-10 if outcome == "deny" else -20))
        if outcome == "back_down":
            if callable(fn_a := getattr(we, "abandon_ambition", None)):
                fn_a(conn, t_top, "warned off", int(day), cooldown_days=BACKDOWN_COOLDOWN_DAYS)
            else:
                st = we._load_state(conn)
                if (ended := we._ambition_end(st, t_top, int(day), "abandoned", "warned off")):
                    st.setdefault("warn_cooldowns", {})[f"{t_top}|{ended.get('target_top', '')}"] = int(day) + BACKDOWN_COOLDOWN_DAYS
                    we._save_state(conn, st)
        elif outcome == "defy":
            if callable(fn_b := getattr(we, "boost_ambition_defiance", None)):
                fn_b(conn, t_top, int(day))
            else:
                st = we._load_state(conn)
                if isinstance((a := (st.get("ambitions") or {}).get(t_top)), dict):
                    a["defied_day"] = int(day)
                    we._save_state(conn, st)
    inst["answer"], inst["state"], p["outcome"] = outcome, "answered", outcome
    if p.get("via") == "present":
        return []
    return [{"spawn": {"kind": REPLY_KIND, "from_cid": t_cid, "to_cid": s_cid, "from_title": t_top, "to_title": s_top,
                       "payload": {"outcome": outcome, "target_top": t_top, "sender_top": s_top, "cover": ""}, "reply_of": inst["id"]}}]


def _narrate_warning(conn, inst):
    p, pid = inst.get("payload") or {}, dp.player_id(conn)
    a, b, note = dp.label_of(conn, pid, inst.get("from_cid")), dp.label_of(conn, pid, inst.get("to_cid")), str(p.get("note") or "").strip()
    return f"{a} warns {b} that their preparations for war are known and bids them stand down." + (f" Beneath the seal: \"{note}\"" if note else "")


def _narrate_warning_reply(conn, inst):
    p, pid = inst.get("payload") or {}, dp.player_id(conn)
    a, out, cover = dp.label_of(conn, pid, inst.get("from_cid")), p.get("outcome"), str(p.get("cover") or "").strip()
    text = (f"{a} answers that the muster is stood down and no war will be pressed." if out in ("back_down", "stand_down")
            else f"{a} defies the warning and will not turn aside from their design." if out == "defy"
            else f"{a} denies any design for war and takes offence at the accusation.")
    return text + (f"\n\n{cover}" if cover else "")


def register_kinds():
    dp.register_kind(KIND, arrive=_arrive_warning, answers=_warning_answers, on_answer=_on_warning_answer, narrate=_narrate_warning)
    dp.register_kind(REPLY_KIND, narrate=_narrate_warning_reply)


register_kinds()


def threats_for_player(conn, pid, day_ord):
    """Committed realm_knowledge threats against player, liege, or vassals."""
    from db import realm_knowledge as rk, war_engine as we
    day_ord, (_p, my_top, _k) = int(day_ord), (we._player_war_title(conn) if pid else ("", "", ""))
    if not (pid and my_top):
        return []
    sv = rk.Survey(conn, pid, day_ord, graph_only=True)
    prot, seen = _protected_map(sv, my_top), {}
    for ent in rk.intents_against(conn, pid, my_top, day_ord, sv=sv):
        seen[ent["attacker_top"]] = (ent, "you")
    for pt, rel in prot.items():
        if pt != my_top:
            for ent in rk.intents_against(conn, pid, pt, day_ord, sv=sv):
                if ent.get("level") == "sure" and ent["attacker_top"] not in seen:
                    seen[ent["attacker_top"]] = (ent, rel)
    if not seen:
        return []
    names = _title_names(conn, list(seen) + [e.get("target_top") or "" for e, _ in seen.values()])
    out = []
    for att in sorted(seen, key=lambda a: (-rk._INTENT_RANK.get(seen[a][0]["level"], 0), seen[a][0].get("seen_day", 0), a)):
        ent, rel = seen[att]
        tt, att_cid, ccid = ent.get("target_top") or "", sv.holder.get(att) or "", ent.get("carrier_cid") or ""
        can_w, w_why = warn_why(conn, my_top, att, day_ord)
        out.append({"attacker_top": att, "attacker_name": names.get(att, att), "attacker_ruler_id": att_cid,
                    "attacker_ruler_name": dp.label_of(conn, pid, att_cid) if att_cid else "", "level": ent["level"],
                    "target_top": tt or None, "target_name": names.get(tt, tt) if tt else None,
                    "target_rel": prot.get(tt, rel) if tt else rel, "stage": ent.get("stage") or None,
                    "cause": ent.get("cause") or None, "cause_word": cause_words(ent.get("cause") or ""),
                    "signs": list(ent.get("signs") or []), "source": ent.get("source") or "",
                    "carrier_name": dp.label_of(conn, pid, ccid) if ccid else "",
                    "seen_date": _date_words(ent.get("seen_day")), "reached_date": _date_words(ent.get("reached_day")),
                    "age_days": int(ent.get("age") or 0), "fresh": bool(ent.get("fresh")),
                    "can_warn": bool(can_w), "warn_why": w_why,
                    "warning_out": _warning_out_for(conn, pid, att_cid, day_ord) if att_cid else None})
    return out


def active_threat_matters(conn, pid, day_ord):
    """Contract D: delivered fresh sure (or stronger bordering signs) threats."""
    from db import war_engine as we
    rows = threats_for_player(conn, pid, day_ord)
    if not rows:
        return []
    _p, my_top, _k = we._player_war_title(conn)
    ctx, out = None, []
    for r in rows:
        keep = r["level"] == "sure" or (r["level"] == "signs" and r.get("stage") == "ready")
        if not keep and r["level"] == "signs" and my_top:
            ctx = ctx or we.WarContext(conn, int(day_ord))
            keep = ctx.strength(r["attacker_top"]) >= SIGN_THREAT_MIN_RATIO * max(1, ctx.strength(my_top))
        if keep:
            out.append({k: r[k] for k in ("attacker_top", "attacker_name", "attacker_ruler_id", "attacker_ruler_name",
                                          "level", "target_top", "target_name", "target_rel", "signs", "cause_word",
                                          "source", "can_warn", "warn_why", "warning_out")})
    return out
