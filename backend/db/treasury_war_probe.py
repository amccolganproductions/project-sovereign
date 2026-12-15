"""treasury_war_probe.py — station morale edge, battlefield permadeath, guarded
treasury chest & physical move_coin, ranked ledger titles, falsy-[] roads fix, and OI-3059."""
import json, os, shutil, sys, tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path: sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import war_api  # noqa: E402
from db import captain, castle_plan as cp, finance_engine as fe, finance_policy as fp  # noqa: E402
from db import finance_roads as fr, probe_fixtures as pf, probe_harness as ph, treasury_chest as tc  # noqa: E402
from db import war_engine as we, war_field as wf  # noqa: E402
from db.castle_grammar import catalog  # noqa: E402

PASSED, FAILED = [], []
def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))

def _one(conn, q, p=None):
    r = ph.rows(conn, q, p); return r[0] if r else None

def run(conn):
    fe.ensure_schema(conn); we.ensure_schema(conn)
    pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0]
    base_tid = fe.top_title_id(conn, pid, is_player=True)
    check("1a STATION_PTS is +0.5 / 0.0 / -0.5", we.STATION_PTS == {"line": 0.5, "reserve": 0.0, "hang_back": -0.5})
    det_s = {"summons": {"side": "attacker", "answer": "answer_call"}, "station": {"day": 500, "place": "line"}}
    check("1b _player_facts reads station for day_ord only", we._player_facts(det_s, 500).get("station") == "line" and "station" not in we._player_facts(det_s, 501))
    host_a = {"side": "attacker", "owner_title": base_tid, "detail": "{}", "knights": "[]", "contributions": "{}"}
    e_l, e_0, e_r = [we._host_edge(conn, host_a, False, {"side": "attacker", "station": s}) for s in ("line", "reserve", "hang_back")]
    check("1c _host_edge shifts +0.5 line, 0.0 reserve, -0.5 hang_back", abs((e_l - e_0) - 0.5) < 1e-9 and abs((e_r - e_0) + 0.5) < 1e-9)
    notes = {c["id"]: c["note"].lower() for c in wf._station_chips()}
    check("1d _station_chips notes describe morale & death risk", "morale" in notes["station_line"] and "death" in notes["station_line"] and "safe" in notes["station_reserve"] and "morale" in notes["station_rear"])
    war_api.configure(conn); m_res = war_api.war_act(war_api.WarActBody(action="mercy_on"))
    check("1e war_api mercy_on disabled & overview mercy False", not m_res.get("ok") and war_api.war_overview().get("mercy") is False)
    dh = next(((f"tw_w{i}", 732000 + i) for i in range(400) if wf.personal_band(f"tw_w{i}", 732000 + i, pid, "line", False, mercy=False)[0] == "dead"), None)
    check("1f front-line defeat carries active death risk (reserve/rear safe)", dh is not None and wf.personal_band(dh[0], dh[1], pid, "reserve", False, mercy=False)[0] != "dead" and wf.personal_band(dh[0], dh[1], pid, "hang_back", False, mercy=False)[0] != "dead")
    pf.create_cypher(conn, "CREATE (w:WarNode {id: 'tw_war_st', cb: 'border_claim', attacker_title: $t, defender_title: $t, goal_title: $t, claimant_cid: '', started_day: 500, ended_day: 0, status: 'raging', outcome: '', score: 0, tier: 'Count', holy: false, detail: '{}', private: false})", {"t": base_tid})
    wf._act_station(conn, {"mercy": True}, {"war_id": "tw_war_st", "day": 500, "phase": "station"}, "station_line", None)
    w_det = json.loads(_one(conn, "MATCH (w:WarNode {id: 'tw_war_st'}) RETURN w.detail ORDER BY w.id LIMIT 1")[0] or "{}")
    check("1g _act_station records det['station'] onto WarNode.detail", w_det.get("station") == {"day": 500, "place": "line"})

    cat_errs = [p for p in catalog.validate_catalog() if "treasury" in p.lower()]
    p_treas, p_cnt = cp._plan_from("f_5_0", cp.synthetic_manifest(5), {}, None, None, None), cp._plan_from("f_3_1", cp.synthetic_manifest(3), {}, None, None, None)
    t_keys, c_keys = {r["key"] for r in p_treas["rooms"] if r["kind"] == "treasury"}, {r["key"] for r in p_cnt["rooms"] if r["kind"] == "counting"}
    check("2a catalog treasury essential (3,4,5) & Watch Post in treasury / counting fallback",
          catalog.ROOM_CATALOG["treasury"]["essential"] == (3, 4, 5) and not cat_errs and bool(t_keys) and bool(c_keys)
          and any(a["name"] == "Watch Post" and a["room"] in t_keys for a in cp.furniture_positions(p_treas))
          and not any(r["kind"] == "treasury" for r in p_cnt["rooms"]) and any(a["name"] == "Watch Post" and a["room"] in c_keys for a in cp.furniture_positions(p_cnt)))
    check("2b captain patrol posts cover treasury & counting fallback", "treasury" in captain.CASTLE_PATROL_POSTS and "counting" in captain.CASTLE_PATROL_POSTS)

    fort_id = str(fe._seat_fort(conn, base_tid) or "")
    if not tc._fort_rooms(conn, fort_id):
        pf.create_cypher(conn, "CREATE (k:LocationNode {id: 'tw_keep', name: 'Probe Keep', type: 'Structure', blob: '{}'})")
        pf.create_cypher(conn, "CREATE (r1:LocationNode {id: 'tw_hall', name: 'Great Hall', type: 'Room', blob: '{\"room_role\":\"great_hall\"}'})")
        pf.create_cypher(conn, "CREATE (r2:LocationNode {id: 'tw_treas', name: 'Treasury', type: 'Room', blob: '{\"room_role\":\"treasury\"}'})")
        conn.execute("MATCH (f:LocationNode {id: $f}), (k:LocationNode {id: 'tw_keep'}), (r1:LocationNode {id: 'tw_hall'}), (r2:LocationNode {id: 'tw_treas'}) CREATE (f)-[:CONTAINS]->(k), (k)-[:CONTAINS]->(r1), (k)-[:CONTAINS]->(r2)", {"f": fort_id})
    tr0 = tc.treasury_room_for_title(conn, pid, base_tid)
    other_rm = next((r[0] for r in tc._fort_rooms(conn, fort_id) if r[0] != tr0["room_id"]), "")
    conn.execute("MATCH (c:Character {id: $p})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)", {"p": pid, "r": other_rm})
    conn.execute("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) SET t.gold = 0", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 500", {"p": pid}); conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000", {"t": base_tid})
    refused = fe.purse_move(conn, pid, base_tid, "draw", 50)
    check("3a move_coin refused when not in treasury room & non-treasury room has_treasury_chest=False",
          not refused.get("ok") and refused.get("reason") == "not_at_treasury" and tr0["room_name"] in (refused.get("error") or "") and tc.room_treasury_info(conn, pid, other_rm).get("has_treasury_chest") is False)
    conn.execute("MATCH (c:Character {id: $p})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)", {"p": pid, "r": tr0["room_id"]})
    info, ok_draw, ok_dep = tc.room_treasury_info(conn, pid, tr0["room_id"]), fe.purse_move(conn, pid, base_tid, "draw", 50), fe.purse_move(conn, pid, base_tid, "deposit", 20)
    check("3b move_coin succeeds in treasury room & room_treasury_info reports chest", info.get("has_treasury_chest") is True and info.get("player_here") is True and ok_draw.get("purse") == 550 and ok_dep.get("treasury") == 970)
    for tid_m, nm_m, tr_m in (("zz_emp", "Empire Z", "Emperor"), ("mm_king", "Kingdom M", "King"), ("xx_duke", "Duchy X", "Duke"), ("aa_cnt", "County A", "Count")):
        pf.create_cypher(conn, "CREATE (t:TitleNode {id: $id, name: $n, tier: $tr, gold: 100})", {"id": tid_m, "n": nm_m, "tr": tr_m})
        conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $id}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid, "id": tid_m})
    lv = fe.ledger_view(conn, pid); rank_vals = [{"Emperor": 4, "Empire": 4, "King": 3, "Duke": 2, "Count": 1}.get(t["tier"], 0) for t in lv["titles"]]
    check("3c ledger_view sorts titles rank-descending & attaches treasury_room", rank_vals == sorted(rank_vals, reverse=True) and lv["titles"][0]["id"] == "zz_emp" and all("treasury_room" in t for t in lv["titles"]))
    check("3d finance_roads._counties_of honours explicit empty ctx['county_ids']=[]", fr.view(conn, {}, {"id": base_tid, "county_ids": ["fake_c"]}, ctx={"county_ids": []}) == {"counties": []})
    rp = fp.set_policy(conn, pid, "aa_cnt", table="lordly", alms="open", repairs="full", works_auto="pick", first_care="trade", trade_good="grain_sack")
    st_p = fe._load_state(conn); promoted = fp.promote(st_p, "zz_emp"); fe._save_state(conn, st_p)
    p_top, p_sub = fp.policy_of(st_p, "zz_emp", conn=conn), fp.policy_of(st_p, "aa_cnt", conn=conn)
    check("3e OI-3059 household policy edited on Count binds & promotes on top title", rp.get("ok") and promoted and p_top["table"] == "lordly" and p_sub["table"] == "lordly" and p_sub["focus"] == "trade" and p_sub["trade_good"] == "grain_sack" and "aa_cnt" not in (st_p.get("policy_next") or {}))

def main():
    work = tempfile.mkdtemp(prefix="treasury_war_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None); db = conn = None
    try:
        db, conn = ph.open_world(ph.fresh_world(work, ph.resolve_src_db(), "treasury_war_probe")); run(conn)
    finally:
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed"); return 1 if FAILED else 0

if __name__ == "__main__": sys.exit(main())
