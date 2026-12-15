"""Player-title risings (OI-2281), deposed relocation (OI-2285) & §6.2 instrument probe.
Run: backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe player_risings_probe
"""
import datetime, json, os, shutil, sys, tempfile

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py"); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []

def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))

def rows(conn, q, p=None): return ph.rows(conn, q, p)
def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None

def _today(conn):
    g = one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
    d = g.date() if hasattr(g, "date") else g
    return d, d.toordinal()

def _give_claim(conn, cid, tid, d_ord, kind="succession"):
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": cid, "t": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: $k, since_day: $d, expires_day: $e}]->(t)",
                 {"c": cid, "t": tid, "k": kind, "d": int(d_ord), "e": int(d_ord) + 3650})

def _find_candidate(conn, r, ptop, tier, d, d_ord, *, landed):
    from db import lieges
    holdings = r._holdings(conn)
    cids = [x[0] for x in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")]
    ok = r.eligible(conn, cids, ptop, tier, d, d_ord, holdings, realm_top=lieges.realm_top_title(conn, ptop))
    return next((c for c in sorted(ok) if bool((holdings.get(c) or {}).get("titles")) == landed), None)

def _prep_hot(conn, fe, ptop, p_counties, *, d_ord=0, unrest=90, block_claim_pid=None):
    st = fe._load_state(conn)
    st.pop("player_rising", None); st.pop("risings_month", None)
    st["risings_marks"] = {"claim": ({block_claim_pid: d_ord} if block_claim_pid else {}), "rise": {}}
    st.setdefault("pressure", {})[ptop] = {"v": 95.0, "m": "", "above": 5, "u3": {}, "fam": [], "dread": 0.0}
    for ct in p_counties: st.setdefault("unrest", {})[ct] = unrest
    return st

def _run_forced_month(conn, r, we, st, d, d_ord):
    real_h01, real_wars = r.h01, we._tops_at_war
    r.h01 = lambda k: 0.0; we._tops_at_war = lambda w: set()
    try: return r.month_step(conn, st, d, d_ord, econ={})
    finally: r.h01, we._tops_at_war = real_h01, real_wars

def _stage_crisis(conn, fe, rid, tid, cl, d_ord, *, stakes_all=True):
    st = fe._load_state(conn)
    st["player_rising"] = {"id": rid, "kind": "claimant", "title_id": tid, "title_name": "Seat", "county_id": "", "county_name": "",
                           "claimant_id": cl, "claimant_name": "Claimant", "opened_day": d_ord, "deadline_day": d_ord + 16,
                           "pressure": 80, "unrest": 50, "stakes_all": stakes_all}
    fe._save_state(conn, st)

def section_a_to_f(conn):
    from db import diplomacy as dp, finance_engine as fe, lieges, npc_debt, post_engine as pe, regency_rule, risings as r, titles as tm, war_engine as we
    fe.ensure_schema(conn); we.ensure_schema(conn); dp.ensure_schema(conn)
    pid, ptop = lieges.player_id(conn), lieges.top_title(conn, lieges.player_id(conn))
    pheld = r._holdings_of(conn, pid)
    p_tier = next(tr for t, tr in pheld if t == ptop)
    p_counties = [t for t, tr in pheld if tr == "Count"]
    d0, d0_ord = _today(conn)
    d1 = datetime.date(d0.year + (d0.month // 12), (d0.month % 12) + 1, 1); d1_ord = d1.toordinal()

    # A. Player pressure & player_pressure_info
    print("A. player pressure & snapshot")
    st = {"unrest": {ct: 80 for ct in p_counties}, "arrears": {ptop: 3}, "pressure": {}, "tidings": []}
    check("_player_debt_status sees bankrupt on 3 arrears", r._player_debt_status(st, ptop, pid) == npc_debt.BANKRUPT)
    r.month_step(conn, st, d1, d1_ord, econ={})
    check("player top title gains pressure record", ptop in st["pressure"] and st["pressure"][ptop]["v"] > 0, str(st["pressure"].get(ptop)))
    info = r.player_pressure_info(conn, st)
    check("player_pressure_info Contract A shape",
          {"pressure", "top_tid", "top_name", "liege_bankrupt", "liege_name", "liege_tid"} <= set(info)
          and info["top_tid"] == ptop and info["pressure"] > 0, str(info))

    # B. Liege bankruptcy notice + catch-up age gate
    print("B. liege bankruptcy notice & age gate")
    lcid = lieges.lieges_of(conn).get(pid); ltop = lieges.top_title(conn, lcid) if lcid else ""
    if lcid and ltop:
        st_b = {"unrest": {}, "pressure": {}, "tidings": [], "npc_debt": {ltop: {"status": npc_debt.BANKRUPT, "bk_since": d0_ord, "debt": 9000}}}
        n0 = len([l for l in pe.all_letters(conn) if l.get("recipient_cid") == pid])
        r.month_step(conn, st_b, d0, d0_ord, econ={})
        n1 = len([l for l in pe.all_letters(conn) if l.get("recipient_cid") == pid])
        check("liege bankruptcy sends letter + tiding", n1 == n0 + 1 and any("receivership" in t for t in st_b["tidings"]), f"{n0}->{n1}")
        check("player_pressure_info reports liege_bankrupt=True", r.player_pressure_info(conn, st_b)["liege_bankrupt"] is True)
        r.month_step(conn, st_b, d1, d1_ord, econ={})
        n2 = len([l for l in pe.all_letters(conn) if l.get("recipient_cid") == pid])
        check("liege bankruptcy notice is idempotent", n2 == n1, f"{n1}->{n2}")
        st_old = {"unrest": {}, "pressure": {}, "tidings": [], "npc_debt": {ltop: {"status": npc_debt.BANKRUPT, "bk_since": d0_ord - 40, "debt": 9000}}}
        r.month_step(conn, st_old, datetime.date.fromordinal(d0_ord - 30), d0_ord - 30, econ={})
        n3 = len([l for l in pe.all_letters(conn) if l.get("recipient_cid") == pid])
        check("old catch-up month skips liege bankruptcy letter", n3 == n2 and any("receivership" in t for t in st_old["tidings"]), f"{n2}->{n3}")
    else:
        check("world has direct liege for player (skipped)", True)

    # C. Unlanded claimant crisis + rising_warning + §6.2 diplomacy rising_demand
    print("C. unlanded claimant crisis & §6.2 rising_demand")
    unlanded = _find_candidate(conn, r, ptop, p_tier, d0, d0_ord, landed=False)
    check("found eligible unlanded contender", bool(unlanded))
    _give_claim(conn, unlanded, ptop, d0_ord)
    p_place = pe.place_of_char(conn, pid)
    if p_place: tm.move_residence(conn, unlanded, p_place)
    st_c = _prep_hot(conn, fe, ptop, p_counties)
    holds_before = sorted(r._holdings_of(conn, pid))
    _run_forced_month(conn, r, we, st_c, d0, d0_ord); fe._save_state(conn, st_c)
    check("month_step never transfers player titles headlessly", sorted(r._holdings_of(conn, pid)) == holds_before)
    cur = r.active_player_rising(conn)
    check("active_player_rising returns Contract A claimant dict",
          bool(cur) and cur["kind"] == "claimant" and cur["claimant_id"] == unlanded
          and cur["verbs"] == ["crush_rising", "concede_rising", "yield_crown"] and 14 <= cur["deadline_day"] - cur["opened_day"] <= 21, str(cur))
    inst_id = (st_c.get("player_rising") or {}).get("inst_id") or ""
    pend_ids = [p["inst_id"] for p in dp.pending_for(conn, pid)]
    check("§6.2 rising_demand instrument delivered in_person & pending", bool(inst_id) and inst_id in pend_ids, f"{inst_id} in {pend_ids}")
    ans = dp.answer(conn, inst_id, "concede_rising", day_ord=d0_ord)
    check("answering via diplomacy.answer closes BOTH instrument and player_rising",
          ans.get("ok") is True and r.active_player_rising(conn) is None and dp.load_state(conn)["instruments"][inst_id]["state"] == "answered"
          and "succession" not in ans and "game_over" not in ans, str(ans))

    # D. Claimant crush win + Popular revolt (2 verbs, yield_crown refused, deadline ravage without deposition)
    print("D. crush win & popular revolt")
    _give_claim(conn, unlanded, ptop, d0_ord)
    _stage_crisis(conn, fe, f"rising_{ptop}_{d0_ord}", ptop, unlanded, d0_ord)
    real_h01 = r.h01; r.h01 = lambda k: 0.0
    try: cr = r.answer_player_rising(conn, pid, "crush_rising", d_ord=d0_ord)
    finally: r.h01 = real_h01
    cl_left = rows(conn, "MATCH (:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) RETURN t.id", {"c": unlanded, "t": ptop})
    check("crush_rising win strikes claim and keeps titles", cr.get("ok") and cr.get("outcome") == "crushed" and not cl_left, str(cr))

    conn.execute("MATCH (:Character)-[cl:CLAIM_ON]->(t:TitleNode) WHERE t.id IN $ts DELETE cl", {"ts": [t for t, _ in pheld]})
    st_p = _prep_hot(conn, fe, ptop, p_counties, d_ord=d0_ord, unrest=92, block_claim_pid=pid)
    _run_forced_month(conn, r, we, st_p, d0, d0_ord); fe._save_state(conn, st_p)
    pop = r.active_player_rising(conn)
    pop_demands = [p for p in dp.pending_for(conn, pid) if p.get("kind") == "rising_demand"]
    check("popular revolt stages with 2 verbs (no yield_crown) and no rising_demand instrument",
          bool(pop) and pop["kind"] == "popular" and pop["verbs"] == ["crush_rising", "concede_rising"] and not pop_demands,
          f"pop={pop} demands={pop_demands}")
    check("popular revolt refuses yield_crown", r.answer_player_rising(conn, pid, "yield_crown", d_ord=d0_ord).get("ok") is False)
    check("daily_player_rising no-ops before deadline", r.daily_player_rising(conn, pop["opened_day"] + 1) is None)
    lap = r.daily_player_rising(conn, pop["deadline_day"])
    check("popular deadline lapse ravages without deposing player",
          bool(lap) and lap.get("outcome") == "popular_ravaged" and sorted(r._holdings_of(conn, pid)) == holds_before and r.active_player_rising(conn) is None, str(lap))

    # E. Landed contender -> real war_engine war (private=True if same realm)
    print("E. landed contender declares war")
    landed = _find_candidate(conn, r, ptop, p_tier, d0, d0_ord, landed=True)
    if landed:
        _give_claim(conn, landed, ptop, d0_ord)
        st_w = _prep_hot(conn, fe, ptop, p_counties, d_ord=d0_ord, block_claim_pid=pid)
        out_w = _run_forced_month(conn, r, we, st_w, d0, d0_ord)
        wid = next((x.get("war_id") for x in out_w["risings"] if x.get("war_id")), "")
        wrow = one(conn, "MATCH (w:WarNode {id: $w}) RETURN w.cb, w.defender_title, w.private", {"w": wid}) if wid else None
        check("landed contender declares real private war, no crisis card",
              bool(wrow) and wrow[0] in ("cb_claim", "cb_succession") and wrow[1] == ptop and bool(wrow[2]) and not st_w.get("player_rising"), f"wid={wid} wrow={wrow}")
    else:
        check("landed peer contender present (skipped)", True)

    # F. Minor-player regency never chooses yield_crown
    print("F. minor-player regent resolution")
    officer = r._player_officer(conn, pid) or unlanded
    _stage_crisis(conn, fe, f"rising_reg_{ptop}_{d0_ord}", ptop, unlanded, d0_ord)
    real_rules = regency_rule.rules
    regency_rule.rules = lambda c, cid=None: {"ruler_cid": pid, "regent_cid": officer}
    r.h01 = lambda k: 0.0
    try: reg_res = r.daily_player_rising(conn, d0_ord + 1)
    finally: regency_rule.rules, r.h01 = real_rules, real_h01
    check("minor regent auto-resolves without yield_crown",
          bool(reg_res) and reg_res.get("ok") and reg_res.get("outcome") in ("conceded", "crushed"), str(reg_res))
    regency_rule.tell_digest(conn, d0_ord + 1, final=True)
    rec_rr = regency_rule.recent(conn)
    check("regency_rule.note_initiative logs prose rising line attributed to regent",
          any(x.get("cid") == officer and x.get("name") != "one of the household"
              and "answered the rising" in str(x.get("line") or "") for x in rec_rr), str(rec_rr))

def section_g_to_i(conn):
    from db import finance_engine as fe, houses, lieges, plot_depose, risings as r, titles as tm
    fe.ensure_schema(conn)
    pid = lieges.player_id(conn); d0, d0_ord = _today(conn); ptop = lieges.top_title(conn, pid)
    prim_ct = tm.primary_seat(conn, pid)[0] or ptop
    other_ct = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) WHERE c.id <> $p AND t.id <> $pt RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid, "pt": prim_ct})[0]
    tm.transfer(conn, other_ct, pid, "grant", d0_ord)
    unlanded = _find_candidate(conn, r, ptop, "Count", d0, d0_ord, landed=False)

    # G. Subordinate county stakes & relocate_player_seat
    print("G. multi-county primary loss & relocate_player_seat")
    old_loc = one(conn, "MATCH (:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    _stage_crisis(conn, fe, f"rising_sub_{prim_ct}_{d0_ord}", prim_ct, unlanded, d0_ord, stakes_all=False)
    res_g = r.answer_player_rising(conn, pid, "yield_crown", d_ord=d0_ord)
    rem_ids = [t for t, _ in r._holdings_of(conn, pid)]
    new_loc = one(conn, "MATCH (:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    check("subordinate yield loses only primary county, keeps other, relocates seat",
          res_g.get("ok") and prim_ct not in rem_ids and other_ct in rem_ids and res_g.get("moved") is True
          and res_g.get("succession") is None and res_g.get("game_over") is None and new_loc != old_loc, f"{res_g} loc {old_loc}->{new_loc}")

    # H. Top-title deposition via diplomacy.answer -> succession payload directly + OI-2285 role strip & seekers
    print("H. deposition succession via diplomacy.answer & OI-2285 relocation")
    from db import diplomacy as dp
    dp.ensure_schema(conn); r.register_kinds()
    pr = one(conn, "MATCH (c:Character {id: $p}) RETURN c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false)", {"p": pid})
    p_house = houses.house_of_row(pr[1], pr[0], bool(pr[2]), True)
    kinsman = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id <> $p AND c.id <> $u AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid, "u": unlanded})[0]
    conn.execute("MATCH (c:Character {id: $k}) SET c.dynasty = $d, c.is_noble = true", {"k": kinsman, "d": pr[1] or p_house})
    cur_top = lieges.top_title(conn, pid)
    _stage_crisis(conn, fe, f"rising_top_{cur_top}_{d0_ord}", cur_top, unlanded, d0_ord, stakes_all=True)
    inst_h = dp.send(conn, "rising_demand", unlanded, pid,
                     {"rising_id": f"rising_top_{cur_top}_{d0_ord}", "kind": "claimant", "title_id": cur_top, "claimant_id": unlanded, "summary": "Yield the seat."},
                     d0_ord, to_title=cur_top, immediate=True)
    res_h = dp.answer(conn, inst_h["id"], "yield_crown", day_ord=d0_ord)
    old_roles = [str(x) for x in ((one(conn, "MATCH (c:Character {id: $p}) RETURN c.roles", {"p": pid}) or [[]])[0] or [])]
    check("yield_crown via diplomacy.answer returns succession directly with non-empty titles",
          res_h.get("ok") and bool(res_h.get("succession")) and bool(res_h["succession"]["epitaph"]["titles"]) and lieges.player_id(conn) == kinsman, str(res_h))
    check("deposed ex-player loses ruler roles & joins seekers (OI-2285)",
          not any(rl in r._RULER_ROLES for rl in old_roles) and pid in (fe._load_state(conn).get("seekers") or {}), str(old_roles))

    # I. plot_depose delegation -> heir.on_player_deposed game_over (no house rulers left)
    print("I. plot_depose delegation & game_over path")
    new_pid = lieges.player_id(conn); top2 = lieges.top_title(conn, new_pid)
    conn.execute("MATCH (c:Character) WHERE c.id <> $p SET c.dynasty = 'OtherHouse'", {"p": new_pid})
    conn.execute("MATCH (c:Character {id: $p}) SET c.dynasty = 'SoleHouse'", {"p": new_pid})
    usurper2 = one(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"p": new_pid})[0]
    plot = {"id": "plot_probe_depose", "target_id": new_pid, "detail_obj": {"claimant_cid": usurper2, "title_id": top2}}
    dep = plot_depose.enact_deposition(conn, plot, d0_ord)
    check("plot_depose delegates to heir.on_player_deposed -> game_over with non-empty titles",
          dep.get("ok") and dep.get("succession") is None and bool(dep.get("game_over")) and bool(dep["game_over"].get("titles")), str(dep))

def main():
    work = tempfile.mkdtemp(prefix="player_risings_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src): check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "pr_a_f"))
            section_a_to_f(conn); ph.close_world(db, conn); db = conn = None
            db, conn = ph.open_world(ph.fresh_world(work, src, "pr_g_i"))
            section_g_to_i(conn)
    except Exception as e:
        import traceback; traceback.print_exc(); check("probe ran without crashing", False, str(e))
    finally:
        if db is not None: ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED: print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1 if FAILED else 0)

if __name__ == "__main__":
    main()
