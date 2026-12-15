"""mount_travel_probe.py — Epic 2.5 Wave 1b (Slice A2) offline probe (0 skips).

Covers:
  M1  Starter-horse lazy seed + latch, unmounted block reason, lame block reason, foot still allowed
  M2  Breed speed multiplier (courser < palfrey < rouncy) in RouteEngine & plan_preview + away mount hire
  M3  Inline same-town collect_stabled=True (purse-short refusal, atomic collect, horse persisted & on travel_status)
  M4  Named lame_horse event (narration names horse, press+worse stamps 3-day lameness, rest leaves healthy)
  M5  passage.embark(): own-county free_home_return + reclaim_home_horses vs foreign-port 14-day capped livery
  M6  town_arrival.mounted_here() False after stabling + world_api arrival.mount & arrival.party_mounts (4-cap, in-town)
  M7  war_field.py destrier charge/survival edge, 1-sentence warhorse battle narration, lame destrier excluded
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from fastapi import HTTPException  # noqa: E402
from db import probe_fixtures as pf, probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def _q(conn, q, p=None):
    return ph.rows(conn, q, p)


def _one(conn, q, p=None):
    r = _q(conn, q, p)
    return r[0] if r else None


def _status_of(fn, *a, **kw):
    try:
        return 200, fn(*a, **kw)
    except HTTPException as e:
        return e.status_code, e.detail


def _place(conn, locations, cid, node):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"id": cid, "l": node})
    locations[cid] = node


def _set_clock(conn, day_ord, minute=720):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(day_ord)), "t": int(minute)})


def _set_gold(conn, cid, amount):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g", {"id": cid, "g": int(amount)})


def _gold(conn, cid):
    from db import purse
    return purse.balance(conn, (purse.CHAR, cid))


def _clear_all_horses(conn, pid):
    from db import stables as st
    for h in st.horses_of(conn, pid) + st.livery_of(conn, pid):
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": h["item_id"]})


def _mint_horse(conn, pid, item_id, *, breed="rouncy", given_name="", primary=False):
    from db import stables as st
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": item_id})
    blob = st.stamp_horse_blob({"good_key": "riding_horse"}, item_id,
                               breed=breed, given_name=given_name, primary=primary)
    name = given_name or f"A {breed}"
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": item_id, "n": name, "v": int(st.BREEDS[breed]["price"]), "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"p": pid, "i": item_id})
    return item_id


def _mint_loc(conn, lid, name, ltype, parent_id, blob=None, x=0.0, y=0.0):
    if _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": lid}):
        return lid
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y),
        "blob": json.dumps(blob or {}), "polygon": "[]", "footprint": "",
        "visual_buildings": "", "visual_roads": "",
    })
    if parent_id:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)",
                     {"p": parent_id, "c": lid})
    return lid


def _mint_npc(conn, locations, cid, name, today_ord, loc, *, roles=None, placeholder=False, gold=100):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": "Male",
        "dob": datetime.date.fromordinal(max(1, int(today_ord) - 28 * 365)),
        "is_noble": "Household Knight" in (roles or ()), "is_placeholder": bool(placeholder),
        "roles": list(roles or ["Resident"]), "home_id": str(loc or ""),
        "health": 100, "stress": 10, "gold": int(gold), "martial": 10,
        "visible_traits": [], "hidden_traits": [], "physical_traits": [], "values": [],
        "sexuality": "Heterosexual", "soul": "", "outfit": "", "physique": "",
    })
    if loc:
        _place(conn, locations, cid, loc)
    return cid


def _ensure_stables_in(conn, locations, town_id, tag, today_ord):
    from db import stables as st
    sid, kind = st._find_town_stabling(conn, town_id, allow_inn=False)
    if sid:
        keeper = st._keeper_in(conn, sid, "Stablemaster")
        rm = _one(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"s": sid})
        rid = rm[0] if rm else _mint_loc(conn, f"-mt_stb_rm_{tag}", "Stables Yard", "Room", sid, {"room_role": "stables"})
        if not keeper:
            keeper = _mint_npc(conn, locations, f"mt_keeper_{tag}", f"Giles Ostler {tag}",
                               today_ord, rid, roles=["Stablemaster"], gold=200)
        return sid, rid, keeper
    sid = _mint_loc(conn, f"-mt_stb_{tag}", "Town Stables", "Structure", town_id,
                    {"charter_category": "Services", "charter_subcategory": "Stables", "parent_settlement_id": town_id})
    rid = _mint_loc(conn, f"-mt_stb_rm_{tag}", "Stables Yard", "Room", sid, {"room_role": "stables"})
    keeper = _mint_npc(conn, locations, f"mt_keeper_{tag}", f"Giles Ostler {tag}",
                       today_ord, rid, roles=["Stablemaster"], gold=200)
    return sid, rid, keeper


def _pick_far_town(engine, conn, origin_id):
    best = None
    for (nid,) in _q(conn, "MATCH (n:LocationNode) WHERE n.type IN ['Settlement', 'Village'] "
                           "AND n.id <> $o RETURN n.id ORDER BY n.id", {"o": origin_id}):
        r = engine.get_route_between(origin_id, nid, mode="mounted")
        if r.get("success") and float(r.get("total_time_minutes") or 0) >= 240:
            if best is None or r["total_time_minutes"] < best[0]:
                best = (r["total_time_minutes"], nid)
    return best[1] if best else None


def run(conn):
    import move_engine
    import player_api
    import tick_engine
    import travel_api as ta
    import world_api
    from db import (finance_engine as fe, passage, sea_lanes as sl, sites,
                    stables as st, town_arrival, travel_events, war_engine as we, war_field as wf)
    from db.travel_routing import RouteEngine

    locations = ph.wire(conn)
    engine = RouteEngine(conn)
    player_api.configure(conn, engine, get_room=locations.get, set_room=locations.__setitem__)
    ta.configure(conn, engine, set_room=locations.__setitem__)
    world_api.configure(conn)
    world_api.prestaff = lambda *a, **kw: None
    move_engine._locations = locations
    move_engine._conn = conn

    pid = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
                     "RETURN c.id ORDER BY c.id LIMIT 1")[0]
    d0 = _one(conn, "MATCH (g:GameState) RETURN g.current_date")[0].toordinal()
    # Advance off Jan 1 (New Year's Day holy shut) to an ordinary weekday
    d0 += 2
    _set_clock(conn, d0, 720)
    _set_gold(conn, pid, 5000)
    tick_engine._save_journeys([])
    ta._save_pending(None)
    conn.execute("MATCH (g:GameState) SET g.last_trip = ''")

    # Find player's home fort / county and two towns far enough for a multi-hour ride.
    held = sites.counties_held(conn, pid)
    check("substrate: player holds at least one county", bool(held), str(held))
    home_county = held[0]
    home_fort = (_one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                            "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1",
                      {"c": home_county}) or [None])[0]
    home_town = (_one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                            "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1",
                      {"c": home_county}) or [None])[0]
    if not home_town:
        home_town = _one(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1")[0]
    far_town = _pick_far_town(engine, conn, home_town)
    check("substrate: found home_town and non-trivial far_town", bool(home_town and far_town), f"{home_town}->{far_town}")

    # =========================================================================
    # M1: Starter-horse lazy seed, latch, unmounted & lame mount gating
    # =========================================================================
    _place(conn, locations, pid, home_fort or home_town)
    _clear_all_horses(conn, pid)
    fst = fe._load_state(conn)
    (fst.get("starter_horse_granted") or {}).pop(pid, None)
    fe._save_state(conn, fst)

    opt1 = ta.plan_options()
    check("M1a plan_options lazily seeds starter horse for unlatched landed player and exposes mounts/horse",
          len(opt1.get("mounts") or []) == 1 and bool(opt1.get("horse_id"))
          and opt1.get("mount_blocked_reason") == "",
          str({k: opt1.get(k) for k in ("mounts", "horse_id", "mount_blocked_reason")}))

    starter_id = opt1["horse_id"]
    prev_ok = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse"))
    check("M1b mounted preview succeeds with starter horse",
          prev_ok["ok"] and prev_ok["horse_id"] == starter_id and prev_ok["mount_blocked_reason"] == "",
          str({k: prev_ok.get(k) for k in ("ok", "errors", "horse_id", "mount_blocked_reason")}))

    # Lame starter horse -> blocked with date reason; foot still allowed
    st.mark_horse_lame(conn, starter_id, d0 + 3)
    opt_lame = ta.plan_options()
    prev_lame = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse"))
    c_lame, _d_lame = _status_of(ta.plan_confirm, ta.PlanBody(target_id=far_town, mode="horse"))
    prev_foot = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="foot"))
    check("M1c lame sole mount blocks mode='horse' with lame reason while mode='foot' still works",
          opt_lame["mounts"] == [] and "lame" in opt_lame["mount_blocked_reason"].lower()
          and not prev_lame["ok"] and "lame" in prev_lame["mount_blocked_reason"].lower()
          and c_lame == 422 and prev_foot["ok"],
          f"opt={opt_lame['mount_blocked_reason']} c={c_lame} foot={prev_foot['ok']}")

    # Remove horse after latch -> no free respawn, unmounted block reason
    _clear_all_horses(conn, pid)
    opt_none = ta.plan_options()
    prev_none = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse"))
    c_none, _d_none = _status_of(ta.plan_confirm, ta.PlanBody(target_id=far_town, mode="horse"))
    check("M1d latched player with 0 horses gets no free respawn and mode='horse' is blocked",
          opt_none["mounts"] == [] and "no horse" in opt_none["mount_blocked_reason"].lower()
          and not prev_none["ok"] and c_none == 422,
          f"opt={opt_none['mount_blocked_reason']} prev={prev_none.get('errors')} c={c_none}")

    # =========================================================================
    # M2: Breed speed multiplier (rouncy vs palfrey vs courser) + away hire fee
    # =========================================================================
    h_rouncy = _mint_horse(conn, pid, "item_mt_rouncy", breed="rouncy", given_name="Hob", primary=True)
    h_palfrey = _mint_horse(conn, pid, "item_mt_palfrey", breed="palfrey", given_name="Silver")
    h_courser = _mint_horse(conn, pid, "item_mt_courser", breed="courser", given_name="Swiftwind")

    r_base = engine.get_route_between(home_town, far_town, mode="mounted", mount_speed_mult=1.0)
    r_pal = engine.get_route_between(home_town, far_town, mode="mounted", mount_speed_mult=1.10)
    r_crs = engine.get_route_between(home_town, far_town, mode="mounted", mount_speed_mult=1.18)
    check("M2a RouteEngine applies mount_speed_mult to SPEED_MOUNTED (courser < palfrey < rouncy)",
          r_crs["total_time_minutes"] < r_pal["total_time_minutes"] < r_base["total_time_minutes"],
          f"crs={r_crs['total_time_minutes']:.1f} pal={r_pal['total_time_minutes']:.1f} base={r_base['total_time_minutes']:.1f}")

    _place(conn, locations, pid, home_town)
    p_r = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", horse_id=h_rouncy))
    p_p = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", horse_id=h_palfrey))
    p_c = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", horse_id=h_courser))
    check("M2b plan_preview ETA scales by selected horse breed speed_mult",
          p_c["ok"] and p_p["ok"] and p_r["ok"]
          and p_c["eta"]["riding_minutes"] < p_p["eta"]["riding_minutes"] < p_r["eta"]["riding_minutes"]
          and p_c["horse"]["breed"] == "courser" and p_c["horse"]["given_name"] == "Swiftwind",
          f"r={p_r['eta']['riding_minutes']} p={p_p['eta']['riding_minutes']} c={p_c['eta']['riding_minutes']}")

    # Away companion/guard mount hire fee: 2 companions + 1 guard away after foot arrival; 2 extra owned horses cover the 2 companions -> only 1 guard hired (4d)
    comp1 = _mint_npc(conn, locations, "mt_comp_1", "Rowan Aide", d0, home_town, roles=["Courtier"])
    comp2 = _mint_npc(conn, locations, "mt_comp_2", "Edith Aide", d0, home_town, roles=["Courtier"])
    grd1 = _mint_npc(conn, locations, "mt_grd_1", "Guard Hal", d0, home_town, roles=["Guard"], placeholder=True)
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
        "trip_id": "mt_foot_in", "from": far_town, "to": home_town, "mode": "foot",
        "companions": [comp1, comp2], "knights": [], "guards": [grd1],
    })})
    p_away = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", horse_id=h_courser,
                                         companions=[comp1, comp2], guards=1))
    check("M2c extra owned horses cover named companions away; remaining unmounted guard pays small per-head hire fee",
          p_away["ok"] and p_away["mount_hire_cost"] == ta.AWAY_MOUNT_HIRE_PENCE,
          f"hire={p_away.get('mount_hire_cost')} err={p_away.get('errors')}")

    # M2d spare_mounts_assigned readout on preview & _build_plan
    from db.name_knowledge import ensure_knows_name
    ensure_knows_name(conn, pid, comp1, "met", 0)
    ensure_knows_name(conn, pid, comp2, "met", 0)
    p_spare2 = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", horse_id=h_courser,
                                           companions=[comp1, comp2], guards=1))
    p_spare1 = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", horse_id=h_courser,
                                           companions=[comp1], guards=0))
    p_spare0 = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="foot", companions=[comp1], guards=0))
    check("M2d plan_preview exposes spare_mounts_assigned [{horse_name, rider_name}] matching extra horses -> companions (empty on foot)",
          p_spare2.get("spare_mounts_assigned") == [
              {"horse_name": "Hob", "rider_name": "Rowan Aide"},
              {"horse_name": "Silver", "rider_name": "Edith Aide"},
          ]
          and p_spare1.get("spare_mounts_assigned") == [{"horse_name": "Hob", "rider_name": "Rowan Aide"}]
          and p_spare0.get("spare_mounts_assigned") == [],
          str((p_spare2.get("spare_mounts_assigned"), p_spare1.get("spare_mounts_assigned"),
               p_spare0.get("spare_mounts_assigned"))))

    # =========================================================================
    # M3: Inline same-town collect_stabled=True departure + travel_status horse
    # =========================================================================
    _clear_all_horses(conn, pid)
    h_bay = _mint_horse(conn, pid, "item_mt_bayard", breed="palfrey", given_name="Bayard", primary=True)
    stb_sid, stb_rid, stb_keeper = _ensure_stables_in(conn, locations, home_town, "t1", d0)
    d_stb = d0
    for off in range(14):
        _set_clock(conn, d0 + off, 720)
        if st.open_place(conn, stb_rid)[0]:
            d_stb = d0 + off
            break
    _set_gold(conn, pid, 5000)
    res_stb = st.stable_horse(conn, pid, stb_rid, h_bay)
    check("M3a setup: stabled Bayard at home_town stables", bool(res_stb.get("ok")), str(res_stb))

    d_col = d_stb + 3
    for off in range(3, 14):
        _set_clock(conn, d_stb + off, 720)
        if st.open_place(conn, stb_rid)[0]:
            d_col = d_stb + off
            break
    expected_owed = st.nights_owed(d_stb, d_col) * st.STABLE_PENCE
    _place(conn, locations, pid, home_town)
    opt_st = ta.plan_options()
    check("M3b plan_options lists stabled_here with collect_cost_d & sid when mounts empty",
          opt_st["mounts"] == [] and len(opt_st["stabled_here"]) == 1
          and opt_st["stabled_here"][0]["item_id"] == h_bay
          and opt_st["stabled_here"][0]["collect_cost_d"] == expected_owed
          and opt_st["stabled_here"][0]["sid"] == stb_sid,
          str((expected_owed, opt_st.get("stabled_here"))))

    # Purse-short refusal (atomic: horse stays in livery, purse unchanged)
    _set_gold(conn, pid, 3)
    prev_short = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", collect_stabled=True, provision_days=0))
    c_short, _d_short = _status_of(ta.plan_confirm, ta.PlanBody(target_id=far_town, mode="horse", collect_stabled=True, provision_days=0))
    check("M3c collect_stabled=True with short purse returns error & leaves horse in livery",
          not prev_short["ok"] and c_short == 422 and _gold(conn, pid) == 3
          and len(st.livery_of(conn, pid, d_col)) == 1 and len(st.horses_of(conn, pid, d_col)) == 0,
          f"prev={prev_short.get('errors')} c={c_short} gold={_gold(conn, pid)}")

    # Funded inline collect + confirm + set_out + travel_status
    _set_gold(conn, pid, 5000)
    k_gold0 = _gold(conn, stb_keeper)
    prev_col = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", collect_stabled=True, provision_days=0))
    conf_col = ta.plan_confirm(ta.PlanBody(target_id=far_town, mode="horse", collect_stabled=True,
                                           provision_days=0, plan_token=prev_col["plan_token"]))
    check("M3d collect_stabled=True confirm atomically collects Bayard (fee to keeper) & returns horse",
          prev_col["ok"] and conf_col["ok"] and conf_col["collect_paid"] == expected_owed
          and _gold(conn, stb_keeper) == k_gold0 + expected_owed
          and len(st.livery_of(conn, pid, d_col)) == 0 and len(st.horses_of(conn, pid, d_col)) == 1
          and (conf_col.get("horse") or {}).get("given_name") == "Bayard",
          str((expected_owed, conf_col.get("collect_paid"), conf_col.get("horse"))))

    pend = ta._load_pending()
    tick_engine.register_journey(pend["row"])
    ta._save_pending(None)
    tstat = ta.travel_status()
    jh = (tstat.get("journey") or {}).get("horse") or {}
    req_hkeys = {"item_id", "name", "given_name", "breed", "breed_label", "coat", "tint", "speed_mult"}
    check("M3e journey row persists horse and travel_status exposes all 8 HorseLook fields",
          req_hkeys <= set(jh) and jh["item_id"] == h_bay and jh["given_name"] == "Bayard"
          and jh["breed"] == "palfrey" and abs(jh["speed_mult"] - 1.10) < 1e-6,
          str(jh))
    tick_engine._save_journeys([])

    # M3f regression: closed-hours inline collect_stabled=True confirm succeeds (no preview-OK/confirm-422 mismatch)
    _set_gold(conn, pid, 5000)
    _set_clock(conn, d_col, 720)
    res_stb2 = st.stable_horse(conn, pid, stb_rid, h_bay)
    _set_clock(conn, d_col, 1320)  # 22:00 night — stables closed for direct counter collect
    _place(conn, locations, pid, home_town)
    direct_night = st.collect_horse(conn, pid, stb_rid, h_bay)
    prev_night = ta.plan_preview(ta.PlanBody(target_id=far_town, mode="horse", collect_stabled=True, provision_days=0))
    conf_night = ta.plan_confirm(ta.PlanBody(target_id=far_town, mode="horse", collect_stabled=True,
                                             provision_days=0, plan_token=prev_night["plan_token"]))
    check("M3f closed-hours inline collect_stabled=True confirm succeeds while direct counter collect stays closed",
          res_stb2.get("ok") and not direct_night.get("ok") and prev_night["ok"] and conf_night["ok"]
          and len(st.livery_of(conn, pid, d_col)) == 0 and len(st.horses_of(conn, pid, d_col)) == 1,
          f"direct={direct_night} conf={conf_night}")
    ta._save_pending(None)
    _set_clock(conn, d_col, 720)

    # =========================================================================
    # M4: Named lame_horse event + 3-day lameness stamp
    # =========================================================================
    j_named = {"v": 2, "kind": "party", "char_id": pid, "is_player": True, "mode": "horse",
               "depart_day": d_col, "delay_min": 0, "resolved": [],
               "party": {"leader": pid, "companions": [], "knights": [], "guards": []},
               "horse": dict(jh)}
    ev_rest = {"key": "mt_lh_rest", "etype": "lame_horse"}
    desc_named = travel_events.describe(conn, j_named, ev_rest)
    j_generic = dict(j_named, horse=None)
    desc_gen = travel_events.describe(conn, j_generic, ev_rest)
    res_rest = travel_events.resolve(conn, j_named, ev_rest, "rest")
    hm_after_rest = st.horse_meta(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id, i.name, i.blob", {"i": h_bay}),
                                  today_ord=d_col)
    check("M4a lame_horse narration names actual horse (with generic fallback) & 'rest' avoids lameness",
          "Bayard" in desc_named["narration"] and "One of the horses" in desc_gen["narration"]
          and res_rest["resolved"] and not hm_after_rest["is_lame"],
          f"named={desc_named['narration']} gen={desc_gen['narration']}")

    worse_key = next(f"mt_lh_w_{i}" for i in range(200) if travel_events._crc(f"mt_lh_w_{i}|worse") % 100 < 40)
    ev_worse = {"key": worse_key, "etype": "lame_horse"}
    res_worse = travel_events.resolve(conn, j_named, ev_worse, "press")
    hm_after_worse = st.horse_meta(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id, i.name, i.blob", {"i": h_bay}),
                                   today_ord=d_col)
    check("M4b lame_horse press+worse stamps lame_until_day == today + 3 on ItemNode and names horse",
          "Bayard" in res_worse["narration"] and hm_after_worse["is_lame"]
          and hm_after_worse["lame_until_day"] == d_col + 3,
          f"narr={res_worse['narration']} hm={hm_after_worse}")
    st.mark_horse_lame(conn, h_bay, 0)

    # =========================================================================
    # M5: passage.embark() own-county free_home_return vs foreign-port livery
    # =========================================================================
    ports = sl.ports(conn)
    by_comp = {}
    for psid, info in sorted(ports.items()):
        by_comp.setdefault(info["component"], []).append(psid)
    pair = next(((m[0], m[1]) for m in by_comp.values() if len(m) >= 2), None)
    check("M5 substrate: two ports on same waters", pair is not None, str(pair))
    own_port, foreign_port = pair[0], pair[1]
    own_p_county = st._county_and_ancestors(conn, own_port)[0]
    for_p_county = st._county_and_ancestors(conn, foreign_port)[0]
    if own_p_county and own_p_county == for_p_county:
        # Pick a port in a different county if available
        alt = next((p for m in by_comp.values() if own_port in m for p in m
                    if p != own_port and st._county_and_ancestors(conn, p)[0] != own_p_county), None)
        if alt:
            foreign_port = alt
            for_p_county = st._county_and_ancestors(conn, foreign_port)[0]
    # Ensure player holds own_p_county and does NOT hold for_p_county
    if own_p_county and own_p_county not in set(sites.counties_held(conn, pid)):
        t_own = _one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) "
                           "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id LIMIT 1", {"c": own_p_county})
        if t_own:
            conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": t_own[0]})
            conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                         {"p": pid, "t": t_own[0]})
    if for_p_county and for_p_county in set(sites.counties_held(conn, pid)):
        t_for = _one(conn, "MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $c}) "
                           "RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid, "c": for_p_county})
        if t_for:
            conn.execute("MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                         {"p": pid, "t": t_for[0]})

    def _setup_docks(port_id, tag):
        dsid = _mint_loc(conn, f"-mt_docks_{tag}", "Harbour Docks", "Structure", port_id,
                         {"charter_category": "Function", "charter_subcategory": "Docks", "parent_settlement_id": port_id})
        drid = _mint_loc(conn, f"-mt_docks_rm_{tag}", "Quay", "Room", dsid, {})
        dm = _mint_npc(conn, locations, f"mt_dm_{tag}", f"Dockmaster {tag}", d_col, dsid, roles=["Dockmaster"], gold=200)
        return dsid, drid, dm

    own_dsid, own_drid, _ = _setup_docks(own_port, "own")
    for_dsid, for_drid, _ = _setup_docks(foreign_port, "for")
    _ensure_stables_in(conn, locations, foreign_port, "forport", d_col)
    _set_gold(conn, pid, 5000)
    _place(conn, locations, pid, own_drid)
    conn.execute("MATCH (g:GameState) SET g.last_trip = ''")

    emb_own = passage.embark(conn, pid, foreign_port, structure_id=own_dsid)
    lv_own = st.livery_of(conn, pid, d_col + 25)
    check("M5a own-county embark leaves horse with free_home_return (0d even 25 days later) & 0 carried",
          emb_own.get("ok") and emb_own.get("free_home_return") is True
          and len(st.horses_of(conn, pid, d_col)) == 0
          and len(lv_own) == 1 and lv_own[0].get("home_return") is True and lv_own[0]["collect_cost_d"] == 0,
          str((emb_own.get("free_home_return"), lv_own)))

    # Return to own county -> plan_options reclaims home_return horse for 0d
    tick_engine._save_journeys([])
    _set_clock(conn, d_col + 25, 720)
    g_before_rec = _gold(conn, pid)
    _place(conn, locations, pid, own_port)
    opt_rec = ta.plan_options()
    check("M5b returning to own county/seat reclaims home_return horse automatically for 0d",
          len(opt_rec["mounts"]) == 1 and opt_rec["mounts"][0]["item_id"] == h_bay
          and len(st.livery_of(conn, pid, d_col + 25)) == 0 and _gold(conn, pid) == g_before_rec,
          str((len(opt_rec["mounts"]), _gold(conn, pid) - g_before_rec)))

    # Foreign-county embark -> NOT free_home_return, NOT reclaimed at seat, 14-day livery cap (56d)
    d_for = d_col + 25
    _place(conn, locations, pid, for_drid)
    emb_for = passage.embark(conn, pid, own_port, structure_id=for_dsid)
    tick_engine._save_journeys([])
    _set_clock(conn, d_for + 30, 720)
    _place(conn, locations, pid, own_port)
    reclaimed_for = st.reclaim_home_horses(conn, pid, own_port)
    lv_for = st.livery_of(conn, pid, d_for + 30)
    check("M5c foreign-port embark sets capped port livery (14d = 56d, not home_return, not auto-reclaimed)",
          emb_for.get("ok") and emb_for.get("free_home_return") is False
          and reclaimed_for == [] and len(lv_for) == 1
          and not lv_for[0].get("home_return")
          and lv_for[0]["collect_cost_d"] == st.PORT_LIVERY_CAP_DAYS * st.STABLE_PENCE,
          str((emb_for.get("free_home_return"), lv_for)))

    # M5d regression: small port with NO Stables/Inn (`port_hold=True`) can still collect horse on return
    h_ph = _mint_horse(conn, pid, "item_mt_porthold", breed="rouncy", given_name="Harbour")
    small_port = _mint_loc(conn, "-mt_small_port", "Tiny Cove", "Village", for_p_county or own_p_county, {})
    _mint_loc(conn, "-mt_small_docks", "Cove Quay", "Structure", small_port,
              {"charter_category": "Function", "charter_subcategory": "Docks", "parent_settlement_id": small_port})
    left_ph = st.leave_at_port(conn, pid, small_port, today_ord=d_for, free_home_return=False)
    _set_clock(conn, d_for + 5, 720)
    _set_gold(conn, pid, 5000)
    col_ph = st.collect_horse(conn, pid, small_port, h_ph)
    check("M5d small-port port_hold horse without Stables/Inn collects cleanly on return",
          len(left_ph) == 1 and col_ph.get("ok") is True and col_ph.get("paid") == 4 * st.STABLE_PENCE
          and any(h["item_id"] == h_ph for h in st.horses_of(conn, pid, d_for + 5)),
          f"left={left_ph} col={col_ph}")

    # M5e regression (Blocker 3): free_home_return does NOT teleport across two directly held counties
    if own_p_county and for_p_county and own_p_county != for_p_county:
        t_for2 = _one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) "
                            "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id LIMIT 1", {"c": for_p_county})
        if t_for2:
            conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": t_for2[0]})
            conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                         {"p": pid, "t": t_for2[0]})
        _clear_all_horses(conn, pid)
        h_ch = _mint_horse(conn, pid, "item_mt_channel", breed="courser", given_name="Channel", primary=True)
        left_ch = st.leave_at_port(conn, pid, own_port, today_ord=d_for + 5, free_home_return=True)
        rec_other_held = st.reclaim_home_horses(conn, pid, foreign_port)
        g_ch0 = _gold(conn, pid)
        rec_same_held = st.reclaim_home_horses(conn, pid, own_port)
        check("M5e home_return horse does not reclaim in a different held county, reclaims for 0d in departure county",
              len(left_ch) == 1 and rec_other_held == []
              and len(rec_same_held) == 1 and rec_same_held[0]["item_id"] == h_ch
              and _gold(conn, pid) == g_ch0 and len(st.livery_of(conn, pid, d_for + 5)) == 0,
              f"other={rec_other_held} same={rec_same_held}")

    # =========================================================================
    # M6: town_arrival.mounted_here() False after stabling + arrival.mount & party_mounts
    # =========================================================================
    d_arr = d_for + 30
    _set_clock(conn, d_arr, 720)
    _clear_all_horses(conn, pid)
    h_lord = _mint_horse(conn, pid, "item_mt_lord", breed="courser", given_name="Tornado", primary=True)
    h_extra = _mint_horse(conn, pid, "item_mt_extra", breed="palfrey", given_name="Bella")
    kn1 = _mint_npc(conn, locations, "mt_kn_1", "Sir Osric", d_arr, home_town, roles=["Household Knight"])
    grd2 = _mint_npc(conn, locations, "mt_grd_2", "Guard Wat", d_arr, home_town, roles=["Guard"], placeholder=True)
    for c_in in (comp1, comp2, kn1, grd1, grd2):
        _place(conn, locations, c_in, home_town)
    _place(conn, locations, pid, home_town)
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
        "trip_id": "mt_arr_1", "from": far_town, "to": home_town, "mode": "horse",
        "companions": [comp1, comp2], "knights": [kn1], "guards": [grd1, grd2],
    })})
    from db.generate_on_demand import ensure_layout_geometry
    ensure_layout_geometry(conn, home_town)

    pay1 = world_api.world_settlement(home_town)
    arr1 = pay1.get("arrival") or {}
    pm1 = arr1.get("party_mounts") or []
    check("M6a mounted arrival ships arrival.mount (lord's horse) & up to 4 party_mounts (extra horse on comp1, knight destrier, guard flag)",
          arr1.get("mounted") is True
          and (arr1.get("mount") or {}).get("item_id") == h_lord
          and (arr1.get("mount") or {}).get("given_name") == "Tornado"
          and len(pm1) == 4
          and pm1[0].get("rider_id") == comp1 and pm1[0].get("item_id") == h_extra
          and any(m.get("rider_id") == kn1 and m.get("breed") == "destrier" for m in pm1)
          and any(m.get("rider_id") == grd1 and m.get("guard") is True for m in pm1),
          str({"mounted": arr1.get("mounted"), "mount": arr1.get("mount"), "pm": pm1}))

    # Move comp2 out of town -> drops from party_mounts (now 4 still filled by grd2, or move grd2 too -> 3)
    _place(conn, locations, comp2, far_town)
    _place(conn, locations, grd2, far_town)
    arr_left = world_api.world_settlement(home_town).get("arrival") or {}
    pm_left = arr_left.get("party_mounts") or []
    check("M6b party_mounts includes only companions/knights/guards still in town",
          len(pm_left) == 3 and all(m.get("rider_id") not in (comp2, grd2) for m in pm_left),
          str([m.get("rider_id") for m in pm_left]))

    # Stable all lord's horses in home_town -> mounted_here False, arrival.mounted False, mount None, party_mounts []
    for off in range(14):
        _set_clock(conn, d_arr + off, 720)
        if st.open_place(conn, stb_rid)[0]:
            d_arr = d_arr + off
            break
    st.stable_horse(conn, pid, stb_rid, h_lord)
    st.stable_horse(conn, pid, stb_rid, h_extra)
    arr_stabled = world_api.world_settlement(home_town).get("arrival") or {}
    check("M6c stabling all horses drops mounted_here to False and clears arrival.mount & party_mounts",
          town_arrival.mounted_here(conn, home_town, pid=pid) is False
          and arr_stabled.get("mounted") is False and arr_stabled.get("mount") is None
          and arr_stabled.get("party_mounts") == [],
          str({k: arr_stabled.get(k) for k in ("mounted", "mount", "party_mounts")}))

    # M6d regression (Blocker 1): tick_engine._player_arrival persists horse & companion_mounts into GameState.last_trip
    _clear_all_horses(conn, pid)
    h_pri_r = _mint_horse(conn, pid, "item_mt_pri_rouncy", breed="rouncy", given_name="Plod", primary=True)
    h_nonpri = _mint_horse(conn, pid, "item_mt_nonpri_courser", breed="courser", given_name="Windfoot", primary=False)
    h_cmount = _mint_horse(conn, pid, "item_mt_comp_palfrey", breed="palfrey", given_name="Sorrel", primary=False)
    _place(conn, locations, comp1, home_town)
    hm_by_id = {h["item_id"]: h for h in st.horses_of(conn, pid, d_arr)}
    j_real_arr = {
        "v": 2, "kind": "party", "trip_id": "mt_real_arr_1",
        "char_id": pid, "is_player": True,
        "from": far_town, "to": home_town, "mode": "horse",
        "party": {"leader": pid, "companions": [comp1], "knights": [], "guards": []},
        "horse": ta._horse_snap(hm_by_id[h_nonpri]),
        "companion_mounts": {comp1: ta._horse_snap(hm_by_id[h_cmount])},
        "path": [], "itinerary": [],
    }
    tick_engine._player_arrival(j_real_arr, events=[])
    am_real = town_arrival.arrival_mounts(conn, home_town, pid=pid, locations=locations)
    check("M6d tick_engine._player_arrival persists non-primary horse & companion_mounts to GameState.last_trip",
          am_real.get("mounted") is True
          and (am_real.get("mount") or {}).get("item_id") == h_nonpri
          and (am_real.get("mount") or {}).get("item_id") != h_pri_r
          and len(am_real.get("party_mounts") or []) == 1
          and am_real["party_mounts"][0].get("rider_id") == comp1
          and am_real["party_mounts"][0].get("item_id") == h_cmount,
          str(am_real))

    # =========================================================================
    # M7: Destrier battlefield charge/survival edge & 1-sentence narration
    # =========================================================================
    # Pure deterministic survival & charge sweeps
    rank = {"unscathed": 4, "minor": 3, "grave": 2, "captured": 1, "dead": 0}
    better_or_eq, strictly_better, delta_ok = True, 0, True
    for k in range(120):
        b0, t0 = wf.personal_band(f"mt_w_{k % 9}", d_arr + k, pid, "line", False, destrier=False)
        b1, t1 = wf.personal_band(f"mt_w_{k % 9}", d_arr + k, pid, "line", False, destrier=True)
        if t1 - t0 != wf.DESTRIER_SURVIVAL_BONUS:
            delta_ok = False
        if rank[b1] < rank[b0]:
            better_or_eq = False
        if rank[b1] > rank[b0]:
            strictly_better += 1
    check("M7a personal_band(destrier=True) grants +DESTRIER_SURVIVAL_BONUS and strictly reduces wound/capture/death risk",
          delta_ok and better_or_eq and strictly_better > 0
          and wf.destrier_charge_bonus(True, "line") == wf.DESTRIER_CHARGE_BONUS
          and wf.destrier_charge_bonus(True, "hang_back") == 0.0
          and wf.destrier_charge_bonus(False, "line") == 0.0,
          f"delta_ok={delta_ok} better_or_eq={better_or_eq} strictly_better={strictly_better}")

    # Live witnessed battle with a named destrier ("Gringolet")
    _clear_all_horses(conn, pid)
    h_dest = _mint_horse(conn, pid, "item_mt_destrier", breed="destrier", given_name="Gringolet", primary=True)
    ld_ok = wf.lord_destrier(conn, pid, d_arr)
    st.mark_horse_lame(conn, h_dest, d_arr + 3)
    ld_lame = wf.lord_destrier(conn, pid, d_arr)
    st.mark_horse_lame(conn, h_dest, 0)
    check("M7b lord_destrier detects non-lame destrier and excludes lame destrier",
          (ld_ok or {}).get("name") == "Gringolet" and ld_lame is None,
          f"ok={ld_ok} lame={ld_lame}")

    # Arm and step through a real witnessed battle in war_field.py
    we._configured["done"] = False
    we.configure(conn)
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h"):
        _q(conn, q)
    w_st = we._load_state(conn)
    w_st.pop("field", None)
    we._save_state(conn, w_st)
    we._EVAL_CACHE.clear()
    _pid2, ptitles = we._player_and_titles(conn)
    mine = we._player_war_title(conn)[1] or ptitles[0]
    ctx = we.WarContext(conn, d_arr)
    p_top = ctx.realm_top(mine)
    foe_t, foe_ct = None, None
    for e in sorted({ctx.realm_top(x) for x in we._evaluators(conn) if not x.startswith("probe_")}):
        if e in (mine, p_top) or not ctx.ruler_of(e) or ctx.ruler_of(e) == pid:
            continue
        for m in sorted(ctx.members(e)):
            if ctx._title.get(m, ("",))[0] == "Count" and we._county_fort(conn, m):
                foe_t, foe_ct = e, m
                break
        if foe_t:
            break
    from db.war_probe import _craft_war
    w = _craft_war(conn, we, "cb_claim", mine, foe_t, foe_ct, "", d_arr)
    we._complete_muster(conn, we.WarContext(conn, d_arr), w, "attacker", d_arr)
    we._complete_muster(conn, we.WarContext(conn, d_arr), w, "defender", d_arr)
    goal_fort = we._county_fort(conn, foe_ct)
    goal_county = we._county_of(conn, goal_fort)
    hosts = we._hosts_of(conn, w["id"])
    for side_k in ("attacker", "defender"):
        conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'engaged', h.loc_id = $l, h.target_loc = $l, h.banners = 600",
                     {"id": hosts[side_k]["id"], "l": goal_fort})
    d_camp = wf.next_campaign_day(w["id"], d_arr)
    _set_clock(conn, d_camp, 480)
    _place(conn, locations, pid, goal_fort or goal_county)
    # Arm battle and walk dawn -> silence -> station_line
    det_w = we._det(w["detail"])
    det_w["battle_pending"] = {"day": d_camp, "mode": "contact"}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det_w)})
    r_open = wf.act(conn, "take_your_place")
    r_sil = wf.act(conn, "keep_silence")
    # Force a real battle report on clash1 via _clash_scene + station_line
    r_stn = wf.act(conn, "station_line")
    sess_after = wf._session(conn) or {}
    war_after = wf._war_row(conn, w["id"])
    det_after = we._det(war_after["detail"]) if war_after else {}
    # If enemy stood, clash1 narration came straight from r_stn; also test _clash_scene directly to be 100% deterministic
    fake_rep = {"battle": True, "step": 1, "phases": [{"kind": "charge", "m": 0.2}, {"kind": "press", "m": 0.1}, {"kind": "break", "m": 0.3}], "fates": []}
    det_syn = dict(det_after, battle=fake_rep)
    sess_syn = dict(sess_after, station="line", destrier={"item_id": h_dest, "name": "Gringolet", "coat": "black", "breed": "destrier"})
    sc_clash1 = wf._clash_scene(conn, war_after, det_syn, sess_syn, 1)
    d_narr = " ".join(sc_clash1.get("narration") or [])
    check("M7c witnessed battle records destrier on session & war detail and surfaces 1-sentence warhorse narration",
          r_open.get("ok") and r_sil.get("ok") and r_stn.get("ok")
          and (sess_after.get("destrier") or {}).get("name") == "Gringolet"
          and (det_after.get("destrier") or {}).get("name") == "Gringolet"
          and float((det_after.get("destrier") or {}).get("bonus") or 0) == wf.DESTRIER_CHARGE_BONUS
          and "Gringolet" in d_narr and len(sc_clash1.get("narration") or []) == 2,
          f"sess_d={sess_after.get('destrier')} det_d={det_after.get('destrier')} narr={sc_clash1.get('narration')}")


def main():
    work = tempfile.mkdtemp(prefix="mount_travel_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "mount_travel_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
