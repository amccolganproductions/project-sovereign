"""war_levers_depth_probe.py — Verify Batch 3 battle depth, skills, occult, terrain/winter/unrest,
moat/palisade, wall breach work damage, officer/company parity, and symmetrical Faith AI.
"""
import datetime
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kuzu
from db import (
    alliances, arms, castle_plan, castellans, conditions, econ, fight,
    finance_engine as fe, finance_military as fm, officer_missions as om,
    outfit_store, religion, religion_engine as re_eng, religion_mechanics as rm,
    ruler_ai as rai, siege_parley as sp, skills,
    vampire, vampire_sun, war_engine as we, war_field as wf,
    war_leaguer as wl, witch_craft as wc,
)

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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _set_clock(conn, d, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})


def _mk_war(conn, wid, atk, dfn, goal, *, cb="cb_conquest", tier="B", sd=1, detail="{}"):
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: $cb, attacker_title: $a, defender_title: $d, goal_title: $g, "
        "claimant_cid: '', started_day: $sd, ended_day: 0, status: 'raging', outcome: '', score: 0, "
        "tier: $tier, holy: false, detail: $det, private: false})",
        {"id": wid, "cb": cb, "a": atk, "d": dfn, "g": goal, "sd": int(sd), "tier": tier, "det": detail},
    )


def _mk_host(conn, hid, wid, owner, side, banners, state, loc="", tloc="", cmd="", sd=1, det="{}"):
    conn.execute(
        "CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $o, side: $s, banners: $b, "
        "knights: '[]', levy: '[]', commander_cid: $c, contributions: '{}', state: $st, loc_id: $loc, "
        "target_loc: $tloc, journey_trip: '', siege_progress: 0, siege_supply: 60, garrison: 200, "
        "created_day: $sd, detail: $det})",
        {"id": hid, "w": wid, "o": owner, "s": side, "b": int(banners), "c": cmd, "st": state,
         "loc": loc, "tloc": tloc, "sd": int(sd), "det": det},
    )


def main():
    world_dir = os.environ.get("SOVEREIGN_WORLD_DIR") or ""
    if not world_dir:
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset -- use run_probes.py")
        sys.exit(2)
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
    conn = kuzu.Connection(db)
    try:
        we.ensure_schema(conn)
        conditions.configure(conn)
        d0_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time ORDER BY g.id LIMIT 1")
        orig_date = d0_row[0] if (d0_row and d0_row[0]) else datetime.date(1066, 10, 14)
        orig_time = int(d0_row[1]) if (d0_row and d0_row[1] is not None) else 720
        _set_clock(conn, datetime.date(1066, 7, 15), 720)
        d_sum = datetime.date(1066, 7, 15).toordinal()
        d_win = datetime.date(1067, 1, 15).toordinal()

        # Pick stable cast & places from any world
        chars = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                            "AND NOT 'Player' IN coalesce(c.roles, []) RETURN c.id ORDER BY c.id LIMIT 6")
        cmd1, cmd2 = str(chars[0][0]), str(chars[1][0])
        pid_row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN coalesce(c.roles, []) RETURN c.id ORDER BY c.id LIMIT 1")
        pid = str(pid_row[0]) if pid_row else str(chars[2][0])
        dukes = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                            "WHERE t.tier = 'Duke' AND coalesce(c.is_dead, false) = false "
                            "RETURN t.id, c.id ORDER BY t.id LIMIT 3")
        duke_t, duke_c = str(dukes[0][0]), str(dukes[0][1])
        duke2_t, duke2_c = str(dukes[1][0]), str(dukes[1][1])
        counties = _rows(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
                               "MATCH (h:Character)-[:HOLDS_TITLE]->(t) WHERE coalesce(h.is_dead, false) = false "
                               "RETURN t.id, l.id, h.id ORDER BY t.id LIMIT 4")
        ct_id, c_loc, c_holder = str(counties[0][0]), str(counties[0][1]), str(counties[0][2])
        fort_id = we._county_fort(conn, ct_id) or ""

        # =====================================================================
        # 1. Commander Conditions, Drunk, Blind, Age & Sev-4 Benching
        # =====================================================================
        print("\n1. Commander conditions, traits, age & sev-4 benching")
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 14, c.dob = $dob, "
                     "c.visible_traits = [], c.hidden_traits = [], c.physical_traits = [], c.temp_traits = '[]'",
                     {"c": cmd1, "dob": datetime.date(1036, 1, 1)})
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 11, c.dob = $dob, "
                     "c.visible_traits = [], c.hidden_traits = [], c.physical_traits = [], c.temp_traits = '[]'",
                     {"c": cmd2, "dob": datetime.date(1036, 1, 1)})
        check("1a healthy young commander effective martial == 14", we._effective_commander_martial(conn, cmd1) == 14)

        now_m = d_sum * 1440 + 720
        conditions.add(conn, cmd1, "wound", 2, now_m, source="test", hp_cost=0)
        check("1b sev-2 wound drops effective martial by -1 (14 -> 13)", we._effective_commander_martial(conn, cmd1) == 13)
        conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '[]'", {"c": cmd1})
        conditions.add(conn, cmd1, "wound", 3, now_m, source="test", hp_cost=0)
        check("1c sev-3 wound drops effective martial by -3 (14 -> 11)", we._effective_commander_martial(conn, cmd1) == 11)

        # Add active Drunk temp trait
        tt_raw = json.loads(_one(conn, "MATCH (c:Character {id: $c}) RETURN c.temp_traits", {"c": cmd1})[0] or "[]")
        tt_raw.append({"trait": "Drunk", "until_min": now_m + 300, "source": "test"})
        conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = $tt", {"c": cmd1, "tt": json.dumps(tt_raw)})
        check("1d Drunk drops effective martial by -2 (11 -> 9)", we._effective_commander_martial(conn, cmd1) == 9)

        conn.execute("MATCH (c:Character {id: $c}) SET c.physical_traits = ['Blind']", {"c": cmd1})
        check("1e Blind drops effective martial by -6 (9 -> 3)", we._effective_commander_martial(conn, cmd1) == 3)

        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $dob, c.physical_traits = [], c.temp_traits = '[]'",
                     {"c": cmd1, "dob": datetime.date(1000, 1, 1)})  # age 66
        check("1f age >= 65 drops effective martial by -2 (14 -> 12)", we._effective_commander_martial(conn, cmd1) == 12)
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $dob", {"c": cmd1, "dob": datetime.date(990, 1, 1)})  # age 76
        check("1g age >= 75 drops effective martial by -4 (14 -> 10)", we._effective_commander_martial(conn, cmd1) == 10)
        # Blocker 3 regression: "null" or malformed temp_traits must NEVER skip age penalty
        conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = 'null'", {"c": cmd1})
        m_null_tt = we._effective_commander_martial(conn, cmd1, day_ord=d_sum)
        conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '{bad json'", {"c": cmd1})
        m_bad_tt = we._effective_commander_martial(conn, cmd1, day_ord=d_sum)
        check("1g2 'null' & malformed temp_traits still apply age >= 75 penalty (14 -> 10)",
              m_null_tt == 10 and m_bad_tt == 10, f"null={m_null_tt}, bad={m_bad_tt}")
        raw_m = int(_one(conn, "MATCH (c:Character {id: $c}) RETURN c.martial", {"c": cmd1})[0])
        check("1h cached Character.martial never mutated (still 14)", raw_m == 14, f"got {raw_m}")

        # Sev-4 benching promotes #2 standing riding knight
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $dob, c.temp_traits = '[]'",
                     {"c": cmd1, "dob": datetime.date(1036, 1, 1)})
        h_bench = {"owner_title": ct_id, "side": "attacker", "detail": "{}", "contributions": "{}",
                   "commander_cid": cmd1, "knights": json.dumps([cmd1, cmd2])}
        check("1i healthy commander stays in command", we._battle_commander(conn, h_bench) == cmd1)
        conditions.add(conn, cmd1, "wound", 4, now_m, source="test", hp_cost=0)
        check("1j sev-4 gravely wounded commander benched; #2 knight steps up",
              we._battle_commander(conn, h_bench) == cmd2, f"got {we._battle_commander(conn, h_bench)}")
        # Note 2 regression: leaderless host with primary benched at sev >= 4 still emits commander_unfit
        from db import war_view as _wv
        h_leaderless = {"id": "h_wv_sev4", "owner_title": ct_id, "side": "attacker", "state": "camped",
                        "detail": "{}", "contributions": "{}", "commander_cid": cmd1, "knights": "[]"}
        fv_sev4 = _wv.factors_view(conn, {"id": "w_wv_sev4", "attacker_title": ct_id, "defender_title": duke_t,
                                          "goal_title": duke_t, "detail": "{}"},
                                   "attacker", d_sum, {"attacker": h_leaderless})
        check("1k war_view emits commander_unfit when primary benched at sev 4 and leaderless",
              we._battle_commander(conn, h_leaderless) == ""
              and any(f["key"] == "commander_unfit" for f in fv_sev4), f"factors={fv_sev4}")
        conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '[]'", {"c": cmd1})

        # =====================================================================
        # 2. Witchcraft Hex Penalty in war_engine & fight.py (Unhexed / -10 / Warded -5)
        # =====================================================================
        print("\n2. Witchcraft hex penalties in war_engine & fight.py")
        wst = wc.load_witch_state(conn)
        wst["hex_penalties"].pop(cmd1, None)
        wc.save_witch_state(conn, wst)
        h_hex = {"owner_title": ct_id, "side": "attacker", "detail": "{}", "contributions": "{}",
                 "commander_cid": cmd1, "knights": "[]"}
        e_unhex = we._host_edge(conn, h_hex, False, {}, raid=False, day_ord=d_sum, now_min=720)
        f_unhex = fight._load_fighter(conn, cmd1, "a", kind="brawl", aim="subdue", weapon_override="fists", now_min=now_m)
        f_def = fight._fighter_from_spec({"cid": "tdef", "martial": 8, "weapon": "fists"}, "b", "brawl", "tdef")

        wst["hex_penalties"][cmd1] = {"mod": -10, "day": d_sum, "warded": False}
        wc.save_witch_state(conn, wst)
        e_hex10 = we._host_edge(conn, h_hex, False, {}, raid=False, day_ord=d_sum, now_min=720)
        f_hex10 = fight._load_fighter(conn, cmd1, "a", kind="brawl", aim="subdue", weapon_override="fists", now_min=now_m)
        check("2a -10 hex drops _host_edge by -1.0", abs((e_hex10 - e_unhex) - (-1.0)) < 1e-6, f"{e_hex10 - e_unhex}")
        check("2b fight._load_fighter records hex_pen=-10 (0 when unhexed)", f_unhex["hex_pen"] == 0 and f_hex10["hex_pen"] == -10)

        # Verify fight._resolve_strike margin drop of -2 on -10 hex with deterministic seed
        hits_0 = sum(1 for s in range(40) if fight._resolve_strike(
            None, {"meta": {}}, 1, dict(f_unhex), dict(f_def), random.Random(s), def_move="strike")["band"] != "miss")
        hits_10 = sum(1 for s in range(40) if fight._resolve_strike(
            None, {"meta": {}}, 1, dict(f_hex10), dict(f_def), random.Random(s), def_move="strike")["band"] != "miss")
        check("2c -10 hex lowers fight strike hit rate vs unhexed", hits_10 < hits_0, f"{hits_10} vs {hits_0}")

        wst["hex_penalties"][cmd1] = {"mod": -5, "day": d_sum, "warded": True}
        wc.save_witch_state(conn, wst)
        e_hex5 = we._host_edge(conn, h_hex, False, {}, raid=False, day_ord=d_sum, now_min=720)
        check("2d warded -5 hex halves _host_edge penalty to -0.5", abs((e_hex5 - e_unhex) - (-0.5)) < 1e-6, f"{e_hex5 - e_unhex}")
        wst["hex_penalties"].pop(cmd1, None)
        wc.save_witch_state(conn, wst)

        # =====================================================================
        # 3. Vampire Daytime Penalty vs Night Sortie / Escalade / Raid Bonus
        # =====================================================================
        print("\n3. Vampire daytime Sun-sick penalty vs night raid/sortie/escalade bonus")
        orig_sky = vampire_sun.sky_sheltered
        try:
            vampire_sun.sky_sheltered = lambda _c, _n, now_min=None: False
            e_mortal_day = we._host_edge(conn, h_hex, False, {}, raid=False, battle_loc=c_loc, day_ord=d_sum, now_min=720)
            e_mortal_nraid = we._host_edge(conn, h_hex, False, {}, raid=True, battle_loc=c_loc, day_ord=d_sum, now_min=60)
            conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Vampire']", {"c": cmd1})
            e_vamp_day = we._host_edge(conn, h_hex, False, {}, raid=False, battle_loc=c_loc, day_ord=d_sum, now_min=720)
            e_vamp_nraid = we._host_edge(conn, h_hex, False, {}, raid=True, battle_loc=c_loc, day_ord=d_sum, now_min=60)
            vampire_sun.sky_sheltered = lambda _c, _n, now_min=None: True
            e_vamp_shlt = we._host_edge(conn, h_hex, False, {}, raid=False, battle_loc=c_loc, day_ord=d_sum, now_min=720)
        finally:
            vampire_sun.sky_sheltered = orig_sky
        check("3a vampire commander in sunlit daytime battle takes -1.5 edge",
              abs((e_vamp_day - e_mortal_day) - (-1.5)) < 1e-6, f"{e_vamp_day - e_mortal_day}")
        check("3b sky-sheltered vampire commander takes 0 sun penalty",
              abs(e_vamp_shlt - e_mortal_day) < 1e-6, f"{e_vamp_shlt - e_mortal_day}")
        check("3c vampire commander in night raid gains +1.5 edge",
              abs((e_vamp_nraid - e_mortal_nraid) - 1.5) < 1e-6, f"{e_vamp_nraid - e_mortal_nraid}")

        _set_clock(conn, datetime.date(1066, 7, 15), 60)  # 01:00 AM night
        vm_night = wf.personal_combat_mods(conn, cmd1, night_bonus=True)
        _set_clock(conn, datetime.date(1066, 7, 15), 720)  # 12:00 PM day
        vm_day = wf.personal_combat_mods(conn, cmd1, night_bonus=True)
        check("3d vampire night escalade/raid grants +3 personal roll bonus (0 by day)",
              vm_night["vamp_bonus"] == 3 and vm_day["vamp_bonus"] == 0, f"{vm_night} {vm_day}")

        _set_clock(conn, datetime.date(1066, 7, 15), 60)
        p_sort_v = wl._sortie_success_p(conn, {"goal_title": ct_id}, {"garrison": 400, "target_title": ct_id, "wall_holder": cmd1})
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = []", {"c": cmd1})
        p_sort_m = wl._sortie_success_p(conn, {"goal_title": ct_id}, {"garrison": 400, "target_title": ct_id, "wall_holder": cmd1})
        check("3e vampire night sortie boosts sortie success odds by +0.15",
              abs((p_sort_v - p_sort_m) - 0.15) < 1e-6, f"{p_sort_v} vs {p_sort_m}")
        # Blocker 3 regression: resolve_battle with vampire commander is invariant across GameState.current_time
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Vampire']", {"c": cmd1})
        orig_sky2 = vampire_sun.sky_sheltered
        try:
            vampire_sun.sky_sheltered = lambda _c, _n, now_min=None: False
            w_vinv = {"id": "w_vamp_inv", "attacker_title": duke_t, "defender_title": ct_id,
                      "goal_title": ct_id, "cb": "cb_conquest", "detail": "{}"}
            ha_v = {"id": "ha_v", "owner_title": duke_t, "side": "attacker", "banners": 400,
                    "commander_cid": cmd1, "knights": "[]", "loc_id": c_loc, "detail": "{}", "contributions": "{}"}
            hd_v = {"id": "hd_v", "owner_title": ct_id, "side": "defender", "banners": 400,
                    "commander_cid": cmd2, "knights": "[]", "loc_id": c_loc, "detail": "{}", "contributions": "{}"}
            _set_clock(conn, datetime.date(1066, 7, 15), 60)
            rep_01 = we.resolve_battle(conn, w_vinv, ha_v, hd_v, d_sum)
            _set_clock(conn, datetime.date(1066, 7, 15), 720)
            rep_12 = we.resolve_battle(conn, w_vinv, ha_v, hd_v, d_sum)
        finally:
            vampire_sun.sky_sheltered = orig_sky2
            conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = []", {"c": cmd1})
        check("3f resolve_battle with vampire commander is invariant across GameState.current_time",
              rep_01 == rep_12, f"night={rep_01.get('edge_a')} vs noon={rep_12.get('edge_a')}")
        _set_clock(conn, datetime.date(1066, 7, 15), 720)

        # =====================================================================
        # 4. Terrain (Mountain/River) & Winter Edge + Tier-A March Attrition
        # =====================================================================
        print("\n4. Mountain/river terrain & winter edge + Tier-A march attrition")
        orig_cblob = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": c_loc})[0] or "{}"
        cb = json.loads(orig_cblob) if orig_cblob else {}
        cb["has_mountain"], cb["has_river"] = False, False
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(cb)})
        h_def_t = {"owner_title": ct_id, "side": "defender", "detail": "{}", "contributions": "{}", "knights": "[]"}
        ed_flat = we._host_edge(conn, h_def_t, True, {}, raid=False, battle_loc=c_loc, day_ord=d_sum)
        cb["has_mountain"] = True
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(cb)})
        ed_mtn = we._host_edge(conn, h_def_t, True, {}, raid=False, battle_loc=c_loc, day_ord=d_sum)
        cb["has_river"] = True
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(cb)})
        ed_both = we._host_edge(conn, h_def_t, True, {}, raid=False, battle_loc=c_loc, day_ord=d_sum)
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": orig_cblob})
        check("4a defender mountain (+1.0) & river (+0.5) terrain bonuses apply cleanly",
              abs((ed_mtn - ed_flat) - 1.0) < 1e-6 and abs((ed_both - ed_mtn) - 0.5) < 1e-6,
              f"mtn={ed_mtn - ed_flat}, riv={ed_both - ed_mtn}")

        orig_temp = we._siege_temp_c
        try:
            we._siege_temp_c = lambda _c, _cid, _d: 14.0
            ea_sum = we._host_edge(conn, h_hex, False, {}, raid=False, battle_loc=c_loc, day_ord=d_sum)
            we._siege_temp_c = lambda _c, _cid, _d: -1.0
            ea_win = we._host_edge(conn, h_hex, False, {}, raid=False, battle_loc=c_loc, day_ord=d_win)
        finally:
            we._siege_temp_c = orig_temp
        check("4b winter (<=2C) applies -0.75 attacker edge", abs((ea_win - ea_sum) - (-0.75)) < 1e-6, f"{ea_win - ea_sum}")

        # Tier-A winter march attrition (+0.5% extra daily)
        mh_id = "host_probe_winter_march"
        _mk_host(conn, mh_id, "w_pm", ct_id, "attacker", 1000, "marching", loc=c_loc, tloc=fort_id or c_loc,
                 det=json.dumps({"march_eta": d_win + 10}))
        try:
            orig_temp2 = we._siege_temp_c
            try:
                we._siege_temp_c = lambda _c, _cid, _d: 14.0
                h_m = {"id": mh_id, "side": "attacker", "owner_title": ct_id, "banners": 1000, "state": "marching",
                       "loc_id": c_loc, "target_loc": fort_id or c_loc, "journey_trip": "",
                       "detail": json.dumps({"march_eta": d_win + 10, "last_attrition_day": d_sum - 1})}
                we._march_host(conn, {"id": "w_pm", "detail": "{}"}, h_m, {"kind": "advance", "target_loc": fort_id or c_loc}, d_sum, [])
                b_sum = int(_one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.banners", {"id": mh_id})[0])
                conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 1000", {"id": mh_id})
                we._siege_temp_c = lambda _c, _cid, _d: -2.0
                h_m["detail"] = json.dumps({"march_eta": d_win + 10, "last_attrition_day": d_win - 1})
                we._march_host(conn, {"id": "w_pm", "detail": "{}"}, h_m, {"kind": "advance", "target_loc": fort_id or c_loc}, d_win, [])
                b_win = int(_one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.banners", {"id": mh_id})[0])
            finally:
                we._siege_temp_c = orig_temp2
            check("4c winter adds +0.5% daily march attrition (10 vs 5 on 1000 banners)",
                  (1000 - b_sum) == 5 and (1000 - b_win) == 10, f"sum_loss={1000 - b_sum}, win_loss={1000 - b_win}")
        finally:
            conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": mh_id})

        # =====================================================================
        # 5. Field-Battle Starvation (hungry_weeks) in _host_morale
        # =====================================================================
        print("\n5. Field-battle starvation (hungry_weeks) in _host_morale")
        fst = fe._load_state(conn)
        fst.setdefault("arrears", {}).pop(ct_id, None)
        fe._save_state(conn, fst)
        hm0 = we._host_morale(conn, None, {"owner_title": ct_id, "detail": "{}", "hungry_weeks": 0}, "attacker", fin_state=fst)
        hm2 = we._host_morale(conn, None, {"owner_title": ct_id, "detail": "{}", "hungry_weeks": 2}, "attacker", fin_state=fst)
        hm5 = we._host_morale(conn, None, {"owner_title": ct_id, "detail": "{}", "hungry_weeks": 5}, "attacker", fin_state=fst)
        est_h = econ.load(conn)
        est_h.setdefault("hosts", {})["host_probe_econ_hw"] = {"hungry_weeks": 2}
        econ.save(conn, est_h)
        hm_econ = we._host_morale(conn, None, {"id": "host_probe_econ_hw", "owner_title": ct_id, "detail": "{}"}, "attacker", fin_state=fst)
        est_h["hosts"].pop("host_probe_econ_hw", None); econ.save(conn, est_h)
        check("5a hungry_weeks applies -1.5/wk capped at -4.5 in _host_morale (dict & econ fallback)",
              abs((hm2 - hm0) - (-3.0)) < 1e-6 and abs((hm5 - hm0) - (-4.5)) < 1e-6
              and abs((hm_econ - hm0) - (-3.0)) < 1e-6, f"hm0={hm0}, hm2={hm2}, hm5={hm5}, econ={hm_econ}")

        # =====================================================================
        # 6. County Unrest in _complete_muster & _siege_pass
        # =====================================================================
        print("\n6. County unrest in muster & siege morale")
        # Find a liege with a direct non-player vassal whose live strength > 20 and not in defender subtree
        ctx_u0 = we.WarContext(conn, d_sum)
        v_pair = None
        for vt, lt in sorted(ctx_u0._liege.items()):
            vc, lc = ctx_u0.ruler_of(vt), ctx_u0.ruler_of(lt)
            if not (vc and lc and vc != lc and vc != pid and ctx_u0._title.get(vt, ("", 0, 0))[2] > 20):
                continue
            def_cand = next((t for t in sorted(ctx_u0._title) if t != lt and vt not in ctx_u0.members(t) and t not in ctx_u0.members(lt)), None)
            if def_cand:
                v_pair = (lt, vt, vc, lc, def_cand)
                break
        check("6a found liege-vassal pair for unrest muster test", bool(v_pair))
        if v_pair:
            lt_id, vt_id, vc_id, lc_id, def_u = v_pair
            ctx_u = we.WarContext(conn, d_sum)
            op_u, fear_u = ctx_u.opinion(vc_id, lc_id), ctx_u.fear(vc_id, lc_id)
            ex_u = we._excomm_muster_penalty(conn, ctx_u, lt_id, lc_id, vt_id, vc_id)
            base_rp = we.MUSTER_BASE_P + max(-25.0, min(25.0, op_u / 2.0)) + fear_u / 4.0 + we._seat_marshal_bonus(conn, lt_id) + ex_u
            lo_r, hi_r = max(1.0, base_rp - 19.0), min(98.0, base_rp - 1.0)
            wid_u = next(f"w_unr_{i}" for i in range(1, 2000)
                         if lo_r < we.h01(f"muster|w_unr_{i}|{vt_id}") * 100.0 < hi_r)
            w_u = {"id": wid_u, "attacker_title": lt_id, "defender_title": def_u,
                   "goal_title": def_u, "cb": "cb_conquest", "detail": "{}"}
            fst_u = fe._load_state(conn)
            old_u = (fst_u.get("unrest") or {}).get(vt_id)
            try:
                fst_u.setdefault("unrest", {})[vt_id] = 0; fe._save_state(conn, fst_u)
                we._complete_muster(conn, ctx_u, w_u, "attacker", d_sum)
                h0_u = _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.contributions", {"id": f"host_{wid_u}_{lt_id}"})
                c0_u = json.loads(h0_u[0]) if (h0_u and h0_u[0]) else {}
                conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": f"host_{wid_u}_{lt_id}"})
                # Restore military_strength before re-muster
                for tk, cv in c0_u.items():
                    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = t.military_strength + $c", {"t": tk, "c": int(cv)})
                fst_u["unrest"][vt_id] = 100; fe._save_state(conn, fst_u)
                we._complete_muster(conn, ctx_u, w_u, "attacker", d_sum)
                h1_u = _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.contributions", {"id": f"host_{wid_u}_{lt_id}"})
                c1_u = json.loads(h1_u[0]) if (h1_u and h1_u[0]) else {}
                conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": f"host_{wid_u}_{lt_id}"})
                for tk, cv in c1_u.items():
                    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = t.military_strength + $c", {"t": tk, "c": int(cv)})
                check("6b high unrest (100 -> -20 respond_p) lowers vassal muster commit",
                      int(c1_u.get(vt_id, 0)) < int(c0_u.get(vt_id, 0)), f"u0={c0_u.get(vt_id, 0)}, u100={c1_u.get(vt_id, 0)}")
            finally:
                if old_u is None: fst_u.get("unrest", {}).pop(vt_id, None)
                else: fst_u["unrest"][vt_id] = old_u
                fe._save_state(conn, fst_u)

        # Unrest daily siege def_morale drain (-0.015 * unrest * due)
        wid_su = "w_siege_unrest_p"
        hid_su = f"host_{wid_su}_{duke_t}"
        sg_base = {"invest_day": d_sum, "garrison": 300, "civ_mouths": 20, "town_mouths": 0, "wall_level": 1,
                   "supply": 120, "days_left": 120, "setback": 0, "ration_tier": "full",
                   "atk_morale": 75.0, "def_morale": 75.0, "last_drain_day": d_sum, "drained_days": 0,
                   "last_event_day": d_sum + 20, "recent_events": [], "camp_food_pd": 5000,
                   "target_title": ct_id, "target_loc": fort_id, "can_sortie": False}
        _mk_war(conn, wid_su, duke_t, ct_id, ct_id, tier="B", sd=d_sum - 10, detail=json.dumps({"siege": sg_base}))
        _mk_host(conn, hid_su, wid_su, duke_t, "attacker", 600, "besieging", loc=fort_id, tloc=fort_id, sd=d_sum - 10)
        try:
            est_su = econ.load(conn)
            orig_barn = dict((est_su.get("barns") or {}).get(fort_id) or {}) if fort_id else {}
            if fort_id:
                est_su.setdefault("barns", {})[fort_id] = {"grain_sack": 500.0}
                econ.save(conn, est_su)
            fst_su = fe._load_state(conn)
            fst_su.setdefault("unrest", {})[ct_id] = 0; fe._save_state(conn, fst_su)
            we._siege_pass(conn, we._war_now(conn, wid_su), d_sum + 10, [])
            dm_u0 = float((we._det(we._war_now(conn, wid_su)["detail"]).get("siege") or {}).get("def_morale", 75.0))
            if fort_id:
                est_su = econ.load(conn); est_su.setdefault("barns", {})[fort_id] = {"grain_sack": 500.0}; econ.save(conn, est_su)
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": wid_su, "d": json.dumps({"siege": sg_base})})
            fst_su["unrest"][ct_id] = 100; fe._save_state(conn, fst_su)
            we._siege_pass(conn, we._war_now(conn, wid_su), d_sum + 10, [])
            dm_u100 = float((we._det(we._war_now(conn, wid_su)["detail"]).get("siege") or {}).get("def_morale", 75.0))
            if fort_id:
                est_su = econ.load(conn); est_su.setdefault("barns", {})[fort_id] = orig_barn; econ.save(conn, est_su)
            check("6c county unrest drains def_morale by -0.015*unrest*days (-15 over 10d at unrest=100)",
                  abs((dm_u0 - dm_u100) - 15.0) < 0.05, f"u0={dm_u0}, u100={dm_u100}")
        finally:
            conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": hid_su})
            conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": wid_su})
            fst_su = fe._load_state(conn); fst_su.get("unrest", {}).pop(ct_id, None); fe._save_state(conn, fst_su)

        # =====================================================================
        # 7. Storm Wall Breach Work Damage (-40, clamped >= 0) + Zero-Shapely Moat/Palisade
        # =====================================================================
        print("\n7. Storm wall work damage (-40) & zero-shapely moat/palisade math")
        cb_w = json.loads(orig_cblob) if orig_cblob else {}
        cb_w.setdefault("works", {}).setdefault("built", {})["walls"] = {"condition": 100, "day_done": 1}
        cb_w["works"]["built"]["town_walls"] = {"condition": 30, "day_done": 1}
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(cb_w)})
        c_after1 = we._damage_wall_work(conn, ct_id, fort_id, False, drop=40)
        c_after_tw = we._damage_wall_work(conn, ct_id, fort_id, True, town_loc="", drop=40)
        cb_check = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": c_loc})[0] or "{}")
        check("7a storm wall breach drops walls condition by -40 (100->60) and clamps town_walls (30->0)",
              c_after1 == 60 and c_after_tw == 0
              and cb_check["works"]["built"]["walls"]["condition"] == 60
              and cb_check["works"]["built"]["town_walls"]["condition"] == 0,
              f"{c_after1}, {c_after_tw}")
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": orig_cblob})

        # Zero-shapely moat/palisade check: poison ensure_castle_plan
        orig_ecp = getattr(castle_plan, "ensure_castle_plan", None)
        orig_lcp = castle_plan.load_cached_plan
        try:
            def _boom(*_a, **_kw): raise AssertionError("ensure_castle_plan MUST NOT be called")
            if orig_ecp is not None: castle_plan.ensure_castle_plan = _boom
            castle_plan.load_cached_plan = lambda _fid: None
            mp_fb1 = we._fort_moat_palisade(conn, "fort_uncached_probe_xyz")
            mp_fb2 = we._fort_moat_palisade(conn, "fort_uncached_probe_xyz")
            castle_plan.load_cached_plan = lambda _fid: {"style": {"moat": True}, "curtain": None}
            mp_cached = we._fort_moat_palisade(conn, "fort_cached_probe_xyz")
        finally:
            if orig_ecp is not None: castle_plan.ensure_castle_plan = orig_ecp
            castle_plan.load_cached_plan = orig_lcp
        check("7b _fort_moat_palisade uses load_cached_plan / deterministic hash fallback (never ensure_castle_plan)",
              mp_fb1 == mp_fb2 and mp_cached == {"moat": True, "palisade": True}, f"{mp_fb1} {mp_cached}")

        p_dry = we.siege_progress_at("w_mp", 10, 40, 200, 0, wall_level=1, atk_banners=600, moat=False)
        p_moat = we.siege_progress_at("w_mp", 10, 40, 200, 0, wall_level=1, atk_banners=600, moat=True)
        check("7c wet moat slows siege works pace (-0.12 WALL_PACE_MULT)", p_moat < p_dry, f"moat={p_moat} < dry={p_dry}")

        # Verify palisade (+0.10 walls defense at wall_level=0) increases storm attacker casualties & moat reduces breach_p
        # Use a deterministic assault roll day that misses breach so host loses casualties cleanly
        w_as_id, h_as_id = "w_assault_mp", "h_assault_mp"
        bad_day = next(d for d in range(d_sum, d_sum + 200) if we.h01(f"siege_breach|{w_as_id}|{d}") > 0.96)
        _mk_war(conn, w_as_id, duke_t, ct_id, ct_id, tier="B")
        _mk_host(conn, h_as_id, w_as_id, duke_t, "attacker", 1000, "besieging", loc=fort_id, tloc=fort_id)
        try:
            fst_as = fe._load_state(conn)
            old_wl = (fst_as.get("military") or {}).get(ct_id, {}).get("walls")
            fst_as.setdefault("military", {}).setdefault(ct_id, {})["walls"] = 0
            fe._save_state(conn, fst_as)
            w_as = we._war_now(conn, w_as_id)
            ha_as = {"id": h_as_id, "owner_title": duke_t, "banners": 1000}
            r_no_pal = we._resolve_assault(conn, w_as, {}, {"target_title": ct_id, "target_loc": fort_id, "moat": False, "palisade": False}, ha_as, bad_day, 50, [])
            conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 1000", {"id": h_as_id})
            r_pal = we._resolve_assault(conn, w_as, {}, {"target_title": ct_id, "target_loc": fort_id, "moat": False, "palisade": True}, ha_as, bad_day, 50, [])
            check("7d timber palisade at wall_level=0 adds +0.10 storm wall defense (higher attacker casualties)",
                  r_pal["cas"] > r_no_pal["cas"], f"pal={r_pal['cas']} > no_pal={r_no_pal['cas']}")
            # Find a day where roll sits strictly in [breach_p - 0.08, breach_p) to prove moat stops breach
            base_bp = min(we.SIEGE_BREACH_CAP, we.SIEGE_BREACH_BASE + we.SIEGE_BREACH_PER_PROGRESS * max(0, 50 - we.SIEGE_ASSAULT_MIN))
            edge_day = next(d for d in range(d_sum, d_sum + 500) if (base_bp - 0.075) < we.h01(f"siege_breach|{w_as_id}|{d}") < (base_bp - 0.005))
            conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 1000", {"id": h_as_id})
            r_moat_hold = we._resolve_assault(conn, w_as, {}, {"target_title": ct_id, "target_loc": fort_id, "moat": True, "palisade": False}, ha_as, edge_day, 50, [])
            check("7e wet moat lowers assault breach_p by -0.08 (holds wall on borderline roll)",
                  r_moat_hold["breached"] is False, f"{r_moat_hold}")
            # End-to-end _resolve_assault storm breach drops works['built']['walls']['condition'] by -40
            cb_s = json.loads(orig_cblob) if orig_cblob else {}
            cb_s.setdefault("works", {}).setdefault("built", {})["walls"] = {"condition": 100, "day_done": 1}
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(cb_s)})
            conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 1000", {"id": h_as_id})
            r_br = we._resolve_assault(conn, w_as, {}, {"target_title": ct_id, "target_loc": fort_id, "moat": False, "palisade": False}, ha_as, edge_day, 50, [])
            cb_s2 = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": c_loc})[0] or "{}")
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": orig_cblob})
            check("7f _resolve_assault storm breach drops walls condition 100->60 end-to-end",
                  r_br["breached"] is True and cb_s2["works"]["built"]["walls"]["condition"] == 60,
                  f"br={r_br}, cond={cb_s2.get('works', {}).get('built', {}).get('walls')}")
            # Note 4 regression: gate betrayal (via_gate=True) must NOT damage stone walls
            gate_day = next(d for d in range(d_sum, d_sum + 500)
                            if (base_bp + 0.01) < we.h01(f"siege_breach|{w_as_id}|{d}") < (base_bp + we.GATE_OPENED_BREACH - 0.01))
            cb_g = json.loads(orig_cblob) if orig_cblob else {}
            cb_g.setdefault("works", {}).setdefault("built", {})["walls"] = {"condition": 100, "day_done": 1}
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(cb_g)})
            conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = 1000", {"id": h_as_id})
            sg_gate = {"target_title": ct_id, "target_loc": fort_id, "moat": False, "palisade": False,
                       "gate_opened": {"day": gate_day, "spent": False}}
            r_gt = we._resolve_assault(conn, w_as, {}, sg_gate, ha_as, gate_day, 50, [])
            cb_g2 = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": c_loc})[0] or "{}")
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": orig_cblob})
            check("7g gate betrayal (via_gate=True) spares stone walls (stays 100)",
                  r_gt["breached"] is True and r_gt["via_gate"] is True
                  and cb_g2["works"]["built"]["walls"]["condition"] == 100,
                  f"r_gt={r_gt}, walls={cb_g2.get('works', {}).get('built', {}).get('walls')}")
        finally:
            conn.execute("MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->(:TitleNode) WHERE o.war_id = $w DELETE o", {"g": ct_id, "w": w_as_id})
            conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": h_as_id})
            conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": w_as_id})
            if old_wl is not None:
                fst_as = fe._load_state(conn); fst_as["military"][ct_id]["walls"] = old_wl; fe._save_state(conn, fst_as)

        # Blocker 4 + Note 2 regression: Duchy goal_t storming a non-capital fort damages besieged county walls, not capital's
        from db import manpower as _mp_b4
        d_cap_c = _mp_b4.county_of_title(conn, duke_t) or ""
        alt_ct = next(((str(t), str(cl)) for t, cl, _h in counties if str(cl) != d_cap_c and we._county_fort(conn, str(t))), None)
        if d_cap_c and alt_ct:
            alt_tid, alt_cl = alt_ct
            alt_fort = we._county_fort(conn, alt_tid)
            orig_cap_b = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": d_cap_c})[0] or "{}"
            orig_alt_b = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": alt_cl})[0] or "{}"
            try:
                b_cap = json.loads(orig_cap_b) if orig_cap_b else {}
                b_alt = json.loads(orig_alt_b) if orig_alt_b else {}
                b_cap.setdefault("works", {}).setdefault("built", {})["walls"] = {"condition": 100, "day_done": 1}
                b_alt.setdefault("works", {}).setdefault("built", {})["walls"] = {"condition": 100, "day_done": 1}
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": d_cap_c, "b": json.dumps(b_cap)})
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": alt_cl, "b": json.dumps(b_alt)})
                c_alt_after = we._damage_wall_work(conn, duke_t, alt_fort, False, drop=40)
                b_cap2 = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": d_cap_c})[0] or "{}")
                b_alt2 = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": alt_cl})[0] or "{}")
                # Also verify that if besieged county has NO walls, capital county walls are STILL untouched
                b_alt_nowall = json.loads(orig_alt_b) if orig_alt_b else {}
                b_alt_nowall.setdefault("works", {}).setdefault("built", {}).pop("walls", None)
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": alt_cl, "b": json.dumps(b_alt_nowall)})
                c_alt_none = we._damage_wall_work(conn, duke_t, alt_fort, False, drop=40)
                b_cap3 = json.loads(_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": d_cap_c})[0] or "{}")
                # Also verify Note 2: war_view sees ruined walls on alt_cl (not d_cap_c) when besieging alt_fort under Duchy goal
                b_alt2["works"]["built"]["walls"]["condition"] = 20
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": alt_cl, "b": json.dumps(b_alt2)})
                fv_sg = _wv.factors_view(
                    conn, {"id": "w_b4_wv", "attacker_title": duke2_t, "defender_title": duke_t, "goal_title": duke_t,
                           "detail": json.dumps({"siege": {"invest_day": d_sum, "target_title": duke_t, "target_loc": alt_fort}})},
                    "attacker", d_sum, {})
                check("7h Duchy goal storming non-capital fort damages besieged county walls (60), spares capital (100) & war_view reads besieged county",
                      c_alt_after == 60 and c_alt_none is None
                      and b_cap2["works"]["built"]["walls"]["condition"] == 100
                      and b_cap3["works"]["built"]["walls"]["condition"] == 100
                      and any(f["key"] == "siege_ruined_walls" for f in fv_sg),
                      f"alt={c_alt_after}, none={c_alt_none}, cap2={b_cap2['works']['built']['walls']}, cap3={b_cap3['works']['built']['walls']}, fv={fv_sg}")
            finally:
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": d_cap_c, "b": orig_cap_b})
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": alt_cl, "b": orig_alt_b})

        # =====================================================================
        # 8. NPC Captain/Castellan Parity & Private-War Duke Company Parity
        # =====================================================================
        print("\n8. Officer siege parity & private-war company parity")
        orig_csd = getattr(castellans, "castellan_siege_defense", None)
        try:
            castellans.castellan_siege_defense = lambda _c, _s, _f: {"cid": cmd2, "banners": 24, "martial": 12, "opinion": -35, "betrayal_risk": True}
            g_with = we.siege_garrison_of(conn, ct_id, target_loc=fort_id)
            castellans.castellan_siege_defense = lambda _c, _s, _f: {"cid": "", "banners": 0, "martial": 0, "opinion": 0, "betrayal_risk": False}
            g_without = we.siege_garrison_of(conn, ct_id, target_loc=fort_id)
        finally:
            if orig_csd is None: delattr(castellans, "castellan_siege_defense")
            else: castellans.castellan_siege_defense = orig_csd
        check("8a siege_garrison_of wires castellan_siege_defense banners (+24) & betrayal_risk for NPC seat",
              (g_with["garrison"] - g_without["garrison"]) == 24 and g_with["castellan_betrayal_risk"] is True and g_with["castellan_cid"] == cmd2,
              f"diff={g_with['garrison'] - g_without['garrison']}, risk={g_with['castellan_betrayal_risk']}")

        # Blocker 5 regression: same soul as castellan AND captain must NOT double-count banners
        from db import captain as _cap_b5
        orig_swd5 = _cap_b5.siege_wall_defense
        orig_csd5 = getattr(castellans, "castellan_siege_defense", None)
        try:
            _cap_b5.siege_wall_defense = lambda *_a, **_kw: {"holder_cid": cmd2, "holder_role": "npc", "martial": 15, "band": "veteran", "banners": 50, "can_sortie": True}
            castellans.castellan_siege_defense = lambda _c, _s, _f: {"cid": cmd2, "banners": 32, "martial": 14, "opinion": 10, "betrayal_risk": False}
            g_same = we.siege_garrison_of(conn, ct_id, target_loc=fort_id)
            castellans.castellan_siege_defense = lambda _c, _s, _f: {"cid": cmd1, "banners": 32, "martial": 14, "opinion": 10, "betrayal_risk": False}
            g_diff = we.siege_garrison_of(conn, ct_id, target_loc=fort_id)
            # Non-fort target_loc (county node) still resolves through fort resolution to fort_id
            seen_fids = []
            castellans.castellan_siege_defense = lambda _c, _s, fid_: (seen_fids.append(fid_), {"cid": "", "banners": 0, "martial": 0, "opinion": 0, "betrayal_risk": False})[1]
            we.siege_garrison_of(conn, ct_id, target_loc=c_loc)
        finally:
            _cap_b5.siege_wall_defense = orig_swd5
            if orig_csd5 is None: delattr(castellans, "castellan_siege_defense")
            else: castellans.castellan_siege_defense = orig_csd5
        check("8a2 same soul as castellan & captain takes max(50,32)=50 (no double-count) & county target_loc resolves fort",
              (g_diff["garrison"] - g_same["garrison"]) == 32 and g_same["castellan_banners"] == 0
              and (not fort_id or (seen_fids and seen_fids[0] == fort_id)),
              f"same={g_same['garrison']}, diff={g_diff['garrison']}, seen_fids={seen_fids}, fort={fort_id}")

        # Private-war Duke company parity (1.0x companies + 0.70x levy)
        fst_pw = fe._load_state(conn)
        orig_d_comps = list((fst_pw.get("military") or {}).get(duke_t, {}).get("companies") or [])
        orig_d_str = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.military_strength, 0)", {"t": duke_t})[0])
        try:
            fst_pw.setdefault("military", {}).setdefault(duke_t, {})["companies"] = [{"kind": "foot", "size": 200, "readiness": 1.0}]
            fe._save_state(conn, fst_pw)
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 1000", {"t": duke_t})
            ctx_pw = we.WarContext(conn, d_sum)
            wid_pw = "w_priv_co_parity"
            w_pw = {"id": wid_pw, "attacker_title": duke_t, "defender_title": duke2_t, "goal_title": ct_id,
                    "cb": "cb_conquest", "detail": json.dumps({"private": True})}
            we._complete_muster(conn, ctx_pw, w_pw, "attacker", d_sum)
            hpw = _one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.contributions", {"id": f"host_{wid_pw}_{duke_t}"})
            cpw = json.loads(hpw[0]) if (hpw and hpw[0]) else {}
            conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": f"host_{wid_pw}_{duke_t}"})
            for tk, cv in cpw.items():
                conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = t.military_strength + $c", {"t": tk, "c": int(cv)})
            # Expected for duke_t: int((1000 - 200) * 0.70) + 200 = 560 + 200 = 760 (NOT 700!)
            check("8b private-war Duke commits 1.0x hired companies + 0.70x levy (760 vs 700)",
                  int(cpw.get(duke_t, 0)) == 760, f"got {cpw.get(duke_t)}")
        finally:
            fst_pw = fe._load_state(conn); fst_pw.setdefault("military", {}).setdefault(duke_t, {})["companies"] = orig_d_comps
            fe._save_state(conn, fst_pw)
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s", {"t": duke_t, "s": orig_d_str})

        # =====================================================================
        # 9. All 5 Skills + arms.py Gear (personal_band, escalade_band, Dip/Stew/Intr/Learn)
        # =====================================================================
        print("\n9. All 5 skills + arms gear in personal_band / escalade_band / siege / upkeep")
        pb0 = wf.personal_band("w_pb", d_sum, pid, "reserve", True)
        pb1 = wf.personal_band("w_pb", d_sum, pid, "reserve", True, martial_bonus=6, gear_bonus=5, cond_pen=3)
        eb0 = wl.escalade_band("w_eb", d_sum, pid, "gatehouse", True)
        eb1 = wl.escalade_band("w_eb", d_sum, pid, "gatehouse", True, martial_bonus=6, gear_bonus=5, cond_pen=3, vamp_bonus=3)
        check("9a personal_band & escalade_band backward-compatible kwargs shift total cleanly",
              (pb1[1] - pb0[1]) == 8 and (eb1[1] - eb0[1]) == 11, f"pb={pb1[1] - pb0[1]}, eb={eb1[1] - eb0[1]}")

        # Live gear read via arms.py
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 14, c.temp_traits = '[]'", {"c": cmd2})
        outfit_store.wear(conn, cmd2, {"armour": {"g": "hauberk"}, "blade": {"g": "arming_sword"}})
        mods_live = wf.personal_combat_mods(conn, cmd2)
        check("9b personal_combat_mods reads live martial//2 (7) and arms gear (>=5: hauberk 3 + sword 2)",
              mods_live["martial_bonus"] == 7 and mods_live["gear_bonus"] >= 5 and mods_live["cond_pen"] == 0, f"{mods_live}")

        # Diplomacy: siege_parley yield odds & war_field._act_add_words oration boost
        orig_sk = skills.skill_of
        try:
            skills.skill_of = lambda _c, _cid, nm: 18 if nm == "diplomacy" else 8
            py_hi = sp._yield_offer_p(conn, pid, {}, False, 4, 30.0, 50)
            skills.skill_of = lambda _c, _cid, nm: 2 if nm == "diplomacy" else 8
            py_lo = sp._yield_offer_p(conn, pid, {}, False, 4, 30.0, 50)
        finally:
            skills.skill_of = orig_sk
        check("9c Diplomacy raises siege_parley yield odds (+0.12 high vs -0.09 low)",
              py_hi > py_lo + 0.15, f"hi={py_hi:.3f}, lo={py_lo:.3f}")

        # Oration boost via Diplomacy in war_field._act_add_words
        wid_or = "w_orat_dip"
        _mk_war(conn, wid_or, duke_t, ct_id, ct_id, tier="A", detail=json.dumps({"goal_name": "Test"}))
        try:
            # Compute player's current trait mod so our chosen roll crosses ORATION_DC cleanly with Dip=18 vs Dip=2
            prow_or = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits, c.physical_traits", {"c": pid})
            ptoks = {t.strip().lower() for t in ((prow_or[0] or []) + (prow_or[1] or []) + (prow_or[2] or []))} if prow_or else set()
            tmod_or = sum(m for nm, m in wf.ORATION_TRAIT_MODS if nm in ptoks)
            od = next(d for d in range(1, 2000) if 48 <= (1 + int(we.h01(f"field_oration|{wid_or}|{d}|{pid}") * 100) + tmod_or) <= 55)
            orig_sk2 = skills.skill_of
            try:
                skills.skill_of = lambda _c, _cid, nm: 18 if nm == "diplomacy" else 8
                wf._act_add_words(conn, {}, {"war_id": wid_or, "day": od, "phase": "oration"}, "add_words", "Hold fast!")
                b_hi = we._det(we._war_now(conn, wid_or)["detail"]).get("oration", {}).get("band")
                skills.skill_of = lambda _c, _cid, nm: 2 if nm == "diplomacy" else 8
                wf._act_add_words(conn, {}, {"war_id": wid_or, "day": od, "phase": "oration"}, "add_words", "Hold fast!")
                b_lo = we._det(we._war_now(conn, wid_or)["detail"]).get("oration", {}).get("band")
            finally:
                skills.skill_of = orig_sk2
            check("9d Diplomacy boosts war_field._act_add_words oration band (high > low)",
                  b_hi == "success" and b_lo in ("partial_failure", "full_failure"), f"hi={b_hi}, lo={b_lo}")
        finally:
            conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": wid_or})

        # Stewardship: siege larder burn & campaign upkeep (-1%/pt above 8, cap -12%)
        burn_0 = we._siege_daily_burn({"garrison": 1000, "civ_mouths": 0, "ration_tier": "full", "stew_disc": 0.0})[0]
        burn_12 = we._siege_daily_burn({"garrison": 1000, "civ_mouths": 0, "ration_tier": "full", "stew_disc": 0.12})[0]
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": ct_id})
        orig_sk3 = skills.skill_of
        try:
            skills.skill_of = lambda _c, _cid, nm: 8
            up_8, _ = we._side_upkeep(conn, {"attacker_title": ct_id, "defender_title": ct_id}, {"banners": 1000, "detail": "{}"}, "attacker")
            skills.skill_of = lambda _c, _cid, nm: 20
            up_20, _ = we._side_upkeep(conn, {"attacker_title": ct_id, "defender_title": ct_id}, {"banners": 1000, "detail": "{}"}, "attacker")
        finally:
            skills.skill_of = orig_sk3
        check("9e Stewardship trims siege larder burn (-12%) & campaign upkeep (-12%)",
              burn_12 == 880 and burn_0 == 1000 and up_20 < up_8 and abs((up_20 / float(up_8)) - 0.88) < 0.02,
              f"burn={burn_12}/{burn_0}, upkeep={up_20}/{up_8}")

        # Intrigue: manual sortie odds & auto-sortie
        orig_sk4 = skills.skill_of
        try:
            skills.skill_of = lambda _c, _cid, nm: 16 if nm == "intrigue" else 8
            ib_hi = we._sortie_intrigue_bonus(conn, ct_id, cmd2)
            skills.skill_of = lambda _c, _cid, nm: 8
            ib_lo = we._sortie_intrigue_bonus(conn, ct_id, cmd2)
        finally:
            skills.skill_of = orig_sk4
        check("9f Intrigue gives +0.015/pt above 8 (cap +0.12) to sortie odds",
              abs(ib_hi - 0.12) < 1e-6 and ib_lo == 0.0, f"hi={ib_hi}, lo={ib_lo}")

        # Learning: siege works pace (+10% cap) & camp_flux severity trim
        p_l0 = we.siege_progress_at("w_lrn", 10, 60, 200, 0, can_sortie=False, wall_level=1, atk_banners=600, learn_bonus=0.0)
        p_l10 = we.siege_progress_at("w_lrn", 10, 60, 200, 0, can_sortie=False, wall_level=1, atk_banners=600, learn_bonus=0.10)
        # Find a deterministic day that picks camp_flux
        flux_d = next(d for d in range(10, 2000)
                      if we.h01(f"siege_ev|w_flx|{d}") < we.SIEGE_EVENT_P
                      and we.SIEGE_MINI_EVENTS[int(we.h01(f"siege_ev_pick|w_flx|{d}") * len(we.SIEGE_MINI_EVENTS)) % len(we.SIEGE_MINI_EVENTS)][0] == "camp_flux")
        sg_f0 = {"atk_morale": 75.0, "def_morale": 75.0, "last_event_day": 0, "learn_bonus": 0.0}
        sg_f1 = {"atk_morale": 75.0, "def_morale": 75.0, "last_event_day": 0, "learn_bonus": 0.10}
        ev0 = we._maybe_siege_mini_event({"id": "w_flx"}, sg_f0, {"banners": 1000}, flux_d)
        ev1 = we._maybe_siege_mini_event({"id": "w_flx"}, sg_f1, {"banners": 1000}, flux_d)
        check("9g Learning boosts siege works pace (+10%) and trims camp_flux morale/casualty severity by 50%",
              p_l10 > p_l0 and ev0[0] == "camp_flux" and ev1[2] < ev0[2] and sg_f1["atk_morale"] > sg_f0["atk_morale"],
              f"pace={p_l10}>{p_l0}, flux_cas={ev1[2]}<{ev0[2]}, atk_m={sg_f1['atk_morale']}>{sg_f0['atk_morale']}")

        # =====================================================================
        # 10. Symmetrical Faith AI (bless_host & peace_of_god, anti-spam)
        # =====================================================================
        print("\n10. Symmetrical Faith AI (bless_host & peace_of_god)")
        wid_ai, hid_ai = "w_ai_faith_p", f"host_w_ai_faith_p_{duke_t}"
        _mk_war(conn, wid_ai, duke_t, duke2_t, ct_id, tier="B")
        _mk_host(conn, hid_ai, wid_ai, duke_t, "attacker", 500, "camped", loc=c_loc, cmd=duke_c)
        try:
            conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 80", {"c": duke_c})
            st_ai = {}
            orig_sh = om.seat_holder
            try:
                om.seat_holder = lambda _c, _r, _role: ""
                r_unpious = rai.maybe_ai_faith_petition(conn, st_ai, duke_c, duke_t, d_sum, zeal=5, fighting=True, threat=False)
                r_bless = rai.maybe_ai_faith_petition(conn, st_ai, duke_c, duke_t, d_sum, zeal=25, fighting=True, threat=False)
            finally:
                om.seat_holder = orig_sh
            bl_ok = bool(r_bless and r_bless.get("kind") == "bless_host" and r_bless.get("ok"))
            hdet_b = we._det(_one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.detail", {"id": hid_ai})[0])
            r_spam = rai.maybe_ai_faith_petition(conn, st_ai, duke_c, duke_t, d_sum + 5, zeal=25, fighting=True, threat=False)
            check("10a unpious AI skipped; pious AI blesses own active war host & cooldown blocks spam",
                  r_unpious is None and bl_ok and bool(hdet_b.get("blessed")) and r_spam is None,
                  f"unpious={r_unpious}, bless={r_bless}, hdet={hdet_b}, spam={r_spam}")
        finally:
            conn.execute("MATCH (h:HostNode {id: $id}) DELETE h", {"id": hid_ai})
            conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": wid_ai})

        # Peace of God on strong same-faith sensed_threat
        rst = re_eng._load_state(conn)
        rst.pop("peace_of_god", None)
        re_eng._save_state(conn, rst)
        ctx_p = we.WarContext(conn, d_sum)
        pair_pog = None
        for t1 in sorted(ctx_p._title):
            r1 = ctx_p.ruler_of(t1)
            if not r1 or r1 == pid or ctx_p.is_demesne(t1): continue
            f1 = religion.religion_of(conn, r1)[0] or "rel_catholic"
            sub1 = set(ctx_p.members(t1))
            for t2 in sorted(ctx_p._title):
                r2 = ctx_p.ruler_of(t2)
                if not r2 or t2 == t1 or r2 == r1 or ctx_p.is_demesne(t2) or t2 in sub1 or t1 in ctx_p.members(t2): continue
                if ctx_p.strength(t2) >= max(1, ctx_p.strength(t1)) and not alliances.allied(conn, t1, t2) and ctx_p.border_pair(t1, t2):
                    f2 = religion.religion_of(conn, r2)[0] or "rel_catholic"
                    if f1 == f2:
                        pair_pog = (t1, r1, t2, r2, f1); break
            if pair_pog: break
        check("10b found same-faith bordering stronger rival for Peace of God test", bool(pair_pog))
        if pair_pog:
            t_w, r_w, _t_s, _r_s, _faith = pair_pog
            conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 80", {"c": r_w})
            g_before = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": t_w})[0])
            st_pog = {"ruler_ai": {"rulers": {t_w: {"threat_until": d_sum + 60}}}}
            rpog = rai.maybe_ai_faith_petition(conn, st_pog, r_w, t_w, d_sum, zeal=30, fighting=False, threat=True)
            g_after = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": t_w})[0])
            pog_st = (re_eng._load_state(conn).get("peace_of_god") or {})
            rpog2 = rai.maybe_ai_faith_petition(conn, {}, r_w, t_w, d_sum + 1, zeal=30, fighting=False, threat=True)
            check("10c pious AI under strong same-faith sensed_threat invokes peace_of_god (0 coin) & respects active hold",
                  bool(rpog and rpog.get("kind") == "peace_of_god" and rpog.get("ok"))
                  and pog_st.get("by") == r_w and rpog2 is None and g_after == g_before,
                  f"rpog={rpog}, pog={pog_st}, repeat={rpog2}, gold={g_before}->{g_after}")

        # Blocker 2 regression: threatened pious vassal under same-faith liege (with no qualifying rival) MUST NOT fire peace_of_god
        rst = re_eng._load_state(conn); rst.pop("peace_of_god", None); re_eng._save_state(conn, rst)
        v_pog = None
        for vt, lt in sorted(ctx_p._liege.items()):
            vr, lr = ctx_p.ruler_of(vt), ctx_p.ruler_of(lt)
            if not vr or not lr or vr == lr or vr == pid or ctx_p.is_demesne(vt): continue
            fv = religion.religion_of(conn, vr)[0] or "rel_catholic"
            fl = religion.religion_of(conn, lr)[0] or "rel_catholic"
            if fv == fl and ctx_p.border_pair(vt, lt) and ctx_p.strength(lt) >= max(1, ctx_p.strength(vt)):
                v_pog = (vt, vr, lt, lr); break
        check("10d found vassal under stronger same-faith liege for Blocker 2 regression", bool(v_pog))
        if v_pog:
            vt_p, vr_p, lt_p, _lr_p = v_pog
            conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 80", {"c": vr_p})
            # Temporarily make vt_p stronger than all non-liege neighbors while liege stays strictly stronger
            ctx_v = we.WarContext(conn, d_sum)
            sub_v = set(ctx_v.members(vt_p))
            saved_str = {}
            try:
                cur_v = max(50, ctx_v.strength(vt_p))
                for ot in sorted(ctx_v._title):
                    if ot == vt_p or ot in sub_v or vt_p in ctx_v.members(ot) or ctx_v.is_demesne(ot): continue
                    if ctx_v.strength(ot) >= cur_v and ctx_v.border_pair(vt_p, ot):
                        for m_t in ctx_v.members(ot):
                            if m_t not in saved_str and m_t != vt_p and m_t not in sub_v:
                                saved_str[m_t] = int(ctx_v._title[m_t][2])
                                conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 0", {"t": m_t})
                st_vpog = {"ruler_ai": {"rulers": {vt_p: {"threat_until": d_sum + 60}}}}
                r_vpog = rai.maybe_ai_faith_petition(conn, st_vpog, vr_p, vt_p, d_sum, zeal=30, fighting=False, threat=True)
                pog_after = (re_eng._load_state(conn).get("peace_of_god") or {})
                check("10e threatened pious vassal under same-faith liege (no qualifying rival) does NOT fire peace_of_god",
                      r_vpog is None and not pog_after, f"r={r_vpog}, pog={pog_after}")
                # Verify after_commit lazily shares ONE WarContext across multiple faith_petition descriptors
                wc_calls = [0]
                orig_wc_cls = we.WarContext
                class _CountingWC(orig_wc_cls):
                    def __init__(self, *a, **kw):
                        wc_calls[0] += 1
                        super().__init__(*a, **kw)
                we.WarContext = _CountingWC
                try:
                    descs = [{"kind": "faith_petition", "ruler": vr_p, "top": vt_p, "zeal": 30, "fighting": False, "threat": True}] * 3
                    rai.after_commit(conn, {}, {"descriptors": descs}, datetime.date.fromordinal(d_sum))
                finally:
                    we.WarContext = orig_wc_cls
                check("10f after_commit lazily shares ONE WarContext across faith_petition loop",
                      wc_calls[0] == 1, f"WarContext calls={wc_calls[0]}")
            finally:
                for tk, sv in saved_str.items():
                    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s", {"t": tk, "s": sv})

        _set_clock(conn, orig_date, orig_time)
        print(f"\nSUMMARY: {_p} passed, {_f} failed")
        sys.exit(0 if _f == 0 else 1)
    finally:
        conn.close()
        db.close()


if __name__ == "__main__":
    main()
