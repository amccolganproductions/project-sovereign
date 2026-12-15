"""
war_api.py — read endpoints for the war ledger (war epic, M0/M6).

The server composes finished sentences; the client stays dumb. Numbers
never cross this boundary — war score is a sentence, host sizes are
spoken estimates, and the field speaks in scenes.
"""
from fastapi import APIRouter

from db import war_engine
from db import war_field
from db import war_leaguer

router = APIRouter()
_conn = None


def configure(conn):
    global _conn
    _conn = conn


_LIVE_SIEGE_KEYS = ("ration_tier", "days_left", "atk_morale", "def_morale", "hostages", "recent_events", "parley_ready")


def _live_siege_fields(war, base=None):
    sg = war_engine._det((war or {}).get("detail")).get("siege") or {}
    if not sg.get("invest_day"): return base
    out = dict(base) if isinstance(base, dict) else {
        "stage": sg.get("stage") or "castle", "approach": sg.get("approach") or "castle",
        "town_name": war_engine._strip(sg.get("town_name") or ""),
        "town_fallen_day": int(sg["town_fallen_day"]) if sg.get("town_fallen_day") else None,
        "fallen": bool(sg.get("fallen_day"))}
    dl = sg.get("days_left") if sg.get("days_left") is not None else sg.get("supply")
    out.update({"ration_tier": str(sg.get("ration_tier") or "full"), "days_left": int(dl) if dl is not None else None,
                "atk_morale": round(float(sg.get("atk_morale", 75.0)), 2), "def_morale": round(float(sg.get("def_morale", 75.0)), 2),
                "hostages": list(sg.get("hostages") or []), "recent_events": list(sg.get("recent_events") or [])[-8:],
                "parley_ready": bool(sg.get("parley_ready"))})
    return out


@router.get("/api/war/overview")
def war_overview():
    """WARS cards + TRUCES + YOUR PART for the HUD's War panel."""
    if _conn is None:
        return {"wars": [], "truces": [], "your_part": None}
    try:
        out = war_engine.overview(_conn)
        out["mercy"] = False
        # M9: the council of war (the player's own lawful causes), his
        # prisoners, and the wars that are HIS to end.
        try:
            out["council"] = war_engine.lawful_causes(_conn)
            try:
                from db import war_declare
                for c in out["council"].get("causes") or []:
                    c["heard"] = war_declare.is_heard(_conn, c["cb"], c["def_top"])
                    c["terms"] = war_declare.allowed_terms(c["cb"])
            except Exception as exc:
                print(f"[war] council hearing block skipped: {exc}")
        except Exception:
            out["council"] = None
        try:
            out["prisoners"] = war_engine.prisoners_of_player(_conn)
        except Exception:
            out["prisoners"] = []
        try:
            # P11b: every war row's siege as data (stage, approach, town) - the client words it
            from db import war_view as _wv_sg
            _byid = {w["id"]: w for w in war_engine.active_wars(_conn)}
            for c in out.get("wars") or []:
                _w = _byid.get(c.get("id"))
                c["siege"] = _live_siege_fields(_w, _wv_sg.siege_fields(_w))
        except Exception as exc:
            print(f"[war] siege fields skipped: {exc}")
        try:
            mine = []
            for w in war_engine.active_wars(_conn):
                if w.get("status") not in ("herald", "raging"):
                    continue
                side = war_engine._player_belligerent(_conn, w)
                if side:
                    their = int(w["score"]) * (-1 if side == "attacker"
                                               else 1)
                    entry = {
                        "war_id": w["id"], "side": side,
                        "status": w.get("status") or "",
                        "losing_badly": their >= 40,
                    }
                    # Priced peace: the AI's offers waiting on the lord, and
                    # the demand as a sentence (never the number).
                    try:
                        from db import diplomacy, peace_terms
                        pid = diplomacy.player_id(_conn)
                        entry["peace_offers"] = [
                            {"inst_id": p["inst_id"], "line": p["line"],
                             "answers": p["answers"]}
                            for p in diplomacy.pending_for(_conn, pid, known_only=True)
                            if p["kind"] == "peace_offer"
                            and (p.get("payload") or {}).get("war_id") == w["id"]]
                        entry["demand_line"] = peace_terms.demand_sentence(
                            peace_terms.demand_for(w, side))
                    except Exception as exc:
                        print(f"[war] peace block skipped: {exc}")
                        entry["peace_offers"] = []
                    # 1.4: the host's order as a sentence, the rider's ETA
                    # or "at your side", and the chips' data.
                    try:
                        from db import host_orders
                        entry["host"] = host_orders.card(_conn, w, side)
                    except Exception as exc:
                        print(f"[war] host block skipped: {exc}")
                        entry["host"] = None
                    # 1.9: the war card's picture - tide, clock, balance, edge.
                    try:
                        from db import war_view
                        entry["view"] = war_view.card(_conn, w, side)
                        if isinstance(entry["view"], dict):
                            entry["view"]["siege"] = _live_siege_fields(w, entry["view"].get("siege"))
                    except Exception as exc:
                        print(f"[war] view block skipped: {exc}")
                        entry["view"] = None
                    entry["siege"] = _live_siege_fields(w, (entry.get("view") or {}).get("siege"))
                    mine.append(entry)
                else:
                    # Realm Statecraft 3.2: a war he fights as an ALLY shows
                    # on the card ("you fight as an ally"), without orders or
                    # terms - those stay the leader's.
                    try:
                        aside = war_engine._player_ally_side(_conn, w)
                        if aside:
                            from db import war_view
                            aent = war_view.ally_entry(_conn, w, aside)
                            aent["siege"] = _live_siege_fields(w, (aent.get("view") or {}).get("siege"))
                            mine.append(aent)
                    except Exception as exc:
                        print(f"[war] ally block skipped: {exc}")
            out["my_wars"] = mine
        except Exception:
            out["my_wars"] = []
        try:
            cap_card = captivity_card(_conn)
            out["captivity"] = cap_card
            out["captive"] = bool(cap_card)
        except Exception:
            out["captivity"] = None
            out["captive"] = False
        # M10: the church's word — what the pulpits could carry today.
        try:
            out["church"] = _church_block()
        except Exception:
            out["church"] = None
        try:
            out["muster_ids"] = war_engine.muster_ids_of(_conn)
        except Exception:
            out["muster_ids"] = []
        # M6 / M10: the road to the field and banner blessing apply to the
        # player's own wars as well as vassal summons.
        try:
            front = war_field.front_state(_conn)
        except Exception:
            front = None
        try:
            _bw, _bh = war_field.bless_target_host(_conn)
            can_bless = bool(
                _bh and not war_engine._det(
                    _bh.get("detail")).get("blessed"))
        except Exception:
            _bw, can_bless = None, False
        s = war_engine.summons_state(_conn, known_only=True)
        if s:
            foe = s["def_name"] if s["side"] == "attacker" else s["atk_name"]
            due = (f"{s['days_left']} days" if s["days_left"] != 1
                   else "one day")
            if s["answer"]:
                line = {"answer_call": "You have answered the call.",
                        "send_banners": "Your banners march without you.",
                        "beg_off": "The scutage is paid; your men stay.",
                        "refuse": "You refused the call."}.get(s["answer"], "")
            else:
                line = (f"Your banners are owed against "
                        f"{war_engine._strip(foe or 'the enemy')} — "
                        f"the muster closes in {due}.")
            out["your_part"] = {"war_id": s["war_id"], "line": line,
                                "answered": bool(s["answer"]),
                                "closed": s["days_left"] <= 0,
                                "front": front,
                                "can_bless": can_bless}
        elif front or can_bless:
            out["your_part"] = {
                "war_id": (front or {}).get("war_id") or (_bw or {}).get("id") or "",
                "line": ("You stand with your host."
                         if (front and front.get("at_front"))
                         else "Your banners are in the field."),
                "answered": True,
                "closed": True,
                "front": front,
                "can_bless": can_bless,
            }
        else:
            out["your_part"] = None
        return out
    except Exception as exc:
        print(f"[war] overview error: {exc}")
        return {"wars": [], "truces": [], "your_part": None}


@router.get("/api/war/field")
def war_field_state():
    """The witnessed field (M6): phase, banner line, and the one chip."""
    if _conn is None:
        return {"live": False, "phase": "none", "reason": "no world"}
    try:
        return war_field.describe(_conn)
    except Exception as exc:
        print(f"[war] field state error: {exc}")
        return {"live": False, "phase": "none",
                "reason": "the field is lost in fog"}


def _church_block():
    """M10: which of the church's war petitions stand open today, spoken.
    bless_host rides YOUR PART (it needs a mustered host); these two are
    realm-scale acts."""
    from db import religion_engine as re_
    from db import religion_mechanics as rm_
    pid, _t = war_engine._player_and_titles(_conn)
    if not pid:
        return None
    from db import religion as rel_
    rid, _rn = rel_.religion_of(_conn, pid)
    if not rid:
        return None
    frow = war_engine._one(_conn, "MATCH (r:ReligionNode {id: $r}) "
                                  "RETURN coalesce(r.fervor, 50)",
                           {"r": rid})
    fervor = int(frow[0]) if frow else 50
    state = re_._load_state(_conn)
    row = war_engine._one(_conn, "MATCH (g:GameState) "
                                 "RETURN g.current_date")
    today = row[0].toordinal() if row and row[0] else 0
    called = state.get("holy_war_called") or {}
    call_open = (fervor >= 70 and not state.get("holy_war")
                 and not (called.get("faith") == rid
                          and today - int(called.get("day") or -9999)
                          <= rm_.CALL_HOLY_WAR_DAYS))
    pog = state.get("peace_of_god") or {}
    pog_held = (pog.get("faith") == rid
                and int(pog.get("until_day") or 0) >= today)
    out = {"call_holy_war": bool(call_open),
           "peace_of_god": not pog_held,
           "lines": []}
    if pog_held:
        out["lines"].append(rm_._cap(rm_.peace_name(rid)) + " holds: no sword of the "
                            "faith against the faith.")
    if called.get("faith") == rid and \
            today - int(called.get("day") or -9999) \
            <= rm_.CALL_HOLY_WAR_DAYS:
        out["lines"].append("The holy war is preached in every holy house "
                            "of the faith.")
    elif fervor >= 70:
        out["lines"].append("The holy houses are at white heat; a word from "
                            "you could turn them to the sword.")
    return out


@router.get("/api/war/leaguer")
def war_leaguer_state():
    """The leaguer at the player's own walls (M8): phase, banner line,
    the one chip. Same shape as the field — the same client runner."""
    if _conn is None:
        return {"live": False, "phase": "none", "reason": "no world"}
    try:
        out = war_leaguer.describe(_conn)
        try:
            from db import war_view as _wv_sg
            w = next((x for x in war_engine.active_wars(_conn) if x["id"] == out.get("war_id")), None)
            sg_live = _live_siege_fields(w, _wv_sg.siege_fields(w))
            out["siege"] = sg_live
            if isinstance(sg_live, dict):
                for _k in _LIVE_SIEGE_KEYS: out[_k] = sg_live[_k]
        except Exception as exc:
            print(f"[war] leaguer siege fields skipped: {exc}")
        return out
    except Exception as exc:
        print(f"[war] leaguer state error: {exc}")
        return {"live": False, "phase": "none",
                "reason": "the walls are lost in fog"}


from pydantic import BaseModel


class WarActBody(BaseModel):
    action: str
    # M9: statecraft parameters — which cause, whose war, whose chains.
    cb: str | None = None
    def_top: str | None = None
    war_id: str | None = None
    cid: str | None = None
    # Military options: the terms the letter states, and the lord's own words.
    terms: list[str] = []
    body: str = ""
    # Knights P3: which household knights ride with the next host.
    muster_ids: list[str] | None = None
    title_id: str | None = None


class MusterIdsBody(BaseModel):
    muster_ids: list[str] | None = None
    title_id: str | None = None


@router.post("/api/war/muster")
def war_set_muster(body: MusterIdsBody):
    """Persist `muster_ids` on the player's military entry (Knights P3)."""
    if _conn is None:
        return {"ok": False, "reason": "no world"}
    try:
        return war_engine.set_muster_ids(_conn, body.muster_ids, body.title_id)
    except Exception as exc:
        print(f"[war] set muster error: {exc}")
        return {"ok": False, "reason": "the clerks dropped the ledger"}


class LeaguerActBody(BaseModel):
    action: str
    words: str | None = None


class SiegeHeraldBody(BaseModel):
    war_id: str = ""; intent: str = "request_parley"; note: str = ""

class SiegeParleyBody(BaseModel):
    war_id: str = ""; action: str = "open"; payload: dict | None = None

def _resolve_siege_wid(war_id):
    return war_id or ((war_leaguer._player_siege(_conn)[0] or {}).get("id") or "")

@router.post("/api/war/siege_herald")
def war_siege_herald(body: SiegeHeraldBody):
    if _conn is None: return {"ok": False, "reason": "no world"}
    try:
        from db import siege_parley
        pid, _t = war_engine._player_and_titles(_conn)
        return siege_parley.send_siege_herald(_conn, pid, _resolve_siege_wid(body.war_id), body.intent, note=body.note)
    except Exception as exc:
        print(f"[war] siege herald error: {exc}")
        return {"ok": False, "reason": "the herald could not reach the lines"}

@router.post("/api/war/siege_parley")
def war_siege_parley(body: SiegeParleyBody):
    if _conn is None: return {"ok": False, "reason": "no world"}
    try:
        from db import siege_parley
        pid, _t = war_engine._player_and_titles(_conn)
        wid = _resolve_siege_wid(body.war_id)
        if (body.action or "open").strip().lower() == "open":
            return siege_parley.open_white_flag_parley(_conn, pid, wid)
        return siege_parley.act_white_flag_parley(_conn, pid, wid, body.action, payload=body.payload)
    except Exception as exc:
        print(f"[war] siege parley error: {exc}")
        return {"ok": False, "reason": "the parley at the gate broke off"}


class CampActionBody(BaseModel):
    action: str; war_id: str | None = None; bribe_d: int | None = None
class PayRansomBody(BaseModel):
    source: str = "personal"
def _best_treasury_title(conn, pid):
    rows = war_engine._rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.tier, coalesce(t.gold, 0) ORDER BY t.id", {"p": pid})
    if not rows: return "", 0
    rows.sort(key=lambda r: (-int(r[2] or 0), 0 if r[1] == "Count" else 1, str(r[0])))
    return str(rows[0][0]), max(0, int(rows[0][2] or 0))
def captivity_card(conn, pid=None):
    if conn is None: return None
    pid = pid or war_engine._player_and_titles(conn)[0]
    if not pid: return None
    from db import diplomacy, dungeon, purse
    edge = dungeon.edge_of(conn, pid)
    if not edge: return None
    cap = (war_engine._load_state(conn) or {}).get("captivity") or {}
    ctop, wid = str(edge[0] or cap.get("captor_top") or ""), str(edge[1] or cap.get("war_id") or "")
    sday, ransom = int((edge[2] if edge and edge[2] else cap.get("since_day")) or 0), int(edge[3]) if (edge and int(edge[3] or 0) > 0) else int(dungeon.worth_of(conn, pid) or war_field.RANSOM_COUNT)
    ccid = str(dungeon.ruler_of_title(conn, ctop) or "")
    crow = war_engine._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": ccid}) if ccid else None
    trow = None if crow else (war_engine._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": ctop}) if ctop else None)
    cname = war_engine._strip((crow[0] if crow and crow[0] else (trow[0] if trow and trow[0] else "")) or "Your captor")
    lrow = war_engine._one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id, l.name ORDER BY l.id LIMIT 1", {"p": pid})
    w_id = str(lrow[0] if lrow and lrow[0] else (war_engine._county_fort(conn, ctop) or ""))
    wrow = None if (lrow and lrow[1]) else (war_engine._one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": w_id}) if w_id else None)
    rec_p = (dungeon.load_state(conn).get("p") or {}).get(pid) or {}
    wname, today, uday = war_engine._strip((lrow[1] if lrow and lrow[1] else (wrow[0] if wrow and wrow[0] else "")) or "Captor's hold"), war_leaguer._today(conn), int(cap.get("until_day") or rec_p.get("until_day") or 0)
    pp, (ptid, ct) = max(0, int(purse.balance(conn, (purse.CHAR, pid)))), _best_treasury_title(conn, pid)
    pd_inst = dungeon.active_price_demand(conn, pid)
    price_demand = None
    if pd_inst:
        ppay = pd_inst.get("payload") or {}
        iid = pd_inst["id"]
        price_demand = {
            "id": iid, "inst_id": iid, "captor_name": cname,
            "price": str(ppay.get("price") or ""), "price_label": str(ppay.get("price_label") or ""),
            "counter_gold": int(ppay.get("counter_gold") or 0),
            "delivered_day": int(pd_inst.get("arrived_day") or pd_inst.get("sent_day") or 0),
            "expires_day": int(uday or 0), "line": diplomacy.narrate(conn, pd_inst),
            "answers": diplomacy.answers_of(pd_inst),
        }
    is_hostage = str(cap.get("cause") or "") == "hostage" or str(rec_p.get("cause") or "") == "hostage"
    cause_k = "hostage" if is_hostage else str(cap.get("cause") or rec_p.get("cause") or "war")
    raw_place = str(rec_p.get("place") or "")
    place_k = raw_place if raw_place in ("chamber", "cell", "seat") else ("chamber" if raw_place == "house" else "seat")
    d_left = max(0, uday - today) if (uday > 0 and today > 0) else None
    ransom_locked = bool(is_hostage or price_demand or dungeon.price_in_flight(conn, rec_p)
                         or dungeon.active_price_demand(conn, pid, include_riding=True))
    try:
        from db import dungeon_cells
        cell_actions = dungeon_cells.player_cell_actions(conn, pid)
    except Exception as exc:
        print(f"[war] captivity cell_actions skipped: {exc}")
        cell_actions = None
    return {"captor_cid": ccid, "captor_name": cname, "where_id": w_id, "where_name": wname, "ransom_pence": ransom,
            "days_held": max(0, today - sday) if (today > 0 and sday > 0) else 0,
            "days_left": d_left, "days_left_deadline": d_left, "place": place_k,
            "personal_purse": pp, "county_treasury": ct, "can_pay_personal": (not ransom_locked) and pp >= ransom,
            "can_pay_treasury": (not ransom_locked) and bool(ptid) and ct >= ransom, "cause": cause_k,
            "price_demand": price_demand, "ransom_locked": ransom_locked,
            **({"cell_actions": cell_actions} if cell_actions is not None else {}),
            **({"war_id": wid} if wid else {})}
def war_alert_summary(conn):
    if conn is None: return {"active_wars": 0, "under_siege": False, "captive": False, "pending_offers": 0, "headline": ""}
    pid = war_engine._player_and_titles(conn)[0]
    n = sum(1 for w in war_engine.active_wars(conn) if w.get("status") in ("herald", "raging") and war_engine.player_war_side(conn, w))
    sg, cap, pn = war_leaguer._player_siege(conn)[2], captivity_card(conn), 0
    us = bool(sg and sg.get("invest_day") and not sg.get("fallen_day"))
    if pid:
        try:
            from db import diplomacy
            pn = sum(1 for p in diplomacy.pending_for(conn, pid, known_only=True) if p.get("kind") == "peace_offer")
        except Exception: pass
    hl = (f"Held captive by {cap['captor_name']} — {'held as hostage' if cap.get('cause') == 'hostage' else 'price demanded' if cap.get('price_demand') else 'ransom demanded'}" if cap else "Your walls are under siege" if us else f"{pn} peace offer{'s' if pn != 1 else ''} awaiting your answer" if pn > 0 else f"At war ({n} active {'war' if n == 1 else 'wars'})" if n > 0 else "")
    return {"active_wars": n, "under_siege": us, "captive": bool(cap), "pending_offers": pn, "headline": hl}
@router.get("/api/war/map")
def war_map():
    if _conn is None: return {"counties": {}, "sightings": []}
    try:
        from db import poi_reports
        return poi_reports.war_map_snapshot(_conn)
    except Exception as exc: print(f"[war] map error: {exc}"); return {"counties": {}, "sightings": []}
@router.post("/api/war/pay_ransom")
def war_pay_ransom(body: PayRansomBody):
    src_k = str(body.source or "").strip().lower()
    if _conn is None: return {"ok": False, "reason": "no world"}
    if src_k not in ("personal", "treasury"): return {"ok": False, "reason": "Choose personal purse or county treasury."}
    try:
        from db import dungeon, purse
        pid, cap = war_engine._player_and_titles(_conn)[0], captivity_card(_conn)
        edge = dungeon.edge_of(_conn, pid) if pid else None
        if not pid or not cap or not edge: return {"ok": False, "reason": "You are not held captive."}
        if cap.get("cause") == "hostage": return {"ok": False, "reason": "You are held as a hostage under the terms of peace and cannot ransom yourself early."}
        if cap.get("ransom_locked"): return {"ok": False, "reason": "Your captor has set a price on your freedom; answer their demand first."}
        st = war_engine._load_state(_conn)
        ctop, ran, ccid = str(edge[0] or (st.get("captivity") or {}).get("captor_top") or ""), max(0, int(cap["ransom_pence"])), str(cap["captor_cid"] or "")
        dst = (purse.CHAR, ccid) if (ccid and ccid != pid) else ((purse.TITLE, ctop) if ctop else None)
        if ran > 0 and dst is None: return {"ok": False, "reason": "No captor stands to receive the ransom."}
        if src_k == "personal":
            if cap["personal_purse"] < ran: return {"ok": False, "reason": "Your personal purse cannot meet the ransom."}
            src = (purse.CHAR, pid)
        else:
            ptid, treas = _best_treasury_title(_conn, pid)
            if not ptid or dst == (purse.TITLE, ptid): return {"ok": False, "reason": "You hold no county chest to pay from."}
            if treas < ran: return {"ok": False, "reason": "Your county treasury cannot meet the ransom."}
            src = (purse.TITLE, ptid)
        if ran > 0 and purse.transfer(_conn, src, dst, ran, why="own_ransom") < ran: return {"ok": False, "reason": "Insufficient coin to meet the ransom."}
        today = war_leaguer._today(_conn)
        st["captivity"] = {**(st.get("captivity") or {"war_id": cap.get("war_id", ""), "captor_top": ctop}), "until_day": today}
        war_engine._save_state(_conn, st); war_field.captivity_release(_conn, today, st, None); war_engine._save_state(_conn, st)
        if dungeon.edge_of(_conn, pid): dungeon.release(_conn, pid, "ransomed", today, send_home=False)
        try:
            from db import matters as _mat_r
            _mat_r.bump_epoch()
        except Exception: pass
        return {"ok": True, "message": f"Ransom paid from your {'personal purse' if src_k == 'personal' else 'county treasury'}; you are free."}
    except Exception as exc: print(f"[war] pay_ransom error: {exc}"); return {"ok": False, "reason": "The ransom could not be settled."}
@router.post("/api/war/camp_action")
def war_camp_action(body: CampActionBody):
    if _conn is None: return {"ok": False, "reason": "no world"}
    try: return war_leaguer.camp_action(_conn, body.action, body.war_id or "", bribe_d=body.bribe_d or 400)
    except Exception as exc: print(f"[war] camp_action error: {exc}"); return {"ok": False, "reason": "The siege camp did not answer."}


@router.post("/api/war/leaguer/act")
def war_leaguer_act(body: LeaguerActBody):
    """An act at the besieged walls (M8) — mechanics decide in
    war_leaguer; canned content only (no LLM leg v1)."""
    if _conn is None:
        return {"ok": False, "reason": "no world"}
    try:
        return war_leaguer.act(_conn, body.action, body.words)
    except Exception as exc:
        print(f"[war] leaguer act error: {exc}")
        return {"ok": False, "reason": "the walls dropped the word"}


@router.post("/api/war/act")
def war_act(body: WarActBody):
    """The player's answer to the live summons (war epic M5), plus the
    M6 mercy toggle (a world preference, not an answer)."""
    if _conn is None:
        return {"ok": False, "reason": "no world"}
    try:
        if body.action in ("mercy_on", "mercy_off"):
            return {"ok": False, "reason": "battlefield mercy is disabled"}
        if body.action in ("set_muster", "set_muster_ids", "muster_ids"):
            return war_engine.set_muster_ids(_conn, body.muster_ids, body.title_id)
        # M9: the player's own statecraft.
        if body.action == "compose":
            from db import war_declare
            return war_declare.compose(_conn, body.cb or "", body.def_top or "")
        if body.action == "declare":
            from db import war_declare
            return war_declare.declare(_conn, body.cb or "", body.def_top or "",
                                       list(body.terms or []), body.body or "")
        if body.action == "sue_for_peace":
            return war_engine.sue_for_peace(_conn, body.war_id or "")
        if body.action == "capitulate":
            return war_engine.offer_capitulation(_conn, body.war_id or "")
        # The old prisoner chips (the HUD, the Military book) keep their
        # names until the Prisoners window lands; they ride the dungeon's
        # one door (Realm Statecraft 2.4): the ransom is a letter now.
        if body.action in ("ransom_demand", "set_free"):
            from db import dungeon
            pid_d, _t_d = war_engine._player_and_titles(_conn)
            return dungeon.apply_fate(
                _conn, pid_d, body.cid or "",
                "ransom" if body.action == "ransom_demand" else "release")
        if body.action == "pay_own_ransom":
            cap_ck = captivity_card(_conn)
            if cap_ck and cap_ck.get("cause") == "hostage":
                return {"ok": False, "reason": "You are held as a hostage under the terms of peace and cannot ransom yourself early.", "lines": []}
            if cap_ck and cap_ck.get("ransom_locked"):
                return {"ok": False, "reason": "Your captor has set a price on your freedom; answer their demand first.", "lines": []}
            return war_engine.pay_own_ransom(_conn)
        # M10: the church's part in war — petitions surfaced where a
        # ruler actually thinks about them. Routed to religion_mechanics;
        # the journal line lands here (the faith endpoint has no caller).
        if body.action in ("bless_host", "shrive_host", "call_holy_war",
                           "peace_of_god"):
            from db import religion_mechanics as rm
            pid, _t = war_engine._player_and_titles(_conn)
            if not pid:
                return {"ok": False, "reason": "no player soul"}
            rm.ensure_schema(_conn)
            res = rm.petition(_conn, pid, body.action)
            if res.get("ok"):
                from db import religion as _rel
                _own_rid, _n = _rel.religion_of(_conn, pid)
                texts = {
                    "bless_host": "The banners were blessed at the gate.",
                    "shrive_host": "The host was cleansed at the fires.",
                    "call_holy_war": "The word goes out: the sword is "
                                     "holy now, for those with cause.",
                    "peace_of_god": rm._cap(rm.peace_name(_own_rid)) + " is read from the "
                                    "steps: no sword of the faith "
                                    "against the faith.",
                }
                war_engine._journal(_conn, pid, texts[body.action],
                                    f"war_petition_{body.action}")
                res.setdefault("lines", [texts[body.action]])
            return res
        return war_engine.player_answer(_conn, body.action)
    except Exception as exc:
        print(f"[war] act error: {exc}")
        return {"ok": False, "reason": "the clerks dropped the ledger"}
