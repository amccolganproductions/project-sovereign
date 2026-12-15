"""war_playability_probe.py - Epic W1 end-to-end playability regression suite (run via run_probes.py, 0 skips)."""
import json, os, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db.war_probe import _craft_war, _one, _rows, _set_today, _teleport_player, _today, world_restore, world_snapshot  # noqa: E402

PASS = FAIL = 0

def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1; print(f"  ok    {label}")
    else:
        FAIL += 1; print(f"  FAIL  {label}  {detail}")

def _wipe_wars(conn, we, d0):
    for q in ("MATCH (w:WarNode) DELETE w", "MATCH (h:HostNode) DELETE h",
              "MATCH (:TitleNode)-[r:OCCUPIED_BY]->(:TitleNode) DELETE r",
              "MATCH (:TitleNode)-[r:TRUCE_WITH]->(:TitleNode) DELETE r",
              "MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r",
              "MATCH (:Character)-[r:CLAIM_ON]->(:TitleNode) DELETE r"):
        _rows(conn, q)
    st = we._load_state(conn)
    st.pop("captivity", None); st.pop("leaguer", None); st["cursor"] = d0; we._save_state(conn, st)
    from db import diplomacy as dp, dungeon
    dp.save_state(conn, {"instruments": {}, "recent": {}}); dungeon.save_state(conn, {"p": {}, "banished": {}})
    we._EVAL_CACHE.clear()

def _prep(conn, we, independent=True):
    d0 = _today(conn); _wipe_wars(conn, we, d0)
    pid, ptitles = we._player_and_titles(conn)
    mine = we._player_war_title(conn)[1] or (ptitles[0] if ptitles else "")
    if independent and mine:
        _rows(conn, "MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": mine})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, t.military_strength = 20000", {"t": mine})
    we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    pc = [t for t in ptitles if ctx._title.get(t, ("",))[0] == "Count" and we._county_fort(conn, t)]
    if not pc:
        alt = next(t for t in sorted(ctx._title) if ctx._title[t][0] == "Count" and we._county_fort(conn, t))
        _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": alt})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": alt})
        pc = [alt]; we._EVAL_CACHE.clear(); ctx = we.WarContext(conn, d0)
    p_top, foes = ctx.realm_top(mine), []
    for t in sorted({ctx.realm_top(e) for e in we._evaluators(conn) if not e.startswith("probe_")}):
        if t in (mine, p_top) or not ctx.ruler_of(t) or ctx.ruler_of(t) == pid or ctx.strength(t) <= 0:
            continue
        fc = next((m for m in sorted(ctx.members(t)) if ctx._title.get(m, ("",))[0] == "Count" and we._county_fort(conn, m)), None)
        if fc:
            foes.append((t, fc))
    return {"pid": pid, "mine": mine, "p_county": pc[0], "p_fort": we._county_fort(conn, pc[0]), "foes": foes, "d0": d0}


def section_vassal(conn, we, fe):
    print("A1+D. vassal cb_independence, _siege_fall(yield), war_leaguer & _prog_now")
    from db import captain, finance_sweep as fsw, war_declare as wd, war_leaguer as wl
    fx = _prep(conn, we, independent=False)
    pid, mine, d0 = fx["pid"], fx["mine"], fx["d0"]
    liege = we.WarContext(conn, d0)._liege.get(mine)
    if not liege:
        liege = fx["foes"][0][0]
        conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)",
                     {"a": mine, "b": liege})
        we._EVAL_CACHE.clear()
    lc = we.lawful_causes(conn)
    check("cb_independence reachable for vassal player",
          any(c["cb"] == "cb_independence" and c["def_top"] == liege and c.get("private")
              for c in lc.get("causes") or []), str(lc))
    res = fsw.apply_decision(conn, fe, pid, mine,
                             {"kind": "press_independence", "args": {"def_top": liege}}, by="table")
    check("finance_sweep press_independence matches cb_independence hearing key",
          bool(res.get("ok")) and wd.is_heard(conn, "cb_independence", liege), str(res))

    foe = next(ft for ft, _fc in fx["foes"] if ft != liege)
    war = _craft_war(conn, we, "cb_border_raid", foe, liege, fx["p_county"], "", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), war, "attacker", d0)
    war = next(w for w in we.active_wars(conn) if w["id"] == war["id"])
    det = we._det(war["detail"])
    sg = {"invest_day": d0, "garrison": 100, "supply": 30, "pace": we.SIEGE_PLAYER_PACE, "player": True,
          "stage": "castle", "target_title": fx["p_county"], "target_loc": fx["p_fort"], "can_sortie": True}
    det["siege"] = sg
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
    _teleport_player(conn, pid, fx["p_fort"]); _set_today(conn, d0 + 1)

    stag = (zlib.crc32(war["id"].encode()) + 3) % 7
    sday = next(d for d in range(d0 + 1, d0 + 400)
                if d % 7 == stag and we.h01(f"siege_sortie|{war['id']}|{d}") < we.SIEGE_SORTIE_P)
    orig_cs = captain.can_sortie
    try:
        captain.can_sortie = lambda *a, **k: True; p_t = wl._prog_now(war, sg, sday, conn=conn)
        captain.can_sortie = lambda *a, **k: False; p_f = wl._prog_now(war, sg, sday, conn=conn)
        check("_prog_now advances faster when captain.can_sortie=False", p_f > p_t, f"{p_t} vs {p_f}")
    finally:
        captain.can_sortie = orig_cs

    pchips = {c["label"]: c["id"] for c in (wl.act(conn, "walls_parley").get("scene") or {}).get("chips") or []}
    check("walls_parley maps 'Ask for the terms in writing' to ask_terms",
          pchips.get("Ask for the terms in writing") == "ask_terms", str(pchips))
    ra = wl.act(conn, "ask_terms")
    w_mid = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.detail", {"id": war["id"]})
    check("ask_terms returns confirm card and does NOT surrender",
          ra.get("ok") is True and (ra.get("scene") or {}).get("phase") == "parley_terms"
          and any(c["id"] == "confirm_yield" for c in (ra["scene"].get("chips") or []))
          and w_mid[0] == "raging" and not (we._det(w_mid[1]).get("siege") or {}).get("fallen_day"))

    j_calls, mint_out = [], []
    orig_j, orig_m = we._journal, we._mint_event
    def spy_j(c, who, text, key):
        j_calls.append((who, key)); return orig_j(c, who, text, key)
    def spy_m(c, w, kind, day, text):
        try:
            c.execute("BEGIN TRANSACTION"); c.execute("ROLLBACK"); mint_out.append((kind, True))
        except Exception:
            mint_out.append((kind, False))
        return orig_m(c, w, kind, day, text)
    we._journal, we._mint_event = spy_j, spy_m
    try:
        ry = wl.act(conn, "confirm_yield")
    finally:
        we._journal, we._mint_event = orig_j, orig_m
    w_end = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.detail", {"id": war["id"]})
    sg_end = (we._det(w_end[1]).get("siege") or {}) if w_end else {}
    occ = _one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->(:TitleNode) WHERE o.war_id = $w RETURN o.war_id",
               {"g": fx["p_county"], "w": war["id"]})
    ev = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": f"war_ev_{war['id']}_war_fall_{d0 + 1}"})
    check("vassal confirm_yield surrenders castle only (OCCUPIED_BY, war still raging)",
          ry.get("ok") is True and w_end[0] == "raging" and sg_end.get("how") == "yield"
          and sg_end.get("fallen_day") == d0 + 1 and occ is not None)
    check("_siege_fall(yield) journals with pid and runs _mint_event post-commit",
          any(who == pid and k.startswith("leaguer_fell_") for who, k in j_calls)
          and any(k == "war_fall" and out for k, out in mint_out) and ev is not None)

    c2 = next((fc for ft, fc in fx["foes"] if ft != foe and fc not in (foe, fx["p_county"])), None)
    if not c2:
        ctx_v = we.WarContext(conn, d0)
        c2 = next(t for t in sorted(ctx_v._title)
                  if ctx_v._title[t][0] == "Count" and t not in (foe, fx["p_county"]) and we._county_fort(conn, t))
    fort2 = we._county_fort(conn, c2)
    _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": c2})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"c": pid, "t": c2})
    det["siege"] = {"invest_day": d0, "garrison": 80, "supply": 25, "pace": we.SIEGE_PLAYER_PACE,
                    "player": True, "stage": "castle", "target_title": c2, "target_loc": fort2}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war["id"], "d": json.dumps(det)})
    pw, _pd, psg = wl._player_siege(conn)
    check("multi-county _player_siege recognizes secondary fort siege",
          bool(pw and psg) and pw["id"] == war["id"] and psg.get("target_loc") == fort2)


def section_cbs_and_sides(conn, we, fx):
    print("A2+B+C. non-shadowing CBs, own-war sides & _muster_days")
    from db import dungeon, war_field as wf
    pid, mine, d0, (foe, foe_c) = fx["pid"], fx["mine"], fx["d0"], fx["foes"][0]
    raid_c = next((c for c in we.lawful_causes(conn).get("causes") or [] if c["cb"] == "cb_border_raid"), None)
    if not raid_c:
        b_top, b_goal = foe, foe_c
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:BORDERS]->(b)",
                     {"a": we._county_of(conn, fx["p_fort"]), "b": we._county_of(conn, we._county_fort(conn, b_goal))})
    else:
        b_top, b_goal = raid_c["def_top"], next((fc for ft, fc in fx["foes"] if ft == raid_c["def_top"]), raid_c["def_top"])
    for _ft, goal in [(b_top, b_goal)] + [(ft, fc) for ft, fc in fx["foes"] if ft != b_top][:5]:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, expires_day: $e}]->(t)",
                     {"c": pid, "t": goal, "d": d0, "e": d0 + 365})
    we._EVAL_CACHE.clear()
    causes = we.lawful_causes(conn).get("causes") or []
    check("cb_border_raid does not shadow cb_claim on bordering neighbor",
          {"cb_border_raid", "cb_claim"} <= {c["cb"] for c in causes if c["def_top"] == b_top})
    check("lawful_causes returns more than 4 causes (global cap lifted)", len(causes) > 4, f"len={len(causes)}")
    for i in range(we.MAX_CONCURRENT_WARS):
        conn.execute(
            "CREATE (w:WarNode {id: $id, cb: 'cb_border_raid', attacker_title: $a, defender_title: $b, "
            "goal_title: $b, claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', outcome: '', "
            "score: 0, tier: 'B', holy: false, detail: '{}', private: false})",
            {"id": f"probe_cap_w_{i}", "a": f"probe_a_{i}", "b": f"probe_b_{i}", "d": d0})
    lc_cap = we.lawful_causes(conn)
    check("player exempt from MAX_CONCURRENT_WARS=4", lc_cap.get("eligible") is True and bool(lc_cap.get("causes")))

    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 8000", {"t": foe})
    for side_exp in ("attacker", "defender"):
        _wipe_wars(conn, we, d0)
        atk, dfd, goal = (mine, foe, foe_c) if side_exp == "attacker" else (foe, mine, fx["p_county"])
        war = _craft_war(conn, we, "cb_claim", atk, dfd, goal, pid, d0)
        ctx = we.WarContext(conn, d0)
        we._complete_muster(conn, ctx, war, "attacker", d0); we._complete_muster(conn, ctx, war, "defender", d0)
        war = next(w for w in we.active_wars(conn) if w["id"] == war["id"])
        det = we._det(war["detail"])
        check(f"{side_exp}: player_war_side & war_field._player_side match",
              we.player_war_side(conn, war) == side_exp and wf._player_side(conn, war, det) == side_exp)
        _r, wp, sp = wf._player_side_rep(conn, war, {**det, "battle": {"step": 8}})
        _r, wn, sn = wf._player_side_rep(conn, war, {**det, "battle": {"step": -8}})
        check(f"{side_exp}: _player_side_rep has no win/loss inversion",
              sp == side_exp and sn == side_exp and wp == (side_exp == "attacker") and wn == (side_exp == "defender"))
        cname = wf._commander_name(conn, war, det)
        exp_cmd = (we._det(we._hosts_of(conn, war["id"])[side_exp]["detail"]).get("commander_name") or "").strip()
        check(f"{side_exp}: _commander_name reads own host commander", bool(cname) and (not exp_cmd or exp_cmd in cname))
        dday = next(d for d in range(d0, d0 + 200) if we.h01(f"field_downed|{war['id']}|{d}") < wf.FIELD_DOWNED_CHANCE)
        downed = wf._pick_downed(
            conn, war, {"day": dday, "fates": [("c_atk", "Sir Atk", "knight", "attacker", "dead"),
                                               ("c_def", "Sir Def", "knight", "defender", "dead")]}, det)
        check(f"{side_exp}: _pick_downed selects own side's fallen",
              bool(downed) and downed["cid"] == ("c_atk" if side_exp == "attacker" else "c_def"))
        bw, bh = wf.bless_target_host(conn)
        check(f"{side_exp}: bless_target_host targets player's host", bool(bw and bh) and bh["owner_title"] == mine)
        pf = we._player_facts({**det, "oration": {"day": d0, "band": "rousing"},
                               "present": {"day": d0}}, d0, conn=conn, war=war)
        check(f"{side_exp}: _player_facts applies own-war oration, presence & side",
              pf.get("side") == side_exp and pf.get("oration") == "rousing" and pf.get("present") is True)
        st = we._load_state(conn)
        wf._captivity_begin(conn, war, d0, st)
        check(f"{side_exp}: _captivity_begin captures to foe (never self)",
              (st.get("captivity") or {}).get("captor_top") == foe and bool(dungeon.edge_of(conn, pid)))
        dungeon.release(conn, pid, "probe", d0)
        st2 = {}
        wf._captivity_begin(conn, war, d0, st2, captor=mine)
        check(f"{side_exp}: _captivity_begin refuses self-capture",
              not st2.get("captivity") and not dungeon.edge_of(conn, pid))

    _wipe_wars(conn, we, d0)
    war = _craft_war(conn, we, "cb_claim", mine, foe, foe_c, pid, d0)
    orig = we._county_adders
    we._county_adders = lambda c, t: {"muster_days": -7} if t == mine else orig(c, t)
    try:
        md = we._muster_days(conn, "attacker", mine)
        check("_muster_days shaves days off MUSTER_DAYS_ATK", md == max(7, we.MUSTER_DAYS_ATK - 7) < we.MUSTER_DAYS_ATK)
        we._run_day(conn, d0 + md, True, [], we._load_state(conn))
        check("_run_day musters non-raid host on _muster_days deadline",
              _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.id", {"id": f"host_{war['id']}_{mine}"}) is not None)
    finally:
        we._county_adders = orig


def section_capture_peace_api_succ(conn, we, fx):
    print("E+G+H+F. capture sync, peace_terms, war_api, host_orders, matters & on_succession")
    import move_engine, war_api
    from db import (departure, dungeon, econ, heir_travel, host_orders, manpower, matters,
                    peace_terms as pt, raid_burn, town_growth as tg, town_plots, war_leaguer as wl)
    pid, mine, d0, (foe, foe_c) = fx["pid"], fx["mine"], fx["d0"], fx["foes"][0]
    _wipe_wars(conn, we, d0)
    ff = we._county_fort(conn, foe) or ""
    cap_top = foe if (_one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": ff}) or [""])[0] == "Fortification" else foe_c
    _teleport_player(conn, pid, fx["p_fort"])
    move_engine._get_locations = None
    locs, move_engine._ward[0], order, notes = {pid: fx["p_fort"]}, fx["p_fort"], [], []
    orig_td, orig_pl = departure.teardown_player_scene, heir_travel.place_player_headless
    departure.teardown_player_scene = lambda c, who, **kw: (order.append(("td", locs.get(pid))), notes.append(kw.get("note")), orig_td(c, who, **kw))[2]
    heir_travel.place_player_headless = lambda *a, **kw: (order.append(("pl", None)), orig_pl(*a, **kw))[1]
    try:
        ok = dungeon.capture(conn, pid, cap_top, d0, "war", war_id="probe_e", locations=locs)
    finally:
        departure.teardown_player_scene, heir_travel.place_player_headless = orig_td, orig_pl
    loc_row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": pid})
    check("dungeon.capture tears down before placement, syncs locations & clears ward",
          ok is True and locs[pid] != fx["p_fort"] and bool(loc_row) and locs[pid] == loc_row[0]
          and move_engine._ward[0] == "" and order == [("td", fx["p_fort"]), ("pl", None)], str(order))
    dungeon.release(conn, pid, "probe", d0)
    ws = _craft_war(conn, we, "cb_border_raid", cap_top, mine, fx["p_county"], "", d0)
    order.clear(); notes.clear(); _teleport_player(conn, pid, fx["p_fort"])
    departure.teardown_player_scene = lambda c, who, **kw: (order.append("td"), notes.append(kw.get("note")), orig_td(c, who, **kw))[2]
    heir_travel.place_player_headless = lambda *a, **kw: (order.append("pl"), orig_pl(*a, **kw))[1]
    try:
        sc = wl.sally_capture(conn, ws, d0, we._load_state(conn))
    finally:
        departure.teardown_player_scene, heir_travel.place_player_headless = orig_td, orig_pl
    check("sally_capture runs single teardown-before-placement with sally note",
          bool(sc and sc.get("captive")) and order == ["td", "pl"]
          and notes == ["the lord was taken at the lines"], f"{sc} {order} {notes}")
    dungeon.release(conn, pid, "probe", d0)

    _wipe_wars(conn, we, d0)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999", {"t": foe})
    ctx = we.WarContext(conn, d0)
    wid = we._declare_war(conn, ctx, "cb_border_raid", mine, foe, {"goal_title": foe_c, "claimant_cid": ""}, d0, [], raid=True)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging'", {"id": wid})
    war = next(w for w in we.active_wars(conn) if w["id"] == wid)
    at, dt = pt.allowed_terms(conn, war, "attacker"), pt.allowed_terms(conn, war, "defender")
    g_opt = next((t["options"] for t in dt if t["id"] == "gold"), [])
    ops = pt.ops_for(war, "defender", ["gold:20"])
    check("stamped raid exposes raid_loot (no uncapped gold) and caps defender gold",
          any(t["id"] == "raid_loot" for t in at) and not any(t["id"] == "gold" for t in at)
          and [o["pct"] for o in g_opt] == list(pt.RAID_GOLD_PCTS) and ops[0].get("cap_x") == pt.RAID_GOLD_CAP_X)
    orig_cb = pt.ruler_mind.choose_binary
    pt.ruler_mind.choose_binary = lambda *a, **k: {"held": True, "accept": False}
    try:
        res = pt.offer(conn, wid, [], via="present")
    finally:
        pt.ruler_mind.choose_binary = orig_cb
    check("via='present' async hold returns pending=True (not refused)",
          res.get("ok") is True and res.get("pending") is True and res.get("status") == "pending"
          and res.get("outcome") == "pending" and res.get("accepted") is False, str(res))

    _wipe_wars(conn, we, d0)
    war_api.configure(conn)
    wh = _craft_war(conn, we, "cb_claim", mine, foe, foe_c, pid, d0, status="herald")
    mw_h = war_api.war_overview().get("my_wars") or []
    check("war_api my_wars includes player's 'herald' war with status='herald'",
          any(m["war_id"] == wh["id"] and m.get("status") == "herald" for m in mw_h), str(mw_h))
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging'", {"id": wh["id"]})
    wh = next(w for w in we.active_wars(conn) if w["id"] == wh["id"])
    we._complete_muster(conn, ctx, wh, "attacker", d0); we._complete_muster(conn, ctx, wh, "defender", d0)
    _teleport_player(conn, pid, we._county_fort(conn, foe_c))
    ov_r = war_api.war_overview(); yp = ov_r.get("your_part") or {}
    check("war_api own-war your_part exposes front/can_bless and my_wars status='raging'",
          yp.get("war_id") == wh["id"] and (yp.get("front") or {}).get("war_id") == wh["id"]
          and yp.get("can_bless") is True
          and any(m["war_id"] == wh["id"] and m.get("status") == "raging" for m in ov_r.get("my_wars") or []), str(yp))
    check("host_orders.card() exposes non-empty target_loc", bool(host_orders.card(conn, wh, "attacker").get("target_loc")))

    cid = manpower.county_of_title(conn, fx["p_county"])
    sid = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                     "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1", {"c": cid})[0]
    with town_plots._guard():
        b = tg._blob(conn, sid); b["v"] = 2
        b.setdefault("plots", [{"id": 0, "kind": "house", "state": "burnt"}])
        b[tg.BLOB_REBUILD] = {"0": {"need": 2.0, "have": 0.0, "start": d0, "last": d0, "done": 0.0, "fam": []}}
        tg._set_blob(conn, sid, b)
    est = econ.load(conn)
    est.setdefault("counties", {}).setdefault(cid, {}).setdefault("stock", {})["timber_load"] = 10.0
    econ.save(conn, est); matters.bump_epoch()
    rm = next((m for m in matters.docket(conn, pid) if m.get("id") == f"rebuild:{sid}"), None)
    vids = [v["id"] for v in (rm or {}).get("verbs") or []]
    check("matters surfaces raid_rebuild with grant_timber & refuse_timber",
          rm is not None and "grant_timber" in vids and "refuse_timber" in vids)
    ar = matters.act(conn, pid, f"rebuild:{sid}", "grant_timber")
    check("matters resolves raid_rebuild grant_timber cleanly",
          ar.get("ok") is True and not raid_burn.pending_timber(conn, sid), str(ar))

    _wipe_wars(conn, we, d0)
    foe_r = we.WarContext(conn, d0).ruler_of(foe)
    w1 = _craft_war(conn, we, "cb_claim", mine, foe, foe_c, foe_r, d0)
    we.on_succession(conn, foe_r, [], d0 * 1440 + 600)
    check("on_succession ends cb_claim white when claimant dies",
          _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome", {"id": w1["id"]}) == ["ended", "white"]
          and _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": f"war_ev_{w1['id']}_war_invalidated_{d0}"}) is not None)
    w2 = _craft_war(conn, we, "cb_excommunicated", mine, foe, foe_c, "", d0)
    we.on_succession(conn, foe_r, [{"title_id": foe, "via": "blood"}], d0 * 1440 + 600)
    check("on_succession ends cb_excommunicated white when target dies",
          _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome", {"id": w2["id"]}) == ["ended", "white"])
    w3 = _craft_war(conn, we, "cb_border_raid", mine, foe, foe_c, "", d0)
    _rows(conn, "MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": foe})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": foe})
    we.on_succession(conn, foe_r, [{"title_id": foe, "via": "blood"}], d0 * 1440 + 600)
    check("on_succession ends war white on same-ruler merger",
          _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome", {"id": w3["id"]}) == ["ended", "white"])


def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    from db import death_engine, drama_engine, finance_engine, war_engine as we
    for fn in (drama_engine.ensure_schema, death_engine.ensure_schema,
               finance_engine.ensure_schema, finance_engine.ensure_money_scale):
        fn(conn)
    we._configured["done"] = False; we.configure(conn)
    snap = world_snapshot(conn)
    section_vassal(conn, we, finance_engine)
    world_restore(conn, snap); we._configured["done"] = False
    fx = _prep(conn, we, independent=True)
    section_cbs_and_sides(conn, we, fx)
    section_capture_peace_api_succ(conn, we, fx)
    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
