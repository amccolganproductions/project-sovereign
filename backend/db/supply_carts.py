"""Map-visible interceptable siege supply carts (Epic F1-B, db/supply_carts.py).

Besiegers short on local forage draw real grain + ale from their nearest stocked
friendly county onto `GameState.journeys` (`kind="war_supply_cart"`). Enemy hosts
or high road banditry can intercept the train; safe arrival feeds `camp_food_pd`.
"""
import json
import math

from db import econ, econ_catalog as ec, econ_war as ew, finance_roads as fr, merchant_travel as mt, war_engine as we

KIND, COOLDOWN_DAYS, MIN_GRAIN_SACKS, ALE_CASKS_TARGET = "war_supply_cart", 7, 4.0, 2.0
DAYS_PER_HOP, HOST_INTERCEPT_P, BANDIT_INTERCEPT_MIN, MORALE_HIT_INTERCEPT = 1.5, 0.70, fr.LAWLESS_AT, 10.0


def _friendly_counties(war, geo, liege_map):
    atk_tops, out = set(we.side_tops(war, "attacker")), []
    for cid, ctid in sorted((geo.get("county_title") or {}).items()):
        cur, seen = ctid, set()
        while cur and cur not in seen and len(seen) < 8:
            if cur in atk_tops:
                out.append(cid); break
            seen.add(cur); cur = liege_map.get(cur)
    return out


def _build_route(conn, econ_st, origin_cid, dest_cid, dest_fort, day_ord):
    w = mt.hop_table(conn)
    src_sid = (w.get("market") or {}).get(origin_cid) or we._fort_in_county(conn, origin_cid) or origin_cid
    dst_loc = dest_fort or (w.get("market") or {}).get(dest_cid) or dest_cid
    hops = int((w.get("hops") or {}).get(origin_cid, {}).get(dest_cid) or 2)
    path, route_c, mins = [], [], max(480, int(round(max(1, hops) * DAYS_PER_HOP * 480)))
    try:
        eng = mt._engine_for(conn)
        itin = mt._carriage_itinerary(eng, src_sid, dst_loc) if eng is not None else None
        if itin:
            path, mins = list(itin.get("path") or []), max(480, int(itin.get("riding_minutes") or mins))
            leg_c = mt._leg_counties(eng, itin.get("legs") or [], dest_cid)
            n_days = max(1, int(math.ceil(mins / 480.0)))
            for i, cids in enumerate(leg_c):
                d = int(day_ord) + int(i * n_days / max(1, len(leg_c)))
                for c in cids:
                    if c and (not route_c or route_c[-1][1] != c):
                        route_c.append([d, c])
    except Exception:
        pass
    if not path:
        cs = econ_st.get("counties") or {}
        sxy = ((cs.get(origin_cid) or {}).get("xy")) or [0.0, 0.0]
        dxy = ((cs.get(dest_cid) or {}).get("xy")) or [0.0, 0.0]
        path = [[float(sxy[0]), float(sxy[1])], [float(dxy[0]), float(dxy[1])]]
    days = max(1, int(math.ceil(mins / 480.0)))
    if not route_c:
        route_c = [[int(day_ord), origin_cid], [int(day_ord) + days, dest_cid]]
    elif route_c[-1][1] != dest_cid:
        route_c.append([int(day_ord) + days, dest_cid])
    return src_sid, dst_loc, path, route_c, mins, int(day_ord) + days


def _push_tiding(conn, war, text, day_ord, events):
    if isinstance(events, list):
        events.append(text)
    try:
        if we.player_war_side(conn, war):
            from db import finance_engine as fe, finance_sweep as fsw
            fst = fe._load_state(conn); fsw.push_tiding(fst, text); fe._save_state(conn, fst)
            we._mint_event(conn, war, "war_supply_cart", day_ord, text)
    except Exception:
        pass


def _give_goods(econ_st, cid, grain, ale):
    if cid and grain > 0: econ.give(econ_st, cid, "grain_sack", grain)
    if cid and ale > 0: econ.give(econ_st, cid, "ale_cask", ale)


def dispatch_supply_cart(conn, econ_st, war, ha, sg, day_ord):
    """Dispatch real grain+ale from nearest stocked friendly county when a besieger is short."""
    if not isinstance(econ_st, dict) or not econ_st.get("seeded_day"):
        return None
    if not ha or ha.get("state") != "besieging" or not sg or not sg.get("invest_day") or sg.get("fallen_day"):
        return None
    day_ord, carts = int(day_ord), (econ_st.get("supply_carts") or {})
    if day_ord - int(sg.get("last_supply_cart_day") or 0) < COOLDOWN_DAYS or any(
            isinstance(c, dict) and c.get("war_id") == war["id"] for c in carts.values()):
        return None
    from db import econ_war as ew
    geo = ew._ensure_geo(conn, extra_locs=[ha.get("loc_id"), ha.get("target_loc"), sg.get("target_loc")])
    liege_map, _ = ew._political_maps(conn)
    dest_fort = str(sg.get("target_loc") or ha.get("target_loc") or we._county_fort(conn, war["goal_title"]) or "")
    dest_cid = geo["loc_to_county"].get(dest_fort) or geo["title_county"].get(sg.get("target_title") or war["goal_title"]) or ""
    if not dest_cid or not ew._is_enemy_county(dest_cid, ha, war, geo, liege_map):
        return None
    banners = max(1, int(ha.get("banners") or 0))
    need_wk, counties = banners * 7, (econ_st.get("counties") or {})
    if econ.food_pd(((counties.get(dest_cid) or {}).get("stock") or {})) >= need_wk or int(sg.get("camp_food_pd") or 0) >= banners * 3:
        return None
    w, cands = mt.hop_table(conn), []
    for cid in _friendly_counties(war, geo, liege_map):
        if cid == dest_cid or ew.is_cut(econ_st, cid):
            continue
        stk_g = float(((counties.get(cid) or {}).get("stock") or {}).get("grain_sack", 0.0) or 0.0)
        fid = we._fort_in_county(conn, cid) or ""
        barn_g = float(((econ_st.get("barns") or {}).get(fid) or {}).get("grain_sack", 0.0) or 0.0) if fid else 0.0
        if stk_g >= MIN_GRAIN_SACKS or barn_g >= MIN_GRAIN_SACKS:
            cands.append((int((w.get("hops") or {}).get(cid, {}).get(dest_cid) or 99), 0 if stk_g >= MIN_GRAIN_SACKS else 1, cid, fid))
    if not cands:
        return None
    _hops, use_barn, orig_cid, orig_fid = sorted(cands)[0]
    want_sacks = round(min(40.0, max(8.0, float(need_wk) / 25.0)), 2)
    if use_barn == 0:
        took_g, took_a = econ.take(econ_st, orig_cid, "grain_sack", want_sacks), econ.take(econ_st, orig_cid, "ale_cask", ALE_CASKS_TARGET)
    else:
        took_g, took_a = econ.barn_take(econ_st, orig_fid, "grain_sack", want_sacks), econ.barn_take(econ_st, orig_fid, "ale_cask", ALE_CASKS_TARGET)
        we._sync_larder(conn, econ_st, orig_fid)
    if took_g <= 0.0:
        return None
    food_pd = int(round(took_g * ec.good_food_pd("grain_sack") + took_a * ec.good_food_pd("ale_cask")))
    src_loc, dst_loc, path, route_c, mins, eta_day = _build_route(conn, econ_st, orig_cid, dest_cid, dest_fort, day_ord)
    cart_id = f"war_supply_cart_{war['id']}_{day_ord}"
    atk_name = we._strip(we._det(war.get("detail")).get("atk_name") or war["attacker_title"])
    rec = {"id": cart_id, "war_id": war["id"], "host_id": ha["id"], "attacker_title": war["attacker_title"],
           "defender_title": war["defender_title"], "origin_county": orig_cid, "dest_county": dest_cid,
           "dest_fort": dest_fort, "grain_sacks": took_g, "ale_casks": took_a, "food_pd": food_pd,
           "depart_day": day_ord, "eta_day": eta_day, "last_day": day_ord, "route_counties": route_c, "minutes_total": mins}
    econ_st.setdefault("supply_carts", {})[cart_id] = rec
    journeys = [j for j in we._journeys_blob(conn) if j.get("id") != cart_id and j.get("char_id") != cart_id]
    journeys.append({"id": cart_id, "trip_id": cart_id, "char_id": cart_id, "kind": KIND,
                     "char_name": f"Supply cart for {atk_name}", "from": src_loc, "to": dst_loc,
                     "path": path, "minutes_done": 0, "minutes_total": mins, "public": False, "is_player": False,
                     "cargo": {"war_id": war["id"], "good": "grain_sack", "units": took_g, "ale_casks": took_a,
                               "food_pd": food_pd, "origin_county": orig_cid, "dest_county": dest_cid, "owner_title": war["attacker_title"]}})
    we._save_journeys_blob(conn, journeys)
    sg["last_supply_cart_day"] = day_ord
    return rec


def _county_on(route_c, day_ord):
    cur = route_c[0][1] if route_c else ""
    for d, cid in route_c:
        if int(d) > int(day_ord): break
        cur = cid
    return cur


def daily_step(conn, econ_st, day_ord, events=None):
    """Advance supply carts, check enemy-host and banditry interceptions, deliver on arrival."""
    out = {"moved": 0, "arrived": [], "intercepted": [], "aborted": []}
    carts = econ_st.get("supply_carts") if isinstance(econ_st, dict) else None
    if not isinstance(carts, dict) or not carts:
        return out
    day_ord = int(day_ord)
    from db import econ_war as ew
    geo, journeys, j_dirty, blobs = ew._ensure_geo(conn), we._journeys_blob(conn), False, {}
    j_by_id = {j.get("char_id"): j for j in journeys if j.get("kind") == KIND}
    def _finish(cid_drop, war_row=None, det_row=None, sg_row=None):
        nonlocal journeys, j_dirty
        if war_row is not None and det_row is not None and sg_row is not None:
            det_row["siege"] = sg_row
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war_row["id"], "d": json.dumps(det_row)})
        carts.pop(cid_drop, None)
        if cid_drop in j_by_id:
            journeys, j_dirty = [j for j in journeys if j.get("char_id") != cid_drop], True
    for cart_id in sorted(list(carts.keys())):
        c = carts.get(cart_id)
        if not isinstance(c, dict) or int(c.get("last_day") or 0) >= day_ord:
            continue
        war = we._war_now(conn, c.get("war_id") or "")
        det = we._det(war.get("detail")) if war else {}
        sg = det.get("siege") or {}
        if not war or war.get("status") != "raging" or not sg.get("invest_day") or sg.get("fallen_day"):
            _give_goods(econ_st, c.get("origin_county"), float(c.get("grain_sacks") or 0.0), float(c.get("ale_casks") or 0.0))
            _finish(cart_id); out["aborted"].append(cart_id); continue
        hd = (we._hosts_of(conn, war["id"]) or {}).get("defender")
        hd_live, hit = bool(hd and hd.get("state") != "disbanded" and int(hd.get("banners") or 0) > 0), ""
        for d in range(int(c.get("last_day") or c.get("depart_day") or day_ord) + 1, min(day_ord, int(c.get("eta_day") or day_ord)) + 1):
            cur_cid = _county_on(c.get("route_counties") or [], d)
            if not cur_cid: continue
            def_cid = ew._host_county(hd, war, d, geo) if hd_live else ""
            if def_cid and cur_cid == def_cid and we.h01(f"sc_host|{cart_id}|{d}|{cur_cid}") < HOST_INTERCEPT_P:
                hit = f"host|{cur_cid}"; break
            if cur_cid not in blobs: blobs[cur_cid] = mt._county_blob(conn, cur_cid)
            b = fr.banditry_of(blobs[cur_cid])
            if b >= BANDIT_INTERCEPT_MIN and we.h01(f"sc_ban|{cart_id}|{d}|{cur_cid}") < min(0.45, (b - 30.0) / 140.0):
                hit = f"bandit|{cur_cid}"; break
        if hit:
            why_k, icid = hit.split("|", 1)
            cname = we._strip(geo["county_name"].get(icid) or icid)
            if why_k == "host":
                _give_goods(econ_st, icid, float(c.get("grain_sacks") or 0.0), float(c.get("ale_casks") or 0.0))
                line = f"A siege supply train bound for the camp was taken by enemy riders in {cname}."
            else:
                try:
                    from db import finance_engine as fe
                    fst = fe._load_state(conn); fr.note_robbery(fst, icid, day_ord); fe._save_state(conn, fst)
                except Exception:
                    pass
                line = f"Outlaws in {cname} fell upon a siege supply train and carried off its grain."
            sg["atk_morale"] = round(max(0.0, float(sg.get("atk_morale", 75.0)) - MORALE_HIT_INTERCEPT), 2)
            _finish(cart_id, war, det, sg); _push_tiding(conn, war, line, day_ord, events); out["intercepted"].append(cart_id)
        elif day_ord >= int(c.get("eta_day") or day_ord):
            sg["camp_food_pd"] = int(sg.get("camp_food_pd") or 0) + int(c.get("food_pd") or 0)
            _finish(cart_id, war, det, sg); out["arrived"].append(cart_id)
        else:
            c["last_day"] = day_ord; out["moved"] += 1
            if cart_id in j_by_id:
                span = max(1, int(c.get("eta_day") or day_ord) - int(c.get("depart_day") or day_ord))
                frac = max(0.0, min(0.95, (day_ord - int(c.get("depart_day") or day_ord)) / float(span)))
                j_by_id[cart_id]["minutes_done"] = int(round(frac * int(j_by_id[cart_id].get("minutes_total") or 480)))
                j_dirty = True
    if j_dirty:
        we._save_journeys_blob(conn, journeys)
    return out


def active_enemy_carts(conn, war_id, econ_st=None):
    """Sorted list of active war_supply_cart dicts in flight for `war_id`."""
    if not war_id: return []
    est = econ_st if isinstance(econ_st, dict) else econ.load(conn)
    carts = (est.get("supply_carts") or {}) if isinstance(est, dict) else {}
    return [carts[k] for k in sorted(carts) if isinstance(carts[k], dict) and carts[k].get("war_id") == war_id]


def raid_enemy_carts(conn, war_id, defender_cid, *, day_ord=None):
    """Covert small-party ambush on an enemy siege supply cart (no field host; 7d cooldown/war)."""
    war = we._war_now(conn, str(war_id or ""))
    det = we._det(war.get("detail")) if war else {}; sg = det.get("siege") or {}
    if not war or war.get("status") != "raging" or not sg.get("invest_day") or sg.get("fallen_day"):
        return {"ok": False, "reason": "No active siege stands for a supply raid."}
    if day_ord is None:
        r_d = we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
        day = int(r_d[0].toordinal()) if (r_d and r_d[0]) else int(sg["invest_day"])
    else: day = int(day_ord)
    if day - int(sg.get("last_cart_raid_day") or 0) < COOLDOWN_DAYS:
        return {"ok": False, "reason": "Your raiders need a week before riding out again."}
    from db import captain, dungeon, officer_missions as om
    if not defender_cid or not om._alive(conn, defender_cid) or dungeon.edge_of(conn, defender_cid):
        return {"ok": False, "reason": "No free commander stands to lead the raid."}
    fort = str(sg.get("target_loc") or we._county_fort(conn, sg.get("target_title") or war["goal_title"]) or "")
    ldr = [c for c in (defender_cid, om.seat_holder(conn, defender_cid, "marshal"), captain.captain_of(conn, fort) if fort else None,
                       om.seat_holder(conn, defender_cid, "spymaster")) if c and om._alive(conn, c) and not dungeon.edge_of(conn, c)]
    best = max((int(om._skill(conn, c, "intrigue")) + int(om._skill(conn, c, "martial")) for c in ldr), default=12)
    ha = (we._hosts_of(conn, war["id"]) or {}).get("attacker") or {}
    esc = str(ha.get("commander_cid") or dungeon.ruler_of_title(conn, war["attacker_title"]) or "")
    p = max(0.15, min(0.85, 0.35 + (best - (int(om._skill(conn, esc, "martial")) if esc else 10) * 1.4) * 0.018))
    with econ.mutate(conn) as est:
        live = active_enemy_carts(conn, war["id"], econ_st=est)
        if not live: return {"ok": False, "reason": "No enemy supply train is on the road."}
        cid = str(live[0]["id"]); hit = we.h01(f"sc_raid|{war['id']}|{cid}|{day}") < p
        sg["last_cart_raid_day"] = day
        if hit:
            (est.get("supply_carts") or {}).pop(cid, None)
            we._save_journeys_blob(conn, [j for j in we._journeys_blob(conn) if j.get("char_id") != cid and j.get("id") != cid])
            sg["atk_morale"] = round(max(0.0, float(sg.get("atk_morale", 75.0)) - MORALE_HIT_INTERCEPT), 2)
        det["siege"] = sg; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
    if hit: _push_tiding(conn, war, "A raiding party ambushed and burned an enemy siege supply train on the road.", day, None)
    return {"ok": True, "hit": bool(hit), "cart_id": cid, "atk_morale": float(sg.get("atk_morale", 75.0)),
            "message": "Your riders ambushed the enemy supply train and burned its carts." if hit else "The escort drove off your raiders before they could fire the carts."}
