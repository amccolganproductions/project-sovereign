"""Lazy, read-only present-thread oracle shared by Parley and the Idle Engine.

Builds 1 compact 2-3 sentence grounding block (<= 320 chars) on demand from
graph, schedule, trip, economy, and vitals state. Zero DB writes, zero LLM calls.
"""
import datetime, json

MAX_CHARS = 320
_RES_HINTS = ("house", "cottage", "hovel", "manor", "hall", "solar", "chamber", "dorm", "quarters", "barracks")
_WP_SUBS = frozenset({"tavern", "inn", "smithy", "forge", "bakery", "mill", "watermill", "windmill", "quarry",
                      "market", "church", "cathedral", "watchtower", "stables", "granary", "farmstead", "shop"})
_WORK_ACTS = ("at their labours", "in the fields", "tending", "on watch", "on patrol", "walking the watch",
              "at the forge", "at the ovens", "at the counter", "at the market", "at the loom", "at the mill",
              "at the quarry", "minding", "working", "keeping the", "at their desk", "at the ledgers",
              "at drill", "walking the walls", "at the butts", "seeing to harness and blade", "overseeing")
_GENERIC_ROLES = frozenset({"Resident", "Household", "Player", "Visiting", "Commoner", "Noble"})
_STALE_STATE_HINTS = ("i have found ", "now to have my word", "the lord has another at hand",
                      "the lord is in talk; i wait", "i waited, but the moment never came")

def _try(fn, default=None):
    try:
        return fn()
    except Exception:
        return default

def _call(mod, attr, *args, default=None, **kw):
    return _try(lambda: getattr(__import__(mod, fromlist=[attr]), attr)(*args, **kw), default)

def _one(conn, q, params=None):
    return _try(lambda: (lambda r: r.get_next() if r.has_next() else None)(conn.execute(q, params or {})))

def _rows(conn, q, params=None):
    def _r():
        r, out = conn.execute(q, params or {}), []
        while r.has_next():
            out.append(r.get_next())
        return out
    return _try(_r, [])

def _loc(conn, lid, parent=False):
    if not lid:
        return None
    q = ("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) RETURN p.id, p.name, p.type, p.blob ORDER BY p.id LIMIT 1"
         if parent else "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.blob")
    r = _one(conn, q, {"id": str(lid)})
    if not r:
        return None
    b = r[3] if isinstance(r[3], dict) else (_try(lambda: json.loads(r[3]), {}) if isinstance(r[3], str) and r[3].startswith("{") else {})
    return {"id": r[0], "name": r[1] or "", "type": r[2] or "", "blob": b}

def _place_chain(conn, lid):
    cur, home, sett, fort = _loc(conn, lid), None, None, None
    for _ in range(5):
        if not cur:
            break
        t = cur["type"]
        home = cur if (t == "Structure" and home is None) else home
        fort = cur if (t == "Fortification" and fort is None) else fort
        sett = cur if (t in ("Settlement", "Village", "Hamlet", "Fortification") and sett is None) else sett
        if sett and fort:
            break
        cur = _loc(conn, cur["id"], parent=True)
    ef_id = (sett["blob"].get("fort_id") if sett and sett["type"] == "Hamlet" else (home["blob"].get("estate_of") if home else None))
    return home, sett, fort, (_loc(conn, ef_id) if ef_id else None)

def _wp_node(conn, cid):
    wid = _call("db.workplace", "workplace_of", conn, cid)
    return _loc(conn, wid) if wid else None

def _workplace_of(home, estate_fort, wp_node=None):
    if wp_node and wp_node.get("name"):
        return wp_node["name"]
    if home:
        nm, sub = home["name"], str(home["blob"].get("charter_subcategory") or home["blob"].get("subcategory") or home["blob"].get("kind") or "").lower()
        if sub in _WP_SUBS or not any(h in nm.lower() for h in _RES_HINTS):
            return nm
    return f"the estate of {estate_fort['name']}" if (estate_fort and estate_fort["name"]) else ""


def _kin_summary(conn, cid):
    sp = _one(conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-(b:Character) WHERE coalesce(b.is_dead, false) = false RETURN b.name, b.gender ORDER BY b.id LIMIT 1", {"c": cid})
    kids = _rows(conn, "MATCH (a:Character {id: $c})-[:IS_PARENT_OF]->(b:Character) WHERE coalesce(b.is_dead, false) = false RETURN b.name ORDER BY b.id", {"c": cid})
    bits = ([f"{'wife' if str(sp[1] or '').lower().startswith('f') else 'husband'} {sp[0]}"] if sp and sp[0] else [])
    if kids:
        bits.append(f"child {kids[0][0]}" if len(kids) == 1 else f"{len(kids)} children")
    if not bits:
        par = _one(conn, "MATCH (b:Character)-[:IS_PARENT_OF]->(a:Character {id: $c}) WHERE coalesce(b.is_dead, false) = false RETURN b.name, b.gender ORDER BY b.id LIMIT 1", {"c": cid})
        if par and par[0]:
            bits.append(f"{'mother' if str(par[1] or '').lower().startswith('f') else 'father'} {par[0]}")
    return " and ".join(bits)


def _saving_concern(conn, cid):
    st = _call("db.finance_engine", "_load_state", conn)
    return _call("db.soul_spend", "concerns_of", st, cid) if isinstance(st, dict) else None


def _active_journey(conn, cid):
    r = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
    for j in (_try(lambda: json.loads(r[0]), []) if r and r[0] else ()):
        if isinstance(j, dict):
            p = j.get("party") or {}
            if cid in ({j.get("char_id")} | set(p.get("companions") or ()) | set(p.get("knights") or ()) | set(p.get("guards") or ())):
                return j
    return None


def _trim(text, cap):
    t = " ".join(str(text or "").replace('"', "").split()).strip()
    if len(t) <= cap:
        return t
    cut = t[:cap - 1].rsplit(" ", 1)[0].rstrip(",;:- ")
    return (cut + ".") if cut else t[:cap]

def _pilg_info(conn, cid, fin_st=None, site_loc="", site_name=""):
    vr = _one(conn, "MATCH (g:GameState) RETURN g.pilgrimage_vows")
    vow = ((_try(lambda: json.loads(vr[0]), {}) if vr and vr[0] else {}).get("vows") or {}).get(cid)
    if isinstance(vow, dict) and vow.get("status") == "active":
        return str(vow.get("site_name") or site_name or ""), str(vow.get("relic") or ""), str(vow.get("kind") or ""), True
    g = ((fin_st or {}).get("soul_goals") or {}).get(cid)
    is_pg = isinstance(g, list) and bool(g) and g[0] == "pilgrimage"
    why = {"pp": "penance", "pg": "grief", "ph": "healing", "pd": "devotion"}.get((str(g[3] or "") if is_pg and len(g) >= 4 else "").split(":", 1)[0], "")
    hs = _call("db.holy_sites", "sites_of", conn, default={}) or {}
    if site_loc and site_loc in hs: return str(site_name or hs[site_loc].get("name") or ""), str(hs[site_loc].get("relic") or ""), why, False
    if is_pg and hs and (fid := (_call("db.religion", "religion_of", conn, cid, default=("", "")) or ("", ""))[0]):
        s = _call("db.holy_sites", "nearest", {"holy_sites": hs}, _call("db.religion_catalog", "resolve_id", fid) or fid,
                  _call("db.location_chain", "county_of_location", conn, _home_id_of(conn, cid)) or "", prefer="great" if why == "penance" else None)
        if isinstance(s, dict): return str(s.get("name") or ""), str(s.get("relic") or ""), why, False
    return str(site_name or ""), "", why, False

def _scriptorium_job(conn, sids):
    sr = _one(conn, "MATCH (g:GameState) RETURN g.station_queues") if sids else None
    for qk, st in sorted(((_try(lambda: json.loads(sr[0]), {}) if sr and sr[0] else {}) or {}).items()):
        if isinstance(st, dict) and st.get("kind") == "scriptorium" and st.get("items") and str(qk).split("|", 1)[0] in sids:
            return str(qk).split("|", 1)[0], str((st["items"][0].get("meta") or {}).get("title") or "a manuscript")
    return None

def _home_id_of(conn, cid, raw_home=None):
    if raw_home:
        return raw_home
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    return r[0] if r else None

def roots_for_enrichment(conn, cid):
    """Real place and saving-goal roots for _ondemand_context / whole_soul."""
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.home_id", {"c": cid})
    home, sett, fort, efort = _place_chain(conn, _home_id_of(conn, cid, r[0] if r else None))
    sn = sett["name"] if sett else (fort["name"] if fort else "")
    if sett and sett["type"] == "Hamlet" and efort and efort["name"] and efort["name"] not in sn:
        sn = f"{sn} (estate of {efort['name']})"
    wp_node = _wp_node(conn, cid)
    gline = ((_saving_concern(conn, cid) or {}).get("goal") or {}).get("line") or ""
    return {k: v for k, v in (("home_name", home["name"] if home else ""), ("workplace_name", _workplace_of(home, efort, wp_node)),
                              ("settlement_name", sn), ("saving_goal", gline)) if v}

def render_thread(data):
    """Join doing, stake, and vitals into 1 compact block <= MAX_CHARS."""
    parts = [s.replace('"', "").strip() for s in (data.get("doing"), data.get("stake"), data.get("vitals")) if s and s.strip()] if isinstance(data, dict) else []
    if not parts:
        return ""
    joined = " ".join(parts)
    if len(joined) <= MAX_CHARS:
        return joined
    if len(parts) == 3 and len(parts[0]) + len(parts[2]) + 1 <= MAX_CHARS:
        rem = MAX_CHARS - len(parts[0]) - len(parts[2]) - 2
        return f"{parts[0]} {_trim(parts[1], rem)} {parts[2]}" if rem >= 32 else f"{parts[0]} {parts[2]}"
    return _trim(joined, MAX_CHARS)


def _doing_clause(conn, cid, now_i, d_ord, mod, hour, g_date, roles, role, home, sett,
                  home_fort, estate_fort, live_loc, live_node, live_sett, live_fort, fort_id, is_holy, wp_node=None, fin_st=None, gender=""):
    home_name, workplace = (home["name"] if home else ""), _workplace_of(home, estate_fort, wp_node)
    commuter = bool(home_name and workplace and workplace != home_name)
    sett_name = sett["name"] if sett else (home_fort["name"] if home_fort else "")
    ol = (_call("db.order_engine", "activity_line", conn, cid, now_i) or "").strip().rstrip(".")
    if ol:
        return "order", f"Right now you are on a set task: {ol}.", ol, False
    if cid in (_call("db.shire_session", "away_cids", conn, default=()) or ()):
        return "shire", "You are attending the shire court sitting.", "At the shire court", False
    st = _call("db.outings", "status_now", conn, cid, g_date, mod, fort_id=(home_fort["id"] if home_fort else fort_id)) if (home_fort or fort_id) else None
    if st:
        sk, info = st
        fn = (_loc(conn, info.get("fort")) or {}).get("name") or (home_fort["name"] if home_fort else "the keep")
        if sk != "away":
            return "outing", f"You are off duty on your half-day at {fn}.", "On half-day", False
        tn, dk = info.get("town_name") or "town", info.get("dest_kind") or "kin"
        if dk != "kin":
            return "outing", f"You are on your half-day off from {fn}, out at the {dk} in {tn}.", "On half-day", False
        kr = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": info["kin_ids"][0]}) if info.get("kin_ids") else None
        kn, hn = (f" {kr[0]}" if kr and kr[0] else ""), (f" at {info['house_name']}" if info.get("house_name") else "")
        return "outing", f"You are on your half-day off from {fn}, visiting your {info.get('kin_kind') or 'kin'}{kn}{hn} in {tn}.", "On half-day", False
    ke = _call("db.keep_errands", "reason_for", conn, cid, g_date, mod / 60.0)
    if isinstance(ke, dict) and ke.get("kind"):
        kk, kn, rn = ke.get("kind"), ke.get("keep_name") or ke.get("dest_name") or "the keep", ke.get("rel_name") or ""
        if kk == "kin_visit":
            who = f"your {ke.get('rel_label') or 'relative'}{f' {rn}' if rn else ''}"
            return "keep_errand", f"You are visiting {who} at {kn} on the holy day.", f"Visiting {rn or 'kin'} at {kn}", False
        if kk == "provisioning":
            return "keep_errand", f"You are fetching provisions at the market for {kn}.", f"Fetching provisions for {kn}", True
        if kk == "supply_delivery":
            return "keep_errand", f"You are bringing wares up to {kn}.", f"Delivering to {kn}", True
        if kk == "manor_tithe":
            return "keep_errand", f"You are bringing manor tallies and tithes up to {kn}.", f"Manor tallies for {kn}", True
    if "Visiting" in roles or "Merchant" in roles:
        est = _call("db.econ", "load", conn)
        ts = _call("db.merchant_stay", "travel_stay_of", est, cid) if "Visiting" in roles else None
        if ts:
            tk, tm = ts.get("kind") or "", ts.get("meta") or {}
            if tk == "pilgrimage_run":
                sn, rel, why, _ = _pilg_info(conn, cid, fin_st, tm.get("site_loc") or "", tm.get("site_name") or (_loc(conn, ts.get("dst_sid")) or {}).get("name") or "the shrine")
                return "pilgrimage", f"You are on pilgrimage at {sn}{f' ({rel})' if rel else ''}{f' for {why}' if why else ''}, lodging before turning home.", f"On pilgrimage at {sn}", False
            if tk == "kin_visit_run":
                kname, evk = tm.get("kin_name") or "kin", str(tm.get("event_kind") or "kin").replace("_", " ")
                orig = tm.get("origin_name") or (_loc(conn, ts.get("home_sid")) or {}).get("name") or ""
                why_v = f"for a {evk}" if evk in ("wedding", "birth", "funeral") else "to see kin"
                return "kin_visit", f"You came{f' from {orig}' if orig else ''} to visit {kname} {why_v}.", f"Visiting {kname}", False
        stay = _call("db.merchant_stay", "stay_of", est, cid)
        if stay:
            oid = ((stay.get("run") or {}).get("cargo") or {}).get("origin_county") or stay.get("home_sid")
            orig = (_loc(conn, oid) or {}).get("name") or "afar"
            dst = (_loc(conn, stay.get("dst_sid")) or {}).get("name") or (live_sett["name"] if live_sett else "town")
            inn = (_loc(conn, stay.get("inn_sid")) or {}).get("name")
            left = max(0, int(stay.get("depart_day") or d_ord) - d_ord)
            lv = "leaving today" if left == 0 else ("leaving tomorrow" if left == 1 else f"leaving in {left} days")
            m_open = 480 <= mod < 930
            abed = bool(_call("db.schedule_model", "_abed_min", cid, g_date, mod, g_date.isoformat(), hour, default=False))
            kin_ev = bool(1080 <= mod < 1290 and not abed and stay.get("kin_house") and stay.get("kin_name"))
            tail = (f"spending the evening with your {stay.get('kin_rel') or 'kin'} {stay['kin_name']} (off market hours)"
                    if kin_ev else ("minding your stall" if m_open else "off market hours"))
            return ("merchant", f"You came from {orig} selling {(stay.get('good') or 'wares').replace('_', ' ')} in {dst}"
                    f"{f', lodged at {inn}' if inn else ''} ({lv}); {tail}.",
                    f"Evening with {stay['kin_name']}" if kin_ev else ("At your stall" if m_open else "Off market hours"), m_open)
    fv = _call("db.town_fair", "visiting_now", cid, g_date, mod)
    if fv and fv.get("node"):
        ev = "market day" if "market" in str(fv.get("activity") or "").lower() else "the fair"
        return "fair", f"You came in{f' from {sett_name or home_name}' if (sett_name or home_name) else ''} to {fv['node'].get('name') or 'town'} for {ev}.", fv.get("activity") or "At the fair", False
    vst = (_call("db.visits", "_staying_index", conn, now_i, default={}) or {}).get(cid)
    if vst:
        hr = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": vst[0].get("host")})
        hn = hr[0] if hr and hr[0] else "your host"
        return "visit", f"You are staying as a guest of {hn}{f' from {sett_name}' if sett_name else ''} ({str(vst[0].get('purpose') or 'a visit').replace('_', ' ')}).", f"Guest of {hn}", False
    j = _active_journey(conn, cid)
    if j:
        to_n = (_loc(conn, j.get("to")) or {}).get("name") or "your destination"
        jk = str(j.get("kind") or "")
        if jk in ("pilgrimage_run", "pilgrimage_return"):
            tm = j.get("trip_meta") or {}
            sn, rel, why, _ = _pilg_info(conn, cid, fin_st, tm.get("site_loc") or "", tm.get("site_name") or to_n)
            d_p = (f"You are on pilgrimage to {sn}{f' ({rel})' if rel else ''}{f' for {why}' if why else ''}."
                   if jk == "pilgrimage_run" else f"You are returning from pilgrimage to {sn}{f' ({rel})' if rel else ''}.")
            return "journey", d_p, f"On pilgrimage to {sn}" if jk == "pilgrimage_run" else f"Returning from {sn}", False
        if jk == "knight_patrol":
            wps = [str(w) for w in (j.get("waypoint_names") or ()) if w]
            where = ", ".join(wps[:2]) or to_n
            return "journey", f"You are riding a knight patrol across {where}.", f"On patrol ({where})", True
        jlbl = {"kin_visit_run": "visiting kin", "kin_visit_return": "returning from a kin visit"}.get(jk, jk.replace("_", " ") or "a journey")
        return "journey", f"You are on the road to {to_n} ({jlbl}).", f"On the road to {to_n}", False
    if 7 <= hour < 17:
        cj = _call("db.construction_jobs", "active_job_for_worker", conn, cid)
        if isinstance(cj, dict) and cj.get("work_name"):
            wn, pl = cj["work_name"], cj.get("place_name") or ""
            fr = "; frost slows the mortar" if cj.get("frost_slow") else ""
            return "construction", f"You are working on the {wn} site{f' at {pl}' if pl else ''}{fr}.", f"Working on the {wn}", True
    if "Player" not in roles and 6 <= hour < 18:
        sj_hit = _scriptorium_job(conn, {x["id"] for x in (wp_node, home) if isinstance(x, dict) and x.get("id")})
        if sj_hit:
            mname = (wp_node["name"] if wp_node and wp_node["id"] == sj_hit[0] else (home["name"] if home else "the monastery"))
            return "work", f"You are at the scriptorium desk in {mname}, copying {sj_hit[1]}.", "Copying in the scriptorium", True
    if "Player" not in roles and ("Hermit" in roles or role.lower() == "hermit" or any("hermitage" in str((n or {}).get("name") or "").lower() or str((n or {}).get("blob", {}).get("charter_subcategory") or "").lower() == "hermitage" for n in (home, wp_node))):
        hname = (home["name"] if home else "") or (wp_node["name"] if wp_node else "") or "the hermitage"
        return (("work", f"You keep a solitary cell at {hname}, given to prayer and counsel.", "Keeping the hermitage", True)
                if 5 <= hour < 22 else ("off", f"It is the night hour at your cell in {hname}.", "Asleep", False))
    if (home_fort and ((live_fort and live_fort["id"] == home_fort["id"]) or (fort_id == home_fort["id"] and not live_loc))
            and (live_node is None or live_node.get("type") in ("Room", "Structure"))):
        def _castle():
            from db import idle_engine as ie, snapshot_facts as _sf_ct
            rk = _call("db.household_generator", "role_key_of", roles)
            mem = {"cid": cid, "role_key": rk, "gender": gender}
            act, _ = ie._duty_parts(mem, hour, g_date.isoformat())
            act = _sf_ct.gender_activity(act, gender) or act
            sroom = ie._schedule_room(conn, home_fort["id"], cid, mem, now_i)
            sn = (_loc(conn, sroom) or {}).get("name") if sroom else ""
            d = (f"It is the night hour at {home_fort['name']}." if act == "Asleep" else
                 f"You are {act.lower()} in {sn} at {home_fort['name']}." if (sroom and live_loc == sroom and sn) else
                 f"Your hour is {act.lower()} in {sn}, though you are in {live_node['name']} now." if (sn and live_node and live_node["name"]) else
                 f"Your hour at {home_fort['name']} is {act.lower()}.")
            return "castle", d, act, bool(rk and act != "Asleep" and "leisure" not in act.lower())
        res = _try(_castle)
        if res:
            return res
    def _sched():
        from db import schedule_model as _sm
        with _sm.clock_at(g_date, mod):
            return _sm.resolve_schedule(conn, cid, roles=roles)
    sched = _try(_sched, {}) or {}
    act, door_of = str(sched.get("activity") or "").strip(), sched.get("door_of")
    place, low = sett_name or (live_sett["name"] if live_sett else ""), act.lower()
    if isinstance(door_of, (tuple, list)) and len(door_of) == 2 and door_of[1]:
        dn = (_loc(conn, door_of[1]) or {}).get("name") or "town"
        hb = f" (home {home_name}{f', work {workplace}' if commuter else ''})" if home_name else ""
        return "errand", f"You are {low or 'out on an errand'} at {dn}{f' in {place}' if place else ''}{hb}.", act, True
    a_role = (f"{'an' if role[:1].lower() in 'aeiou' else 'a'} {role}" if role else "")
    if any(w in low for w in _WORK_ACTS):
        d = (f"You are {a_role or 'a cottager'} of {place}, working {'the estate fields' if estate_fort['name'] in place else 'the fields of ' + estate_fort['name']}."
             if (sett and sett["type"] == "Hamlet" and estate_fort and not (wp_node and wp_node.get("name"))) else
             f"You work as {a_role or 'a hand'} at {workplace}{f' in {place}' if (place and place != workplace) else ''}{f' (living at {home_name})' if commuter else ''}; {low}." if workplace else
             f"You live at {home_name or place}{f' as {a_role}' if a_role else ''}; {low}.")
        return "work", d, act, True
    hm = f"{home_name} in {place}" if (home_name and place and home_name != place) else (home_name or place or "here")
    if low == "asleep":
        wb = f" ({a_role or 'working'} at {workplace})" if commuter else ""
        return "off", f"It is the night hour at {hm}{wb}.", act, False
    why = ("keeping the holy day" if is_holy else
           f"taking ease at {live_node['name']}" if (live_node and any(k in live_node["name"].lower() for k in ("tavern", "inn", "alehouse"))) else
           low if (low and low not in ("about the streets", "about the lane")) else
           "out after the day's work" if hour >= 17 else "out about the place")
    wb = (f", {a_role} at {workplace}" if (commuter and a_role) else
          f", working at {workplace}" if commuter else f", {a_role}" if a_role else "")
    return "off", f"You live at {hm}{wb}; {why}.", act, False


def build_thread(conn, cid, now_min, *, live_loc=None, g_date=None, fort_id=None, roles=None,
                 health=None, stress=None, piety=None, energy=None, resting_point=None, aim=None, state_note=None):
    """Build unified present-thread dict and rendered text (read-only, <=320 chars)."""
    now_i, (d_ord, mod) = int(now_min or 0), divmod(int(now_min or 0), 1440)
    g_date = g_date or _call("db.drama_engine", "date_of_abs", now_i) or datetime.date.fromordinal(max(1, d_ord))
    hour = mod // 60
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, c.health, c.stress, c.piety, c.home_id, coalesce(c.gender, '')", {"c": cid})
    roles = list(roles if roles is not None else (crow[0] if crow and crow[0] else ()))
    health = int(health if health is not None else (crow[1] if crow and crow[1] is not None else 70))
    stress = int(stress if stress is not None else (crow[2] if crow and crow[2] is not None else 0))
    piety = int(piety if piety is not None else (crow[3] if crow and crow[3] is not None else 50))
    gender = str(crow[5] or "") if (crow and len(crow) > 5) else ""
    if energy is None:
        energy = (_call("db.needs", "read", conn, cid, now_i) or {}).get("energy")
    home, sett, home_fort, estate_fort = _place_chain(conn, _home_id_of(conn, cid, crow[4] if crow else None))
    wp_node = _wp_node(conn, cid)
    live_node = _loc(conn, live_loc) if live_loc else None
    _, live_sett, live_fort, _ = _place_chain(conn, live_loc) if live_loc else (None, None, None, None)
    role = next((str(r).strip() for r in roles if str(r or "").strip() and str(r).strip() not in _GENERIC_ROLES), "")
    fr = _one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(f:ReligionNode) RETURN f.id ORDER BY f.id LIMIT 1", {"c": cid})
    is_holy = bool(fr and _call("db.holy_day", "day_of", fr[0], g_date))
    fin_st = _call("db.finance_engine", "_load_state", conn)
    fin_st = fin_st if isinstance(fin_st, dict) else {}
    kind, doing, duty_label, on_work = _doing_clause(
        conn, cid, now_i, d_ord, mod, hour, g_date, roles, role, home, sett,
        home_fort, estate_fort, live_loc, live_node, live_sett, live_fort, fort_id, is_holy, wp_node=wp_node, fin_st=fin_st, gender=gender)
    conc, kin = (_call("db.soul_spend", "concerns_of", fin_st, cid) or {}), _kin_summary(conn, cid)
    g_obj, unmet = conc.get("goal") or {}, conc.get("unmet") or []
    p_sn, p_rel, p_why, p_vow = _pilg_info(conn, cid, fin_st)
    g_line, sbits = g_obj.get("line") or "", ([f"Household with {kin}"] if kin else [])
    if p_vow and p_sn: g_line = f"Vowed to a {p_why or 'devotional'} pilgrimage to {p_sn}{f' ({p_rel})' if p_rel else ''}"
    elif g_obj.get("kind") == "pilgrimage" and p_sn: g_line = f"Saving for pilgrimage to {p_sn}{f' ({p_rel})' if p_rel else ''}{f' for {p_why}' if p_why else ''} ({g_obj.get('pct', 0)}% put by)"
    if g_line:
        sbits.append(g_line[0].lower() + g_line[1:] if sbits else g_line)
    elif unmet:
        sbits.append(f"short of {unmet[0].lower()} lately" if sbits else f"Short of {unmet[0].lower()} lately")
    elif state_note or aim:
        _sn_txt = (state_note.get("text") if isinstance(state_note, dict) else state_note) or ""
        if _sn_txt and any(h in str(_sn_txt).lower() for h in _STALE_STATE_HINTS):
            _sn_txt = ""
        raw_n = _sn_txt or (aim.get("text") if isinstance(aim, dict) else aim) or ""
        t_n = _trim(raw_n, 90).rstrip(".")
        if t_n:
            sbits.append((t_n[0].lower() + t_n[1:]) if sbits else t_n)
    else:
        recs = [g for g in (_call("db.goals", "live_goals", conn, cid, now_i, default=[]) or ()) if g.get("state") == "open"]
        if recs and recs[-1].get("why"):
            t_w = _trim(recs[-1]["why"], 85).rstrip(".")
            sbits.append((t_w[0].lower() + t_w[1:]) if (sbits and t_w) else t_w)
        elif _call("db.seekers", "is_active_seeker", conn, cid, default=False): sbits.append("seeking service" if sbits else "Seeking service")
        elif wp_node and (wk := _call("db.keeper_franchises", "kind_of_structure", wp_node["blob"], wp_node["name"], default="") or ""):
            if _call("db.keeper_franchises", "tier_of", wk, default=2) == 1: sbits.append(f"holding the {wk.lower()} franchise" if sbits else f"Holding the {wk.lower()} franchise")
            elif wc := _try(lambda: __import__("db.trade_catalog", fromlist=["TRADE_WEALTH_CLASS"]).TRADE_WEALTH_CLASS.get(wk, ""), ""): sbits.append(f"earning a {wc} living" if sbits else f"Earning a {wc} living")
        elif not home_fort and "Player" not in roles and set(roles) <= {"Resident", "Servant", "Labourer", "Peasant", "Farmer", "Hand", "Apprentice"}: sbits.append("seeking work" if sbits else "Seeking work")
    stake = ("; ".join(sbits) + ".") if sbits else ""
    vbits = ([("health frail" if health < 30 else "health poorly" if health < 50 else "health worn")] if health < 60 else [])
    vbits += (["body spent" if energy < 25 else "weary"] if (energy is not None and energy < 40) else [])
    vbits += (["near breaking" if stress >= 85 else ("fraying" if stress >= 65 else "strained")] if stress >= 45 else [])
    vbits += (["vowed to pilgrimage"] if (p_vow or g_obj.get("kind") == "pilgrimage") else ["devout"] if piety >= 75 else
              ["lax in faith"] if piety <= 25 else ["holy day"] if is_holy else [])
    rhythm = ("day of rest" if (is_holy and not on_work) else "mid-shift" if (on_work and hour < 16) else
              "late work hour" if on_work else "late hour" if (hour >= 21 or hour < 5) else
              "work done for the day" if hour >= 17 else "free hour")
    vitals = f"State now: {', '.join(vbits) if vbits else 'sound and steady'}; {rhythm}."
    data = {"cid": cid, "kind": kind, "doing": doing, "stake": stake, "vitals": vitals,
            "duty_label": duty_label, "has_goal": bool(g_line), "on_work": on_work,
            "home_name": home["name"] if home else "", "workplace_name": _workplace_of(home, estate_fort, wp_node),
            "settlement_name": sett["name"] if sett else (home_fort["name"] if home_fort else ""), "saving_goal": g_line}
    data["text"] = render_thread(data)
    return data
