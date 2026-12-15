"""
offers_statecraft.py - statecraft offers face to face and by letter (Knights P5c).

`make(conn, player_id, target_id, kind, detail, channel, day) -> dict`
dispatches the four statecraft offer kinds:
  - peace_terms     peace_terms.offer(..., via='present' in parley, 'envoy' by letter)
  - ransom          parley with the PAYER -> immediate in the talk, no ransom_reply;
                    target is not the payer or channel is letter -> letter to payer
  - fealty          captive ruler -> dungeon.apply_fate(..., 'price', 'fealty');
                    free ruler -> 'fealty_demand' instrument (answered by rules:
                    relative strength via manpower.military_strength / WarContext,
                    regard, active wars; yes -> DE_FACTO_VASSAL_OF transfer;
                    no -> war_catalog.py:153-187 cb_demand_fealty is purely
                    structural on border + perceived_ratio >= 2.0, requiring no
                    refused-demand edge/flag)
  - faith_petition  parley -> religion_mechanics.petition with the priest present;
                    letter -> religion_mechanics.petition(..., via_letter=True,
                    clergy_cid=target_id)
and, marriage under strain P4, the player's own doors (db/marriage_player.py):
  - end_marriage / put_aside_concubine / ask_khul
"""
from db import diplomacy as dp


def _top_title(conn, cid):
    if not cid:
        return ""
    from db import lieges
    t = lieges.top_title(conn, cid)
    if isinstance(t, (tuple, list)):
        return str(t[0] or "") if t else ""
    return str(t or "")


def _realm_strength(conn, top, day):
    """Military strength of `top`'s realm: prefers manpower.military_strength
    when present, else war_engine.WarContext.strength / TitleNode.military_strength."""
    if not top:
        return 1
    try:
        from db import manpower
        fn = getattr(manpower, "military_strength", None)
        if callable(fn):
            try:
                return max(1, int(fn(conn, top)))
            except TypeError:
                return max(1, int(fn(conn, top, day)))
    except Exception:
        pass
    try:
        from db import war_engine as we
        ctx = we.WarContext(conn, int(day))
        s = int(ctx.strength(top) or 0)
        if s > 0:
            return s
    except Exception:
        pass
    from db import dungeon as dg
    row = dg._one(conn, "MATCH (t:TitleNode {id: $t}) "
                        "RETURN coalesce(t.military_strength, 0)", {"t": top})
    return max(1, int(row[0] or 0) if row else 0)


def _active_wars_count(conn, top, exclude_top=""):
    """How many raging wars `top` is fighting (excluding one against `exclude_top`),
    plus whether `top` and `exclude_top` are at war with each other."""
    from db import war_engine as we
    wars = we.active_wars(conn)
    n = 0
    at_war_pair = False
    for w in wars:
        if w.get("status") != "raging":
            continue
        atk = w.get("attacker_title") or ""
        dfd = w.get("defender_title") or ""
        if top in (atk, dfd):
            other = dfd if atk == top else atk
            if exclude_top and other == exclude_top:
                at_war_pair = True
            else:
                n += 1
    return n, at_war_pair


def _fealty_acceptance(conn, sender_cid, target_cid, sender_top, target_top, day):
    """(accepts, why) for a free ruler's answer to a fealty_demand: weighs
    relative military strength, regard (opinion, respect, fear), active wars,
    and temperament (ambition, boldness)."""
    from db import dungeon as dg
    if dg.fealty_why_not(conn, sender_cid, target_cid, cap_top=sender_top) is not None:
        return False, "ineligible"
    their_wars, at_war = _active_wars_count(conn, target_top, exclude_top=sender_top)
    if at_war:
        return False, "at_war"
    my_str = _realm_strength(conn, sender_top, day)
    their_str = _realm_strength(conn, target_top, day)
    ratio = float(my_str) / float(max(1, their_str))
    opinion = dg._score(conn, target_cid, sender_cid, "OPINION_OF")
    respect = dg._score(conn, target_cid, sender_cid, "RESPECT_OF")
    fear = dg._score(conn, target_cid, sender_cid, "FEAR_OF")
    if ratio < 1.0 and opinion < 20 and fear < 40:
        return False, "strength"
    vals = dg._values(conn, target_cid)
    amb = int(vals.get("ambition") or 0)
    bold = int(vals.get("boldness") or 0)
    str_term = (ratio - 1.5) * 0.25
    regard_term = (opinion + respect + 0.5 * fear) / 250.0
    war_term = 0.12 * min(3, their_wars)
    pride_term = (amb + bold) / 400.0
    score = 0.35 + str_term + regard_term + war_term - pride_term
    if score >= 0.65:
        return True, ""
    if score <= 0.25:
        return False, "pride"
    if dg.h01(f"fealty|{sender_cid}|{target_cid}|{day}") < dg._clamp(score, 0.05, 0.95):
        return True, ""
    return False, "pride"


def _apply_vassalage_transfer(conn, sender_cid, target_cid, sender_top, target_top, day):
    """Apply the same de facto vassalage transfer peace_terms' vassalage term
    and dungeon._fate_price('fealty') use."""
    from db import dungeon as dg
    if not sender_top or not target_top or sender_top == target_top:
        return False
    conn.execute("MATCH (t:TitleNode {id: $g})-[r:DE_FACTO_VASSAL_OF]->"
                 "(:TitleNode) DELETE r", {"g": target_top})
    conn.execute("MATCH (t:TitleNode {id: $g}), (l:TitleNode {id: $w}) "
                 "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                 {"g": target_top, "w": sender_top})
    try:
        from db import titles
        titles.clear_independent(conn, target_top)
    except Exception:
        pass
    dg._ctx_reset()
    try:
        from db import life_deeds
        nm = int(dg._now_min(conn))
        life_deeds.oath_of_fealty(
            conn, target_cid, sender_cid,
            nm if nm // 1440 == int(day) else int(day) * 1440 + 600)
    except Exception as exc:
        print(f"[offers_statecraft] fealty deed skipped: {exc}")
    try:
        from db import station_meetings
        station_meetings.run(conn)
    except Exception as exc:
        print(f"[offers_statecraft] met-by-station skipped: {exc}")
    return True


def _narrate_fealty_demand(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    a = dp.label_of(conn, pid, inst.get("from_cid"))
    b = dp.label_of(conn, pid, inst.get("to_cid"))
    cover = str(p.get("cover") or "").strip()
    text = f"{a} demands that {b} kneel and swear fealty."
    return text + (f" {cover}" if cover else "")


def _narrate_fealty_reply(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    a = dp.label_of(conn, pid, inst.get("from_cid"))
    out = p.get("outcome")
    if out == "accepted":
        text = f"{a} kneels in fealty and brings the realm under your banner."
    elif out == "void":
        text = f"Your demand of fealty reached {a} too late."
    else:
        text = f"{a} refuses to bow; no oath of fealty is given."
    cover = str(p.get("cover") or "").strip()
    return text + (f" {cover}" if cover else "")


def _arrive_fealty_demand(conn, inst, day):
    p = inst.get("payload") or {}
    present = p.get("via") == "present"
    sender_cid = inst.get("from_cid") or ""
    target_cid = inst.get("to_cid") or ""
    sender_top = p.get("sender_top") or inst.get("from_title") or _top_title(conn, sender_cid)
    target_top = p.get("target_top") or inst.get("to_title") or _top_title(conn, target_cid)
    from db import dungeon as dg
    if not dg._alive(conn, sender_cid) or not dg._alive(conn, target_cid) \
            or not sender_top or not target_top:
        inst["state"] = "void"
        p["outcome"] = "void"
        return ([] if present else
                [{"spawn": {"kind": "fealty_reply", "from_cid": target_cid,
                            "to_cid": sender_cid, "from_title": target_top,
                            "to_title": sender_top,
                            "payload": {"outcome": "void", "cover": ""},
                            "reply_of": inst["id"]}}])
    ok, why = _fealty_acceptance(conn, sender_cid, target_cid,
                                 sender_top, target_top, day)
    if ok:
        ok = _apply_vassalage_transfer(conn, sender_cid, target_cid,
                                       sender_top, target_top, day)
    # Note on refusal: war_catalog.py:153-187 (_valid_demand_fealty /
    # CBS['cb_demand_fealty']) is purely structural (border_pair +
    # perceived_ratio >= DEMAND_FEALTY_RATIO), requiring no refused-demand
    # edge or flag. We record refused_day on the payload for auditability.
    outcome = "accepted" if ok else "refused"
    p["outcome"] = outcome
    if not ok:
        p["why"] = why
        p["refused_day"] = int(day)
    if present:
        inst["state"] = "answered"
        return []
    return [{"spawn": {"kind": "fealty_reply", "from_cid": target_cid,
                       "to_cid": sender_cid, "from_title": target_top,
                       "to_title": sender_top,
                       "payload": {"outcome": outcome, "why": why,
                                   "sender_top": sender_top,
                                   "target_top": target_top, "cover": ""},
                       "reply_of": inst["id"]}}]


def register_kinds():
    dp.register_kind("fealty_demand", arrive=_arrive_fealty_demand,
                     narrate=_narrate_fealty_demand)
    dp.register_kind("fealty_reply", narrate=_narrate_fealty_reply)


register_kinds()


# --------------------------------------------------------- offer branches

def _is_parley(channel):
    return str(channel or "parley").strip().lower() in ("parley", "present", "talk")


def _make_peace_terms(conn, player_id, target_id, detail, channel, day):
    from db import peace_terms as pt
    from db import war_engine as we
    det = detail if isinstance(detail, dict) else {}
    war_id = str(det.get("war_id") or "")
    if not war_id:
        my_top, _ = pt._player_side(conn)
        if not my_top:
            return {"ok": False, "reason": "you hold no realm at war", "lines": []}
        ctx = we.WarContext(conn, int(day))
        for w in we.active_wars(conn):
            wid = w.get("id") or ""
            w_obj, _side, err = pt._my_war(conn, wid, my_top)
            if err or not w_obj:
                continue
            _etop, eruler = pt._enemy(ctx, w_obj, my_top)
            if eruler == target_id:
                war_id = wid
                break
    if not war_id:
        return {"ok": False, "reason": "you are not at war with this ruler", "lines": []}
    basket = det.get("basket")
    if basket is None and isinstance(det.get("terms"), (list, tuple)):
        if all(isinstance(x, str) for x in det["terms"]):
            basket = list(det["terms"])
    via = "present" if _is_parley(channel) else "envoy"
    r = pt.offer(conn, war_id, basket or [], via=via)
    if not r.get("ok"):
        r.setdefault("lines", [])
        return r
    if via == "present":
        r.setdefault("status", "done" if r.get("accepted") else "refused")
    else:
        r.setdefault("status", "sent")
    return r


def _resolve_ransom_prisoner(conn, player_id, target_id, detail):
    from db import dungeon as dg
    from db import kin, lieges
    det = detail if isinstance(detail, dict) else {}
    for k in ("cid", "prisoner_id", "prisoner_cid"):
        if det.get(k):
            return str(det[k])
    for list_k in ("prisoners", "prisoner_ids"):
        plist = det.get(list_k)
        if isinstance(plist, (list, tuple)) and plist:
            first = plist[0]
            if isinstance(first, dict) and first.get("cid"):
                return str(first["cid"])
            if isinstance(first, str) and first:
                return first
    if dg.held(conn, target_id) and dg._captor_ok(conn, player_id, target_id):
        return target_id
    st = dg.load_state(conn)
    pid, tops = dg.player_tops(conn)
    if not tops:
        return ""
    rows = dg._rows(
        conn,
        "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) "
        "WHERE t.id IN $tops AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id",
        {"tops": list(tops)},
    )
    t_kin = dg._kin_ids(conn, target_id) | set(kin.close_kin(conn, target_id))
    t_titles = set(dg._titles_of(conn, target_id))
    fallback = ""
    for (pcid,) in rows:
        if pcid in (player_id, target_id):
            continue
        rec = st["p"].get(pcid) or dg.rec_of(conn, pcid, player_id, adopt=False)
        if dg.ransom_in_flight(conn, rec):
            continue
        payer, ptop = dg._ransom_payer(conn, pcid, rec)
        if not payer:
            continue
        if payer == target_id:
            return pcid
        if not fallback and (
            (ptop and ptop in t_titles)
            or pcid in t_kin
            or lieges.liege_of(conn, pcid) == target_id
            or lieges.ruler_of_subject(conn, pcid) == target_id
        ):
            fallback = pcid
    return fallback


def _make_ransom(conn, player_id, target_id, detail, channel, day):
    from db import dungeon as dg
    pcid = _resolve_ransom_prisoner(conn, player_id, target_id, detail)
    if not pcid:
        return {"ok": False, "reason": "no prisoner held for this soul", "lines": []}
    why = dg._why(dg.fate_options(conn, player_id, pcid, day), "ransom")
    if why:
        return {"ok": False, "reason": why, "lines": []}
    rec = dg.rec_of(conn, pcid, player_id)
    if (int(day) - int((rec.get("tried") or {}).get("ransom", -10**6))) < 14:
        return {"ok": False, "reason": "ransom was recently refused; ask again later", "lines": []}
    e = dg.edge_of(conn, pcid)
    det = detail if isinstance(detail, dict) else {}
    price = int(det.get("price") or (e[3] if e else dg.worth_of(conn, pcid)))
    payer, payer_top = ((player_id, "") if pcid == player_id
                        else dg._ransom_payer(conn, pcid, rec))
    if not payer:
        return {"ok": False, "reason": "no kin can be found to ask", "lines": []}
    if _is_parley(channel) and target_id == payer:
        from db import purse
        captor_top = rec.get("top") or (e[0] if e else "")
        src = (purse.TITLE, payer_top) if payer_top else (purse.CHAR, payer)
        if payer_top:
            row = dg._one(conn, "MATCH (t:TitleNode {id: $t}) "
                                "RETURN coalesce(t.gold, 0)", {"t": payer_top})
        else:
            row = dg._one(conn, "MATCH (c:Character {id: $c}) "
                                "RETURN coalesce(c.gold, 0)", {"c": payer})
        have = int(row[0]) if row else 0
        greed = int(dg._values(conn, payer).get("greed") or 0)
        pp = dg._clamp(0.45 + 0.4 * dg._dearness(conn, payer, pcid, payer_top)
                       - greed / 300.0, 0.05, 0.95)
        if have < price:
            outcome = "poor"
        elif dg.h01(f"ransom|{pcid}|{payer}|{day}") < pp:
            outcome = ("paid" if dg.settle_ransom(conn, pcid, src, captor_top, price, day)
                       else "poor")
        else:
            outcome = "refused"
        if outcome in ("refused", "poor"):
            st = dg.load_state(conn)
            rec_p = st["p"].get(pcid) or dg.rec_of(conn, pcid, player_id)
            rec_p.setdefault("tried", {})["ransom"] = int(day)
            st["p"][pcid] = rec_p
            dg.save_state(conn, st)
        pname = dp.label_of(conn, player_id, payer)
        cname = dg._name(conn, pcid)
        accepted = outcome == "paid"
        if accepted:
            line = f"{pname} counts out {dg._lsd(price)} for {cname}'s freedom."
        elif outcome == "poor":
            line = f"{pname} cannot meet the ransom of {dg._lsd(price)}."
        else:
            line = f"{pname} refuses to pay {cname}'s ransom."
        return {"ok": True, "status": "done" if accepted else "refused",
                "accepted": accepted, "outcome": outcome,
                "cid": pcid, "payer_cid": payer, "price": price,
                "lines": [line]}
    r = dg.apply_fate(conn, player_id, pcid, "ransom", day=day)
    if not r.get("ok"):
        r.setdefault("lines", [])
        return r
    return {"ok": True, "status": "sent", "sent": True,
            "cid": pcid, "payer_cid": payer, "price": price,
            "inst_id": r.get("inst_id", ""),
            "arrive_day": int(r.get("arrive_day") or day),
            "lines": list(r.get("lines") or [])}


def _make_fealty(conn, player_id, target_id, detail, channel, day):
    from db import dungeon as dg
    if dg.held(conn, target_id):
        if not dg._captor_ok(conn, player_id, target_id):
            return {"ok": False, "reason": "he is not yours to judge", "lines": []}
        why = dg.fealty_why_not(conn, player_id, target_id)
        if why:
            return {"ok": False, "reason": why, "lines": []}
        r = dg.apply_fate(conn, player_id, target_id, "price", "fealty", day=day)
        if not r.get("ok"):
            r.setdefault("lines", [])
            return r
        accepted = bool(r.get("accepted"))
        return {"ok": True, "status": "done" if accepted else "refused",
                "accepted": accepted,
                "outcome": "accepted" if accepted else "refused",
                "captive": True, "lines": list(r.get("lines") or [])}
    why = dg.fealty_why_not(conn, player_id, target_id)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    st = dp.load_state(conn)
    if any(i.get("kind") == "fealty_demand" and i.get("from_cid") == player_id
           and i.get("to_cid") == target_id and i.get("state") == "riding"
           for i in st["instruments"].values()):
        return {"ok": False, "reason": "your demand of fealty is still on the road",
                "lines": []}
    player_top = _top_title(conn, player_id)
    target_top = _top_title(conn, target_id)
    via = "present" if _is_parley(channel) else "envoy"
    payload = {"sender_top": player_top, "target_top": target_top,
               "via": via, "cover": ""}
    sent = dp.send(conn, "fealty_demand", player_id, target_id, payload, day,
                   from_title=player_top, to_title=target_top,
                   immediate=(via == "present"))
    dp.after_commit(conn, sent.get("letters") or [])
    if via == "present":
        inst = dp.load_state(conn)["instruments"].get(sent["id"]) or {}
        outcome = (inst.get("payload") or {}).get("outcome") or "refused"
        accepted = outcome == "accepted"
        tname = dp.label_of(conn, player_id, target_id)
        line = (f"{tname} kneels and swears fealty to you."
                if accepted else f"{tname} refuses to swear fealty.")
        return {"ok": True, "status": "done" if accepted else "refused",
                "accepted": accepted, "outcome": outcome,
                "inst_id": sent["id"], "lines": [line]}
    n = max(0, int(sent["arrive_day"]) - int(day))
    return {"ok": True, "status": "sent", "sent": True,
            "inst_id": sent["id"], "arrive_day": int(sent["arrive_day"]),
            "lines": [f"Your demand of fealty is sealed and the herald rides; "
                      f"he should reach them in {n} day{'s' if n != 1 else ''}."]}


def _default_petition_arg(conn, player_id, pkind):
    from db import religion_mechanics as rm
    if pkind == "adopt_law":
        return _top_title(conn, player_id) or None
    if pkind == "legitimize":
        try:
            from db.death_engine import BASEBORN_STATUSES
        except Exception:
            BASEBORN_STATUSES = frozenset({"concubine_born", "bastard"})
        for (kid, bstat) in rm._rows(
                conn,
                "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
                "WHERE coalesce(k.is_dead, false) = false "
                "RETURN k.id, coalesce(k.birth_status, 'legitimate') ORDER BY k.id",
                {"p": player_id}):
            if bstat in BASEBORN_STATUSES:
                return kid
    if pkind in ("divorce", "annul"):
        spouses = rm.spouses_of(conn, player_id)
        return spouses[0] if spouses else None
    return None


def _make_faith_petition(conn, player_id, target_id, detail, channel, day):
    from db import religion as _religion
    from db import religion_mechanics as rm
    rid, _ = _religion.religion_of(conn, player_id)
    rid = rid or "rel_catholic"
    if not rm.is_faith_clergy(conn, target_id, rid):
        return {"ok": False, "reason": "not a cleric of your faith", "lines": []}
    det = detail if isinstance(detail, dict) else {}
    if isinstance(detail, str) and detail:
        pkind = detail
    else:
        pkind = (det.get("petition_kind") or det.get("petition")
                 or det.get("kind") or "")
        if not pkind and isinstance(det.get("kinds"), (list, tuple)) and det["kinds"]:
            pkind = str(det["kinds"][0])
        if not pkind:
            kinds = rm.eligible_petition_kinds(conn, player_id)
            pkind = kinds[0] if kinds else "bless"
    arg = det.get("arg")
    if arg is None:
        arg = _default_petition_arg(conn, player_id, pkind)
    via_letter = not _is_parley(channel)
    r = rm.petition(conn, player_id, pkind, arg=arg,
                    via_letter=via_letter, clergy_cid=target_id)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "it could not be done",
                "lines": []}
    out = dict(r)
    out["ok"] = True
    out["status"] = "done"
    out["petition_kind"] = pkind
    out.setdefault("lines", [r["line"]] if r.get("line") else [])
    return out


def make(conn, player_id, target_id, kind, detail=None, channel="parley", day=None):
    """Execute a statecraft offer (`peace_terms`, `ransom`, `fealty`,
    `faith_petition`) face to face (`channel='parley'`) or by letter
    (`channel='letter'`)."""
    player_id = player_id or dp.player_id(conn)
    day = dp._today(conn) if day is None else int(day)
    if kind == "peace_terms":
        return _make_peace_terms(conn, player_id, target_id, detail, channel, day)
    if kind == "ransom":
        return _make_ransom(conn, player_id, target_id, detail, channel, day)
    if kind == "fealty":
        return _make_fealty(conn, player_id, target_id, detail, channel, day)
    if kind == "faith_petition":
        return _make_faith_petition(conn, player_id, target_id, detail, channel, day)
    # marriage under strain P4: the player's own doors (his act, so it lands at once on either channel;
    # only the khul' ask rides when it goes by letter - the head's answer rides back)
    if kind == "end_marriage":
        from db import marriage_player
        return marriage_player.end_marriage(conn, player_id, target_id, day,
                                            "parley" if _is_parley(channel) else "letter")
    if kind == "put_aside_concubine":
        from db import marriage_player
        return marriage_player.put_aside(conn, player_id, target_id, day)
    if kind == "ask_khul":
        from db import marriage_player
        return marriage_player.ask_khul(conn, player_id, target_id,
                                        "parley" if _is_parley(channel) else "letter", day)
    return {"ok": False, "reason": f"unknown statecraft offer kind: {kind}", "lines": []}
