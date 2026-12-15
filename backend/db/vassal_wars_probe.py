"""
vassal_wars_probe.py - Pillar 3 (OI-3032, OI-3033, OI-3039, OI-3038 notice,
King's Peace) + Pillar 4 Contract C / pre-emption / defensive war-pacts.
Run via run_probes.py on a pristine world copy:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe vassal_wars_probe
"""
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
from db import alliances, diplomacy as dp, dungeon, finance_engine as fe, officer_missions as om  # noqa: E402
from db import peace_terms as pt, post_engine as pe, realm_knowledge as rk  # noqa: E402
from db import war_catalog as wc, war_engine as we, war_field as wf, world_paths  # noqa: E402
import rulers_api, war_api  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def opinion(conn, a, b):
    r = one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
    return int(r[0]) if r and r[0] is not None else 0

def set_opinion(conn, a, b, val):
    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $v}]->(y)", {"a": a, "b": b, "v": int(val)})

def clear_wars(conn):
    conn.execute("MATCH (w:WarNode) WHERE w.status <> 'ended' SET w.status = 'ended', w.outcome = 'white'")
    conn.execute("MATCH (:TitleNode)-[tr:TRUCE_WITH]->(:TitleNode) DELETE tr")


def run(conn):
    we.ensure_schema(conn)
    dungeon.ensure_schema(conn)
    dungeon.register_kinds()
    war_api.configure(conn)
    d0 = (one(conn, "MATCH (g:GameState) RETURN g.current_date") or [None])[0].toordinal()
    pid, ptids = we._player_and_titles(conn)
    check("fixture: player + held title", bool(pid and ptids))
    ptop = we._player_war_top(conn, we.WarContext(conn, d0))[1] or ptids[0]
    ctx0 = we.WarContext(conn, d0)

    by_liege = {}
    for t, l in sorted(ctx0._liege.items()):
        r_t, r_l = ctx0.ruler_of(t), ctx0.ruler_of(l)
        if r_t and r_l and r_t != r_l and r_t != pid and r_l != pid and not ctx0.is_demesne(t):
            by_liege.setdefault(l, []).append(t)
    liege, v1, v2 = next(((l, vs[0], vs[1]) for l, vs in sorted(by_liege.items()) if len(vs) >= 2), ("", "", ""))
    check("fixture: AI liege with 2 sworn AI vassals", bool(liege and v1 and v2), f"{liege} {v1} {v2}")
    if not liege: return
    r_liege, r_v1, r_v2 = ctx0.ruler_of(liege), ctx0.ruler_of(v1), ctx0.ruler_of(v2)
    for t, amt in ((liege, 800), (v1, 700), (v2, 500), (ptop, 600)):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s, t.gold = 90000", {"t": t, "s": amt})
    clear_wars(conn)

    # A. Pre-existing cb_independence bug fixes
    print("\n[A] cb_independence strength, muster & succession fixes")
    ctx = we.WarContext(conn, d0)
    s_full, s_v1, s_exc = ctx.strength(liege), ctx.strength(v1), ctx.strength(liege, exclude=v1)
    check("WarContext.strength(exclude=v1) subtracts rebel subtree", s_exc == s_full - s_v1 and s_v1 > 0, f"{s_exc} vs {s_full}-{s_v1}")
    raw_r = s_v1 / max(1, s_full)
    check("perceived_ratio excludes rebel from liege", we.perceived_ratio(conn, v1, liege, ctx) > raw_r * 1.1)
    check("judged_ratio_for excludes rebel from liege", we.judged_ratio_for(conn, v1, liege, d0) > raw_r)
    wid_a = we._declare_war(conn, ctx, "cb_independence", v1, liege, {"goal_title": liege, "claimant_cid": ""}, d0, [], private=True)
    war_a = next(w for w in we.active_wars(conn) if w["id"] == wid_a)
    we._complete_muster(conn, ctx, war_a, "defender", d0)
    h_def = one(conn, "MATCH (h:HostNode {war_id: $w, side: 'defender'}) RETURN h.contributions ORDER BY h.id LIMIT 1", {"w": wid_a})
    con_d = json.loads(h_def[0]) if h_def and h_def[0] else {}
    check("_complete_muster excludes rebel subtree from liege host", v1 not in con_d and v2 in con_d, f"keys={list(con_d)}")
    conn.execute("MATCH (t:TitleNode {id: $v})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"v": v1})
    we._invalidate_wars_on_succession(conn, "nobody", [], d0)
    st_a = one(conn, "MATCH (w:WarNode {id: $w}) RETURN w.status, w.outcome", {"w": wid_a})
    check("_invalidate_wars_on_succession ends cb_independence white when fealty broken", st_a == ["ended", "white"], str(st_a))
    conn.execute("MATCH (t:TitleNode {id: $v}), (l:TitleNode {id: $l}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"v": v1, "l": liege})
    clear_wars(conn)

    # B. OI-3032 AI claims, private wars, independence, alliances, officer_missions
    print("\n[B] OI-3032 private wars, independence, alliances & officer_missions")
    check("cb_claim base_p == 0.145 & AI_MONTH_CAP == 2", wc.CBS["cb_claim"]["base_p"] == 0.145 and om.AI_MONTH_CAP == 2)
    check("cb_independence base_p == 0.03 & CAUSE_AXIS == ambition", wc.CBS["cb_independence"]["base_p"] == 0.03 and we.CAUSE_AXIS.get("cb_independence") == "ambition")
    evs, vevs = set(we._evaluators(conn)), set(we._vassal_evaluators(conn))
    sworn_cnt = next((t for t in vevs if one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": t}) == ["Count"]), "")
    check("_evaluators excludes sworn Counts while _vassal_evaluators includes them", bool(sworn_cnt) and sworn_cnt not in evs and sworn_cnt in vevs, sworn_cnt)
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, expires_day: $e}]->(t)", {"c": r_v1, "t": v2, "d": d0, "e": d0 + 365})
    set_opinion(conn, r_v1, r_v2, -50); set_opinion(conn, r_liege, r_v1, 20)
    f_st = fe._load_state(conn); f_st.setdefault("debt", {}).pop(v1, None); fe._save_state(conn, f_st)
    orig_h01 = we.h01
    try:
        we.h01 = lambda _k: 0.0
        ctx = we.WarContext(conn, d0)
        wid_p = we._evaluate_private_vassal(conn, ctx, v1, d0 + 1, [], state={})
        w_p = next((w for w in we.active_wars(conn) if w["id"] == wid_p), None)
        check("fellow-vassal cb_claim private=True & docks liege opinion -10",
              bool(w_p and we._det(w_p["detail"]).get("private") and w_p["cb"] == "cb_claim" and opinion(conn, r_liege, r_v1) == 10), f"wid={wid_p} op={opinion(conn, r_liege, r_v1)}")
        check("alliances._gate blocks allies on fellow-vassal private war",
              alliances._gate(conn, w_p, "attacker", liege, ctx)[0] == "private", str(alliances._gate(conn, w_p, "attacker", liege, ctx)))
        check("MAX_CONCURRENT_PRIVATE_WARS=1 blocks second private war",
              we._evaluate_private_vassal(conn, we.WarContext(conn, d0 + 1), v2, d0 + 1, [], state={}) is None)
        clear_wars(conn)
        conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": r_v1, "t": v2})
        set_opinion(conn, r_v1, r_liege, 10)
        check("cb_independence blocked when vassal opinion > -30",
              we._evaluate_private_vassal(conn, we.WarContext(conn, d0 + 2), v1, d0 + 2, [], state={}) is None)
        set_opinion(conn, r_v1, r_liege, -45)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s, t.gold = 500000", {"t": v1, "s": max(2500, ctx0.strength(liege) * 2)})
        ctx_i = we.WarContext(conn, d0 + 2)
        wid_i = we._evaluate_private_vassal(conn, ctx_i, v1, d0 + 2, [], state={})
        w_i = next((w for w in we.active_wars(conn) if w["id"] == wid_i), None)
        check("cb_independence fires when hostile + solvent & allows allies",
              bool(w_i and w_i["cb"] == "cb_independence") and alliances._gate(conn, w_i, "attacker", ptop, ctx_i)[0] != "private",
              f"wid_i={wid_i} r={we._judged_ratio(conn, ctx_i, v1, liege):.2f} g={ctx_i.gold(v1)} need={we.war_chest_need(ctx_i.strength(v1))}")
    finally:
        we.h01 = orig_h01
    clear_wars(conn)
    check("forge_pretext appetite active for deceitful/ambitious, 0 for honourable",
          om._appetite({"ambition": 60, "honour": -30}, "forge_pretext") > 0 and om._appetite({"ambition": 60, "honour": 30}, "forge_pretext") == 0)
    wst_s = we._load_state(conn)
    wst_s.setdefault("ambitions", {})[liege] = {"target_top": ptop, "cause": "cb_claim", "stage": "preparing", "since_day": d0}
    we._save_state(conn, wst_s)
    orig_om_h01 = om.h01
    try:
        om.h01 = lambda k: 0.99 if (k.endswith("|disc") or k.startswith("betray|")) else 0.0
        g_om, off_p = om._graph(conn), om.seat_holder(conn, pid, "spymaster") or pid
        m_spy = {"id": "m_spy_probe", "kind": "spy_on_realm", "owner_pid": pid, "officer_cid": off_p, "target_tid": liege, "due_day": d0, "state": "open", "ai": False, "physical": False}
        om._resolve_travel(conn, fe._load_state(conn), m_spy, g_om, d0, pid)
        it_s = rk.intent_of(conn, pid, liege, d0)
        check("spy_on_realm writes sure intent on active ambition", bool(it_s and it_s.get("level") == "sure" and it_s.get("target_top") == ptop), str(it_s))
        wst_s["ambitions"].pop(liege, None); we._save_state(conn, wst_s)
        om._resolve_travel(conn, fe._load_state(conn), dict(m_spy, state="open"), g_om, d0 + 1, pid)
        check("spy_on_realm clears intent when ambition gone", rk.intent_of(conn, pid, liege, d0 + 1) is None)
    finally:
        om.h01 = orig_om_h01

    # C. OI-3033 Player-defender notice & loyal player vassal summons
    print("\n[C] OI-3033 player-defender notice & loyal vassal summons")
    p_liege = ctx0._liege.get(ptop)
    wid_d = we._declare_war(conn, we.WarContext(conn, d0 + 3), "cb_claim", v1, ptop, {"goal_title": ptop, "claimant_cid": r_v1}, d0 + 3, [], private=True)
    we._instrument_effect(conn, next(w for w in we.active_wars(conn) if w["id"] == wid_d), "declaration", d0 + 3, [])
    lid_d = (we._det(next(w for w in we.active_wars(conn) if w["id"] == wid_d)["detail"]).get("defender_notice") or {}).get("letter") or ""
    ltr_d = pe.load_letter(conn, lid_d) if lid_d else {}
    check("OI-3033 delivers urgent war_declaration letter at delivery",
          bool(lid_d and ltr_d.get("urgent") and ltr_d.get("narration") and ltr_d.get("instrument") == "war_declaration" and ltr_d.get("war_ref") == wid_d), str(ltr_d))
    check("OI-3033 _event_is_local True for war_declared against player title",
          we._event_is_local(conn, wid_d, {"kind": "war_declared"}, "", set(ptids), {}))
    dungeon.capture(conn, pid, liege, d0 + 4, "war", war_id="cap_test")
    wid_d2 = we._declare_war(conn, we.WarContext(conn, d0 + 4), "cb_claim", v2, ptop, {"goal_title": ptop, "claimant_cid": r_v2}, d0 + 4, [], private=True)
    we._send_defender_notice(conn, next(w for w in we.active_wars(conn) if w["id"] == wid_d2), d0 + 4)
    lid_c = (we._det(next(w for w in we.active_wars(conn) if w["id"] == wid_d2)["detail"]).get("defender_notice") or {}).get("letter") or ""
    check("OI-3033 captive player defender receives letter in delivered_hand",
          bool(lid_c and (pe.load_letter(conn, lid_c) or {}).get("state") == "delivered_hand"), str((pe.load_letter(conn, lid_c) or {}).get("state")))
    dungeon.release(conn, pid, "probe", d0 + 4); clear_wars(conn)
    if not p_liege or ctx0.ruler_of(p_liege) == pid:
        conn.execute("MATCH (t:TitleNode {id: $p})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"p": ptop})
        conn.execute("MATCH (t:TitleNode {id: $p}), (l:TitleNode {id: $l}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"p": ptop, "l": liege})
        p_liege = liege
    fellow_reb = next((t for t, l in sorted(we.WarContext(conn, d0 + 5)._liege.items()) if l == p_liege and t not in set(ptids) and we.WarContext(conn, d0 + 5).ruler_of(t) != pid), "")
    moved_v1 = False
    if not fellow_reb:
        conn.execute("MATCH (t:TitleNode {id: $v})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"v": v1})
        conn.execute("MATCH (t:TitleNode {id: $v}), (l:TitleNode {id: $l}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"v": v1, "l": p_liege})
        fellow_reb, moved_v1 = v1, True
    wid_loy = we._declare_war(conn, we.WarContext(conn, d0 + 5), "cb_independence", fellow_reb, p_liege, {"goal_title": p_liege, "claimant_cid": ""}, d0 + 5, [], private=True)
    side_loy, my_t = we._player_side(conn, next(w for w in we.active_wars(conn) if w["id"] == wid_loy))
    check("loyal player vassal lands on liege's defender side in fellow cb_independence", side_loy == "defender" and my_t in ptids, f"{side_loy} {my_t}")
    clear_wars(conn)
    if moved_v1:
        conn.execute("MATCH (t:TitleNode {id: $v})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"v": v1})
        conn.execute("MATCH (t:TitleNode {id: $v}), (l:TitleNode {id: $l}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"v": v1, "l": liege})

    # D. OI-3039 Lost independence hostage & opinion
    print("\n[D] OI-3039 lost independence hostage & opinion")
    w_mock = {"id": "w_mock", "cb": "cb_independence", "attacker_title": v1, "defender_title": liege, "goal_title": liege, "detail": "{}"}
    check("peace_terms allows & phrases rebel_hostage on cb_independence defender win",
          any(t["id"] == "rebel_hostage" for t in pt.allowed_terms(conn, w_mock, "defender"))
          and any(o.get("op") == "rebel_hostage" for o in pt.ops_for(w_mock, "defender", ["rebel_hostage"]))
          and "hostage" in pt.phrase(w_mock, "rebel_hostage", "defender"))
    wid_h1 = we._declare_war(conn, we.WarContext(conn, d0 + 6), "cb_independence", v1, liege, {"goal_title": liege, "claimant_cid": ""}, d0 + 6, [], private=True)
    set_opinion(conn, r_liege, r_v1, 10)
    we._make_peace(conn, next(w for w in we.active_wars(conn) if w["id"] == wid_h1), "defender", d0 + 6, [])
    rec_v1, edge_v1 = (dungeon.load_state(conn).get("p") or {}).get(r_v1) or {}, dungeon.edge_of(conn, r_v1)
    check("OI-3039 AI rebel: -40 liege op + 90d hostage survives release_prisoners",
          opinion(conn, r_liege, r_v1) == -30 and bool(edge_v1 and edge_v1[0] == liege and edge_v1[1] == "")
          and rec_v1.get("cause") == "hostage" and rec_v1.get("until_day") == d0 + 96,
          f"op={opinion(conn, r_liege, r_v1)} edge={edge_v1} rec={rec_v1}")
    dungeon.release(conn, r_v1, "probe", d0 + 6); clear_wars(conn)
    wid_h2 = we._declare_war(conn, we.WarContext(conn, d0 + 7), "cb_independence", ptop, p_liege, {"goal_title": p_liege, "claimant_cid": ""}, d0 + 7, [], private=True)
    # Blocker 5 regression: pre-capture player rebel with active price_demand before peace settles
    wst_pre = we._load_state(conn)
    wf._captivity_begin(conn, None, d0 + 7, wst_pre, captor=p_liege)
    we._save_state(conn, wst_pre)
    p_liege_cid = we.WarContext(conn, d0 + 7).ruler_of(p_liege) or r_liege
    pre_pd = dungeon._send_price_demand(conn, p_liege_cid, pid, dungeon.rec_of(conn, pid), "fealty", "swear fealty", d0 + 7)
    pre_pd_id = pre_pd.get("inst_id") or ""
    we._make_peace(conn, next(w for w in we.active_wars(conn) if w["id"] == wid_h2), "defender", d0 + 7, [])
    cap_p = we._load_state(conn).get("captivity") or {}
    rec_hp = (dungeon.load_state(conn).get("p") or {}).get(pid) or {}
    pre_pd_st = (dp.load_state(conn).get("instruments") or {}).get(pre_pd_id) or {}
    card_hp = war_api.captivity_card(conn, pid) or {}
    check("OI-3039 pre-captured player rebel converts to 90d hostage, voids price_demand & blocks ransom",
          (dungeon.edge_of(conn, pid) or (None,))[0] == p_liege
          and (dungeon.edge_of(conn, pid) or ("", "x"))[1] == ""
          and cap_p.get("until_day") == d0 + 97 and rec_hp.get("cause") == "hostage" and rec_hp.get("until_day") == d0 + 97
          and bool(pre_pd_id) and pre_pd_st.get("state") == "void"
          and card_hp.get("ransom_locked") is True and card_hp.get("cause") == "hostage"
          and "hostage" in (war_api.war_alert_summary(conn).get("headline") or "")
          and not we.pay_own_ransom(conn).get("ok")
          and not war_api.war_pay_ransom(war_api.PayRansomBody(source="personal")).get("ok"),
          f"edge={dungeon.edge_of(conn, pid)} rec={rec_hp} pd={pre_pd_st.get('state')} card={card_hp}")
    dungeon.release(conn, pid, "probe", d0 + 7); clear_wars(conn)

    # E. Addendum #24 King's Peace & OI-3038 discovered forge_pretext notice
    print("\n[E] King's Peace & OI-3038 discovered forge_pretext notice")
    wid_kp = we._declare_war(conn, we.WarContext(conn, d0 + 8), "cb_claim", v1, v2, {"goal_title": v2, "claimant_cid": r_v1}, d0 + 8, [], private=True)
    check("kings_peace_why accepts common liege, rejects outsider",
          we.kings_peace_why(conn, r_liege, wid_kp, d0 + 8)[0] and not we.kings_peace_why(conn, r_v2, wid_kp, d0 + 8)[0])
    set_opinion(conn, r_v1, r_liege, 20); set_opinion(conn, r_v2, r_liege, 20)
    try:
        we.h01 = lambda _k: 0.0
        res_ob = we.demand_kings_peace(conn, r_liege, wid_kp, "present", d0 + 8)
        tr_u = one(conn, "MATCH (a:TitleNode {id: $a})-[tr:TRUCE_WITH]->(b:TitleNode {id: $b}) RETURN tr.until_day", {"a": v1, "b": v2})
        check("King's Peace obey -> white peace + >=3y truce + op -10/+15 + 30d cooldown",
              res_ob["ok"] and res_ob["outcome"] == "obey" and tr_u and int(tr_u[0]) >= d0 + 8 + 1095
              and opinion(conn, r_v1, r_liege) == 10 and opinion(conn, r_v2, r_liege) == 35
              and not we.kings_peace_why(conn, r_liege, wid_kp, d0 + 9)[0], f"res={res_ob} tr={tr_u}")
        clear_wars(conn)
        wid_kp2 = we._declare_war(conn, we.WarContext(conn, d0 + 9), "cb_claim", v1, v2, {"goal_title": v2, "claimant_cid": r_v1}, d0 + 9, [], private=True)
        set_opinion(conn, r_liege, r_v1, 20)
        we.h01 = lambda _k: 0.99
        res_df = we.demand_kings_peace(conn, r_liege, wid_kp2, "present", d0 + 9)
        cl_df = one(conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) WHERE cl.kind = 'fabricated' RETURN cl.expires_day", {"c": r_liege, "t": v1})
        check("King's Peace defy -> war continues, -25 liege op, 1y claim & defied stamp",
              res_df["ok"] and res_df["outcome"] == "defy" and opinion(conn, r_liege, r_v1) == -5
              and cl_df and int(cl_df[0]) == d0 + 9 + 365 and (we._load_state(conn).get("kings_peace_defied") or {}).get(v1) == d0 + 9 + 365, f"res={res_df} cl={cl_df}")
    finally:
        we.h01 = orig_h01
    clear_wars(conn)
    # Blocker 2 regression: rulers_api._wars_block exposes can_kings_peace=True on active private vassal war under player
    conn.execute("MATCH (t:TitleNode)-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) WHERE t.id IN [$a, $b] DELETE r", {"a": v1, "b": v2})
    conn.execute("MATCH (t:TitleNode), (l:TitleNode {id: $l}) WHERE t.id IN [$a, $b] CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"a": v1, "b": v2, "l": ptop})
    # Restore player Realm Treasury solvency after Section D's war indemnity drained ptop
    # (and Section B inflated v1's banners) so lawful_causes can evaluate kings_peace_defied.
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 200000", {"t": ptop})
    try:
        wid_rkp = we._declare_war(conn, we.WarContext(conn, d0 + 10), "cb_claim", v1, v2, {"goal_title": v2, "claimant_cid": r_v1}, d0 + 10, [], private=True)
        wb_rkp = rulers_api._wars_block(conn, rk.Survey(conn, pid, d0 + 10), {}, {}, v1, we.active_wars(conn))
        check("rulers_api._wars_block sets can_kings_peace=True on private vassal war",
              any(w["id"] == wid_rkp and w.get("can_kings_peace") is True for w in wb_rkp), str(wb_rkp))
        we.h01 = lambda _k: 0.99
        res_pkp = we.demand_kings_peace(conn, pid, wid_rkp, "present", d0 + 10)
        we.h01 = lambda _k: 0.0
        lc_kp = we.lawful_causes(conn)
        kp_cause = next((c for c in lc_kp.get("causes") or [] if c["cb"] == "cb_claim" and c["def_top"] == v1), None)
        ctx_kp = we.WarContext(conn, d0 + 10)
        jb_a, jb_d = we._judged_banners(ctx_kp, ptop, v1)
        decl_kp = we.player_declare(conn, "cb_claim", v1)
        w_pun = next((w for w in we.active_wars(conn) if w["id"] == decl_kp.get("war_id")), None) if decl_kp.get("ok") else None
        con_a = {}
        if w_pun:
            we._complete_muster(conn, ctx_kp, w_pun, "attacker", d0 + 10)
            h_atk = one(conn, "MATCH (h:HostNode {war_id: $w, side: 'attacker'}) RETURN h.contributions ORDER BY h.id LIMIT 1", {"w": w_pun["id"]})
            con_a = json.loads(h_atk[0]) if h_atk and h_atk[0] else {}
        law_ar = dungeon._lawful_arrest_cause(conn, pid, r_v1)
        check("kings_peace_defied gives pressable private cb_claim, excludes defiant subtree & grants lawful arrest",
              res_pkp.get("outcome") == "defy" and bool(kp_cause and kp_cause.get("private") is True)
              and jb_a == ctx_kp.strength(ptop, exclude=v1) and jb_d == ctx_kp.strength(v1)
              and bool(w_pun and we._det(w_pun["detail"]).get("private") and w_pun["cb"] == "cb_claim")
              and v1 not in con_a and v2 in con_a and law_ar[:2] == (True, "treason"),
              f"out={res_pkp.get('outcome')} priv={kp_cause and kp_cause.get('private')} jb={(jb_a, jb_d)} con_a={list(con_a)} ar={law_ar}")
    finally:
        we.h01 = orig_h01
        clear_wars(conn)
        conn.execute("MATCH (c:Character {id: $p})-[cl:CLAIM_ON]->(t:TitleNode {id: $v}) DELETE cl", {"p": pid, "v": v1})
        wst_cl = we._load_state(conn); (wst_cl.get("kings_peace_defied") or {}).pop(v1, None); we._save_state(conn, wst_cl)
        conn.execute("MATCH (t:TitleNode)-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) WHERE t.id IN [$a, $b] DELETE r", {"a": v1, "b": v2})
        conn.execute("MATCH (t:TitleNode), (l:TitleNode {id: $l}) WHERE t.id IN [$a, $b] CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"a": v1, "b": v2, "l": liege})
    # Blocker 8 regression: ended private war drops & voids stale kings_peace instrument
    wid_kp3 = we._declare_war(conn, we.WarContext(conn, d0 + 11), "cb_claim", ptop, v1, {"goal_title": v1, "claimant_cid": pid}, d0 + 11, [], private=True)
    we.register_kings_peace()
    kp_st = dp.send(conn, "kings_peace", r_liege, pid, {"war_id": wid_kp3, "liege_title": p_liege, "atk_title": ptop, "def_title": v1, "ask": True, "cover": ""}, d0 + 11, from_title=p_liege, to_title=ptop, immediate=True)
    kp_iid = kp_st["id"]
    seen_before = any(p["inst_id"] == kp_iid for p in dp.pending_for(conn, pid))
    we._make_peace(conn, next(w for w in we.active_wars(conn) if w["id"] == wid_kp3), "white", d0 + 11, [])
    seen_after = any(p["inst_id"] == kp_iid for p in dp.pending_for(conn, pid))
    dp.daily_step(conn, d0 + 12)
    kp_rec = (dp.load_state(conn).get("instruments") or {}).get(kp_iid) or {}
    check("stale kings_peace dropped from pending_for & voided (war_over) on daily_step",
          seen_before and (not seen_after) and kp_rec.get("state") == "void" and kp_rec.get("void_why") == "war_over",
          f"before={seen_before} after={seen_after} rec={kp_rec}")
    clear_wars(conn)
    om_st = fe._load_state(conn); n_tid0 = len(om_st.get("tidings") or [])
    try:
        om.h01 = lambda _k: 0.0
        m_fp = {"id": "m_fp_probe", "kind": "forge_pretext", "owner_pid": r_v1, "officer_cid": r_v1, "target_tid": ptop, "due_day": d0, "state": "open", "ai": True}
        out_fp = om._resolve_claim(conn, om_st, m_fp, om._graph(conn), d0)
        fp_ltr = next((l for l in pe.all_letters(conn) if l.get("recipient_cid") == pid and l.get("instrument") == "forged_pretext_caught"), None)
        check("OI-3038 caught AI forge_pretext pushes tiding + urgent letter",
              out_fp == "discovered" and len(om_st.get("tidings") or []) > n_tid0 and bool(fp_ltr and fp_ltr.get("urgent")), f"out={out_fp} ltr={bool(fp_ltr)}")
    finally:
        om.h01 = orig_om_h01

    # F. Pillar 4 Contract C, Pre-emption & Defensive War-Pact
    print("\n[F] Pillar 4 Contract C, pre-emption & defensive war-pacts")
    wst_p4 = we._load_state(conn)
    wst_p4.setdefault("ambitions", {})[liege] = {"target_top": ptop, "cause": "cb_claim", "stage": "ready", "since_day": d0}
    we._save_state(conn, wst_p4)
    we.boost_ambition_defiance(conn, liege, d0)
    check("boost_ambition_defiance stamps defied_day", we._load_state(conn)["ambitions"][liege].get("defied_day") == d0)
    check("abandon_ambition ends ambition & sets warn_cooldowns",
          we.abandon_ambition(conn, liege, "warned", d0, cooldown_days=365)
          and liege not in (we._load_state(conn).get("ambitions") or {})
          and (we._load_state(conn).get("warn_cooldowns") or {}).get(f"{liege}|{ptop}") == d0 + 365)
    wst_p4 = we._load_state(conn)
    wst_p4.setdefault("ambitions", {})[liege] = {"target_top": ptop, "cause": "cb_claim", "stage": "preparing", "since_day": d0}
    we._save_state(conn, wst_p4)
    check("alliances._pact_holds accepts defensive war-pact against aiming rival",
          alliances._pact_holds(conn, ptop, v2, {"kind": "war", "by": ptop, "against": liege}, wst=wst_p4))


def main():
    print("=== vassal_wars probe ===")
    db = kuzu.Database(world_paths.db_file()); conn = kuzu.Connection(db)
    try: run(conn)
    finally: conn.close(); db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ==="); sys.exit(0 if FAIL == 0 else 1)

if __name__ == "__main__": main()
