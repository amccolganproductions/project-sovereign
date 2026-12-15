"""npc_courts_probe.py - Pillar 5 (OI-2283 + Cases C5g-2b/C7/C8 + AFK-1129 + spy_staff Pillar 4 fixes).
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_courts_probe
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import (ai_courts, carriers, case_trail, cover_up, deeds, diplomacy, finance_engine as fe, finance_policy as fp,  # noqa: E402
                idle_engine as ie, justice_engine as je, probe_fixtures, realm_knowledge as rk,
                rumours as ru, spy_staff, town_court, war_engine as we, word, world_paths)

PASS = FAIL = 0
D = 765000
M = D * 1440


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")


def main():
    print("=== npc courts probe (Pillar 5 + spy_staff) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_cu_h01, real_spy_h01, real_ru_odds = cover_up._h01, spy_staff.h01, ru.INVENT_ODDS

    def rows(q, p=None):
        r = conn.execute(q, p or {}); out = []
        while r.has_next(): out.append(r.get_next())
        return out

    def fort_of(co):
        r = rows("MATCH (:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) WHERE f.type = 'Fortification' "
                 "RETURN f.id ORDER BY f.id LIMIT 1", {"c": co})
        return r[0][0] if r else ""

    def char(cid, home="", traits=(), noble=False):
        probe_fixtures.create_cypher(
            conn, "CREATE (c:Character {id: $id, name: $id, gold: 200, roles: [], council_of: '', visible_traits: $t, "
                  "hidden_traits: [], piety: 50, oft_guilty: 0, is_noble: $nb, is_dead: false, is_placeholder: false, "
                  "home_id: $h, gender: 'm', dob: date('1030-01-01')})",
            {"id": cid, "t": list(traits), "nb": bool(noble), "h": home})
        if home: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": home})

    def loc(lid, typ, parent=""):
        probe_fixtures.create_full(conn, "LocationNode", {"id": lid, "name": lid, "type": typ})
        if parent: conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)", {"a": parent, "b": lid})

    def move_p(pid, lid):
        conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
        if lid: conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"p": pid, "l": lid})

    try:
        deeds.configure(conn); deeds.ensure_schema(conn); je.configure(conn)
        rk.ensure_schema(conn); we.configure(conn); ai_courts.invalidate()
        pid, pcos = word._player(conn), ru._player_counties(conn)
        orig_p = next((r[0] for r in rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                                          "RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})), "")
        loc("nc_far_county", "County"); loc("nc_far_fort", "Fortification", "nc_far_county")
        loc("nc_vac_county", "County"); loc("nc_vac_fort", "Fortification", "nc_vac_county")

        # A. Capped AI courts scoping + Tier 1 visited
        capped = ai_courts.capped_ai_courts(conn)
        check("A1 capped_ai_courts <= 8, non-empty, disjoint from player, skips disconnected",
              0 < len(capped) <= ai_courts.AI_COURTS_CAP and not (set(capped) & pcos) and "nc_far_county" not in capped, str(capped))
        ai_co = next((co for co in capped if je._county_lord(conn, co)[0] and fort_of(co)), "")
        lord_a, fort_a = (je._county_lord(conn, ai_co)[0], fort_of(ai_co)) if ai_co else ("", "")
        check("A2 real capped NPC county has living lord and fort", bool(ai_co and lord_a and fort_a), f"{ai_co} {lord_a} {fort_a}")
        if not (ai_co and lord_a and fort_a): return
        far_real = next((r[0] for r in rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                                            "WHERE t.tier = 'Count' RETURN DISTINCT l.id ORDER BY l.id")
                         if r[0] not in pcos and r[0] not in capped and fort_of(r[0])), "")
        if far_real:
            move_p(pid, fort_of(far_real)); ai_courts.invalidate()
            top1 = ai_courts.capped_ai_courts(conn, cap=1)
            check("A3 Tier 1 visited NPC county takes top priority", top1 == (far_real,), f"{top1} vs {far_real}")
            move_p(pid, orig_p); ai_courts.invalidate()
        # Blocker 4 regression: Tier 4 spy_agents & envoy to_top (without dest_fort) enter capped_ai_courts
        far_pair = [(r[0], r[1]) for r in rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                                               "WHERE t.tier = 'Count' RETURN DISTINCT l.id, t.id ORDER BY l.id")
                    if r[0] not in pcos and r[0] not in capped and fort_of(r[0])]
        if len(far_pair) >= 2:
            (co_spy, _t_spy), (co_env, tid_env) = far_pair[0], far_pair[1]
            fst_t4 = fe._load_state(conn)
            fst_t4.setdefault("spy_agents", {})["ag_t4_probe"] = {
                "id": "ag_t4_probe", "owner_pid": pid, "state": "running", "dest_fort": fort_of(co_spy)}
            fe._save_state(conn, fst_t4)
            dst_t4 = diplomacy.load_state(conn)
            dst_t4.setdefault("envoys", {})["env_t4_probe"] = {
                "id": "env_t4_probe", "by": pid, "state": "posted", "to_top": tid_env, "dest_fort": "", "since": D}
            diplomacy.save_state(conn, dst_t4)
            ai_courts.invalidate()
            cap_t4 = ai_courts.capped_ai_courts(conn, cap=16)
            check("A4 Tier 4 spy_agents & envoy to_top (no dest_fort) qualify for capped_ai_courts",
                  co_spy in cap_t4 and co_env in cap_t4, f"spy={co_spy} env={co_env} cap={cap_t4}")
            fst_t4["spy_agents"].pop("ag_t4_probe", None); fe._save_state(conn, fst_t4)
            dst_t4["envoys"].pop("env_t4_probe", None); diplomacy.save_state(conn, dst_t4)
            ai_courts.invalidate()

        # B. Unrest theft-at-70 in capped AI county + vacant guard
        title_a = rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $c}) WHERE t.tier = 'Count' "
                       "RETURN t.id ORDER BY t.id LIMIT 1", {"c": ai_co})[0][0]
        char("nc_thief", fort_a)
        probe_fixtures.create_full(conn, "TitleNode", {"id": "title_nc_vac", "name": "Vac", "tier": "Count"})
        conn.execute("MATCH (t:TitleNode {id: 'title_nc_vac'}), (l:LocationNode {id: 'nc_vac_county'}) CREATE (t)-[:CAPITAL_LOCATION]->(l)")
        st = fe._load_state(conn); st.setdefault("unrest", {}).update({title_a: 85, "title_nc_vac": 85})
        teeth = fp.unrest_flags(st, title_a, {"day_ord": D, "county_ids": [ai_co], "county_titles": {ai_co: title_a}})
        check("B1 unrest_flags(3-arg) fires unrest_crime at >= 70", ai_co in (teeth.get("unrest_crime") or []), str(teeth))
        st["unrest_crime_q"] = {ai_co: "nc-m1", "nc_vac_county": "nc-m1"}
        fp.consume_flags(conn, st, D); fe._save_state(conn, st)
        uc = rows("MATCH (k:CaseNode) WHERE k.county_id = $co AND k.crime = 'theft' AND k.state = 'accused' "
                  "RETURN k.id ORDER BY k.minted_minute DESC, k.id LIMIT 1", {"co": ai_co})
        vac_c = rows("MATCH (k:CaseNode) WHERE k.county_id = 'nc_vac_county' RETURN k.id")
        check("B2 unrest theft mints accused in capped AI county, skips vacant", bool(uc) and not vac_c, f"{uc} {vac_c}")
        if uc:
            for dd in range(D + 1, D + 35):
                je.migrate_and_moots(conn, dd, [])
                if (je.case_of(conn, uc[0][0]) or {}).get("state") not in ("accused", "moot"): break
            check("B3 NPC moot tries and settles unrest theft",
                  (je.case_of(conn, uc[0][0]) or {}).get("state") not in ("accused", "moot"))

        # C. Tales, cover-ups (5d wait + lord excluded from hush), inquiry solver, 14d acquittal close, found_slain
        for cid in ("nc_liar", "nc_tgt", "nc_b1", "nc_b2", "nc_cul", "nc_wit", "nc_ally", "nc_far_liar", "nc_far_tgt"):
            char(cid, "nc_far_fort" if "far" in cid else fort_a, ("Deceitful",) if "liar" in cid else ())
        for a, b, sc in (("nc_liar", "nc_tgt", -80), ("nc_far_liar", "nc_far_tgt", -80),
                         ("nc_ally", "nc_cul", 80), ("nc_b1", "nc_cul", -75)):
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                         {"a": a, "b": b, "s": sc})
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:HAS_MET]->(y)", {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: 'nc_cul'}), (y:Character {id: 'nc_ally'}) CREATE (x)-[:MARRIED_TO]->(y)")
        ru.INVENT_ODDS = 1.0
        minted = ru.invent_daily(conn, D + 2, ["nc_liar", "nc_far_liar"],
                                 place_of_soul={"nc_liar": fort_a, "nc_far_liar": "nc_far_fort"},
                                 county_of={fort_a: ai_co, "nc_far_fort": "nc_far_county"})
        check("C1 invent_daily mints in capped AI county and skips far county",
              len(minted) == 1 and (deeds.get(conn, minted[0]) or {}).get("county_id") == ai_co, str(minted))
        ie._TALE_KEEP_CACHE.clear()
        for b in ("nc_b1", "nc_b2"):
            deeds.learn(conn, b, minted[0], "told", M + 2880, feel=False, queue=False)
            deeds.set_belief(conn, b, minted[0], "believed", minute=M + 2880)
        wb = len(fe._load_state(conn).get("word_queue") or [])
        bt_ctx = {"cid": "nc_liar", "name": "nc_liar", "trait_names": ["Deceitful"], "age": 30,
                  "grudge": {"cid": "nc_tgt"}, "admired": set(), "player_id": pid}
        bt_res = ie._execute_tale(conn, fort_a, bt_ctx, {"target": {"name": "nc_tgt"},
                                  "tale_pick": {"target_cid": "nc_tgt", "deed_id": minted[0]}},
                                  "bring_tale", {"cid": "nc_tgt", "name": "nc_tgt"}, M + 2880)
        wa = len(fe._load_state(conn).get("word_queue") or [])
        check("C2 live bring_tale in NPC county teaches NPC lord with zero player word",
              bt_res == "tale" and bool(deeds.via_of(conn, lord_a, minted[0])) and wa == wb,
              f"res={bt_res} via={deeds.via_of(conn, lord_a, minted[0])} w={wb}->{wa}")
        did_c = deeds.record(conn, "theft", "nc_cul", victim_id=lord_a, witnesses=["nc_wit", lord_a],
                             place_id=fort_a, fort_id=fort_a, county_id=ai_co, minute=M + 4000, deed_id="deed_nc_cul")
        case_trail.lay(conn, did_c, "theft", place=fort_a, room="", minute=M + 4000,
                       present=["nc_cul", "nc_wit", "nc_b1"], keep=["nc_cul"])
        for b in ("nc_b1", "nc_b2", "nc_wit"):
            deeds.learn(conn, b, did_c, "saw" if b == "nc_wit" else "told", M + 4000, feel=False, queue=False)
            deeds.set_belief(conn, b, did_c, "believed", minute=M + 4000)
        bday = next((D + 4 + o for o in range(40) if je.h01(f"npc_bring|{D + 4 + o}|{did_c}|nc_b1") < ai_courts.AI_BRING_P), D + 4)
        ai_courts.npc_bring_tale_daily(conn, bday, {ai_co})
        kc_r = rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": did_c})
        check("C3 npc_bring_tale_daily opens inquiry with note_asked", bool(kc_r), str(kc_r))
        if kc_r:
            kc = kc_r[0][0]
            ai_courts.npc_inquiries_daily(conn, bday + 2, {ai_co})
            check("C4 npc_inquiries_daily waits AI_INQ_DAYS (open at +2d)", je.case_of(conn, kc)["state"] == "inquiry")
            cover_up._h01 = lambda _k: 0.0
            st = fe._load_state(conn); st["cover_up"] = {"cursor_day": bday}; fe._save_state(conn, st)
            cover_up.daily(conn, bday + 1)
            lh = rows("MATCH (c:Character {id: $l})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN coalesce(r.hushed_by, '')", {"l": lord_a, "d": did_c})
            wh = rows("MATCH (c:Character {id: 'nc_wit'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN coalesce(r.hushed_by, '')", {"d": did_c})
            check("C5 cover_up runs in capped AI county during 5d wait and skips hushing NPC lord",
                  bool(wh and wh[0][0] == "nc_cul") and (not lh or not lh[0][0]), f"wit={wh} lord={lh}")
            n_res = ai_courts.npc_inquiries_daily(conn, bday + ai_courts.AI_INQ_DAYS, {ai_co})
            check("C6 npc_inquiries_daily resolves cleanly at +5d", n_res >= 1 and je.case_of(conn, kc)["state"] != "inquiry",
                  f"{n_res} {je.case_of(conn, kc)['state']}")
        did_aq = deeds.record(conn, "theft", "nc_tgt", victim_id=lord_a, place_id=fort_a, fort_id=fort_a,
                              county_id=ai_co, minute=M + 1000, deed_id="deed_nc_aq")
        kaq = je.open_inquiry(conn, did_aq, opened_by="nc_b1", minute=M + 1000)["case_id"]
        det_aq = je.case_of(conn, kaq)["detail_obj"]
        det_aq["acquittals"] = [{"cid": "nc_tgt", "crime": "theft", "doom": "acquitted", "by": lord_a, "day": D + 10}]
        je._set_case(conn, kaq, detail=json.dumps(det_aq))
        ai_courts.npc_inquiries_daily(conn, D + 16, {ai_co})
        stay_open = je.case_of(conn, kaq)["state"] == "inquiry"
        ai_courts.npc_inquiries_daily(conn, D + 24, {ai_co})
        check("C7 post-acquittal inquiry stays open at +6d and auto-closes at +14d",
              stay_open and je.case_of(conn, kaq)["state"] == "settled", f"{stay_open} {je.case_of(conn, kaq)['state']}")
        char("nc_vic", fort_a); char("nc_kil", fort_a); char("nc_far_v", "nc_far_fort")
        deeds.record(conn, "murder", "nc_kil", victim_id="nc_vic", place_id=fort_a, fort_id=fort_a,
                     county_id=ai_co, minute=M + 5000, deed_id=deeds.death_id("nc_vic"))
        deeds.record(conn, "murder", "nc_far_liar", victim_id="nc_far_v", place_id="nc_far_fort", fort_id="nc_far_fort",
                     county_id="nc_far_county", minute=M + 5000, deed_id=deeds.death_id("nc_far_v"))
        fs_ai = case_trail.found_slain(conn, "nc_vic", "nc_kil", place=fort_a, county=ai_co, minute=M + 5000, present=["nc_b1", "nc_b2", "nc_kil"])
        fs_far = case_trail.found_slain(conn, "nc_far_v", "nc_far_liar", place="nc_far_fort", county="nc_far_county",
                                        minute=M + 5000, present=["nc_far_tgt", "nc_far_liar"])
        check("C8 found_slain opens in capped AI county (told_unknown), skips far county",
              bool(fs_ai) and not fs_far and deeds.via_of(conn, lord_a, deeds.death_id("nc_vic")) == "told_unknown",
              f"{fs_ai} {fs_far} {deeds.via_of(conn, lord_a, deeds.death_id('nc_vic'))}")

        # D. AFK-1129 pruning + Spec 6.5 visited-keep player moot witnessing
        char("nc_far_nob", "nc_far_fort", noble=True)
        je._DAILY_MOOT.on = True
        try:
            check("D1 AFK-1129 prunes distant commoner judgement and keeps distant noble",
                  not ai_courts.should_record_far_judgement(conn, {"county_id": "nc_far_county", "accused_id": "nc_far_tgt"})
                  and ai_courts.should_record_far_judgement(conn, {"county_id": "nc_far_county", "accused_id": "nc_far_nob"}))
            move_p(pid, fort_a)
            jd_s = town_court.record_judgement(
                conn, {"id": "case_nc_visit", "accused_id": "nc_tgt", "crime": "theft"}, "bot", lord_a,
                M + 6000, ["court:npc_moot"], teach_doers=False, fort_id=fort_a, county_id=ai_co)
            wits = ai_courts.npc_moot_witnesses(conn, {"fort_id": fort_a, "county_id": ai_co, "accused_id": "nc_tgt"},
                                                lord_a, jd_s, M + 6000)
            check("D2 Spec 6.5 visiting player witnesses moot judgement directly (via=saw) + judge + <=3 courtiers",
                  pid in wits and deeds.via_of(conn, pid, jd_s) == "saw" and lord_a in wits and len(wits) <= 5,
                  f"wits={wits} via={deeds.via_of(conn, pid, jd_s)}")
            move_p(pid, orig_p)
        finally: je._DAILY_MOOT.on = False

        # E. spy_staff scandal + Pillar 4 high-station sure-intent & plain cause words
        sd = deeds.record(conn, "suborned", "nc_cul", partner_ids=["nc_wit"], fort_id=fort_a, county_id=ai_co,
                          minute=(D + 5) * 1440, deed_id="deed_nc_sub_spy")
        picked = spy_staff._pick_scandal_deed(conn, pid, fort_a, "k1", D + 6)
        check("E1 _pick_scandal_deed picks recent suborned deed at rival fort", bool(picked and picked["deed_id"] == sd), str(picked))
        sv = rk.Survey(conn, pid)
        rival_top, my_top = sv.realm_top(title_a) or title_a, sv.realm_top(sorted(sv.held.get(pid) or [""])[0])
        ws = we._load_state(conn)
        ws.setdefault("ambitions", {})[rival_top] = {"target_top": my_top, "cause": "cb_de_jure", "stage": "ready",
            "since": D - 10, "stage_since": D - 2, "signs": {"chest": 1, "banners": 1, "council": 0}, "ruler": lord_a, "why": []}
        we._save_state(conn, ws); spy_staff.h01 = lambda _k: 0.0
        facts_w, _pl = spy_staff._do_watch(conn, fe._load_state(conn), {"id": "ag_nc", "cid": "nc_b1", "owner_pid": pid,
            "target_tid": rival_top, "dest_fort": fort_a, "home_fort": fort_a, "task": "watch"}, "success", D + 6, {"holder": {rival_top: lord_a}}, lord_a)
        check("E2 _do_watch uses plain war_catalog cause words (no raw cb_*)",
              "cb_" not in " ".join(facts_w) and "old right of fealty" in " ".join(facts_w), str(facts_w))
        st_s, inf_rec = fe._load_state(conn), {"id": "inf_nc", "cid": "nc_b2", "owner_pid": pid, "target_tid": rival_top,
                                               "host_fort": fort_a, "state": "active", "station": "high", "unpaid_months": 0}
        spy_staff._informer_month(conn, st_s, inf_rec, {"holder": {rival_top: lord_a}}, D + 6, f"{D + 6}", 0)
        pl_i = (carriers.get(conn, inf_rec.get("report_id") or "") or {}).get("payload") or {}
        ftxt = " ".join(pl_i.get("facts") or [])
        check("E3 high-station informer attaches scandal deed + sure intent with plain cause words",
              sd in (pl_i.get("deed_ids") or []) and (pl_i.get("intent") or {}).get("level") == "sure"
              and "cb_" not in ftxt and "old right of fealty" in ftxt, f"pl={pl_i}")
    finally:
        cover_up._h01, spy_staff.h01, ru.INVENT_ODDS = real_cu_h01, real_spy_h01, real_ru_odds
        je._DAILY_MOOT.on = False; conn.close(); db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ==="); sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
