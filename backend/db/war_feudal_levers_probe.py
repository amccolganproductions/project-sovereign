"""war_feudal_levers_probe.py — End-to-end verification of Batch 2 feudal war levers:
alliances.call_p / blackmail sit-out / mid-war pact recall, diplomacy sow_discord &
suborn_vassal (player + AI), ally solvency morale parity, excommunicated & blackmail
muster refusal, mid-war vassal fracture recall, opportunistic second-front wars,
wartime rising exception, and symmetric Peace of God in player lawful_causes.

Run via run_probes.py on a pristine world copy:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe war_feudal_levers_probe
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import (  # noqa: E402
    alliances as al,
    blackmail as bm,
    deeds,
    diplomacy as dp,
    finance_engine as fe,
    manpower as mp,
    officer_missions as om,
    plot_depose as pd,
    realm_knowledge as rk,
    religion_engine as re_eng,
    risings,
    war_engine as we,
    world_paths,
)

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def get_rel(conn, table, a, b):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(r[0]) if r and r[0] is not None else 0


def set_rel(conn, table, a, b, val):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) CREATE (x)-[:{table} {{score: $s}}]->(y)",
                 {"a": a, "b": b, "s": int(val)})


def clear_wars(conn):
    conn.execute("MATCH (w:WarNode) WHERE w.status <> 'ended' SET w.status = 'ended', w.outcome = 'white'")
    conn.execute("MATCH (h:HostNode) WHERE h.state <> 'disbanded' SET h.state = 'disbanded'")
    conn.execute("MATCH (:TitleNode)-[tr:TRUCE_WITH]->(:TitleNode) DELETE tr")


def bond(conn, ra, rb):
    for x, y in ((ra, rb), (rb, ra)):
        conn.execute("MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(b:Character {id: $b}) DELETE m", {"a": x, "b": y})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": x, "b": y})
    al.invalidate()


def unbond(conn, ra, rb):
    for x, y in ((ra, rb), (rb, ra)):
        conn.execute("MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(b:Character {id: $b}) DELETE m", {"a": x, "b": y})
    al.invalidate()


def make_war(conn, atk, dfd, d0, cb="cb_claim", status="raging", score=0, claimant=""):
    ctx = we.WarContext(conn, d0)
    goal = next((t for t in ctx.members(dfd) if ctx._title.get(t, ("",))[0] == "Count"), dfd)
    wid = we._declare_war(conn, ctx, cb, atk, dfd, {"goal_title": goal, "claimant_cid": claimant}, d0, [])
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = $s, w.score = $sc", {"id": wid, "s": status, "sc": int(score)})
    return next(w for w in we.active_wars(conn) if w["id"] == wid)


def run(conn):
    dp.ensure_schema(conn)
    al.ensure_schema(conn)
    deeds.ensure_schema(conn)
    fe.ensure_schema(conn)
    rk.ensure_schema(conn)
    we._configured["done"] = False
    we.configure(conn)
    d0 = dp._today(conn)
    pid = dp.player_id(conn)
    ptop = al.top_of(conn, pid)
    check("0. substrate: player & top title", bool(pid and ptop), f"{pid} {ptop}")
    if not (pid and ptop):
        return

    # Make player independent and locate 4 distinct independent AI realms + 1 AI liege with sworn vassal
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": ptop})
    we._EVAL_CACHE.clear()
    ctx0 = we.WarContext(conn, d0)

    liege_pair = None
    for vt, lt in sorted(ctx0._liege.items()):
        rv, rl = ctx0.ruler_of(vt), ctx0.ruler_of(lt)
        if rv and rl and rv != rl and rv != pid and rl != pid and not ctx0.is_demesne(vt) and lt == ctx0.realm_top(lt):
            if ctx0.strength(vt) > 0 and ctx0.strength(lt) > 0:
                liege_pair = (lt, vt, rl, rv)
                break
    check("0b. found AI liege + sworn vassal pair", liege_pair is not None, str(liege_pair))
    if not liege_pair:
        return
    L_TOP, V_TOP, R_LIEGE, R_VAS = liege_pair

    tops, seen_r = [], {pid, R_LIEGE, R_VAS}
    for e in sorted(we._evaluators(conn)):
        r = ctx0.ruler_of(e)
        if e in (ptop, L_TOP, V_TOP) or not r or r in seen_r or al.realm_key(conn, e) != e or ctx0.strength(e) <= 0:
            continue
        if e != ctx0.realm_top(e):
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": e})
        tops.append(e)
        seen_r.add(r)
        if len(tops) >= 4:
            break
    we._EVAL_CACHE.clear()
    check("0c. found 4 distinct independent AI realms", len(tops) >= 4, str(tops))
    if len(tops) < 4:
        return
    B, C, D, E = tops[:4]
    R = {ptop: pid, L_TOP: R_LIEGE, V_TOP: R_VAS, B: al.ruler_of(conn, B), C: al.ruler_of(conn, C), D: al.ruler_of(conn, D), E: al.ruler_of(conn, E)}
    for t in (ptop, L_TOP, V_TOP, B, C, D, E):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 200000", {"t": t})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 2000", {"t": ptop})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 1500", {"t": C})
    clear_wars(conn)

    # ================================================================== 1. alliances.call_p & blackmail sit-out & mid-war recall
    print("\n1. alliances: call_p, blackmail sit-out & mid-war recall")
    w1 = make_war(conn, ptop, B, d0)
    set_rel(conn, "OPINION_OF", R[C], pid, 0)
    set_rel(conn, "TRUST_OF", R[C], pid, 0)
    set_rel(conn, "OPINION_OF", R[C], R[B], 0)
    fst = fe._load_state(conn)
    fst.setdefault("arrears", {}).pop(C, None)
    (fst.get("npc_debt") or {}).pop(C, None)
    fst["wage_arrears"] = {k: v for k, v in (fst.get("wage_arrears") or {}).items() if not (isinstance(v, dict) and v.get("by") == R[C])}
    fe._save_state(conn, fst)
    ctx1 = we.WarContext(conn, d0)
    p_base = al.call_p(conn, ctx1, w1, "attacker", C, pid, R[C])

    set_rel(conn, "OPINION_OF", R[C], R[B], 80)
    p_like_foe = al.call_p(conn, ctx1, w1, "attacker", C, pid, R[C])
    check("1a call_p drops by -0.20*80/100 when ally likes foe (+80)", abs((p_base - p_like_foe) - 0.16) < 1e-6, f"{p_base:.3f}->{p_like_foe:.3f}")

    set_rel(conn, "OPINION_OF", R[C], R[B], 0)
    set_rel(conn, "TRUST_OF", R[C], pid, 80)
    p_trust = al.call_p(conn, ctx1, w1, "attacker", C, pid, R[C])
    check("1b call_p rises by +0.10*80/100 with ally->caller TRUST_OF (+80)", abs((p_trust - p_base) - 0.08) < 1e-6, f"{p_base:.3f}->{p_trust:.3f}")

    set_rel(conn, "TRUST_OF", R[C], pid, 0)
    fst["arrears"][C] = 2
    fe._save_state(conn, fst)
    p_arr2 = al.call_p(conn, ctx1, w1, "attacker", C, pid, R[C])
    check("1c call_p drops by -0.20 when ally has 2 missed wage months", abs((p_base - p_arr2) - 0.20) < 1e-6, f"{p_base:.3f}->{p_arr2:.3f}")

    # Clamping in [0.05, 0.95]
    fst["arrears"][C] = 5
    fe._save_state(conn, fst)
    set_rel(conn, "OPINION_OF", R[C], pid, -100)
    set_rel(conn, "OPINION_OF", R[C], R[B], 100)
    p_lo = al.call_p(conn, ctx1, w1, "attacker", C, pid, R[C])
    fst["arrears"].pop(C, None)
    fe._save_state(conn, fst)
    set_rel(conn, "OPINION_OF", R[C], pid, 100)
    set_rel(conn, "TRUST_OF", R[C], pid, 100)
    set_rel(conn, "OPINION_OF", R[C], R[B], -100)
    p_hi = al.call_p(conn, ctx1, w1, "attacker", C, pid, R[C])
    check("1d call_p clamps cleanly inside [0.05, 0.95]", abs(p_lo - 0.05) < 1e-9 and abs(p_hi - 0.95) < 1e-9, f"lo={p_lo} hi={p_hi}")

    # Blackmail sits_out_alliance gate
    bond(conn, pid, R[C])
    al.consent(conn, ptop, C, d0, [pid, R[C]])
    orig_sits = getattr(bm, "sits_out_alliance", None)
    bm.sits_out_alliance = lambda c_, cid_, **kw: cid_ == R[C]
    try:
        g_code, g_txt = al._gate(conn, w1, "attacker", C, ctx1)
        why_bm = al.call_why(conn, w1, "attacker", C, ctx1)
        res_bm = al.call_ally(conn, w1["id"], C)
        check("1e blackmail.sits_out_alliance blocks _gate, call_why, and call_ally cleanly",
              g_code == "blackmail" and bool(g_txt) and bool(why_bm) and res_bm["ok"] is False, f"{g_code} {why_bm} {res_bm}")
    finally:
        if orig_sits is None:
            delattr(bm, "sits_out_alliance")
        else:
            bm.sits_out_alliance = orig_sits

    # Mid-war pact break & bridging-marriage dissolution recall ally banners cleanly
    we._complete_muster(conn, we.WarContext(conn, d0), w1, "attacker", d0)
    we._complete_muster(conn, we.WarContext(conn, d0), w1, "defender", d0)
    ha0 = we._hosts_of(conn, w1["id"])["attacker"]
    b_before_join = int(ha0["banners"])
    j_res = we.join_side(conn, w1, "attacker", C, d0)
    ha1 = we._hosts_of(conn, w1["id"])["attacker"]
    check("1f ally C joined attacker host", j_res.get("ok") and int(ha1["banners"]) > b_before_join and C in we.war_allies(next(w for w in we.active_wars(conn) if w["id"] == w1["id"]), "attacker"))
    al.break_alliance(conn, ptop, C, d0 + 1, by_tid=ptop)
    ha2 = we._hosts_of(conn, w1["id"])["attacker"]
    w1_now = next(w for w in we.active_wars(conn) if w["id"] == w1["id"])
    check("1g break_alliance mid-war recalls ally C banners and strips detail.allies",
          int(ha2["banners"]) == b_before_join and C not in we.war_allies(w1_now, "attacker")
          and C not in (we._det(ha2["detail"]).get("ally_keys") or {}), f"b={ha2['banners']}/{b_before_join} al={we.war_allies(w1_now, 'attacker')}")

    # Bridging-marriage dissolution via end_with_match recalls ally D banners too
    bond(conn, pid, R[D])
    al.consent(conn, ptop, D, d0 + 1, [pid, R[D]])
    we.join_side(conn, w1_now, "attacker", D, d0 + 1)
    ha_d1 = we._hosts_of(conn, w1["id"])["attacker"]
    ended = al.end_with_match(conn, pid, R[D], [pid, R[D]], d0 + 2, breaker_cid=pid)
    ha_d2 = we._hosts_of(conn, w1["id"])["attacker"]
    w1_d = next(w for w in we.active_wars(conn) if w["id"] == w1["id"])
    check("1h bridging-marriage end_with_match recalls ally D banners cleanly",
          ended and int(ha_d2["banners"]) == b_before_join and D not in we.war_allies(w1_d, "attacker"),
          f"ended={ended} b={ha_d2['banners']} vs {b_before_join}")

    # Bridging-marriage dissolution via death/unbond caught by alliances.daily() mid-war
    bond(conn, pid, R[D])
    al.consent(conn, ptop, D, d0 + 2, [pid, R[D]])
    we.join_side(conn, w1_d, "attacker", D, d0 + 2)
    unbond(conn, pid, R[D])
    al.daily(conn, d0 + 3)
    ha_d3 = we._hosts_of(conn, w1["id"])["attacker"]
    w1_d3 = next(w for w in we.active_wars(conn) if w["id"] == w1["id"])
    check("1i bridging-marriage dissolution mid-war recalled cleanly by alliances.daily",
          int(ha_d3["banners"]) == b_before_join and D not in we.war_allies(w1_d3, "attacker"),
          f"b={ha_d3['banners']} vs {b_before_join} al={we.war_allies(w1_d3, 'attacker')}")
    unbond(conn, pid, R[C])
    unbond(conn, pid, R[D])
    clear_wars(conn)

    # ================================================================== 2. diplomacy: sow_discord & suborn_vassal (player + AI)
    print("\n2. diplomacy: sow_discord & suborn_vassal envoy tasks")
    check("2a sow_discord and suborn_vassal registered in diplomacy.TASKS & menu (ENVOY_TASKS kept 6 for kin_abroad)",
          {"sow_discord", "suborn_vassal"} <= set(dp.TASKS) and len(dp.ENVOY_TASKS) == 6
          and {"sow_discord", "suborn_vassal"} <= {t["key"] for t in dp.envoy_tasks_menu(conn, pid)["tasks"]})

    # Setup alliance between B and C so an envoy at C can sow_discord against B
    bond(conn, R[B], R[C])
    al.consent(conn, B, C, d0, [R[B], R[C]])
    envoy_cid = next((c["cid"] for c in dp.envoy_candidates(conn, pid)), None) or pid
    conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = 16, c.intrigue = 16", {"c": envoy_cid})
    set_rel(conn, "OPINION_OF", R[C], R[B], 10)
    e_disc = {"id": "env_probe_disc", "cid": envoy_cid, "by": pid, "by_top": ptop, "to_cid": R[C], "to_top": C,
              "dest_fort": om._seat_fort(conn, R[C]) or "", "task": "sow_discord", "task_target": "", "task_arg": {}}
    check("2b _validate_task allows sow_discord at allied court and rejects suborn_vassal at independent court",
          dp._validate_task(conn, e_disc, "sow_discord", "", {}, pid) == ""
          and dp._validate_task(conn, e_disc, "suborn_vassal", "", {}, pid) != "")
    dp._apply_task(conn, dp.load_state(conn), e_disc, "sow_discord", "success", R[C], d0 + 10)
    op_cb = get_rel(conn, "OPINION_OF", R[C], R[B])
    check("2c sow_discord degrades OPINION_OF(host -> top ally) by -12..-20",
          -10 <= op_cb <= -2, f"10 -> {op_cb}")

    # Exposure on sow_discord failure mints slander deed
    n_sl0 = len(rows(conn, "MATCH (d:Deed {kind: 'slander'}) RETURN d.id"))
    dp._apply_task(conn, dp.load_state(conn), e_disc, "sow_discord", "failure", R[C], d0 + 11)
    n_sl1 = len(rows(conn, "MATCH (d:Deed {kind: 'slander'}) RETURN d.id"))
    check("2d sow_discord exposure mints slander deed", n_sl1 == n_sl0 + 1, f"{n_sl0}->{n_sl1}")

    # suborn_vassal at L_TOP's vassal V_TOP
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, 5)
    set_rel(conn, "TRUST_OF", R_VAS, R_LIEGE, 10)
    e_sub = {"id": "env_probe_sub", "cid": envoy_cid, "by": pid, "by_top": ptop, "to_cid": R_VAS, "to_top": V_TOP,
             "dest_fort": om._seat_fort(conn, R_VAS) or "", "task": "suborn_vassal", "task_target": "", "task_arg": {}}
    check("2e _validate_task allows suborn_vassal at rival vassal court",
          dp._validate_task(conn, e_sub, "suborn_vassal", "", {}, pid) == "")
    dp._apply_task(conn, dp.load_state(conn), e_sub, "suborn_vassal", "success", R_VAS, d0 + 12)
    op_vl = get_rel(conn, "OPINION_OF", R_VAS, R_LIEGE)
    tr_vl = get_rel(conn, "TRUST_OF", R_VAS, R_LIEGE)
    b_after_sub = we._vassal_defense_bonus(conn, {"id": "w_sub", "cb": "cb_claim"}, {"private": True}, "defender", L_TOP, op_vl)
    check("2f suborn_vassal degrades vassal->liege opinion by -15..-24, drops trust, and strips _vassal_defense_bonus",
          -19 <= op_vl <= -10 and tr_vl == 0 and b_after_sub == 0.0, f"op={op_vl} tr={tr_vl} def_b={b_after_sub}")

    n_br0 = len(rows(conn, "MATCH (d:Deed {kind: 'bribery'}) RETURN d.id"))
    dp._apply_task(conn, dp.load_state(conn), e_sub, "suborn_vassal", "failure", R_VAS, d0 + 13)
    n_br1 = len(rows(conn, "MATCH (d:Deed {kind: 'bribery'}) RETURN d.id"))
    check("2g suborn_vassal exposure mints bribery deed", n_br1 == n_br0 + 1, f"{n_br0}->{n_br1}")

    # AI envoy selection (_npc_pick_task) under war ambition & sensed_threat
    wst = we._load_state(conn)
    wst.setdefault("ambitions", {})[D] = {"target_top": L_TOP, "cause": "cb_claim", "stage": "friends"}
    we._save_state(conn, wst)
    g_dp = om._graph(conn)
    ai_e_v = {"id": "env_ai_v", "cid": envoy_cid, "by": R[D], "by_top": D, "to_cid": R_VAS, "to_top": V_TOP, "dest_fort": ""}
    t_sub, _, _ = dp._npc_pick_task(conn, dp.load_state(conn), ai_e_v, d0 + 14, {"g": g_dp, "ws": None, "pid": pid})
    wst["ambitions"][D] = {"target_top": B, "cause": "cb_claim", "stage": "friends"}
    we._save_state(conn, wst)
    ai_e_a = {"id": "env_ai_a", "cid": envoy_cid, "by": R[D], "by_top": D, "to_cid": R[C], "to_top": C, "dest_fort": ""}
    t_disc, _, _ = dp._npc_pick_task(conn, dp.load_state(conn), ai_e_a, d0 + 14, {"g": g_dp, "ws": None, "pid": pid})
    wst["ambitions"].pop(D, None)
    we._save_state(conn, wst)
    check("2h AI _npc_pick_task picks suborn_vassal at foe's vassal and sow_discord at foe's ally",
          t_sub == "suborn_vassal" and t_disc == "sow_discord", f"vassal={t_sub} ally={t_disc}")

    # sensed_threat triggers AI sow_discord too; vanished bond on success mints NO slander deed
    fst_t = fe._load_state(conn)
    fst_t.setdefault("ruler_ai", {}).setdefault("rulers", {})[D] = {"threat_until": d0 + 60}
    fe._save_state(conn, fst_t)
    rk.record_intent(conn, R[D], B, "sure", reached_day=d0 + 14, target_top=D, cause="cb_claim", source="probe")
    t_thr, _, _ = dp._npc_pick_task(conn, dp.load_state(conn), ai_e_a, d0 + 14, {"g": g_dp, "ws": None, "pid": pid})
    unbond(conn, R[B], R[C])
    al.break_alliance(conn, B, C, d0 + 15)
    n_sl_pre = len(rows(conn, "MATCH (d:Deed {kind: 'slander'}) RETURN d.id"))
    dp._apply_task(conn, dp.load_state(conn), e_disc, "sow_discord", "success", R[C], d0 + 16)
    n_sl_post = len(rows(conn, "MATCH (d:Deed {kind: 'slander'}) RETURN d.id"))
    check("2i sensed_threat triggers AI sow_discord & missing bond on success mints no slander deed",
          t_thr == "sow_discord" and n_sl_post == n_sl_pre, f"thr={t_thr} sl={n_sl_pre}->{n_sl_post}")

    # ================================================================== 3. Ally solvency parity in _side_upkeep & _host_morale
    print("\n3. war_engine: ally solvency parity in _side_upkeep & _host_morale")
    w_sol = make_war(conn, B, D, d0 + 20)
    we._complete_muster(conn, we.WarContext(conn, d0 + 20), w_sol, "attacker", d0 + 20)
    we._complete_muster(conn, we.WarContext(conn, d0 + 20), w_sol, "defender", d0 + 20)
    we.join_side(conn, w_sol, "attacker", C, d0 + 20)
    ha_sol = we._hosts_of(conn, w_sol["id"])["attacker"]
    fst = fe._load_state(conn)
    for t in (B, C):
        fst.setdefault("arrears", {}).pop(t, None)
        (fst.get("npc_debt") or {}).pop(t, None)
    fe._save_state(conn, fst)
    m_clean = we._host_morale(conn, w_sol, ha_sol, "attacker", fin_state=fst)
    fst["arrears"][C] = 2
    fe._save_state(conn, fst)
    m_ally_arr = we._host_morale(conn, w_sol, ha_sol, "attacker", fin_state=fst)
    fst["arrears"].pop(C, None)
    fe._save_state(conn, fst)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": C})
    chg, bk_lead = we._side_upkeep(conn, w_sol, ha_sol, "attacker", day_ord=d0 + 21)
    m_ally_bk = we._host_morale(conn, w_sol, ha_sol, "attacker", fin_state=fst)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 200000", {"t": C})
    check("3a ally arrears & broke-ally solvency hurt combined host morale without flipping leader broke flag",
          abs(m_clean) < 1e-6 and m_ally_arr < -0.1 and not bk_lead and C in (w_sol.get("_broke_allies") or {}).get("attacker", [])
          and m_ally_bk < -0.1, f"clean={m_clean:.2f} arr={m_ally_arr:.2f} bk={m_ally_bk:.2f} lead_bk={bk_lead}")
    clear_wars(conn)

    # ================================================================== 4. Muster: excommunicated liege -20 & blackmail refusal
    print("\n4. war_engine: excommunicated liege -20 same-faith muster penalty & blackmail refusal")
    rel_rows = rows(conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id")
    f1 = rel_rows[0][0] if rel_rows else ""
    f2 = rel_rows[1][0] if len(rel_rows) > 1 else ""
    if f1:
        for cid_f in (R_LIEGE, R_VAS):
            conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid_f})
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $f}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid_f, "f": f1})
    conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false", {"c": R_LIEGE})
    ctx_ex0 = we.WarContext(conn, d0 + 30)
    pen0 = we._excomm_muster_penalty(conn, ctx_ex0, L_TOP, R_LIEGE, V_TOP, R_VAS)
    conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = true", {"c": R_LIEGE})
    ctx_ex1 = we.WarContext(conn, d0 + 30)
    pen1 = we._excomm_muster_penalty(conn, ctx_ex1, L_TOP, R_LIEGE, V_TOP, R_VAS)
    pen_diff = 0.0
    if f2:
        conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": R_VAS})
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $f}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": R_VAS, "f": f2})
        pen_diff = we._excomm_muster_penalty(conn, we.WarContext(conn, d0 + 30), L_TOP, R_LIEGE, V_TOP, R_VAS)
        conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": R_VAS})
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $f}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": R_VAS, "f": f1})
    conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false", {"c": R_LIEGE})
    check("4a excommunicated liege gives -20.0 muster penalty to same-faith vassal and 0.0 to other-faith",
          pen0 == 0.0 and pen1 == -20.0 and pen_diff == 0.0, f"0={pen0} same={pen1} diff={pen_diff}")

    # Blackmail refuses_muster hard-refusal inside _complete_muster
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, 80)
    w_bm = make_war(conn, L_TOP, B, d0 + 31)
    orig_ref = getattr(bm, "refuses_muster", None)
    bm.refuses_muster = lambda c_, cid_, **kw: cid_ == R_VAS
    try:
        we._complete_muster(conn, we.WarContext(conn, d0 + 31), w_bm, "attacker", d0 + 31)
        h_bm = we._hosts_of(conn, w_bm["id"])["attacker"]
        con_bm = json.loads(h_bm["contributions"] or "{}")
        check("4b blackmail.refuses_muster causes hard refusal in _complete_muster", V_TOP not in con_bm, str(con_bm))
    finally:
        if orig_ref is None:
            delattr(bm, "refuses_muster")
        else:
            bm.refuses_muster = orig_ref
    clear_wars(conn)

    # ================================================================== 5. Mid-war vassal fracture recall
    print("\n5. war_engine: mid-war vassal fracture recall")
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, 60)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 400", {"t": V_TOP})
    w_fr = make_war(conn, L_TOP, B, d0 + 40)
    orig_h01 = we.h01
    we.h01 = lambda _k: 0.0
    try:
        we._complete_muster(conn, we.WarContext(conn, d0 + 40), w_fr, "attacker", d0 + 40)
    finally:
        we.h01 = orig_h01
    h_fr = we._hosts_of(conn, w_fr["id"])["attacker"]
    con_fr0 = json.loads(h_fr["contributions"] or "{}")
    check("5a fixture: vassal V_TOP rides in liege's host", V_TOP in con_fr0 and con_fr0[V_TOP] > 0, str(con_fr0))

    # Solvency intact (missed==0) with op=-50 does NOT fracture yet
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, -50)
    fst["arrears"].pop(L_TOP, None)
    (fst.get("npc_debt") or {}).pop(L_TOP, None)
    fe._save_state(conn, fst)
    dep0 = we._apply_vassal_fracture(conn, w_fr, h_fr, d0 + 41, fin_state=fst)
    check("5b op <= -45 without liege arrears does not trigger mid-war fracture", dep0 == [], str(dep0))

    # Add 1 missed wage month -> vassal fractures and banners recall cleanly + event minted
    fst["arrears"][L_TOP] = 1
    fe._save_state(conn, fst)
    b_fr0 = int(h_fr["banners"])
    dep1 = we._apply_vassal_fracture(conn, w_fr, h_fr, d0 + 42, fin_state=fst)
    h_fr1 = we._hosts_of(conn, w_fr["id"])["attacker"]
    ev_fr = one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.description", {"id": f"war_ev_{w_fr['id']}_war_vassal_fracture_attacker_{d0 + 42}"})
    check("5c op <= -45 + missed_wage_months >= 1 recalls vassal banners cleanly and posts war note",
          V_TOP in dep1 and V_TOP not in json.loads(h_fr1["contributions"] or "{}") and int(h_fr1["banners"]) < b_fr0 and bool(ev_fr),
          f"dep={dep1} b={b_fr0}->{h_fr1['banners']} ev={ev_fr}")
    fst["arrears"].pop(L_TOP, None)
    fe._save_state(conn, fst)
    clear_wars(conn)

    # Ripe depose plot mid-war fracture
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, 40)
    w_fr2 = make_war(conn, L_TOP, B, d0 + 45)
    we.h01 = lambda _k: 0.0
    try:
        we._complete_muster(conn, we.WarContext(conn, d0 + 45), w_fr2, "attacker", d0 + 45)
    finally:
        we.h01 = orig_h01
    h_fr2 = we._hosts_of(conn, w_fr2["id"])["attacker"]
    orig_pd_ref = pd.refuses_muster
    pd.refuses_muster = lambda c_, vt_, lr_: vt_ == V_TOP and lr_ == R_LIEGE
    try:
        dep_pd = we._apply_vassal_fracture(conn, w_fr2, h_fr2, d0 + 46, fin_state=fst)
        check("5d ripe depose plot recalls vassal banners mid-war", V_TOP in dep_pd, str(dep_pd))
    finally:
        pd.refuses_muster = orig_pd_ref
    clear_wars(conn)

    # ================================================================== 6. Opportunistic second-front war (_vulnerable_for_second_front)
    print("\n6. war_engine: opportunistic second-front war")
    check("6a peacetime realm is NOT vulnerable_for_second_front", not we._vulnerable_for_second_front(conn, B))
    w_sf = make_war(conn, C, B, d0 + 50, score=0)
    fst["arrears"].pop(B, None)
    fe._save_state(conn, fst)
    check("6b healthy realm in 1 even war (score=0, arrears=0) is NOT vulnerable", not we._vulnerable_for_second_front(conn, B, fin_state=fst))

    # Give player a claim on B so lawful_causes can test busy vs second-front
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": B})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, expires_day: $e}]->(t)",
                 {"c": pid, "t": B, "d": d0, "e": d0 + 3650})
    lc_healthy = we.lawful_causes(conn).get("causes") or []
    check("6c player lawful_causes hides healthy busy target B", not any(x["def_top"] == B for x in lc_healthy))

    # B is defender and losing badly (score=+30 -> -30 against B)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = 30", {"id": w_sf["id"]})
    check("6d defender losing by score <= -25 IS vulnerable_for_second_front", we._vulnerable_for_second_front(conn, B, fin_state=fst))
    lc_vuln = we.lawful_causes(conn).get("causes") or []
    cbs_b = {x["cb"] for x in lc_vuln if x["def_top"] == B}
    check("6e player lawful_causes allows cb_claim (and NOT cb_border_raid) as opportunistic 2nd front",
          "cb_claim" in cbs_b and "cb_border_raid" not in cbs_b, str(cbs_b))

    # Arrears >= 2 also unlocks vulnerability even when warscore is 0
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = 0", {"id": w_sf["id"]})
    fst["arrears"][B] = 2
    fe._save_state(conn, fst)
    check("6f arrears >= 2 at war makes target vulnerable even at score=0", we._vulnerable_for_second_front(conn, B, fin_state=fst))

    # Once a 2nd war opens against B, NO 3rd front is permitted
    make_war(conn, D, B, d0 + 51, score=0)
    check("6g target already in 2 active wars is NOT vulnerable (capped at 1 second front)",
          not we._vulnerable_for_second_front(conn, B, fin_state=fst))
    fst["arrears"].pop(B, None)
    fe._save_state(conn, fst)
    clear_wars(conn)

    # ================================================================== 7. Wartime rising exception in risings.py
    print("\n7. risings: wartime rising exception")
    w_ris = make_war(conn, C, B, d0 + 60, score=0)
    st_r = {"arrears": {}, "npc_debt": {}, "wage_arrears": {}}
    check("7a healthy warring realm blocked from wartime rising", not risings._wartime_rising_allowed(conn, st_r, B, B))
    st_r_arr = {"arrears": {B: 2}, "npc_debt": {}, "wage_arrears": {}}
    check("7b wartime rising allowed when missed_wage_months >= 2", risings._wartime_rising_allowed(conn, st_r_arr, B, B))
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = 30", {"id": w_ris["id"]})
    check("7c wartime rising allowed when losing warscore <= -25", risings._wartime_rising_allowed(conn, st_r, B, B))
    clear_wars(conn)

    # ================================================================== 8. Symmetric Peace of God in player lawful_causes
    print("\n8. war_engine: symmetric Peace of God (peace_faith) in lawful_causes")
    # Ensure player and B share faith f1 while E holds different faith f2
    if f1 and f2:
        for t_f, fid in ((ptop, f1), (B, f1), (E, f2)):
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:STATE_RELIGION]->(:ReligionNode) DELETE r", {"t": t_f})
            conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $f}) CREATE (t)-[:STATE_RELIGION]->(r)", {"t": t_f, "f": fid})
        conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": pid, "t": E})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, expires_day: $e}]->(t)",
                     {"c": pid, "t": E, "d": d0, "e": d0 + 3650})
        we._EVAL_CACHE.clear()
        rst = re_eng._load_state(conn)
        orig_pog = rst.get("peace_of_god")
        try:
            rst["peace_of_god"] = {"faith": f1, "until_day": d0 + 30}
            re_eng._save_state(conn, rst)
            lc_pog = we.lawful_causes(conn)
            decl_pog = we.player_declare(conn, "cb_claim", B)
            check("8a active Peace of God blocks same-faith B in lawful_causes & player_declare while allowing other-faith E",
                  not any(x["def_top"] == B for x in lc_pog.get("causes") or [])
                  and any(x["def_top"] == E for x in lc_pog.get("causes") or [])
                  and decl_pog["ok"] is False and "peace of god" in (decl_pog.get("reason") or "").lower(),
                  f"causes_B={[x for x in lc_pog.get('causes') or [] if x['def_top'] == B]} decl={decl_pog}")
            rst["peace_of_god"] = {"faith": f1, "until_day": d0 - 1}
            re_eng._save_state(conn, rst)
            lc_after = we.lawful_causes(conn)
            check("8b expired Peace of God restores same-faith B in lawful_causes",
                  any(x["def_top"] == B and x["cb"] == "cb_claim" for x in lc_after.get("causes") or []))
        finally:
            if orig_pog is None:
                rst.pop("peace_of_god", None)
            else:
                rst["peace_of_god"] = orig_pog
            re_eng._save_state(conn, rst)
    else:
        check("8. world has >= 2 religions for Peace of God test", False, str(rel_rows))

    # ================================================================== 9. Blocker 1: 0-banner recall lifts siege & _campaign_week ends war with 0 phantom battle casualties
    print("\n9. Blocker 1: 0-banner attacker recall lifts siege & _campaign_week ends war cleanly")
    from db import plot_betray as pb, war_leaguer as wl
    clear_wars(conn)
    d_b1 = d0 + 70
    w_s0 = make_war(conn, L_TOP, B, d_b1)
    we._complete_muster(conn, we.WarContext(conn, d_b1), w_s0, "attacker", d_b1)
    we._complete_muster(conn, we.WarContext(conn, d_b1), w_s0, "defender", d_b1)
    ha_s0 = we._hosts_of(conn, w_s0["id"])["attacker"]
    hd_s0 = we._hosts_of(conn, w_s0["id"])["defender"]
    b_fort = we._county_fort(conn, w_s0["goal_title"]) or ""
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.state = 'besieging', h.banners = 100, h.contributions = $c, h.loc_id = $f",
                 {"id": ha_s0["id"], "c": json.dumps({V_TOP: 100}), "f": b_fort})
    det_s0 = we._det(we._war_now(conn, w_s0["id"])["detail"])
    det_s0["siege"] = {"invest_day": d_b1, "garrison": 40, "civ_mouths": 10, "wall_level": 2, "supply": 30,
                       "target_loc": b_fort, "target_title": w_s0["goal_title"], "atk_morale": 75.0, "def_morale": 75.0}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w_s0["id"], "d": json.dumps(det_s0)})
    wl.clear_besieged_cache()
    w_s0_live = we._war_now(conn, w_s0["id"])
    ha_s0_live = we._hosts_of(conn, w_s0["id"])["attacker"]
    rec_s0 = we.recall_host_titles(conn, w_s0_live, ha_s0_live, [V_TOP], day_ord=d_b1 + 1)
    det_s0_after = we._det(we._war_now(conn, w_s0["id"])["detail"])
    live_ids = [w["id"] for w, _, _, _ in wl._live_sieges(conn)]
    check("9a 0-banner attacker recall lifts active siege & clears live siege views",
          rec_s0["banners_left"] == 0 and not (det_s0_after.get("siege") or {})
          and bool(det_s0_after.get("siege_lifted")) and w_s0["id"] not in live_ids
          and (not b_fort or pb.active_siege_on_fort(conn, b_fort) is None)
          and ha_s0_live["state"] == "camped",
          f"rec={rec_s0} sg={det_s0_after.get('siege')} lifted={det_s0_after.get('siege_lifted')} state={ha_s0_live.get('state')}")
    # _campaign_week when _apply_vassal_fracture drops attacker to 0 banners ends war with 0 phantom battle casualties
    clear_wars(conn)
    w_ph = make_war(conn, L_TOP, B, d_b1 + 2)
    we._complete_muster(conn, we.WarContext(conn, d_b1 + 2), w_ph, "attacker", d_b1 + 2)
    we._complete_muster(conn, we.WarContext(conn, d_b1 + 2), w_ph, "defender", d_b1 + 2)
    ha_ph = we._hosts_of(conn, w_ph["id"])["attacker"]
    hd_ph = we._hosts_of(conn, w_ph["id"])["defender"]
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 100, h.contributions = $c",
                 {"id": ha_ph["id"], "c": json.dumps({V_TOP: 100})})
    def_b0 = int(hd_ph["banners"])
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, -50)
    fst = fe._load_state(conn)
    fst["arrears"][L_TOP] = 1
    fe._save_state(conn, fst)
    evs_ph = []
    we._campaign_week(conn, we._war_now(conn, w_ph["id"]), d_b1 + 9, evs_ph)
    w_ph_row = one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome", {"id": w_ph["id"]})
    hd_ph_end = we._hosts_of(conn, w_ph["id"])["defender"]
    battle_evs = rows(conn, "MATCH (e:EventNode) WHERE e.id CONTAINS $w AND (e.id CONTAINS '_battle_' OR e.id CONTAINS '_skirmish_') RETURN e.id", {"w": w_ph["id"]})
    fst["arrears"].pop(L_TOP, None)
    fe._save_state(conn, fst)
    check("9b _campaign_week ends war immediately at 0 banners with 0 phantom battle casualties or battle events",
          bool(w_ph_row) and w_ph_row[0] == "ended" and w_ph_row[1] == "defender"
          and int(hd_ph_end["banners"]) == def_b0 and not battle_evs,
          f"row={w_ph_row} def_b={def_b0}->{hd_ph_end['banners']} evs={battle_evs}")
    clear_wars(conn)

    # ================================================================== 10. Blocker 6 + Note 4: stale allied() cache in daily() & on_declare recall
    print("\n10. Blocker 6 + Note 4: alliances.daily stale cache invalidation & on_declare ally recall")
    d_b6 = d0 + 80
    w_b6 = make_war(conn, ptop, B, d_b6)
    we._complete_muster(conn, we.WarContext(conn, d_b6), w_b6, "attacker", d_b6)
    we._complete_muster(conn, we.WarContext(conn, d_b6), w_b6, "defender", d_b6)
    b6_base = int(we._hosts_of(conn, w_b6["id"])["attacker"]["banners"])
    bond(conn, pid, R[D])
    al.consent(conn, ptop, D, d_b6, [pid, R[D]])
    we.join_side(conn, we._war_now(conn, w_b6["id"]), "attacker", D, d_b6)
    # Warm allied() cache to True for today, then dissolve marriage WITHOUT calling al.invalidate()
    cached_true = al.allied(conn, ptop, D)
    for x, y in ((pid, R[D]), (R[D], pid)):
        conn.execute("MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(b:Character {id: $b}) DELETE m", {"a": x, "b": y})
    al.daily(conn, d_b6)
    ha_b6 = we._hosts_of(conn, w_b6["id"])["attacker"]
    w_b6_after = we._war_now(conn, w_b6["id"])
    check("10a alliances.daily invalidates stale allied() cache and recalls same-day dissolved ally banners",
          cached_true is True and int(ha_b6["banners"]) == b6_base and D not in we.war_allies(w_b6_after, "attacker"),
          f"cached={cached_true} b={ha_b6['banners']}/{b6_base} al={we.war_allies(w_b6_after, 'attacker')}")
    # Note 4: alliances.on_declare recalls ally banners when allies sharing a war side declare war on each other
    bond(conn, pid, R[C])
    al.consent(conn, ptop, C, d_b6 + 1, [pid, R[C]])
    we.join_side(conn, we._war_now(conn, w_b6["id"]), "attacker", C, d_b6 + 1)
    al.on_declare(conn, "w_probe_note4", C, ptop, d_b6 + 2)
    ha_n4 = we._hosts_of(conn, w_b6["id"])["attacker"]
    w_n4_after = we._war_now(conn, w_b6["id"])
    check("10b Note 4: alliances.on_declare recalls ally banners from shared active war",
          int(ha_n4["banners"]) == b6_base and C not in we.war_allies(w_n4_after, "attacker"),
          f"b={ha_n4['banners']}/{b6_base} al={we.war_allies(w_n4_after, 'attacker')}")
    unbond(conn, pid, R[C])
    clear_wars(conn)

    # ================================================================== 11. Note 1: Unmocked cross-module blackmail -> alliances & war_engine integration
    print("\n11. Note 1: Unmocked blackmail.redeem_favour -> alliances & war_engine (including expiry)")
    bm.ensure_schema(conn)
    d_int = d0 + 90
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(d_int)})
    w_ia = make_war(conn, ptop, B, d_int)
    bond(conn, pid, R[C])
    al.consent(conn, ptop, C, d_int, [pid, R[C]])
    st_bm = bm.load_state(conn)
    st_bm["war_favours"].pop(f"{R[C]}|sit_out_alliance", None)
    st_bm["favours"][f"{R[C]}|{pid}"] = {"bm_id": "bm_int_sa", "debtor": R[C], "creditor": pid, "deed_id": "d_int", "day": d_int}
    bm.save_state(conn, st_bm)
    r_sa = bm.redeem_favour(conn, pid, R[C], now_min=d_int * 1440 + 600, favour_kind="sit_out_alliance")
    g_blk, _ = al._gate(conn, w_ia, "attacker", C, we.WarContext(conn, d_int))
    res_blk = al.call_ally(conn, w_ia["id"], C)
    g_exp, _ = al._gate(conn, w_ia, "attacker", C, we.WarContext(conn, d_int + bm.WAR_FAVOUR_DAYS + 1))
    check("11a unmocked redeem_favour(sit_out_alliance) blocks alliances._gate & call_ally, and expires after WAR_FAVOUR_DAYS",
          r_sa.get("ok") and g_blk == "blackmail" and res_blk["ok"] is False and g_exp != "blackmail",
          f"r={r_sa} blk={g_blk} call={res_blk} exp={g_exp}")
    unbond(conn, pid, R[C])
    clear_wars(conn)

    # Real redeem_favour(refuse_muster) -> war_engine._complete_muster & _apply_vassal_fracture + expiry
    set_rel(conn, "OPINION_OF", R_VAS, R_LIEGE, 80)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 400", {"t": V_TOP})
    st_bm = bm.load_state(conn)
    st_bm["war_favours"].pop(f"{R_VAS}|refuse_muster", None)
    st_bm["favours"][f"{R_VAS}|{pid}"] = {"bm_id": "bm_int_rm", "debtor": R_VAS, "creditor": pid, "deed_id": "d_int", "day": d_int}
    bm.save_state(conn, st_bm)
    r_rm = bm.redeem_favour(conn, pid, R_VAS, now_min=d_int * 1440 + 600, favour_kind="refuse_muster")
    w_im = make_war(conn, L_TOP, B, d_int)
    we._complete_muster(conn, we.WarContext(conn, d_int), w_im, "attacker", d_int)
    h_im = we._hosts_of(conn, w_im["id"])["attacker"]
    con_im = json.loads(h_im["contributions"] or "{}")
    # Plant V_TOP into host to exercise real _apply_vassal_fracture before and after expiry
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = h.banners + 50, h.contributions = $c",
                 {"id": h_im["id"], "c": json.dumps({**con_im, V_TOP: 50})})
    h_im_live = we._hosts_of(conn, w_im["id"])["attacker"]
    dep_exp = we._apply_vassal_fracture(conn, w_im, h_im_live, d_int + bm.WAR_FAVOUR_DAYS + 1, fin_state=fst)
    dep_act = we._apply_vassal_fracture(conn, w_im, h_im_live, d_int + 1, fin_state=fst)
    check("11b unmocked redeem_favour(refuse_muster) blocks _complete_muster, drives _apply_vassal_fracture, and respects expiry",
          r_rm.get("ok") and V_TOP not in con_im and dep_exp == [] and V_TOP in dep_act,
          f"r={r_rm} con={con_im} exp={dep_exp} act={dep_act}")
    clear_wars(conn)


def main():
    print("=== war_feudal_levers probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        conn.close()
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
