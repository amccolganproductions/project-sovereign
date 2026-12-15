"""siege_parley.py — same-day siege herald & live white-flag parley at the walls (Epic S1a-C).

Same-day short-range heralds (eta_day = today, 0-day ride) reach the commander outside the gate.
Subordinate field commanders grant local surrender, safe conduct, or hostage exchange on the spot;
realm-wide peace rides by courier to their sovereign.
"""
import json
from db import diplomacy as dp, dungeon, purse, ruler_mind, temperament, war_engine as we

HERALD_INTENTS = ("request_parley", "ask_terms", "offer_safe_conduct", "answer_hostage")
PARLEY_ACTIONS = ("ask_terms", "offer_safe_conduct", "propose_peace", "exchange_hostage", "defy", "break_off")


def _today(conn):
    row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0

def _live_siege(conn, war_id):
    war = next((w for w in we.active_wars(conn) if w["id"] == war_id), None)
    if not war or war.get("status") != "raging": return None, None, None
    det = we._det(war.get("detail")); sg = det.get("siege") or {}
    return (war, det, sg) if (sg.get("invest_day") and not sg.get("fallen_day")) else (None, None, None)

def _player_side(conn, war, det, sg):
    side = we.player_war_side(conn, war, det)
    if side in ("attacker", "defender"): return side
    tset = set(we._player_and_titles(conn)[1] or ())
    if sg.get("target_title") in tset or war.get("goal_title") in tset: return "defender"
    try:
        from db import war_leaguer as wl
        fort = wl.siege_fort(conn, sg, war)
        if fort and wl.siege_side(conn, war, det, sg, fort) == "attacker": return "attacker"
    except Exception: pass
    return "defender"

def _save_sg(conn, war, det, sg, day=None, kind=None, text=None, **extra):
    if kind and text:
        sg["recent_events"] = (list(sg.get("recent_events") or []) + [{"day": int(day or 0), "kind": kind, "text": text, **extra}])[-8:]
    det["siege"] = sg
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
    try:
        from db import war_leaguer as _wl
        _wl.clear_besieged_cache()
    except Exception:
        pass

def _narrate_herald(conn, inst):
    p, pid = inst.get("payload") or {}, dp.player_id(conn)
    a, b = dp.label_of(conn, pid, inst.get("from_cid")), dp.label_of(conn, pid, inst.get("to_cid"))
    intent, note = str(p.get("intent") or "request_parley").replace("_", " "), str(p.get("note") or "").strip()
    return f"Under white flag before the walls, {a} sent a herald to {b} ({intent})." + (f" {note}" if note else "")

dp.register_kind("siege_herald", narrate=_narrate_herald)


def _siege_hostages(conn, war, sg, foe_side):
    foe_top = war.get("attacker_title" if foe_side == "attacker" else "defender_title") or ""
    by_cid = {}
    for h in (sg.get("hostages") or []):
        if not isinstance(h, dict) or h.get("released"): continue
        cid = str(h.get("cid") or "")
        if cid and not dungeon._alive(conn, cid): continue
        edge = dungeon.edge_of(conn, cid) if cid else None
        if edge and foe_top and edge[0] != foe_top: continue
        ran = int(edge[3]) if (edge and int(edge[3]) > 0) else (int(dungeon.worth_of(conn, cid) or 200) if cid else 200)
        by_cid[cid or h.get("name", "")] = {"cid": cid, "name": str(h.get("name") or (dungeon._name(conn, cid) if cid else "a hostage")),
                                            "rel": str(h.get("rel") or "household"), "day": int(h.get("day") or 0), "ransom": ran}
    if foe_top:
        for cid, cname, ran in we._rows(
                conn, "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode {id: $t}) WHERE p.war_id = $w "
                      "AND NOT coalesce(c.is_dead, false) RETURN c.id, c.name, coalesce(p.ransom, 0) ORDER BY c.id",
                {"t": foe_top, "w": war["id"]}):
            by_cid.setdefault(cid, {"cid": cid, "name": cname or "a hostage", "rel": "prisoner", "day": 0,
                                    "ransom": int(ran) if int(ran) > 0 else int(dungeon.worth_of(conn, cid) or 200)})
    return list(by_cid.values())


def _eval_herald(conn, war, sg, cmd, intent, today, note):
    v = temperament.values_of(conn, cmd["cid"]) if cmd.get("cid") else {}
    hon, rat, comp, veng = v.get("honour", 0), v.get("rationality", 0), v.get("compassion", 0), v.get("vengefulness", 0)
    pen = 0.12 if sg.get("defied") else 0.0
    boost = 0.10 if (float(sg.get("atk_morale", 75.0)) < 45.0 or float(sg.get("def_morale", 75.0)) < 40.0) else 0.0
    base = (0.85 + (rat + hon) / 400.0 - veng / 500.0 - pen if intent in ("offer_safe_conduct", "ask_terms")
            else 0.82 + (rat + comp - veng) / 400.0 if intent == "answer_hostage"
            else 0.75 + (hon + rat) / 350.0 - veng / 400.0 - pen)
    p = max(0.20, min(0.98, base + boost))
    s_ok = we.h01(f"siege_herald|{war['id']}|{today}|{intent}|{cmd.get('cid', '')}") < p
    rm = ruler_mind.choose_binary(
        conn, cmd.get("cid") or "", "siege_herald", s_ok, round(p, 3),
        {"war_id": war["id"], "intent": intent, "note": str(note or "")[:200],
         "stage": sg.get("stage") or "castle", "commander_is_ruler": bool(cmd.get("is_ruler"))},
        ref=f"{war['id']}|{today}|{intent}", sync=True,
        accept_label="grant a white-flag parley before the gate", refuse_label="turn the herald back")
    return bool(rm.get("accept")), str(rm.get("reason") or "")


def send_siege_herald(conn, pid, war_id, intent, note=""):
    """Send a same-day (eta_day = today, 0-day ride) herald to the commander outside the gate."""
    intent = str(intent or "").strip().lower()
    if intent not in HERALD_INTENTS:
        return {"ok": False, "reason": f"unknown intent '{intent}'", "line": "The herald waits for a clear word."}
    war, det, sg = _live_siege(conn, war_id)
    if not war: return {"ok": False, "reason": "no active siege", "line": "No host lies encamped before these walls."}
    pid = pid or we._player_and_titles(conn)[0] or ""; today = _today(conn)
    if pid and dungeon.edge_of(conn, pid):
        return {"ok": False, "reason": "captive", "line": "A captive cannot send heralds from the walls."}
    my_side = _player_side(conn, war, det, sg)
    cmd = we.siege_commander_of(conn, war, side="defender" if my_side == "attacker" else "attacker")
    granted, reason = _eval_herald(conn, war, sg, cmd, intent, today, note)
    if granted:
        sg["parley_ready"] = {"day": today, "intent": intent, "commander_cid": cmd["cid"], "commander_name": cmd["name"], "commander_is_ruler": bool(cmd["is_ruler"])}
        line = f"{cmd['name']} receives your herald at the ditch-lip and raises a white flag for parley."
    else: line = f"{cmd['name']} turns your herald back from the lines without a parley."
    _save_sg(conn, war, det, sg, today, "siege_herald", line, intent=intent, granted=granted)
    dp.ensure_schema(conn)
    my_top = war.get("attacker_title" if my_side == "attacker" else "defender_title") or ""
    inst = dp.send(conn, "siege_herald", pid, cmd["cid"],
                   {"war_id": war["id"], "intent": intent, "note": str(note or "")[:240], "eta_day": today, "granted": granted, "commander_cid": cmd["cid"]},
                   today, from_title=my_top, to_title=cmd["title_id"], immediate=True)
    if cmd["cid"] and inst.get("letters"):
        try: dp.after_commit(conn, inst["letters"])
        except Exception: pass
    if pid: we._journal(conn, pid, line, f"siege_herald_{war['id']}_{today}_{intent}")
    return {"ok": True, "war_id": war["id"], "intent": intent, "eta_day": today, "delay_days": 0, "granted": granted,
            "parley_ready": bool(sg.get("parley_ready")), "commander": cmd, "commander_is_ruler": bool(cmd["is_ruler"]),
            "instrument_id": inst.get("id", ""), "line": line, "reason": reason}


def open_white_flag_parley(conn, pid, war_id):
    """Return live white-flag parley state + structured chips with explicit commander authority."""
    war, det, sg = _live_siege(conn, war_id)
    if not war: return {"ok": False, "reason": "no active siege", "line": "No siege stands before these walls."}
    my_side = _player_side(conn, war, det, sg); foe_side = "defender" if my_side == "attacker" else "attacker"
    cmd = we.siege_commander_of(conn, war, side=foe_side); is_ruler = bool(cmd["is_ruler"])
    hostages = _siege_hostages(conn, war, sg, foe_side); is_bel = we._player_belligerent(conn, war) is not None
    specs = (("ask_terms", "Ask for their terms", True, "on_the_spot"),
             ("offer_safe_conduct", "Yield walls for safe conduct" if my_side == "defender" else "Offer safe conduct", True, "on_the_spot"),
             ("propose_peace", "Propose realm peace", is_bel, "on_the_spot" if is_ruler else "courier_to_ruler"),
             ("exchange_hostage", "Ransom or exchange hostage", bool(hostages), "on_the_spot"),
             ("defy", "Defy them", my_side == "defender" and not sg.get("defied"), "on_the_spot"),
             ("break_off", "Break off parley", True, "on_the_spot"))
    auth = (f"{cmd['name']} commands in their own right and may settle local or realm terms on the spot." if is_ruler else
            f"{cmd['name']} can grant local surrender, safe conduct, or hostage exchange on the spot; realm-wide peace rides by courier to their sovereign.")
    return {"ok": True, "war_id": war["id"], "side": my_side, "stage": sg.get("stage") or "castle",
            "commander": cmd, "commander_is_ruler": is_ruler, "authority_note": auth,
            "parley_ready": bool(sg.get("parley_ready")), "defied": bool(sg.get("defied")),
            "ration_tier": str(sg.get("ration_tier") or "full"), "days_left": sg.get("days_left"),
            "atk_morale": sg.get("atk_morale", 75.0), "def_morale": sg.get("def_morale", 75.0),
            "hostages": hostages, "chips": [{"id": i, "label": l, "available": a, "authority": u} for i, l, a, u in specs]}


def _yield_offer_p(conn, pid, v, empty, dl, def_m, prog):
    dip_b = 0.0
    if conn is not None and pid:
        try: from db import skills as _sk; dip_b = max(-0.12, min(0.12, (int(_sk.skill_of(conn, pid, "diplomacy")) - 8) * 0.015))
        except Exception: pass
    return max(0.10, min(0.92, (0.40 if empty else (0.18 if dl <= 5 else 0.0))
                         + (max(0.0, 35.0 - def_m) * 0.012) + (0.25 if prog >= we.BREACH_THRESHOLD else 0.0)
                         + (v.get("rationality", 0) + v.get("compassion", 0) - v.get("boldness", 0)) / 400.0 + dip_b))


def act_white_flag_parley(conn, pid, war_id, action, payload=None):
    """Execute white-flag parley chip: ask_terms, offer_safe_conduct, propose_peace, exchange_hostage, defy, break_off."""
    action = str(action or "").strip().lower()
    if action not in PARLEY_ACTIONS:
        return {"ok": False, "reason": f"unknown action '{action}'", "line": "That offer has no place at the gate."}
    war, det, sg = _live_siege(conn, war_id)
    if not war: return {"ok": False, "reason": "no active siege", "line": "The siege is no longer before these walls."}
    pid = pid or we._player_and_titles(conn)[0] or ""; today = _today(conn)
    if pid and dungeon.edge_of(conn, pid):
        return {"ok": False, "reason": "captive", "line": "A captive cannot treat from the walls."}
    pay = payload if isinstance(payload, dict) else {}
    my_side = _player_side(conn, war, det, sg); foe_side = "defender" if my_side == "attacker" else "attacker"
    cmd = we.siege_commander_of(conn, war, side=foe_side)

    if action == "ask_terms":
        from db import peace_terms as pt, war_leaguer as wl
        frac = wl._prog_now(war, sg, today, conn=conn) / float(we.SIEGE_FALL_PROGRESS)
        rung = 0 if frac < wl.PARLEY_RUNGS[0] else (1 if frac < wl.PARLEY_RUNGS[1] else 2)
        return {"ok": True, "action": action, "commander": cmd, "commander_is_ruler": bool(cmd["is_ruler"]),
                "line": wl.PARLEY_DEMANDS[rung], "demand_line": pt.demand_sentence(pt.effective_demand(conn, war, my_side)),
                "hostages": _siege_hostages(conn, war, sg, foe_side)}

    if action == "offer_safe_conduct":
        from db import war_leaguer as wl
        if my_side == "attacker":
            _tier, dl, empty = wl._siege_food_info(sg, today)
            def_m = float(sg.get("def_morale", 75.0))
            prog = wl._prog_now(war, sg, today, conn=conn)
            if not (empty or dl <= 5 or def_m <= 35.0 or prog >= we.BREACH_THRESHOLD):
                return {"ok": True, "action": action, "yielded": False, "commander": cmd,
                        "reason": "the garrison is well provisioned and unbroken",
                        "line": f"{cmd['name']} refuses to yield the walls while the garrison still stands."}
            v = temperament.values_of(conn, cmd["cid"]) if cmd.get("cid") else {}
            p_y = _yield_offer_p(conn, pid, v, empty, dl, def_m, prog)
            s_ok = we.h01(f"siege_yield_offer|{war['id']}|{today}|{cmd.get('cid', '')}") < p_y
            rm = ruler_mind.choose_binary(
                conn, cmd.get("cid") or "", "siege_yield_offer", s_ok, round(p_y, 3),
                {"war_id": war["id"], "larder_empty": empty, "days_left": dl, "def_morale": round(def_m, 1), "progress": round(prog, 1)},
                ref=f"{war['id']}|{today}|yield", sync=True,
                accept_label="yield the walls under safe conduct", refuse_label="refuse and hold the walls")
            if not bool(rm.get("accept")):
                return {"ok": True, "action": action, "yielded": False, "commander": cmd, "reason": str(rm.get("reason") or ""),
                        "line": f"{cmd['name']} refuses to yield the walls while the garrison still stands."}
        was_town = (sg.get("stage") == "town")
        sg["safe_conduct"] = {"day": today, "granted_by": cmd["cid"], "spared": True}; sg["parley_ready"] = None
        sg["recent_events"] = (list(sg.get("recent_events") or []) + [{"day": today, "kind": "safe_conduct_yield", "text": "The gates opened under safe conduct; the household was spared."}])[-8:]
        det["siege"] = sg
        we._siege_fall(conn, war, det, sg, (we._hosts_of(conn, war["id"]) or {}).get("attacker") or {"id": ""}, today, [], how="yield")
        w_after = next((w for w in we.active_wars(conn) if w["id"] == war["id"]), None)
        sg_after = we._det(w_after.get("detail")).get("siege") or {} if w_after else {}
        to_castle = bool(was_town and w_after and w_after.get("status") == "raging" and sg_after.get("stage") == "castle" and not sg_after.get("fallen_day"))
        if not to_castle:
            st = we._load_state(conn); st["ward"] = ""
            if isinstance(st.get("leaguer"), dict) and st["leaguer"].get("war_id") == war["id"]: st["leaguer"].update({"phase": "done", "done": True})
            we._save_state(conn, st)
        wl.clear_besieged_cache()
        line = ("The town gates open under white flag; the household falls back behind the castle walls." if to_castle
                else "The keys are yielded under white flag; the household is spared and granted safe passage.")
        if pid: we._journal(conn, pid, line, f"siege_parley_yield_{war['id']}_{today}")
        out_y = {"ok": True, "action": action, "yielded": True, "safe_passage": True, "household_spared": True, "how": "yield", "war_id": war["id"], "commander": cmd, "line": line}
        if to_castle: out_y.update({"stage_fell": "town", "stage": "castle"})
        return out_y

    if action == "propose_peace":
        if we._player_belligerent(conn, war) is None:
            return {"ok": False, "reason": "only a belligerent ruler may conclude realm peace", "commander_is_ruler": bool(cmd["is_ruler"]),
                    "line": "Realm peace belongs to the sovereigns at war; here you may treat for the walls or hostages."}
        from db import peace_terms as pt
        res = pt.offer(conn, war["id"], list(pay.get("terms") or pay.get("basket") or []), via="present" if cmd["is_ruler"] else "envoy")
        res.update({"action": action, "commander": cmd, "commander_is_ruler": bool(cmd["is_ruler"]),
                    "delivery": "on_the_spot" if cmd["is_ruler"] else "courier"})
        return res

    if action == "exchange_hostage":
        req_cid = str(pay.get("cid") or "")
        target = next((h for h in _siege_hostages(conn, war, sg, foe_side) if not req_cid or h["cid"] == req_cid), None)
        if not target or not target.get("cid"):
            return {"ok": False, "reason": "no hostage held", "line": "No hostage from these walls is held in their camp."}
        h_cid, h_name, mode, paid = target["cid"], target["name"], str(pay.get("mode") or "ransom").strip().lower(), 0
        if mode == "concession":
            sg["setback"] = int(sg.get("setback") or 0) + (6 if my_side == "attacker" else -6)
        elif mode == "swap" and pay.get("offer_cid"):
            ocid = str(pay["offer_cid"]); oe = dungeon.edge_of(conn, ocid)
            if not oe or oe[0] not in dungeon.player_tops(conn)[1]:
                return {"ok": False, "reason": "offered prisoner not held", "line": "You do not hold that prisoner to exchange."}
            dungeon.release(conn, ocid, "hostage_swap", today)
        else:
            min_price = max(1, int(target.get("ransom") or 200))
            mode, price = "ransom", (int(pay["gold"]) if pay.get("gold") is not None else min_price)
            edge = dungeon.edge_of(conn, h_cid)
            foe_t = (edge[0] if edge else "") or war.get("attacker_title" if foe_side == "attacker" else "defender_title") or ""
            ptids = we._player_and_titles(conn)[1] or []
            pay_t = sg.get("target_title") if sg.get("target_title") in set(ptids) else (ptids[0] if ptids else "")
            if price < min_price or not foe_t:
                return {"ok": False, "reason": "insufficient ransom offer", "required": min_price,
                        "line": f"{cmd['name']} demands at least {min_price}d for {h_name}."}
            key = f"h_ran|{war['id']}|{h_cid}|{today}"
            ok_p = (bool(pay_t) and pay_t != foe_t and int(purse.transfer(conn, ("title", pay_t), ("title", foe_t), price, why="hostage_ransom", key=key, day_ord=today)) >= price)
            if not ok_p and pid:
                ok_p = int(purse.transfer(conn, ("char", pid), ("title", foe_t), price, why="hostage_ransom", key=key, day_ord=today)) >= price
            if not ok_p: return {"ok": False, "reason": "insufficient coin", "ransom": price, "line": f"Neither chest nor purse holds the ransom for {h_name}."}
            paid = price
        dungeon.release(conn, h_cid, f"hostage_{mode}", today)
        sg["hostages"] = [h for h in (sg.get("hostages") or []) if not (isinstance(h, dict) and h.get("cid") == h_cid)]
        line = f"{h_name} is released from the siege camp under white flag ({mode})."
        _save_sg(conn, war, det, sg, today, "hostage_released", line, cid=h_cid, mode=mode)
        if pid: we._journal(conn, pid, line, f"siege_hostage_{war['id']}_{h_cid}_{today}")
        return {"ok": True, "action": action, "released_cid": h_cid, "released_name": h_name, "mode": mode, "paid": paid, "commander": cmd, "line": line}

    sg["parley_ready"] = None
    defy = action == "defy"
    if defy: sg["defied"] = True
    line = ("You defy them from the gatehouse; the white flag drops." if defy
            else "The white flag comes down and the gate bars slide home.")
    _save_sg(conn, war, det, sg, today, "parley_defied" if defy else "parley_broken", line)
    if defy and pid: we._journal(conn, pid, line, f"siege_parley_defy_{war['id']}_{today}")
    out = {"ok": True, "action": action, "parley_ready": False, "commander": cmd, "line": line}
    if defy: out["defied"] = True
    return out
