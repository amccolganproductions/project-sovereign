"""coronation_homage_probe.py — Cathedral coronations, coronation feast & 3-path liege homage (OI-2150, OI-2151)."""
import datetime, json, os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path: sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu, move_engine, swearing_api, swearing_prompts as sp, tick_engine  # noqa: E402
from db import (  # noqa: E402
    calendar_view, clergy_gen, council_engine, death_engine as dth, deeds, drama_engine as de,
    dungeon, econ, feasts, finance_engine as fe, holy_sites, knights, liege_homage as lh,
    probe_fixtures as pf, religion, swearing, visits, war_engine,
)

P = "0ch_probe_"
PASS = FAIL = 0

def check(name, cond, detail=""):
    global PASS, FAIL
    if cond: PASS += 1; print(f"PASS {name}")
    else: FAIL += 1; print(f"FAIL {name}" + (f" -- {detail}" if detail else ""))
def rows(conn, q, p=None):
    res = conn.execute(q, p or {}); out = []
    while res.has_next(): out.append(res.get_next())
    return out
def one(conn, q, p=None):
    r = rows(conn, q, p); return r[0] if r else None

def mk_char(conn, cid, name, d_ord, *, roles=None, faith="rel_catholic", loc="", locs=None):
    cid = cid if (cid.startswith(P) or cid.startswith("ch_")) else P + cid
    if not one(conn, "MATCH (c:Character {id: $i}) RETURN c.id", {"i": cid}):
        pf.create_full(conn, "Character", {"id": cid, "name": name, "dob": datetime.date.fromordinal(max(1, d_ord - 30 * 365)), "gender": "Male", "sexuality": "Heterosexual", "health": 100, "piety": 50, "stress": 10, "gold": 5000, "military_strength": 100, "is_noble": True, "is_placeholder": False, "is_dead": False, "roles": list(roles or ["Ruler"]), "goals": [], "visible_traits": ["Loyal"], "hidden_traits": [], "physical_traits": [], "values": [], "dynasty": "House_CH_Probe", "council_of": "", "home_id": loc or "", "soul": "", "outfit": "", "physique": ""})
    if faith: religion.follow(conn, cid, faith)
    if loc:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
        if locs is not None: locs[cid] = loc
    return cid
def mk_title(conn, tid, name, tier, holder, capital="", liege_tid=""):
    tid = tid if tid.startswith(P) else P + tid
    if not one(conn, "MATCH (t:TitleNode {id: $i}) RETURN t.id", {"i": tid}):
        pf.create_full(conn, "TitleNode", {"id": tid, "name": name, "tier": tier, "gold": 50000, "military_strength": 500, "succession_law": "Primogeniture", "polygon": "[]", "arms": ""})
    conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": holder, "t": tid})
    if capital:
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:CAPITAL_LOCATION]->(:LocationNode) DELETE r", {"t": tid})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": tid, "l": capital})
    if liege_tid:
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": tid})
        conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": tid, "b": liege_tid})
    return tid
def edge_score(conn, table, a, b):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(r[0] or 0) if r else 0
def set_sole_player(conn, cid):
    for (old,) in rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id"):
        if old != cid:
            r = one(conn, "MATCH (c:Character {id: $i}) RETURN c.roles", {"i": old})
            conn.execute("MATCH (c:Character {id: $i}) SET c.roles = $rs", {"i": old, "rs": [x for x in (r[0] or []) if x != "Player"]})
    r = one(conn, "MATCH (c:Character {id: $i}) RETURN c.roles", {"i": cid})
    rs = list(r[0] or []) if r else []
    if "Player" not in rs: rs.insert(0, "Player")
    conn.execute("MATCH (c:Character {id: $i}) SET c.roles = $rs", {"i": cid, "rs": rs})
def mk_loc(conn, lid, name, ltype, parent="", blob="{}"):
    if not one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.id", {"i": lid}):
        pf.create_full(conn, "LocationNode", {"id": lid, "name": name, "type": ltype, "x": 10.0, "y": 10.0, "z_level": 0, "blob": blob})
    if parent: conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})
    return lid

def run(conn):
    dth.ensure_schema(conn); de.ensure_schema(conn); war_engine.ensure_schema(conn)
    dungeon.ensure_schema(conn); council_engine.ensure_schema(conn); fe.ensure_schema(conn)
    deeds.configure(conn); knights._ensure_home_col(conn); clergy_gen.ensure_schema(conn)
    religion.ensure_religions(conn)
    d_ord, today = econ.world_date(conn); at_min = d_ord * 1440 + 600; locs = {}
    move_engine.configure(conn, lambda: locs); tick_engine.configure(conn, None, lambda: locs); swearing_api.configure(conn)

    f_row = one(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(:LocationNode {type: 'Structure'})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) WHERE coalesce(r.blob, '') CONTAINS 'great_hall' RETURN co.id, f.id, r.id ORDER BY f.id, r.id LIMIT 1")
    seat_co, fort_id, hall_id = f_row[0], f_row[1], f_row[2]

    # 1. Cathedral venue resolution (lazy City, materialized City, non-cathedral faith, holy_sites great church)
    print("[1] coronation_venue: City Cathedral, lazy City, holy_sites, non-cathedral faith fallback")
    co_city = mk_loc(conn, P + "co_city", "County of Minster", "County")
    fort_city = mk_loc(conn, P + "fort_city", "Minster Keep", "Fortification", co_city)
    hall_city = mk_loc(conn, P + "hall_city", "Great Hall", "Room", mk_loc(conn, P + "keep_city", "Keep", "Structure", fort_city), '{"room_role":"great_hall"}')
    city_lazy = mk_loc(conn, P + "city_lazy", "Minster City", "Settlement", co_city, '{"kind":"City"}')
    king_cath = mk_char(conn, "king_cath", "King Edward", d_ord, roles=["Player", "Ruler", "King"], faith="rel_catholic", loc=hall_city, locs=locs)
    bp_id = clergy_gen._cid("bishop", city_lazy, 0)
    mk_char(conn, bp_id, "Bishop Wulstan", d_ord, roles=["Bishop"], faith="rel_catholic", loc=city_lazy, locs=locs)
    mk_title(conn, "t_king_cath", "Kingdom of Minster", "King", king_cath, capital=fort_city)
    v_lazy = lh.coronation_venue(conn, king_cath, seat_fort=fort_city)
    off_cid, _ = swearing.officiant_of(conn, king_cath, seat_fort=fort_city, venue=v_lazy)
    check("1a lazy unmaterialized City resolves cathedral + bishop_of cleanly",
          v_lazy["kind"] == "cathedral" and v_lazy["settlement_id"] == city_lazy and v_lazy["materialized"] is False and off_cid == bp_id, f"v={v_lazy} off={off_cid} bp={bp_id}")

    cat_st = mk_loc(conn, P + "cat_struct", "Cathedral of Minster", "Structure", city_lazy, '{"charter_subcategory":"Cathedral"}')
    cat_nave = mk_loc(conn, P + "cat_nave", "Grand Nave", "Room", cat_st, '{"room_role":"grounds_chapel"}')
    v_mat = lh.coronation_venue(conn, king_cath, seat_fort=fort_city)
    check("1b materialized City Cathedral resolves Nave room & matches_cathedral_room",
          v_mat["kind"] == "cathedral" and v_mat["room_id"] == cat_nave and v_mat["materialized"] is True and lh.matches_cathedral_room(conn, cat_nave, v_lazy), str(v_mat))

    fallbacks = []
    for fid in ("rel_norse", "rel_tengri", "rel_cathar", "rel_atheism"):
        religion.follow(conn, king_cath, fid)
        fallbacks.append(lh.coronation_venue(conn, king_cath, seat_fort=fort_city)["kind"] == "great_hall")
    religion.follow(conn, king_cath, "rel_catholic")
    check("1c non-cathedral faiths (Norse/Tengri/Cathar/Atheism) fall back to Great Hall", all(fallbacks), str(fallbacks))

    co_hs = mk_loc(conn, P + "co_hs", "County of Shrine", "County")
    fort_hs = mk_loc(conn, P + "fort_hs", "Shrine Keep", "Fortification", co_hs)
    mk_loc(conn, P + "hall_hs", "Great Hall", "Room", mk_loc(conn, P + "keep_hs", "Keep", "Structure", fort_hs), '{"room_role":"great_hall"}')
    hs_struct = mk_loc(conn, P + "hs_church", "Great Abbey of Shrine", "Structure", mk_loc(conn, P + "hs_town", "Shrine Town", "Settlement", co_hs, '{"kind":"Town"}'), '{"charter_subcategory":"Church"}')
    hs_nave = mk_loc(conn, P + "hs_nave", "Abbey Nave", "Room", hs_struct, '{"room_role":"grounds_chapel"}')
    rst = holy_sites._load_state(conn); rst.setdefault("holy_sites", {})[hs_struct] = {"faith": "rel_catholic", "rank": holy_sites.GREAT, "county": co_hs, "name": "Great Abbey of Shrine", "relic": "the bones of Saint Bede", "x": 10.0, "y": 10.0}
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": json.dumps(rst)})
    king_hs = mk_char(conn, "king_hs", "King Harold", d_ord, roles=["Ruler", "King"], faith="rel_catholic", loc=fort_hs, locs=locs)
    mk_title(conn, "t_king_hs", "Kingdom of Shrine", "King", king_hs, capital=fort_hs)
    v_hs = lh.coronation_venue(conn, king_hs, seat_fort=fort_hs)
    check("1d no-City realm resolves faith holy_sites great church", v_hs["kind"] == "cathedral" and v_hs["holy_site"] is True and v_hs["room_id"] == hs_nave, str(v_hs))

    # 1e regression: cathedral swearing_convene places alive non-captive officiant & swearers into Cathedral Nave
    import parley_session as _ps_ch
    from types import SimpleNamespace as _NS
    sw_vas = mk_char(conn, "cat_vassal", "Earl Godwin", d_ord, roles=["Ruler", "Count"], loc=hall_city, locs=locs)
    mk_title(conn, "t_cat_vas", "County of CatVas", "Count", sw_vas, capital=fort_city, liege_tid=P + "t_king_cath")
    set_sole_player(conn, king_cath)
    conn.execute("MATCH (e:EventNode) WHERE e.type IN ['swearing', 'coronation'] DETACH DELETE e")
    c_ev = swearing.on_succession(conn, king_cath, [{"title_id": P + "t_king_cath", "successor_id": king_cath, "tier": "King"}], at_min, is_player=True)
    locs[king_cath] = cat_nave; locs[bp_id] = city_lazy; locs[sw_vas] = hall_city
    fake_m_c = _NS(conn=conn, character_locations=locs, session_history=[], witnessed_history=[], last_reckoned_idx=0,
                   active_parley_members=set(), turns_since_last_speech={}, parley_votes={}, parley_spoke_count={}, pending_join_requests=[])
    old_m_c = sys.modules.get("main"); sys.modules["main"] = fake_m_c; _ps_ch.set_formal(False)
    try:
        conv_c = swearing_api.swearing_convene(swearing_api.SwearingConveneBody(ev_id=c_ev["ev_id"], force=True))
        bp_placed = locs.get(bp_id) == cat_nave
        vas_ready = (sw_vas not in [r.get("cid") for r in (conv_c.get("swearing") or {}).get("roster") or []]) or (locs.get(sw_vas) == cat_nave and swearing_api._absent_reason(conn, fake_m_c, sw_vas, cat_nave) == "")
        check("1e cathedral swearing_convene places officiant & swearers into Cathedral Nave (never marked away)",
              bool(conv_c.get("convened")) and bp_placed and vas_ready, f"conv={conv_c.get('convened')} bp={locs.get(bp_id)} vas={locs.get(sw_vas)}")
    finally:
        _ps_ch.set_formal(False)
        if old_m_c is None: sys.modules.pop("main", None)
        else: sys.modules["main"] = old_m_c

    # 2. Funeral wait bugfix (swearing.py:2031 funeral_beat)
    print("[2] swearing._funeral_day_for_seat matches template_key='funeral_beat'")
    fun_day = d_ord + 4
    conn.execute("CREATE (e:EventNode {id: $i, description: 'Castle funeral', type: 'drama_beat', fort_id: $f, room_id: $r, room_name: 'Chapel', subject_id: $s, target_id: '', thread_id: '', template_key: 'funeral_beat', state: 'scheduled', juiciness: 2, is_public: true, abs_minute: $at, duration_min: 60, created_date: $td, rumor_t0: -1, detail: '{}'})", {"i": P + "ev_funeral", "f": fort_city, "r": hall_city, "s": king_cath, "at": fun_day * 1440 + 540, "td": today})
    check("2a _funeral_day_for_seat detects funeral_beat", swearing._funeral_day_for_seat(conn, fort_city, d_ord) == fun_day)

    # 3. Coronation feast (feasts.py + /api/swearing/coronation_feast)
    print("[3] coronation feast: OCCASIONS, picker clean, /api/swearing/coronation_feast")
    set_sole_player(conn, king_cath)
    est = econ.load(conn); econ.ensure_seeded(conn, est, d_ord, today)
    real_co = next(iter(sorted((est.get("counties") or {}).keys())))
    est["counties"][real_co]["stock"].update({"grain_sack": 5000.0, "wine_cask": 40.0, "spice_box": 20.0}); est["counties"][real_co]["band"] = "enough"
    econ.save(conn, est)
    mk_title(conn, "t_kc_cnt", "County of Feast", "Count", king_cath, capital=real_co)
    cf_res = swearing_api.swearing_coronation_feast(swearing_api.CoronationFeastBody(tier="grand"))
    check("3a coronation in OCCASIONS, absent from PICKER_OCCASIONS, endpoint holds coronation feast",
          "coronation" in feasts.OCCASIONS and "coronation" not in feasts.PICKER_OCCASIONS and cf_res.get("ok") is True
          and cf_res.get("tier") == "grand" and cf_res.get("coin_d", 0) > 0 and any("coronation feast" in ln for ln in (cf_res.get("lines") or ())), str(cf_res))
    import statecraft_api
    statecraft_api.configure(conn)
    f_opts = statecraft_api.feasts_options()
    dungeon.capture(conn, king_cath, P + "t_king_cath", d_ord, "test")
    cf_cap = swearing_api.swearing_coronation_feast(swearing_api.CoronationFeastBody(tier="modest"))
    dungeon.release(conn, king_cath, "freed", d_ord, send_home=False, evict=False)
    check("3b statecraft_api.feasts_options excludes 'coronation' & swearing_coronation_feast refuses captive player",
          f_opts.get("ok") is True and "coronation" not in (f_opts.get("occasions") or ())
          and cf_cap.get("ok") is False and cf_cap.get("reason") == "captive", f"opts={f_opts.get('occasions')} cap={cf_cap}")

    # 4. 3-Path Liege Homage + Calendar + Captive Postponement + Overdue
    print("[4] 3-path liege homage (court_ride, envoy, letter, llm refuse, overdue + captive postpone)")
    l_co = mk_loc(conn, P + "co_liege", "County of Highcrown", "County")
    l_fort = mk_loc(conn, P + "fort_liege", "Highcrown Keep", "Fortification", l_co)
    l_hall = mk_loc(conn, P + "hall_liege", "Highcrown Great Hall", "Room", mk_loc(conn, P + "keep_liege", "Keep", "Structure", l_fort), '{"room_role":"great_hall"}')
    liege_c = mk_char(conn, "liege", "King Alfred", d_ord, roles=["Ruler", "King"], loc=l_hall, locs=locs)
    envoy_c = mk_char(conn, "envoy", "Herald Cuthbert", d_ord, roles=["Herald", "Chancellor"], loc=l_hall, locs=locs)
    conn.execute("MATCH (c:Character {id: $i}) SET c.council_of = $l", {"i": envoy_c, "l": liege_c})
    t_liege = mk_title(conn, "t_liege", "Kingdom of Highcrown", "King", liege_c, capital=l_fort)
    duke_p = mk_char(conn, "duke_p", "Duke Leofric", d_ord, roles=["Player", "Ruler", "Duke"], loc=hall_id, locs=locs)
    t_duke = mk_title(conn, "t_duke", "Duchy of Mercia", "Duke", duke_p, capital=fort_id, liege_tid=t_liege)
    set_sole_player(conn, duke_p)

    conn.execute("MATCH (e:EventNode) WHERE e.type IN ['swearing', 'coronation', 'homage_due'] DETACH DELETE e")
    sres = swearing.on_succession(conn, duke_p, [{"title_id": t_duke, "successor_id": duke_p, "tier": "Duke"}], at_min, is_player=True)
    cres = swearing.close(conn, sres["ev_id"])
    hom = lh.active_homage_for(conn, duke_p, liege_c)
    ev_strs = one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.description, e.fort_id, e.room_id, e.room_name, e.subject_id, e.target_id, e.thread_id, e.template_key, e.state, e.detail", {"i": hom["ev_id"] if hom else ""})
    cal_has_hom = any(due == d_ord + lh.HOMAGE_DEADLINE_DAYS and "Homage due" in ttl for due, ttl, _ in calendar_view._Ctx(conn, duke_p).deadlines)
    check("4a close() opens 60d homage_due (non-NULL strings) & surfaces on calendar",
          cres.get("homage_due") is True and hom is not None and ev_strs is not None and all(x is not None for x in ev_strs) and cal_has_hom, f"cres={cres} hom={hom} cal={cal_has_hom}")

    off_ok = lh.offer_liege_hall_homage(conn, l_hall, duke_p, now_min=at_min)
    dungeon.capture(conn, duke_p, t_liege, d_ord, "test")
    off_cap, res_cap = lh.offer_liege_hall_homage(conn, l_hall, duke_p, now_min=at_min), lh.settle_homage(conn, duke_p, liege_c, "court_ride", at_min, room_id=l_hall)
    dungeon.release(conn, duke_p, "freed", d_ord, send_home=False, evict=False)
    op0, tr0 = edge_score(conn, "OPINION_OF", liege_c, duke_p), edge_score(conn, "TRUST_OF", liege_c, duke_p)
    r_ride, r_ride2 = lh.settle_homage(conn, duke_p, liege_c, "court_ride", at_min, room_id=l_hall), lh.settle_homage(conn, duke_p, liege_c, "court_ride", at_min, room_id=l_hall)
    check("4b court_ride: banner + captive gate + +8 op/+5 trust + oath_of_fealty + idempotent",
          bool(off_ok and off_ok["can_swear"]) and bool(off_cap and not off_cap["can_swear"]) and res_cap.get("ok") is False
          and r_ride.get("ok") and r_ride.get("deed_id") and r_ride2.get("already") is True
          and edge_score(conn, "OPINION_OF", liege_c, duke_p) == op0 + 8 and edge_score(conn, "TRUST_OF", liege_c, duke_p) == tr0 + 5,
          f"off={off_ok} cap={off_cap} r={r_ride} dop={edge_score(conn,'OPINION_OF',liege_c,duke_p)-op0} dtr={edge_score(conn,'TRUST_OF',liege_c,duke_p)-tr0}")

    sres2 = swearing.on_succession(conn, duke_p, [{"title_id": t_duke, "successor_id": duke_p, "tier": "Duke"}], (d_ord + 2) * 1440 + 600, is_player=True)
    op1 = edge_score(conn, "OPINION_OF", liege_c, duke_p)
    env_r, c_env = lh.dispatch_liege_envoy(conn, duke_p, liege_c, swearing_ev_id=sres2["ev_id"]), swearing.close(conn, sres2["ev_id"])
    check("4c envoy: guests.lodge + close() settles via envoy (+3 op, no homage_due)",
          env_r.get("ok") and env_r.get("envoy_cid") == envoy_c and c_env.get("homage_due") is False
          and lh.active_homage_for(conn, duke_p, liege_c) is None and edge_score(conn, "OPINION_OF", liege_c, duke_p) == op1 + 3, f"env={env_r} c={c_env} dop={edge_score(conn,'OPINION_OF',liege_c,duke_p)-op1}")

    op2 = edge_score(conn, "OPINION_OF", liege_c, duke_p)
    lh.open_homage_obligation(conn, duke_p, liege_c, d_ord + 4)
    r_let = lh.settle_homage(conn, duke_p, liege_c, "letter", (d_ord + 5) * 1440 + 600)
    op3 = edge_score(conn, "OPINION_OF", liege_c, duke_p)
    lh.open_homage_obligation(conn, duke_p, liege_c, d_ord + 6)
    r_ref = lh.settle_homage(conn, duke_p, liege_c, "court_ride", (d_ord + 7) * 1440 + 600, llm_verdict="refuse_homage")
    check("4d letter (-5 op) & llm refuse_homage (-15 op + refused_fealty)",
          r_let.get("ok") and op3 == op2 - 5 and r_ref.get("refused") is True and edge_score(conn, "OPINION_OF", liege_c, duke_p) == op3 - 15, f"let={r_let} ref={r_ref}")

    oh = lh.open_homage_obligation(conn, duke_p, liege_c, d_ord + 10); due1 = oh["due_day"]
    dungeon.capture(conn, duke_p, t_liege, due1, "war")
    dp_cap, hom_post = swearing.daily(conn, due1), lh.active_homage_for(conn, duke_p, liege_c)
    dungeon.release(conn, duke_p, "freed", due1 + 1, send_home=False, evict=False)
    op4 = edge_score(conn, "OPINION_OF", liege_c, duke_p)
    dp_exp = swearing.daily(conn, due1 + lh.HOMAGE_POSTPONE_DAYS)
    check("4e overdue homage postpones while captive, expires when free (-15 op)",
          dp_cap.get("homage_postponed") == 1 and hom_post is not None and dp_exp.get("homage_overdue") == 1
          and lh.active_homage_for(conn, duke_p, liege_c) is None and edge_score(conn, "OPINION_OF", liege_c, duke_p) == op4 - 15, f"cap={dp_cap} exp={dp_exp}")

    # 4f regression: captive envoy refusal & jump-past-due_day settles as of due_day (N-day jump parity)
    dungeon.capture(conn, duke_p, t_liege, d_ord + 11, "war")
    env_cap = lh.dispatch_liege_envoy(conn, duke_p, liege_c)
    dungeon.release(conn, duke_p, "freed", d_ord + 11, send_home=False, evict=False)
    oh_j = lh.open_homage_obligation(conn, duke_p, liege_c, d_ord + 11); due_j = oh_j["due_day"]
    lh.daily_homage_pass(conn, due_j + 9)
    j_det = json.loads((one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.detail", {"i": oh_j["ev_id"]}) or ["{}"])[0])
    check("4f dispatch_liege_envoy refuses captive & daily_homage_pass jump stamps settled_day == due_day",
          env_cap.get("ok") is False and env_cap.get("reason") == "captive" and int(j_det.get("settled_day") or 0) == due_j,
          f"env_cap={env_cap} j_det={j_det} due_j={due_j}")

    # 5. Notable NPC King coronation + jump auto-resolve + visits._homage_due for Count/Duke
    print("[5] NPC King coronation invite + jump auto-resolve; visits._homage_due for Count/Duke")
    npc_king = mk_char(conn, "npc_king2", "King Edgar", d_ord, roles=["Ruler", "King"], loc=l_hall, locs=locs)
    mk_title(conn, "t_liege", "Kingdom of Highcrown", "King", npc_king, capital=l_fort)
    nc = swearing.on_succession(conn, npc_king, [{"title_id": t_liege, "successor_id": npc_king, "tier": "King"}], (d_ord + 12) * 1440 + 600, is_player=False)
    cer_day = (nc or {}).get("ceremony_day") or d_ord
    ev_nc = one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.state, e.type", {"i": (nc or {}).get("ev_id") or ""})
    cal_nc = any(e.get("type") == "coronation" for e in calendar_view._entries_for(calendar_view._Ctx(conn, duke_p), datetime.date.fromordinal(cer_day), with_birthdays=False))
    swearing.daily(conn, cer_day + 2)
    ev_nc2 = one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.state", {"i": (nc or {}).get("ev_id") or ""})
    nc_deed = one(conn, "MATCH (c:Character {id: $k})-[:INVOLVED_IN]->(d:Deed {kind: 'crowned'}) RETURN d.id LIMIT 1", {"k": npc_king})
    check("5a notable NPC King schedules coronation + invite + calendar, jump daily() auto-resolves headless",
          bool(nc and ev_nc and ev_nc[0] == "scheduled" and cal_nc and ev_nc2 and ev_nc2[0] == "resolved" and nc_deed), f"nc={nc} pre={ev_nc} cal={cal_nc} post={ev_nc2} deed={nc_deed}")

    vas_c = mk_char(conn, "duke_vas", "Count Osric", d_ord, roles=["Ruler", "Count"], loc=l_hall, locs=locs)
    mk_title(conn, "t_duke_vas", "County of Osric", "Count", vas_c, capital=l_fort, liege_tid=t_duke)
    due_before = visits._homage_due(conn, duke_p, vas_c, d_ord + 15)
    lh.settle_homage(conn, vas_c, duke_p, "court_ride", (d_ord + 15) * 1440 + 600, room_id=hall_id)
    due_after = visits._homage_due(conn, duke_p, vas_c, d_ord + 15)
    check("5b visits._homage_due fires for Count/Duke player succession & clears once vassal swears",
          due_before is True and due_after is False, f"before={due_before} after={due_after}")

    # 6. Prompts check (zero double quotes)
    p1 = sp.oath_directive("sworn", swearer="Count Osric", lord="King Edward", hall="Cathedral of Minster", kind="vassal", coronation=True, cathedral=True)
    p2 = sp.homage_oath_directive(vassal="Duke Leofric", liege="King Alfred", hall="Highcrown Great Hall")
    check("6a cathedral & homage prompts are compact and quote-free",
          bool(p1 and p2) and '"' not in p1 and '"' not in p2 and "Cathedral of Minster" in p1, f"p1={p1!r} p2={p2!r}")

def main():
    db = kuzu.Database(os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")); conn = kuzu.Connection(db)
    try: run(conn)
    finally: conn.close(); db.close()
    print(f"\n{PASS} passed, {FAIL} failed"); sys.exit(1 if FAIL else 0)
if __name__ == "__main__": main()
