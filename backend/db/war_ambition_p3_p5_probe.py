"""
war_ambition_p3_p5_probe.py - War Ambition P3-P5 + Spec §6.3 end-to-end probe.

A. P3 road/border sensing & carrier gating ("nothing simply arrives", zero oracle)
B. P3 NPC counter-preparation (`threat_until` + `ruler_ai.sensed_threat`)
C. P3 parley info-stake ambition spill (`parley_turn._spill_ambition_info`)
D. P4 prompts (`realm_facts.court_lines`, `finance_facts.chest_facts`) & Military threats
E. P5 player->AI diplomatic warning (`war_warning` Contract D: back_down / deny / defy)
F. Spec §6.3 AI->player `war_warning` detection & answers (`stand_down` / `deny` / `defy`)

Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe war_ambition_p3_p5_probe
"""
import datetime
import os
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}", flush=True)
    else:
        FAIL += 1
        print(f"  FAIL  {label}  [{detail}]", flush=True)


def _seed_ambition(conn, att_top, tgt_top, ruler_cid, today, stage="host", cause="cb_claim"):
    from db import war_engine as we
    wst = we._load_state(conn)
    wst.setdefault("ambitions", {})[att_top] = {
        "target_top": tgt_top, "cause": cause, "since": today - 30,
        "stage": stage, "stage_since": today - 10, "chest_goal_d": 5000,
        "host_goal": 200, "sought": [tgt_top], "ruler": ruler_cid,
        "signs": {"chest": 0.8, "drill": "some", "companies": 1, "envoys": [tgt_top], "arms_bought": 5},
        "why": ["host"], "judged_m": 0, "best_gap": 0.4, "progress_m": 0, "patience_m": 12,
    }
    we._save_state(conn, wst)


def _clear_intents(conn):
    from db import realm_knowledge as rk
    conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
    rk.invalidate()


def _seat_officer(conn, lord_cid, role, exclude):
    from db import diplomacy as dp
    rows = dp._rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                          "AND NOT 'Player' IN c.roles RETURN c.id, c.roles, coalesce(c.council_of, '') ORDER BY c.id")
    for cid, roles, cof in rows:
        if cof == lord_cid and any(str(r).strip().lower() == role.lower() for r in (roles or [])):
            return cid
    for cid, roles, cof in rows:
        if cid not in exclude and not cof:
            new_roles = list(roles or []) + [role.title()]
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l, c.roles = $r",
                         {"c": cid, "l": lord_cid, "r": new_roles})
            return cid
    return ""


def run():
    from db import (carriers, diplomacy as dp, drama_engine as de, econ as _econ,
                    finance_engine as fe, finance_facts as ff, officer_missions as om,
                    realm_facts as rf, realm_knowledge as rk, ruler_ai as ra,
                    war_engine as we, war_sensing as ws, war_warning as ww)
    import military_api, parley_turn, rulers_api, war_api

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="war_amb_p35_")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "w"), src, "wambp35")
        db, conn = ph.open_world(dst)
        ph.wire(conn)
        de.ensure_schema(conn)
        rk.ensure_schema(conn)
        we.configure(conn)
        war_api.configure(conn)
        military_api.configure(conn)
        ww.register_kinds()

        pid, seat = ph.world_ids(conn)
        today = rk.today_ord(conn)
        _p, my_top, _k = we._player_war_title(conn)
        check("setup: player, seat, war title", bool(pid and seat and my_top), str((pid, seat, my_top)))
        if not (pid and my_top):
            return
        conn.execute("MATCH (w:WarNode) DETACH DELETE w")
        _clear_intents(conn)

        sv = rk.Survey(conn, pid, today, graph_only=True)
        bmap = ws._border_map(conn, sv)
        borders = [t for t in sorted(bmap.get(my_top, set()))
                   if sv.holder.get(t) and sv.holder.get(t) != pid and sv.realm_top(t) != sv.realm_top(my_top)]
        all_other = [t for t in sorted(sv.tier_name)
                     if sv.realm_top(t) == t and sv.holder.get(t) and sv.holder.get(t) != pid
                     and sv.realm_top(t) != sv.realm_top(my_top)]
        rival = borders[0] if borders else (all_other[0] if all_other else "")
        rival_cid = sv.holder.get(rival) or ""
        other = next((t for t in all_other if t != rival), "")
        other_cid = sv.holder.get(other) or ""
        check("setup: bordering rival & second NPC realm found", bool(rival and rival_cid and other and other_cid),
              str((rival, other)))
        if not (rival and rival_cid and other and other_cid):
            return

        used = {pid, rival_cid, other_cid}
        spy_cid = _seat_officer(conn, pid, "spymaster", used)
        used.add(spy_cid)
        mar_cid = _seat_officer(conn, pid, "marshal", used)
        used.add(mar_cid)
        cha_cid = _seat_officer(conn, pid, "chancellor", used)
        used.add(cha_cid)
        riv_mar = _seat_officer(conn, rival_cid, "marshal", used)
        used.add(riv_mar)
        riv_spy = _seat_officer(conn, rival_cid, "spymaster", used)
        used.add(riv_spy)
        # Ensure player's spymaster is at seat so road_rumour stages for Hear his news.
        if spy_cid and seat:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": spy_cid})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": spy_cid, "l": seat})

        # ---- A. P3 Sensing, zero-oracle fog, & carrier gating ----
        print("\nA. P3 road/border sensing & carrier gating")
        _seed_ambition(conn, rival, my_top, rival_cid, today, stage="host", cause="cb_claim")
        book0 = military_api.build_book(conn)
        check("A.1 zero-oracle: raw ambition leaks no Military threat before intel",
              book0["wars"]["threats"] == [] and ww.active_threat_matters(conn, pid, today) == [])
        check("A.2 zero-oracle: player spymaster chest_facts mention no unsensed ambition",
              not any("means war" in l or "arming" in l for l in ff.chest_facts(conn, spy_cid)))

        fst = fe._load_state(conn)
        est = _econ.load(conn)
        # Seed a recent merchant arrival from rival's county to player's county (works even if landlocked).
        riv_cty = next((sv.cap[t] for t in sv.subtree(rival) if t in sv.cap), "")
        my_cty = next((sv.cap[t] for t in sv.subtree(my_top) if t in sv.cap), "")
        if riv_cty and my_cty:
            fst.setdefault("train_log", []).append(
                {"kind": "arrived", "day": today, "origin_county": riv_cty, "dest_county": my_cty})
        # Try consecutive months until keyed road/border roll fires (deterministic across worlds).
        res_s = None
        for step_m in range(12):
            d_try = today + step_m * 31
            if riv_cty and my_cty:
                fst["train_log"][-1]["day"] = d_try
            res_s = ws.month_pass(conn, fst, est, d_try, force=True)
            if res_s["staged_player"] > 0:
                today_s = d_try
                break
        else:
            today_s = today
        check("A.3 war_sensing.month_pass stages road_rumour via carriers for player",
              res_s is not None and res_s["staged_player"] >= 1, str(res_s))
        check("A.4 replay same month is a no-op (skipped=True)",
              ws.month_pass(conn, fst, est, today_s)["skipped"] is True)
        road_items = [it for it in carriers.items(conn, viewer_cid=pid) if it.get("kind") == "road_rumour"]
        check("A.5 nothing simply arrives: intent is still None until delivered",
              bool(road_items) and rk.intent_of(conn, pid, rival, today_s) is None, str(road_items[:1]))
        if road_items:
            carriers.commit_carrier(conn, road_items[0]["id"], pid, how="told", day_ord=today_s)
        ent_road = rk.intent_of(conn, pid, rival, today_s)
        check("A.6 after delivery: road intent commits at signs/rumour (NEVER sure, aim empty)",
              bool(ent_road) and ent_road["level"] in ("signs", "rumour") and ent_road["source"] == "road"
              and ent_road["target_top"] == "", str(ent_road))

        # ---- B. P3 NPC counter-preparation ----
        print("\nB. P3 NPC counter-preparation")
        rk.record_intent(conn, other_cid, rival, "sure", reached_day=today, seen_day=today,
                         target_top=other, stage="host", cause="cb_claim", source="agent")
        fst2 = fe._load_state(conn)
        res_b = ws.month_pass(conn, fst2, est, today + 10, force=True)
        check("B.1 NPC with sure threat gets threat_until set & sensed_threat True",
              res_b["threats_set"] >= 1 and ra.sensed_threat(fst2, other, today + 10),
              str((res_b, (fst2.get("ruler_ai") or {}).get("rulers", {}).get(other))))

        # ---- C. P3 Parley ambition spill ----
        print("\nC. P3 parley info-stake ambition spill")
        _clear_intents(conn)
        note_p = parley_turn._spill_ambition_info(
            conn, {"id": pid}, {"id": riv_mar}, rival_cid, "success", today * 1440 + 600)
        ent_p = rk.intent_of(conn, pid, rival, today)
        check("C.1 parley extraction on rival marshal writes sure intent (source='parley')",
              bool(ent_p) and ent_p["level"] == "sure" and ent_p["source"] == "parley"
              and ent_p["target_top"] == my_top, str(ent_p))
        check("C.2 parley spill directive uses plain cause words (no cb_* IDs, no quotes)",
              bool(note_p) and "cb_" not in note_p and '"' not in note_p, repr(note_p))

        # ---- D. P4 Prompts & Military Book threats ----
        print("\nD. P4 prompts & Military Book threats")
        d_obj = datetime.date.fromordinal(today)
        rl_r = rf.court_lines(conn, rival_cid, state={}, d=d_obj, viewer_cid=pid)
        rl_m = rf.court_lines(conn, riv_mar, state={}, d=d_obj, viewer_cid=pid)
        rl_s = rf.court_lines(conn, riv_spy, state={}, d=d_obj, viewer_cid=pid)
        check("D.1 preparing ruler court_lines has private-counsel ambition FIRST targeting player, no cb_*",
              bool(rl_r) and len(rl_r) <= 4 and "lord before you" in rl_r[0]
              and "do not blurt" in rl_r[0] and "cb_" not in rl_r[0], str(rl_r))
        check("D.2 rival marshal & spymaster court_lines carry their own ambition slice",
              any("host" in l for l in rl_m) and any("lord before you" in l for l in rl_s), str((rl_m, rl_s)))
        pr_state = {"player_rising": {"claimant_id": riv_spy, "title_name": "Test Shire", "kind": "claimant"}}
        rl_cl = rf.court_lines(conn, riv_spy, state=pr_state, d=d_obj, viewer_cid=pid)
        check("D.3 Pillar 1 active player_rising claimant line surfaces in court_lines",
              any("Test Shire" in l and "rising" in l for l in rl_cl), str(rl_cl))
        ff_spy = ff.chest_facts(conn, spy_cid)
        ff_mar = ff.chest_facts(conn, mar_cid)
        check("D.4 Spymaster & Marshal chest_facts include committed threat within BUDGET caps",
              len(ff_spy) <= ff.BUDGET_SPYMASTER and len(ff_mar) <= ff.BUDGET_MARSHAL
              and any("means war" in l for l in ff_spy) and any("means war" in l for l in ff_mar)
              and all("cb_" not in l for l in ff_spy + ff_mar), str((ff_spy, ff_mar)))
        book1 = military_api.build_book(conn)
        ths = book1["wars"]["threats"]
        req_keys = {"attacker_top", "attacker_name", "attacker_ruler_id", "level", "target_top",
                    "target_name", "target_rel", "stage", "cause", "signs", "source", "carrier_name",
                    "seen_date", "reached_date", "age_days", "fresh", "can_warn", "warn_why", "warning_out"}
        check("D.5 Military Book threats & active_threat_matters match Contract D",
              len(ths) >= 1 and req_keys <= set(ths[0].keys()) and ths[0]["can_warn"] is True
              and len(ww.active_threat_matters(conn, pid, today)) >= 1, str(ths[:1]))

        # ---- E. P5 Player->AI diplomatic war_warning ----
        print("\nE. P5 player->AI diplomatic war_warning")
        _clear_intents(conn)
        rk.record_intent(conn, pid, rival, "signs", reached_day=today, seen_day=today, signs=["drill"], source="road")
        ok_no, _ = ww.warn_why(conn, my_top, rival, today)
        check("E.1 warn_why rejects signs-only intel (requires sure)", not ok_no)
        rk.record_intent(conn, pid, rival, "sure", reached_day=today, seen_day=today,
                         target_top=my_top, stage="host", cause="cb_claim", source="agent")
        terms = ww.warning_terms(conn, pid, rival, today)
        check("E.2 warning_terms returns Contract D keys & ok=True",
              terms["ok"] is True and "letter" in terms["vias"] and terms["warning_out"] is None, str(terms))
        sent = ww.send_warning(conn, pid, rival, "present", today, note="Stand down.")
        replies_now = [i for i in (dp.load_state(conn).get("instruments") or {}).values()
                       if i.get("kind") == ww.REPLY_KIND and i.get("reply_of") == sent.get("id")]
        check("E.3 send_warning(present) gets valid AI verdict with no delayed reply letter",
              sent["ok"] is True and sent.get("verdict") in ("back_down", "deny", "defy")
              and isinstance(sent.get("warning_out"), dict) and not replies_now, str((sent, replies_now)))
        ok_cd, why_cd = ww.warn_why(conn, my_top, rival, today + 5)
        check("E.4 90-day cooldown blocks immediate repeat warning", not ok_cd and "lately" in why_cd, str((ok_cd, why_cd)))
        sv_r = rk.Survey(conn, pid, today + 5)
        dip_r = rulers_api._diplomacy_block(conn, sv_r, rival, pid, {"id": rival_cid}, rk.KNOWN)
        check("E.5 rulers_api._diplomacy_block exposes answered warning_out within 90d",
              isinstance(dip_r.get("warning_out"), dict) and dip_r["warning_out"].get("answer") == sent.get("verdict"),
              str(dip_r.get("warning_out")))

        # ---- F. Spec §6.3 AI->Player war_warning ----
        print("\nF. Spec §6.3 AI->player war_warning & answers")
        fst3 = fe._load_state(conn)
        fst3.setdefault("military", {}).setdefault(my_top, {})["drill"] = "some"
        other_cty = next((t for t in sv.subtree(other) if t in sv.cap), other)
        riv_cty_m = next((t for t in sv.subtree(rival) if t in sv.cap), rival)
        fst3.setdefault("missions", []).extend([
            {"id": "m_fab_warn", "kind": "fabricate_claim", "owner_pid": pid, "officer_cid": cha_cid or pid,
             "title_id": my_top, "target_tid": other_cty, "started_day": today, "due_day": today + 90,
             "cost_month": 120, "state": "running", "result": ""},
            {"id": "m_fab_other", "kind": "fabricate_claim", "owner_pid": pid, "officer_cid": cha_cid or pid,
             "title_id": my_top, "target_tid": riv_cty_m, "started_day": today, "due_day": today + 90,
             "cost_month": 120, "state": "running", "result": ""},
        ])
        fe._save_state(conn, fst3)
        r_ai = ww.send_ai_warning(conn, other_cid, other, pid, my_top, today, reason="arming")
        check("F.1 send_ai_warning seals war_warning to player", r_ai["ok"] and bool(r_ai["id"]))
        dp.daily_step(conn, today + 60)
        pend = [p for p in dp.pending_for(conn, pid) if p["inst_id"] == r_ai["id"]]
        check("F.2 arrived AI warning lands in pending_for with stand_down/deny/defy answers",
              bool(pend) and [a["id"] for a in pend[0]["answers"]] == ["stand_down", "deny", "defy"], str(pend))
        ans1 = dp.answer(conn, r_ai["id"], "stand_down", day_ord=today + 61)
        fst_after = fe._load_state(conn)
        ms_after = {m["id"]: m for m in fst_after.get("missions") or [] if isinstance(m, dict) and "id" in m}
        check("F.3 stand_down clears drill, recalls rival fabricate_claim & writes real Kuzu TRUCE_WITH edge",
              ans1["ok"] and fst_after["military"][my_top]["drill"] == "none"
              and (ms_after.get("m_fab_warn") or {}).get("state") == "cancelled"
              and (ms_after.get("m_fab_other") or {}).get("state") == "running"
              and "recall" in " ".join(ans1.get("lines") or []).lower()
              and we._truce_between(conn, other, my_top, today + 62)
              and we._truce_between(conn, other, my_top, today + 61 + 365),
              str((ans1, fst_after["military"][my_top], ms_after.get("m_fab_warn"), ms_after.get("m_fab_other"))))
        rk.record_intent(conn, pid, other, "sure", reached_day=today + 62, seen_day=today + 62,
                         target_top=my_top, stage="ready", cause="cb_claim", source="agent")
        ok_tr, why_tr = ww.warn_why(conn, my_top, other, today + 62)
        fst_tr = fe._load_state(conn)
        fst_tr.setdefault("military", {}).setdefault(my_top, {})["drill"] = "some"
        we._bump_opinion(conn, other_cid, pid, -80)
        real_ws_h01 = ws.h01
        ws.h01 = lambda _k: 0.0
        try:
            tr_warned = ws._ai_warn_player(conn, fst_tr, rk.Survey(conn, pid, today + 62, graph_only=True),
                                           {my_top: {other}}, {other_cid: 20}, today + 62, ws._mk(today + 62), pid)
        finally:
            ws.h01 = real_ws_h01
        check("F.3b real TRUCE_WITH blocks both ww.warn_why and war_sensing._ai_warn_player",
              (not ok_tr) and ("truce" in why_tr) and tr_warned == 0, str((ok_tr, why_tr, tr_warned)))
        r_ai2 = ww.send_ai_warning(conn, rival_cid, rival, pid, my_top, today + 100, reason="claim")
        dp.daily_step(conn, today + 160)
        ans2 = dp.answer(conn, r_ai2["id"], "defy", day_ord=today + 161)
        fst_defy = fe._load_state(conn)
        check("F.4 defy sets AI threat_until +180d & records sure intent on player",
              ans2["ok"] and ra.sensed_threat(fst_defy, rival, today + 300)
              and (rk.intent_of(conn, rival_cid, my_top, today + 161) or {}).get("level") == "sure",
              str((ans2, (fst_defy.get("ruler_ai") or {}).get("rulers", {}).get(rival))))
    finally:
        if conn is not None:
            conn.close()
        if db is not None:
            db.close()
    print(f"\nSUMMARY: {PASS} passed, {FAIL} failed")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    run()
