"""slowburn_corruption_probe.py — Epic 1 §2E Slow-Burn Corruption, Officer Alibis,
Reeve 6-Month Receipts, Bandit Witness Memories, Commodity & Marshal Skimming.

Runs on a pristine world COPY via run_probes.py:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe slowburn_corruption_probe
"""
import copy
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
    carts,
    cooked_books as cb,
    council_intel as ci,
    deeds,
    econ,
    finance_audit as fa,
    finance_engine as fe,
    finance_military as fm_mil,
    finance_model as fm,
    justice_engine as je,
    officer_missions as om,
    probe_fixtures,
    purse,
    render_ride as rr,
    strongbox,
    world_doctors as wd,
    world_paths,
)

PASS = 0
FAIL = 0
BASE = 406000


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    return fe._rows(conn, q, p)


def _one(conn, q, p=None):
    return fe._one(conn, q, p)


def _char(conn, cid, name="", roles=(), traits=(), stw=10, intr=8, gold=100, council=""):
    probe_fixtures.create_cypher(
        conn,
        "CREATE (c:Character {id: $id, name: $n, gold: $g, roles: $r, "
        "council_of: $co, visible_traits: $t, hidden_traits: [], stewardship: $s, "
        "is_noble: false, is_dead: false})",
        {"id": cid, "n": name or cid, "g": int(gold), "r": list(roles),
         "co": council, "t": list(traits), "s": int(stw)},
    )
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.intrigue = $i", {"id": cid, "i": int(intr)})
    except Exception:
        pass


def _loc(conn, lid, name, ltype, blob=None):
    conn.execute(
        "CREATE (l:LocationNode {id: $id, name: $n, type: $t, blob: $b, "
        "polygon: '', footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": lid, "n": name, "t": ltype, "b": json.dumps(blob or {})},
    )


def _contains(conn, a, b):
    conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) "
                 "CREATE (x)-[:CONTAINS]->(y)", {"a": a, "b": b})


def _loc_in(conn, cid, lid):
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": lid})


def _tills(conn):
    n = 0
    for (b,) in _rows(conn, 'MATCH (l:LocationNode) WHERE l.blob CONTAINS \'"till"\' RETURN l.blob'):
        try:
            n += int(((json.loads(b) or {}).get("shop") or {}).get("till") or 0)
        except Exception:
            pass
    return n


def _world_coin(conn, est):
    from db import marriage_end
    boxes = sum(purse.balance(conn, (purse.BOX, c_)) for c_ in strongbox.box_owners(conn))
    return (int(_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0]) + boxes
            + int(_one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0])
            + _tills(conn) + marriage_end.escrow_in_flight(conn)
            + sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0)
                  for c in (est.get("counties") or {}).values()))


def main():
    print("=== slowburn corruption probe (Epic 1 §2E) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        fe.ensure_schema(conn)
        fe.ensure_money_scale(conn)
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        if not econ.load(conn).get("counties"):
            wd._mig_econ_seed(conn)

        pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0]
        held = ci._held(conn, pid)
        pt_id, p_county, _ = held[0]

        # ------------------------------------------------------------------
        # A. Single keep-wide low leak roll (~10-14%), size-independent, zero-oracle
        # ------------------------------------------------------------------
        print("\nA. single keep-wide leak roll (size-independent & zero-oracle)")
        for fid, n_clerks in (("sb_fort_small", 2), ("sb_fort_crowd", 15)):
            _loc(conn, fid, fid, "Fortification")
            _loc(conn, f"{fid}_cr", "Counting Room", "Room", {"room_role": "counting"})
            _contains(conn, fid, f"{fid}_cr")
            for i in range(n_clerks):
                c_id = f"{fid}_clk_{i}"
                _char(conn, c_id, f"Clerk {i}", roles=("Clerk",))
                _loc_in(conn, c_id, f"{fid}_cr")
        _char(conn, "sb_stw_sly", "Godwin Sly", roles=("Steward",), traits=("Greedy", "Deceitful"), stw=16, intr=18)
        _char(conn, "sb_stw_clumsy", "Bobo Clumsy", roles=("Steward",), traits=("Greedy",), stw=4, intr=4)

        p_sly = fa.leak_chance(conn, "sb_stw_sly")
        p_clumsy = fa.leak_chance(conn, "sb_stw_clumsy")
        check("A1 leak_chance is damped by officer Intrigue/Stewardship (sly < clumsy, bounded 0.06..0.16)",
              fa.LEAK_MIN <= p_sly < p_clumsy <= fa.LEAK_MAX, f"sly={p_sly:.3f} clumsy={p_clumsy:.3f}")

        hits_small = [fa.witnesses_for(conn, f"d_sb_{i}", "sb_fort_small", officer_cid="sb_stw_sly") for i in range(200)]
        hits_crowd = [fa.witnesses_for(conn, f"d_sb_{i}", "sb_fort_crowd", officer_cid="sb_stw_sly") for i in range(200)]
        rate_s = sum(1 for h in hits_small if h) / 200.0
        rate_c = sum(1 for h in hits_crowd if h) / 200.0
        check("A2 keep-wide leak rate is identical for 2 vs 15 counting-room souls (~6-16%, max 1 witness)",
              abs(rate_s - rate_c) < 1e-9 and 0.05 <= rate_s <= 0.18
              and all(len(h) <= 1 for h in hits_small + hits_crowd),
              f"small={rate_s:.3f} crowd={rate_c:.3f}")

        # Trigger a zero-oracle *_unknown leak on a player title
        st_a = {}
        hit_mkey = next(
            f"1070-{m:02d}" for m in range(1, 80)
            if fa._h01(f"skim_leak|deed_embezzlement_sb_stw_clumsy_sb_tA_1070-{m:02d}") < p_clumsy
            and fa._h01(f"skim_redhanded|deed_embezzlement_sb_stw_clumsy_sb_tA_1070-{m:02d}|"
                        f"{fa.witnesses_for(conn, f'deed_embezzlement_sb_stw_clumsy_sb_tA_1070-{m:02d}', 'sb_fort_crowd', officer_cid='sb_stw_clumsy')[0]}")
            >= fa.P_RED_HANDED
        )
        did_unk = fa.record_skim_deed(
            conn, st_a, "sb_tA", {"cid": "sb_stw_clumsy", "pence": 420, "month_key": hit_mkey, "real_coin": 3000},
            BASE, pid, "sb_fort_crowd", p_county, is_player=True,
        )
        lord_via = deeds.via_of(conn, pid, did_unk)
        case_row = _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state, k.detail ORDER BY k.id LIMIT 1",
                        {"d": did_unk})
        c_det = json.loads(case_row[2] or "{}") if case_row else {}
        v_unk = fa.view(conn, st_a, {"id": "sb_tA", "holder_cid": pid})
        check("A3 leak surfaces zero-oracle told_unknown + inquiry CaseNode with alibi finding (no culprit leaked)",
              lord_via == "told_unknown" and case_row is not None and case_row[1] == "inquiry"
              and any(f.get("k") == "alibi" and f.get("c") == [] for f in (c_det.get("found") or []))
              and v_unk["found_total_pence"] == 0,
              f"via={lord_via} case={case_row} view={v_unk}")

        # ------------------------------------------------------------------
        # B. Spymaster slow-burn intrigue-opposed curve & early told_unknown whispers
        # ------------------------------------------------------------------
        print("\nB. Spymaster slow-burn intrigue-opposed curve & early leak whispers")
        check("B1 CULPRIT_BASE lowered to 0.06 and culprit_chance opposed by officer Intrigue",
              abs(ci.CULPRIT_BASE - 0.06) < 1e-9
              and ci.culprit_chance(10, 16) < ci.culprit_chance(10, 6) < ci.culprit_chance(18, 6),
              f"low={ci.culprit_chance(10, 16):.3f} mid={ci.culprit_chance(10, 6):.3f} hi={ci.culprit_chance(18, 6):.3f}")

        spy = om.seat_holder(conn, pid, "spymaster")
        stw = om.seat_holder(conn, pid, "steward")
        mar = om.seat_holder(conn, pid, "marshal")
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 11", {"c": spy})
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 14", {"c": stw})
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 12", {"c": mar})
        d_b_stw = fa.record_skim_deed(conn, {}, pt_id, {"cid": stw, "pence": 300, "month_key": "1071-01", "real_coin": 2400},
                                      BASE + 10, pid, "", p_county, is_player=False)
        d_b_mar = fa.record_skim_deed(conn, {}, pt_id, {"cid": mar, "pence": 180, "month_key": "1071-01", "real_d": 1500,
                                                        "reported_d": 1680, "kind": "wage_skim", "office": "marshal"},
                                      BASE + 10, pid, "", p_county, is_player=False)
        st_b = {
            "unrest": {},
            "steward": {pt_id: {"cid": stw, "stw": 10, "honest": False, "honest_cid": stw}},
            "marshal": {pt_id: {"cid": mar, "honest": False, "honest_cid": mar}},
        }
        leak_seen_before_culprit = False
        culprit_month = None
        for m_i in range(36):
            ci.daily_step(conn, st_b, BASE + 30 + m_i * 31)
            lks = (st_b.get("intel") or {}).get("leaks") or {}
            if lks and not ci.culprit_of(st_b, pt_id):
                leak_seen_before_culprit = True
            if ci.culprit_of(st_b, pt_id) and culprit_month is None:
                culprit_month = m_i + 1
        rv_b = ci.realm_view(conn, st_b, pid, held, BASE + 30 + 36 * 31)
        check("B2 Spymaster emits zero-oracle leak whisper (renders/garrison_payroll, told_unknown) before naming culprit",
              leak_seen_before_culprit
              and deeds.via_of(conn, pid, d_b_stw) in ("told_unknown", "")
              and (deeds.via_of(conn, pid, d_b_stw) == "told_unknown" or deeds.via_of(conn, pid, d_b_mar) == "told_unknown")
              and all(stw not in json.dumps(lk) and mar not in json.dumps(lk) for lk in rv_b["spymaster"]["leaks"]),
              f"leak_before={leak_seen_before_culprit} cul_mo={culprit_month} vias={(deeds.via_of(conn, pid, d_b_stw), deeds.via_of(conn, pid, d_b_mar))}")
        check("B3 slow-burn Spymaster eventually names clever corrupt Steward/Marshal (not instant Month-1)",
              (culprit_month is None or culprit_month >= 2)
              and (ci.culprit_of(st_b, pt_id) == stw or ci.culprit_of(st_b, pt_id, office="marshal") == mar),
              f"cul_mo={culprit_month} stw={ci.culprit_of(st_b, pt_id)} mar={ci.culprit_of(st_b, pt_id, office='marshal')}")

        # ------------------------------------------------------------------
        # C. Deterministic alibis, hidden_tally metadata & alibi cross-checking
        # ------------------------------------------------------------------
        print("\nC. officer alibis, hidden_tally metadata & Reeve/bandit cross-checks")
        stw_alibis = {fa.pick_alibi("steward", pt_id, f"1072-{m:02d}")[0] for m in range(1, 30)}
        mar_alibis = {fa.pick_alibi("marshal", pt_id, f"1072-{m:02d}", kind="wage_skim")[0] for m in range(1, 30)}
        comm_alibis = {fa.pick_alibi("steward", pt_id, f"1072-{m:02d}", kind="commodity_skim")[0] for m in range(1, 30)}
        check("C1 deterministic alibi pools cover Steward, Marshal, and commodity cover stories",
              stw_alibis <= set(fa.STEWARD_ALIBIS) and len(stw_alibis) >= 3
              and mar_alibis == set(fa.MARSHAL_ALIBIS)
              and comm_alibis == {"spoilage", "market_price"}
              and fa.pick_alibi("steward", pt_id, "1072-04") == fa.pick_alibi("steward", pt_id, "1072-04"),
              f"stw={stw_alibis} mar={mar_alibis} comm={comm_alibis}")

        # ------------------------------------------------------------------
        # D. 6-month Reeve receipt roll & real bandit witness MemoryNodes (Reeve + Carter)
        # ------------------------------------------------------------------
        print("\nD. 6-month Reeve receipt roll & bandit witness MemoryNodes")
        _char(conn, "sb_reeve1", "Reeve Osric", roles=("Reeve",))
        _char(conn, "sb_reeve2", "Reeve Leofric", roles=("Reeve",))
        _char(conn, "sb_outlaw1", "Red Hugh", roles=("Outlaw",))
        st_rr = {}
        pl_rr = {"county": p_county, "lord": pid, "principal": 0, "towns": [
            {"sid": "sb_town1", "name": "Wychhope", "style": "Reeve", "head": "sb_reeve1",
             "head_name": "Reeve Osric", "w": 60.0, "honest": True, "outlaw": "sb_outlaw1", "farm_m": 0},
            {"sid": "sb_town2", "name": "Aldmere", "style": "Reeve", "head": "sb_reeve2",
             "head_name": "Reeve Leofric", "w": 40.0, "honest": True, "outlaw": "", "farm_m": 0},
        ]}
        for m in range(1, 9):
            rr.resolve(copy.deepcopy(pl_rr), st_rr, {"banditry": 0, "corruption": 0}, 1000 + m * 10,
                       BASE + m * 30, f"1073-{m:02d}")
        # Replay month 8 (idempotence check)
        rr.resolve(copy.deepcopy(pl_rr), st_rr, {"banditry": 0, "corruption": 0}, 1080, BASE + 240, "1073-08")
        recs = rr.reeve_receipts(st_rr, p_county)
        check("D1 reeve_receipts retains exact 6-month history without duplicating on replay (town_reports keeps 7 keys)",
              len(recs["sb_town1"]["history"]) == 6
              and [h["mkey"] for h in recs["sb_town1"]["history"]] == [f"1073-{m:02d}" for m in range(3, 9)]
              and set(st_rr["town_reports"]["sb_town1"].keys()) == {
                  "day", "by", "mkey", "render_d", "robbed_d", "said_due_d", "prev_render_d"},
              str(recs["sb_town1"]))

        # Fake bandit alibi on clean month 1073-08 -> ZERO bandit memory on Reeve -> cross_check_alibi CRACKS it!
        chan = om.seat_holder(conn, pid, "chancellor")
        fa.record_skim_deed(conn, st_rr, "sb_t_alibi",
                            {"cid": "sb_stw_sly", "pence": 350, "month_key": "1073-08",
                             "alibi": "bandits", "alibi_text": "Bandits struck the Wychhope render cart."},
                            BASE + 240, pid, "", p_county, is_player=True)
        check("D2 unrobbed Reeve has zero bandit MemoryNode and tally records the alibi",
              not rr.has_bandit_memory(conn, "sb_reeve1", "1073-08")
              and cb.compare_tally(conn, cb.tally_id("sb_t_alibi", "sb_stw_sly"))["rows"][-1].get("alibi") == "bandits")
        cc_fake = fa.cross_check_alibi(conn, st_rr, "sb_t_alibi", chan, BASE + 245,
                                       method="circuit_eyre", county_id=p_county)
        check("D3 circuit_eyre cross-check CRACKS fake bandit alibi (clean receipts + zero bandit memory) & teaches evidence",
              len(cc_fake["cracked"]) == 1 and cc_fake["cracked"][0]["alibi"] == "bandits"
              and deeds.via_of(conn, chan, cc_fake["cracked"][0]["deed_ids"][0]) == "evidence",
              str(cc_fake))

        # Real robbery on 1073-09 writes Law-#10 first-person MemoryNode on robbed Reeve & does NOT falsely crack
        rob_ride = {
            "mkey": "1073-09", "county": p_county, "lord": pid, "day": BASE + 270,
            "towns": {"sb_town1": {"name": "Wychhope", "style": "Reeve", "head": "sb_reeve1",
                                   "share_d": 600, "robbed_d": 320, "skim_d": 0, "delivered_d": 280,
                                   "outlaw": "sb_outlaw1"}},
        }
        rr.after_commit(conn, st_rr, {"id": "sb_t_alibi", "holder": pid}, {"ride": rob_ride, "seat": ""}, {}, BASE + 270, fm)
        mrow = _one(conn, "MATCH (c:Character {id: 'sb_reeve1'})-[:HAS_MEMORY]->(m:MemoryNode {id: 'mem_rob_render_sb_town1_1073-09'}) "
                          "RETURN m.subjective_summary, m.narrative, m.moments, m.memory_type, m.deed_id")
        check("D4 real render robbery writes Law-#10 first-person MemoryNode on robbed Reeve (idempotent)",
              mrow is not None and "Outlaws waylaid me" in str(mrow[0])
              and all(isinstance(x, str) for x in mrow) and rr.has_bandit_memory(conn, "sb_reeve1", "1073-09"),
              str(mrow))
        fa.record_skim_deed(conn, st_rr, "sb_t_realrob",
                            {"cid": "sb_stw_sly", "pence": 200, "month_key": "1073-09",
                             "alibi": "bandits", "alibi_text": "Bandits struck the road."},
                            BASE + 270, pid, "", p_county, is_player=True)
        cc_real = fa.cross_check_alibi(conn, st_rr, "sb_t_realrob", chan, BASE + 272,
                                       method="circuit_eyre", county_id=p_county)
        check("D5 real bandit MemoryNode corroborates bandit activity (does not falsely crack bandit alibi)",
              len(cc_real["cracked"]) == 0, str(cc_real))

        # County trade cart bandit witness MemoryNode on living robbed Carter vs clean Carter
        _char(conn, "sb_carter_rob", "Carter Wat", roles=("Carter",))
        _char(conn, "sb_carter_ok", "Carter Hob", roles=("Carter",))
        est_c = {"carts": {
            "cart_rob": {"carter": "sb_carter_rob", "home_cid": p_county,
                         "last": {"from": p_county, "to": p_county, "good": "grain_sack", "day": BASE + 275, "outcome": "robbed"}},
            "cart_ok": {"carter": "sb_carter_ok", "home_cid": p_county,
                        "last": {"from": p_county, "to": p_county, "good": "grain_sack", "day": BASE + 275, "outcome": "arrived"}},
        }}
        synced = carts.sync_bandit_memories(conn, est_c, {}, BASE + 276)
        cmem = _one(conn, "MATCH (c:Character {id: 'sb_carter_rob'})-[:HAS_MEMORY]->(m:MemoryNode) "
                          "WHERE m.id STARTS WITH 'mem_rob_cart_' "
                          "RETURN m.subjective_summary, m.narrative, m.moments, m.memory_type, m.deed_id ORDER BY m.id LIMIT 1")
        check("D6 robbed Carter gets Law-#10 first-person MemoryNode; unrobbed Carter has none",
              synced >= 1 and cmem is not None and "Bandits ambushed my wain" in str(cmem[0])
              and all(isinstance(x, str) for x in cmem)
              and rr.has_bandit_memory(conn, "sb_carter_rob") and not rr.has_bandit_memory(conn, "sb_carter_ok"),
              f"synced={synced} cmem={cmem}")

        # ------------------------------------------------------------------
        # E. Commodity skimming, Marshal army-wage skimming & discretionary purse skimming (100% coin-conserved!)
        # ------------------------------------------------------------------
        print("\nE. commodity skim, Marshal wage skim & discretionary purse skim (coin conservation)")
        est = econ.load(conn)
        est["counties"][p_county]["folk_d"] = econ.folk_reserve(est, p_county) + 25000
        est["counties"][p_county]["stock"]["grain_sack"] = 80.0
        est["counties"][p_county]["band"] = "plenty"
        econ.reprice_county(est, p_county)
        econ.save(conn, est)

        # E1: Direct off-the-books commodity skim
        st_comm = {"steward": {pt_id: {"cid": stw, "stw": 12, "honest": False, "honest_cid": stw}}}
        grain_pre = float(est["counties"][p_county]["stock"]["grain_sack"])
        cflag = fa.plan_commodity_skim(conn, st_comm, est, {"id": pt_id, "name": "County", "holder": pid, "is_player": True},
                                       "", p_county, "1074-02", BASE + 320, fe.h01, force=True)
        check("E1 dishonest Steward commodity skim diverts surplus grain and stamps spoilage/market_price alibi",
              cflag is not None and cflag["pence"] > 0 and cflag["units"] >= 1.0
              and cflag["alibi"] in ("spoilage", "market_price")
              and float(est["counties"][p_county]["stock"]["grain_sack"]) < grain_pre,
              str(cflag))

        # E2: Discretionary purse skim (strict coin conservation)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10000", {"t": pt_id})
        t_pre = purse.balance(conn, (purse.TITLE, pt_id))
        s_pre = purse.balance(conn, (purse.CHAR, stw))
        p_res = fa.skim_discretionary_purse(conn, st_comm, pt_id, stw, "steward", 200, BASE + 321,
                                            county_id=p_county, lord_cid=pid, execute=True)
        check("E2 discretionary purse skim moves 10-18% title -> officer purse with exact conservation & deed",
              20 <= p_res["skimmed_d"] <= 36 and p_res["net_outlay_d"] + p_res["skimmed_d"] == 200
              and t_pre - purse.balance(conn, (purse.TITLE, pt_id)) == p_res["skimmed_d"]
              and purse.balance(conn, (purse.CHAR, stw)) - s_pre == p_res["skimmed_d"]
              and bool(p_res["deed_id"]),
              str(p_res))

        # E3: Full _run_month with BOTH dishonest Steward & dishonest Marshal -> exact world coin conservation!
        from db import soul_spend as ss
        ss.OFF = True
        top_p = fe.top_title_id(conn, pid, is_player=True) or pt_id
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": top_p})
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Greedy', 'Deceitful']", {"c": mar})
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Greedy', 'Deceitful']", {"c": stw})
        # Force deterministic dishonest honesty snapshots via patched honest_of
        orig_hon = fa.honest_of
        fa.honest_of = lambda c_, cid_, h_, lord_="": False if cid_ in (stw, mar) else orig_hon(c_, cid_, h_, lord_)
        try:
            est = econ.load(conn)
            est["counties"][p_county]["folk_d"] = econ.folk_reserve(est, p_county) + 30000
            est["counties"][p_county]["stock"]["grain_sack"] = 90.0
            est["counties"][p_county]["band"] = "plenty"
            econ.save(conn, est)
            st_m = fe._load_state(conn)
            st_m.setdefault("military", {}).setdefault(top_p, {"retinue": 3, "drill": "none", "walls": 0, "patrol": 0, "escort": 0})
            fe._save_state(conn, st_m)

            mar_g0 = purse.total_wealth(conn, mar)
            w0 = _world_coin(conn, est)
            cap = {"render_of": None, "src": 0, "exit": 0}
            from db import finance_sweep as fsw
            orig_mm, orig_tr = fsw.month_modules, purse.transfer

            def _mm(conn_, fe_, state_, title_list, render_of, *a, **k):
                cap["render_of"] = render_of
                return orig_mm(conn_, fe_, state_, title_list, render_of, *a, **k)

            def _tr(conn_, src, dst, pence, why, **k):
                moved = orig_tr(conn_, src, dst, pence, why, **k)
                if moved and src is None and dst is not None:
                    cap["src"] += int(moved)
                if moved and dst is None and src is not None:
                    cap["exit"] += int(moved)
                return moved

            fsw.month_modules, purse.transfer = _mm, _tr
            try:
                day_run = datetime.date(1075, 5, 1)
                fe._run_month(conn, day_run, day_run.toordinal(), [], st_m, econ=est)
            finally:
                fsw.month_modules, purse.transfer = orig_mm, orig_tr
        finally:
            fa.honest_of = orig_hon

        est_after = econ.load(conn)
        w1 = _world_coin(conn, est_after)
        mine_d = sum(int(r_.get("mine_d") or 0) for r_ in (cap["render_of"] or {}).values())
        resid = (w1 - w0) - mine_d - cap["src"] + cap["exit"]
        mar_g1 = purse.total_wealth(conn, mar)
        mar_deeds = fa.skim_deeds_of(conn, mar, top_p, 0, ref_prefix="garrison_")
        mar_tally = cb.compare_tally(conn, cb.tally_id(top_p, mar))
        check("E3 full _run_month with dishonest Steward + Marshal conserves world coin to the exact penny",
              resid == 0, f"w0={w0} w1={w1} mine={mine_d} src={cap['src']} exit={cap['exit']} resid={resid}")
        check("E4 dishonest Marshal pockets 8-15% garrison wages, mints garrison embezzlement deed + hidden tally + muster discrepancy",
              mar_g1 > mar_g0 and bool(mar_deeds) and mar_tally is not None
              and any(r.get("office") == "marshal" and r.get("alibi") in fa.MARSHAL_ALIBIS for r in mar_tally["rows"])
              and bool((st_m.get("muster_discrepancy") or {}).get(top_p)),
              f"mar_gold={mar_g0}->{mar_g1} deeds={mar_deeds} tally={mar_tally} disc={(st_m.get('muster_discrepancy') or {}).get(top_p)}")
        cc_mar = fa.cross_check_alibi(conn, st_m, top_p, chan, datetime.date(1075, 5, 5).toordinal(), method="muster_roll")
        check("E5 Muster Roll headcount cross-check cracks Marshal wage-skim alibi and teaches evidence",
              len(cc_mar["cracked"]) >= 1 and cc_mar["cracked"][0]["office"] == "marshal"
              and deeds.via_of(conn, chan, mar_deeds[-1][0]) == "evidence",
              str(cc_mar))

        # E6 (Blocker #1): Commodity skim + barn_sales in same month conserves coin & replay-safe
        fa.honest_of = lambda c_, cid_, h_, lord_="": False if cid_ in (stw, mar) else orig_hon(c_, cid_, h_, lord_)
        try:
            p_fort6 = (_one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id LIMIT 1", {"c": p_county}) or [""])[0]
            est6 = econ.load(conn)
            est6["counties"][p_county]["folk_d"] = econ.folk_reserve(est6, p_county) + 250
            est6["counties"][p_county]["stock"]["grain_sack"] = 90.0
            est6["counties"][p_county]["band"] = "plenty"
            est6["counties"][p_county].pop("comm_skim_mk", None)
            if p_fort6:
                econ.barn(est6, p_fort6)["grain_sack"] = 60.0
            econ.save(conn, est6)
            st6 = fe._load_state(conn)
            st6.setdefault("policy", {}).setdefault(top_p, {})["barn_sales"] = "surplus_6"
            fe._save_state(conn, st6)
            w6_0 = _world_coin(conn, est6)
            cap6 = {"render_of": None, "src": 0, "exit": 0}
            orig_mm6, orig_tr6 = fsw.month_modules, purse.transfer
            def _mm6(conn_, fe_, state_, title_list, render_of, *a, **k):
                cap6["render_of"] = render_of
                return orig_mm6(conn_, fe_, state_, title_list, render_of, *a, **k)
            def _tr6(conn_, src, dst, pence, why, **k):
                moved = orig_tr6(conn_, src, dst, pence, why, **k)
                if moved and src is None and dst is not None: cap6["src"] += int(moved)
                if moved and dst is None and src is not None: cap6["exit"] += int(moved)
                return moved
            fsw.month_modules, purse.transfer = _mm6, _tr6
            try:
                day6 = datetime.date(1075, 6, 1)
                fe._run_month(conn, day6, day6.toordinal(), [], st6, econ=est6)
            finally:
                fsw.month_modules, purse.transfer = orig_mm6, orig_tr6
            est6_after = econ.load(conn)
            w6_1 = _world_coin(conn, est6_after)
            mine6 = sum(int(r_.get("mine_d") or 0) for r_ in (cap6["render_of"] or {}).values())
            resid6 = (w6_1 - w6_0) - mine6 - cap6["src"] + cap6["exit"]
            replay_cf = fa.plan_commodity_skim(
                conn, st6, est6_after, {"id": pt_id, "name": "Test", "holder": pid, "is_player": True},
                p_fort6, p_county, "1075-06", day6.toordinal(), fe.h01, force=True)
            check("E6 commodity skim + barn_sales in tight-folk month conserves coin (resid==0) & blocks same-month replay",
                  resid6 == 0 and replay_cf is None,
                  f"resid6={resid6} replay_cf={replay_cf}")
        finally:
            fa.honest_of = orig_hon

        # E7 (Blocker #2 + NIT #2): Two same-day purse skims stay distinct in deeds & tally, and Marshal purse_skim cracks on muster_roll
        d_e7 = datetime.date(1075, 7, 10).toordinal()
        st7 = fe._load_state(conn)
        st7.setdefault("steward", {})[pt_id] = {"cid": stw, "honest": False, "honest_cid": stw}
        st7.setdefault("marshal", {})[top_p] = {"cid": mar, "honest": False, "honest_cid": mar}
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 20000", {"t": pt_id})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 20000", {"t": top_p})
        fa.honest_of = lambda c_, cid_, h_, lord_="": False if cid_ in (stw, mar) else orig_hon(c_, cid_, h_, lord_)
        try:
            p7a = fa.skim_discretionary_purse(conn, st7, pt_id, stw, "steward", 120, d_e7, county_id=p_county, lord_cid=pid, execute=True, seq=11)
            p7b = fa.skim_discretionary_purse(conn, st7, pt_id, stw, "steward", 120, d_e7, county_id=p_county, lord_cid=pid, execute=True, seq=12)
            t7_rows = [r for r in ((cb.compare_tally(conn, cb.tally_id(pt_id, stw)) or {}).get("rows") or [])
                       if r.get("month") == "1075-07" and r.get("kind") == "purse_skim"]
            p7_mar = fa.skim_discretionary_purse(conn, st7, top_p, mar, "marshal", 100, d_e7, county_id=p_county, lord_cid=pid, execute=True, seq=13)
            cc7_mar = fa.cross_check_alibi(conn, st7, top_p, chan, d_e7 + 1, method="muster_roll")
        finally:
            fa.honest_of = orig_hon
        check("E7 same-day purse skims keep distinct deeds & tally rows; Marshal purse_skim cracks on muster_roll",
              bool(p7a["deed_id"]) and bool(p7b["deed_id"]) and p7a["deed_id"] != p7b["deed_id"]
              and len(t7_rows) == 2 and bool(p7_mar["deed_id"])
              and any(c.get("office") == "marshal" and c.get("mkey") == "1075-07" for c in cc7_mar["cracked"]),
              f"a={p7a['deed_id']} b={p7b['deed_id']} tally_n={len(t7_rows)} cc={cc7_mar}")
    finally:
        del conn
        db.close()
    print(f"\n=== slowburn_corruption_probe: {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
