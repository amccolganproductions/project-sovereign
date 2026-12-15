"""war_tier_balance_probe.py — Verify tier-scaled standing retinues (Duke < King < Emperor),
gradual erosion on missed monthly wages (not instant abandonment at gold=0), severe army
battle morale penalties on missed wages, and loyal-vassal civil defense rally.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kuzu
from db import finance_engine as fe, manpower as mp, war_engine as we

_p = _f = 0


def check(label, cond, detail=""):
    global _p, _f
    if cond:
        _p += 1
        print(f"  PASS  {label}")
    else:
        _f += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def main():
    world_dir = os.environ.get("SOVEREIGN_WORLD_DIR") or ""
    if not world_dir:
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset -- use run_probes.py")
        sys.exit(2)
    world_path = os.path.join(world_dir, "world.kuzu")
    db = kuzu.Database(world_path)
    conn = kuzu.Connection(db)
    try:
        # 1. Tier scaling order: Count (0) < Duke < King < Emperor
        d_b = mp.TIER_RETINUE_BANNERS.get("Duke", 0)
        k_b = mp.TIER_RETINUE_BANNERS.get("King", 0)
        e_b = mp.TIER_RETINUE_BANNERS.get("Emperor", 0)
        check("1a tier retinue scales Count(0) < Duke < King < Emperor",
              0 < d_b < k_b < e_b, f"Duke={d_b}, King={k_b}, Emperor={e_b}")

        row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                         "WHERE t.tier = 'Duke' AND coalesce(c.is_dead, false) = false "
                         "RETURN t.id, c.id, coalesce(t.gold, 0) ORDER BY t.id LIMIT 1")
        check("1b found a held Duke title in world", bool(row))
        if row:
            duchy_id, holder_id, orig_gold = str(row[0]), str(row[1]), int(row[2] or 0)
            st = mp.load_state(conn)
            fin = fe._load_state(conn)
            fin.setdefault("arrears", {}).pop(duchy_id, None)
            (fin.get("npc_debt") or {}).pop(duchy_id, None)
            # Clear any existing wage_arrears for this holder
            fin["wage_arrears"] = {
                k: v for k, v in (fin.get("wage_arrears") or {}).items()
                if not (isinstance(v, dict) and str(v.get("by") or "") == holder_id)
            }
            fe._save_state(conn, fin)

            # Spending coffers down to 0d with NO missed wage yet keeps 100% retinue & 0 morale hit
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": duchy_id})
            check("1c gold=0 with 0 missed wage months keeps full Duke retinue (no instant abandonment)",
                  mp.tier_retinue_banners(conn, duchy_id, "Duke") == d_b)
            check("1d gold=0 with 0 missed wage months has 0 morale penalty",
                  we.unpaid_morale_penalty(conn, duchy_id) == 0.0)

            # Gradual erosion: 0 -> 1 -> 2 -> 3 missed wage months
            hs0 = mp.household_strength(conn, st, duchy_id, "Duke")
            host_stub = {"owner_title": duchy_id, "side": "defender", "detail": "{}", "contributions": "{}", "knights": "[]"}
            edge0 = we._host_edge(conn, host_stub, True, {}, raid=False)
            mor0 = we._host_morale(conn, None, host_stub, "defender")

            fin["arrears"][duchy_id] = 1
            fe._save_state(conn, fin)
            r1 = mp.tier_retinue_banners(conn, duchy_id, "Duke")
            hs1 = mp.household_strength(conn, st, duchy_id, "Duke")
            edge1 = we._host_edge(conn, host_stub, True, {}, raid=False)
            mor1 = we._host_morale(conn, None, host_stub, "defender")
            check("1e 1 missed wage month erodes Duke retinue to 70% (not 0)",
                  r1 == int(round(d_b * 0.70)) and 0 < r1 < d_b, f"{r1} vs {d_b}")
            check("1f 1 missed wage month hits _host_morale by -2.5 (tactical _host_edge unchanged)",
                  abs((mor1 - mor0) - (-2.5)) < 1e-6 and abs(edge1 - edge0) < 1e-6,
                  f"mor={mor1 - mor0} edge={edge1 - edge0}")

            fin["arrears"][duchy_id] = 2
            fe._save_state(conn, fin)
            r2 = mp.tier_retinue_banners(conn, duchy_id, "Duke")
            mor2 = we._host_morale(conn, None, host_stub, "defender")
            check("1g 2 missed wage months erodes Duke retinue to 35%",
                  r2 == int(round(d_b * 0.35)) and 0 < r2 < r1, f"{r2} vs {r1}")
            check("1h 2 missed wage months hits _host_morale by -5.0",
                  abs((mor2 - mor0) - (-5.0)) < 1e-6, f"delta={mor2 - mor0}")

            fin["arrears"][duchy_id] = 3
            fe._save_state(conn, fin)
            r3 = mp.tier_retinue_banners(conn, duchy_id, "Duke")
            mor3 = we._host_morale(conn, None, host_stub, "defender")
            check("1i 3 missed wage months dissolves standing retinue to 0", r3 == 0, str(r3))
            check("1j 3 missed wage months hits _host_morale by -7.5",
                  abs((mor3 - mor0) - (-7.5)) < 1e-6, f"delta={mor3 - mor0}")

            # NPC wage_arrears path (without arrears[duchy_id]) triggers the same curve
            fin["arrears"].pop(duchy_id, None)
            fin.setdefault("wage_arrears", {})["ch_test_knight"] = {"by": holder_id, "owed": 120, "months": 2}
            fe._save_state(conn, fin)
            check("1k NPC wage_arrears (2 months) triggers 35% retinue & -5.0 morale",
                  mp.tier_retinue_banners(conn, duchy_id, "Duke") == r2
                  and we.unpaid_morale_penalty(conn, duchy_id) == -5.0)

            # Clear arrears and verify King / Emperor scaling, dust arrears, npc_debt, tier_retinue_pct & sync_strength parity
            fin["wage_arrears"].pop("ch_test_knight", None)
            fe._save_state(conn, fin)
            check("1l King > Duke and Emperor > King when wages are paid",
                  mp.tier_retinue_banners(conn, duchy_id, "King", is_top=True) == k_b > d_b
                  and mp.tier_retinue_banners(conn, duchy_id, "Emperor", is_top=True) == e_b > k_b)
            check("1m sync_strength matches household_strength",
                  mp.sync_strength(conn, st, duchy_id) == hs0)
            check("1n 1d dust arrears ignored (missed==0) while 120d triggers",
                  mp.missed_wage_months(conn, duchy_id, fin_state={"wage_arrears": {"ch_dust": {"by": holder_id, "owed": 1, "months": 3}}}, holder_id=holder_id) == 0
                  and mp.missed_wage_months(conn, duchy_id, fin_state={"wage_arrears": {"ch_mat": {"by": holder_id, "owed": 120, "months": 2}}}, holder_id=holder_id) == 2)
            fin_nd = {"npc_debt": {duchy_id: {"months_short": 2}}}
            check("1o npc_debt.months_short triggers missed_wage_months, erosion & morale",
                  mp.missed_wage_months(conn, duchy_id, fin_state=fin_nd, holder_id=holder_id) == 2
                  and mp.tier_retinue_banners(conn, duchy_id, "Duke", fin_state=fin_nd, holder_id=holder_id, is_top=True) == r2
                  and we.unpaid_morale_penalty(conn, duchy_id, fin_state=fin_nd) == -5.0)
            check("1p tier_retinue_pct=50 halves tier_retinue_banners",
                  mp.tier_retinue_banners(conn, duchy_id, "Duke", fin_state={"military": {duchy_id: {"tier_retinue_pct": 50}}}, holder_id=holder_id, is_top=True) == int(round(d_b * 0.50)))

            # 2. Vassal defense rally scales with missed wage months
            war_dep = {"id": "w_test", "kind": "depose"}
            war_conq = {"id": "w_test2", "kind": "conquest"}

            b_neutral = we._vassal_defense_bonus(conn, war_dep, {"private": True}, "defender", duchy_id, 0)
            b_warm = we._vassal_defense_bonus(conn, war_dep, {"private": True}, "defender", duchy_id, 25)
            b_cold = we._vassal_defense_bonus(conn, war_dep, {"private": True}, "defender", duchy_id, -20)
            b_atk = we._vassal_defense_bonus(conn, war_dep, {"private": True}, "attacker", duchy_id, 25)
            b_non_civil = we._vassal_defense_bonus(conn, war_conq, {"private": False}, "defender", duchy_id, 25)

            check("2a neutral loyal vassal gets full defense rally bonus (0 missed wages)",
                  b_neutral == we.LOYAL_VASSAL_DEFENSE_BONUS, str(b_neutral))
            check("2b warm loyal vassal gets warm defense rally bonus",
                  b_warm == we.LOYAL_VASSAL_DEFENSE_WARM_BONUS > b_neutral, str(b_warm))
            check("2c disgruntled vassal (op=-20) gets no defense rally bonus", b_cold == 0.0, str(b_cold))
            check("2d attacker side gets no defense rally bonus", b_atk == 0.0, str(b_atk))
            check("2e non-civil foreign conquest gets no civil-defense rally bonus", b_non_civil == 0.0, str(b_non_civil))

            fin["arrears"][duchy_id] = 1
            fe._save_state(conn, fin)
            b_m1 = we._vassal_defense_bonus(conn, war_dep, {"private": True}, "defender", duchy_id, 25)
            check("2f 1 missed wage month halves vassal defense rally bonus",
                  b_m1 == we.LOYAL_VASSAL_DEFENSE_WARM_BONUS * 0.5, str(b_m1))

            fin["arrears"][duchy_id] = 2
            fe._save_state(conn, fin)
            b_m2 = we._vassal_defense_bonus(conn, war_dep, {"private": True}, "defender", duchy_id, 25)
            check("2g 2+ missed wage months removes vassal defense rally bonus", b_m2 == 0.0, str(b_m2))

            fin["arrears"].pop(duchy_id, None); fe._save_state(conn, fin)
            # 2h: non-private cb_claim / cb_independence rally + op/arrears gates
            b_cl = we._vassal_defense_bonus(conn, {"id": "w_c", "cb": "cb_claim"}, {"private": False}, "defender", duchy_id, 20)
            b_in = we._vassal_defense_bonus(conn, {"id": "w_i", "cb": "cb_independence"}, {"private": False}, "defender", duchy_id, 0)
            b_lo = we._vassal_defense_bonus(conn, {"id": "w_c", "cb": "cb_claim"}, {"private": False}, "defender", duchy_id, -15)
            fin["arrears"][duchy_id] = 2; fe._save_state(conn, fin)
            b_ar = we._vassal_defense_bonus(conn, {"id": "w_c", "cb": "cb_claim"}, {"private": False}, "defender", duchy_id, 20)
            fin["arrears"].pop(duchy_id, None); fe._save_state(conn, fin)
            check("2h non-private cb_claim & cb_independence trigger defense rally (and fail on op<-10 or missed>=2)",
                  b_cl == we.LOYAL_VASSAL_DEFENSE_WARM_BONUS and b_in == we.LOYAL_VASSAL_DEFENSE_BONUS and b_lo == 0.0 and b_ar == 0.0)

            # 3. battle_math morale_delta breaks through EDGE_CLAMP
            bm0 = we.battle_math("w_mor", 7, 1000, 1000, 10.0, 0.0)
            bm1 = we.battle_math("w_mor", 7, 1000, 1000, 10.0, 0.0, morale_delta=-4.5)
            p1_d, p2_d = bm0["phases"][0]["m"] - bm1["phases"][0]["m"], bm0["phases"][1]["m"] - bm1["phases"][1]["m"]
            check("3a battle_math morale_delta=-4.5 breaks through EDGE_CLAMP",
                  bm0["edge"] == we.EDGE_CLAMP and bm1["edge"] == we.EDGE_CLAMP and bm1.get("morale") == -4.5
                  and abs(p1_d - 1.5) < 0.01 and abs(p2_d - 1.5) < 0.01 and bm1["raw"] <= bm0["raw"] - 4.0,
                  f"p1={p1_d:.3f} p2={p2_d:.3f} raw={bm0['raw']}->{bm1['raw']}")

            # 4. Unpaid morale separated from tactical _judged_edge and applied via battle_math morale_delta
            other_row = _one(conn, "MATCH (t:TitleNode) WHERE t.id <> $t AND coalesce(t.military_strength, 0) > 0 RETURN t.id ORDER BY t.tier DESC, t.id LIMIT 1", {"t": duchy_id})
            ctx0 = we.WarContext(conn, 0)
            je0, _ = we._judged_edge(conn, ctx0, duchy_id, True)
            jm0 = we._judged_morale(conn, ctx0, duchy_id)
            jr0 = we._judged_ratio(conn, ctx0, str(other_row[0]), duchy_id) if other_row else 0.0
            fin["arrears"][duchy_id] = 2; fe._save_state(conn, fin)
            ctx2 = we.WarContext(conn, 0)
            je2, _ = we._judged_edge(conn, ctx2, duchy_id, True)
            jm2 = we._judged_morale(conn, ctx2, duchy_id)
            jr2 = we._judged_ratio(conn, ctx2, str(other_row[0]), duchy_id) if other_row else 1.0
            fin["arrears"].pop(duchy_id, None); fe._save_state(conn, fin)
            check("4a unpaid morale sits in _judged_morale (-5.0) not tactical _judged_edge, shifting _judged_ratio",
                  abs(je2 - je0) < 1e-6 and abs((jm2 - jm0) - (-5.0)) < 1e-6 and jr2 > jr0,
                  f"je={je0}->{je2} jm={jm0}->{jm2} jr={jr0:.3f}->{jr2:.3f}")

            # 5. destrier day-fact adds +0.5 on battle day only
            det_d = {"summons": {"answer": "answer_call", "side": "defender"}, "destrier": {"day": 50, "name": "Gringolet", "bonus": 0.5}}
            e_hit = we._host_edge(conn, host_stub, True, we._player_facts(det_d, 50), raid=False)
            e_old = we._host_edge(conn, host_stub, True, we._player_facts(det_d, 51), raid=False)
            check("5a destrier day-fact adds +0.5 to _host_edge on battle day and 0 on stale day",
                  abs((e_hit - edge0) - 0.5) < 1e-6 and abs(e_old - edge0) < 1e-6, f"hit={e_hit - edge0} old={e_old - edge0}")

            # 6. _effective_wall_level degrades at cond=20 and drops to 0 at cond=0
            seat_c = mp.county_of_title(conn, duchy_id)
            if seat_c:
                crow = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": seat_c})
                raw_blob = crow[0] if crow else ""
                b0 = json.loads(raw_blob) if raw_blob else {}
                try:
                    b0.setdefault("works", {}).setdefault("built", {})["walls"] = {"condition": 20}
                    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": seat_c, "b": json.dumps(b0)})
                    w_dmg = we._effective_wall_level(conn, fin, duchy_id, 2)
                    b0["works"]["built"]["walls"]["condition"] = 0
                    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": seat_c, "b": json.dumps(b0)})
                    w_ruin = we._effective_wall_level(conn, fin, duchy_id, 2)
                    check("6a _effective_wall_level degrades at cond=20 (raw-1) and drops to 0 at cond=0", w_dmg == 1 and w_ruin == 0, f"{w_dmg}/{w_ruin}")
                finally:
                    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": seat_c, "b": raw_blob or "{}"})

            # 7. Active-host unpaid desertion + recall_host_titles (zero phantom combat dead)
            hid, wid = "host_probe_des_1", "w_probe_des_1"
            try:
                conn.execute(
                    "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $t, side: 'defender', banners: 100, "
                    "knights: '[]', levy: '[]', commander_cid: '', contributions: $con, state: 'camped', loc_id: '', "
                    "target_loc: '', journey_trip: '', siege_progress: 0, siege_supply: 0, garrison: 0, created_day: 1, detail: '{}'})",
                    {"id": hid, "w": wid, "t": duchy_id, "con": json.dumps({duchy_id: 100})})
                fin["arrears"][duchy_id] = 2; fe._save_state(conn, fin)
                hrow = we._hosts_of(conn, wid)["defender"]
                des, des_dup = we._apply_unpaid_desertion(conn, {"id": wid}, hrow, 10, fin_state=fin), we._apply_unpaid_desertion(conn, {"id": wid}, hrow, 10, fin_state=fin)
                h_after = we._hosts_of(conn, wid)["defender"]
                c_after = json.loads(h_after["contributions"])
                check("7a active-host unpaid desertion shrinks banners & contributions proportionally (no phantom dead, idempotent)",
                      des == 10 and des_dup == 0 and int(h_after["banners"]) == 90 and sum(c_after.values()) == 90, f"{des}/{des_dup} b={h_after['banners']} con={c_after}")
                rec = we.recall_host_titles(conn, {"id": wid, "detail": "{}"}, h_after, [duchy_id])
                check("7b recall_host_titles pulls remaining survivors cleanly with 0 phantom dead",
                      rec["pulled"] == 90 and rec["dead"] == 0 and rec["banners_left"] == 0, str(rec))
                # 7c multi-title full recall (largest-remainder: 0 ghost banners, con={})
                conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 99, h.contributions = $con, h.detail = '{}'",
                             {"id": hid, "con": json.dumps({"t_r1": 50, "t_r2": 50})})
                h_mt = we._hosts_of(conn, wid)["defender"]
                rec_mt = we.recall_host_titles(conn, {"id": wid, "detail": "{}"}, h_mt, ["t_r1", "t_r2"])
                check("7c multi-title full recall leaves 0 ghost banners and empty contributions",
                      rec_mt["pulled"] == 99 and rec_mt["banners_left"] == 0 and json.loads(h_mt["contributions"]) == {}, str(rec_mt))
                # 7d surv > total partial recall caps pull <= c and updates war['detail'] in place
                conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 120, h.contributions = $con, h.detail = $det",
                             {"id": hid, "con": json.dumps({"t_r1": 50, "t_r2": 30}), "det": json.dumps({"ally_keys": {"t_al": ["t_r2"]}})})
                h_ov, w_ov = we._hosts_of(conn, wid)["defender"], {"id": wid, "detail": json.dumps({"allies": {"defender": ["t_al"], "attacker": []}})}
                rec_ov = we.recall_host_titles(conn, w_ov, h_ov, ["t_al"], as_ally=True)
                check("7d surv > total partial recall caps pulled <= c and updates war['detail'] in place",
                      rec_ov["pulled"] == 30 and rec_ov["banners_left"] == 90 and json.loads(h_ov["contributions"]) == {"t_r1": 50}
                      and json.loads(w_ov["detail"])["allies"]["defender"] == [], f"{rec_ov} {w_ov['detail']}")
            finally:
                conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": hid})
                fin["arrears"].pop(duchy_id, None); fe._save_state(conn, fin)

            # 8. Enemy-territory 50% upkeep marks empty chest broke
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": duchy_id})
            up_e, bk_e = we._side_upkeep(conn, {"attacker_title": duchy_id, "defender_title": duchy_id},
                                         {"banners": 100, "detail": "{}", "created_day": 1}, "attacker", day_ord=10, upkeep_mult=we.ENEMY_TERRITORY_UPKEEP_MULT)
            check("8a enemy-territory 50% upkeep marks empty chest broke", up_e == 0 and bk_e is True, f"{up_e},{bk_e}")
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": duchy_id, "g": orig_gold})

        print(f"\nSUMMARY: {_p} passed, {_f} failed")
        sys.exit(0 if _f == 0 else 1)
    finally:
        conn.close()
        db.close()


if __name__ == "__main__":
    main()
