"""Offline probe for Batch 3 war-depth deliverables (officers, works, raids, NPC knights).

Covers (against an isolated world COPY):
  1. NPC Captain Parity (`captain.py`): materialized NPC captain/sergeant gives real
     `CAPTAIN_SIEGE_BANNERS` and `_BAND_SNEAK_MULT`, degrades to `watch_factor=1.10` /
     `0` banners when killed or captured (`PRISONER_OF`), and keeps unvisited/unmaterialized
     forts neutral (`0` banners, `band='green'`, `watch_factor=1.0`, zero minting).
  2. Sleep Draught `Drowsy` watch hook (`captain.py` + `temp_traits_engine`): active
     `Drowsy` weakens `watch_factor` by `1.5x` (clamped `<= 1.65`) on both player and NPC forts.
  3. Castellan Siege Defense (`castellans.castellan_siege_defense`): O(1) lookup, martial-scaled
     banners clamped `[-10, 40]`, `betrayal_risk` at `opinion <= -30`, `0` banners and no
     betrayal risk when dead or captive, safe on empty/missing `fin_state`, zero minting.
  4. Unwalled Rural Raid Work Damage (`raid_burn.burn_for_raid`): `-30` condition damage
     (clamped `>= 0`, guarded for `condition=None -> 100`) to up to 1 rural work
     (`stables`, `granary`, `muster_yard`, `mill`, `ind:smith`), skipping fortified works,
     exact `RAID_UNREST_BASE + RAID_UNREST_PER_HOUSE * burnt`, 0 coin moved, walled spared.
  5. Real NPC Knight Attrition & Desertion Parity (`manpower.py`): fresh worlds stay at
     `base_retinue_cap(tier) * 10`, `npc_debt['deserted']` subtracts `10` per deserter
     (clamped `>= 0`), and dead/captive materialized NPC knights scale down proportionally
     with `household_strength` and `week_step` in exact agreement.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))
    return bool(cond)


def _mint_char(conn, cid, name, roles, home_id, martial=10, is_noble=False, dob=None):
    from db import knights, placeholder_generator as pg
    knights._ensure_home_col(conn)
    pg.insert_placeholder_char(
        conn, cid, name, dob or datetime.date(1038, 4, 12), "Male",
        is_noble=is_noble, roles=list(roles), dynasty="of Probe" if is_noble else "",
    )
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": home_id})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = $m",
                 {"c": cid, "h": home_id, "m": int(martial)})
    return cid


def _set_opinion(conn, src, dst, score):
    r = ph.rows(conn, "MATCH (a:Character {id: $a})-[e:OPINION_OF]->(b:Character {id: $b}) RETURN e.score",
                {"a": src, "b": dst})
    if r:
        conn.execute("MATCH (a:Character {id: $a})-[e:OPINION_OF]->(b:Character {id: $b}) SET e.score = $s",
                     {"a": src, "b": dst, "s": int(score)})
    else:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                     {"a": src, "b": dst, "s": int(score)})


def _char_count(conn):
    r = ph.rows(conn, "MATCH (c:Character) RETURN count(c)")
    return int(r[0][0]) if r else 0


def run(conn, work_dir):
    from db import (
        captain,
        castellans,
        drama_engine as de,
        dungeon,
        econ,
        finance_engine as fe,
        finance_military as fm,
        finance_works as fw,
        generate_on_demand as god,
        knights,
        manpower as mp,
        raid_burn as rb,
        settlement_setting as ss,
        temp_traits_engine as tte,
        town_growth as tg,
        war_engine as we,
    )
    fe.ensure_schema(conn)
    dungeon.ensure_schema(conn)
    we.ensure_schema(conn)
    mp.ensure_schema(conn)
    tte.ensure_temp_traits_schema(conn)

    pid = knights.player_id(conn)
    p_top = knights.top_title_of(conn, pid)
    p_fort = knights.seat_fort_of(conn, p_top, holder_cid=pid)
    p_keep = knights.keep_of_fort(conn, p_fort) or p_fort
    now_min = int(de.now_abs(conn) or 1066 * 365 * 1440)

    # -----------------------------------------------------------------------
    # 1. NPC Captain Parity + Zero Minting
    # -----------------------------------------------------------------------
    print("\n-- 1. NPC Captain Parity & Unvisited Fallback --")
    npc_dukes = ph.rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE t.tier = 'Duke' AND NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN t.id, c.id ORDER BY t.id",
    )
    check("1.0 world has an NPC Duke", bool(npc_dukes))
    npc_tid, npc_holder = npc_dukes[0][0], npc_dukes[0][1]
    npc_fort = knights.seat_fort_of(conn, npc_tid, holder_cid=npc_holder)
    check("1.0b NPC Duke resolves a seat fort distinct from player fort",
          bool(npc_fort) and npc_fort != p_fort, f"npc_fort={npc_fort} p_fort={p_fort}")

    # Pick/prepare a clean unvisited NPC fort (0 guards, 0 captains anchored there)
    p_tids = {r[0] for r in ph.rows(
        conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"p": pid}
    )}
    all_npc_forts = [
        r[0] for r in ph.rows(
            conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id"
        )
        if r[0] != p_fort and not knights.is_player_fort(conn, r[0])
        and captain._resolve_title_id(conn, r[0]) not in p_tids
    ]
    unvisited_fort = next(
        (f for f in all_npc_forts if captain._npc_materialized_captain(conn, f) == (None, False)),
        None,
    )
    if unvisited_fort is None:
        # Strip any pre-existing worldgen captain/guards on a spare NPC fort to test unvisited state
        unvisited_fort = next((f for f in all_npc_forts if f != npc_fort), npc_fort)
        uhomes = list(knights.seat_homes(conn, unvisited_fort))
        conn.execute(
            "MATCH (c:Character) WHERE c.home_id IN $h SET c.roles = ['Resident']",
            {"h": uhomes},
        )
    pre_n = _char_count(conn)
    uv_swd = captain.siege_wall_defense(conn, None, fort_id=unvisited_fort)
    uv_wf = captain.watch_factor(conn, unvisited_fort)
    post_n = _char_count(conn)
    check(
        "1.1 unvisited NPC fort stays neutral green (0 banners, 1.0 watch, can_sortie=True, 0 minted)",
        pre_n == post_n
        and uv_swd["banners"] == 0
        and uv_swd["band"] == "green"
        and uv_swd["can_sortie"] is True
        and uv_swd["holder_role"] == "npc"
        and uv_swd["holder_cid"] is None
        and uv_wf == 1.0,
        f"mint={post_n - pre_n} swd={uv_swd} wf={uv_wf}",
    )

    # Clear any pre-existing guards/captains on npc_fort so our staged cast is deterministic
    npc_homes = list(knights.seat_homes(conn, npc_fort))
    conn.execute("MATCH (c:Character) WHERE c.home_id IN $h SET c.roles = ['Resident']", {"h": npc_homes})
    npc_g1 = _mint_char(conn, "ch_wdw_npcg1", "Osric Guard", ["Resident", "Household", "Guard"], npc_fort, martial=8)
    npc_cap = _mint_char(
        conn, "ch_wdw_npccap", "Eadric Captain", ["Resident", "Household", "Captain of the Guard"],
        npc_fort, martial=15, dob=datetime.date(1025, 1, 1),
    )

    swd_vet = captain.siege_wall_defense(conn, npc_tid, fort_id=npc_fort)
    wf_vet = captain.watch_factor(conn, npc_fort)
    check(
        "1.2 materialized NPC veteran captain gives +50 banners and 0.80 watch_factor",
        swd_vet["holder_cid"] == npc_cap
        and swd_vet["holder_role"] == "npc"
        and swd_vet["band"] == "veteran"
        and swd_vet["banners"] == 50
        and swd_vet["can_sortie"] is True
        and wf_vet == 0.80,
        f"swd={swd_vet} wf={wf_vet}",
    )

    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 11", {"c": npc_cap})
    swd_sea = captain.siege_wall_defense(conn, npc_tid, fort_id=npc_fort)
    wf_sea = captain.watch_factor(conn, npc_fort)
    check(
        "1.3 materialized NPC seasoned captain gives +25 banners and 0.90 watch_factor",
        swd_sea["band"] == "seasoned" and swd_sea["banners"] == 25 and wf_sea == 0.90,
        f"swd={swd_sea} wf={wf_sea}",
    )

    # Capture NPC captain -> degraded watch (1.10) and 0 banners
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF]->(t)",
                 {"c": npc_cap, "t": p_top})
    swd_cap_pr = captain.siege_wall_defense(conn, npc_tid, fort_id=npc_fort)
    wf_cap_pr = captain.watch_factor(conn, npc_fort)
    check(
        "1.4 captured NPC captain drops banners to 0 and degrades watch_factor to 1.10",
        swd_cap_pr["banners"] == 0 and swd_cap_pr["holder_cid"] is None and wf_cap_pr == 1.10,
        f"swd={swd_cap_pr} wf={wf_cap_pr}",
    )
    conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": npc_cap})

    # Kill NPC captain -> degraded watch (1.10) and 0 banners
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": npc_cap})
    swd_dead = captain.siege_wall_defense(conn, npc_tid, fort_id=npc_fort)
    wf_dead = captain.watch_factor(conn, npc_fort)
    check(
        "1.5 killed NPC captain drops banners to 0 and degrades watch_factor to 1.10",
        swd_dead["banners"] == 0 and swd_dead["holder_cid"] is None and wf_dead == 1.10,
        f"swd={swd_dead} wf={wf_dead}",
    )

    # Legacy Guard Sergeant role on NPC fort is also recognized
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Household', 'Guard Sergeant'], c.martial = 15",
                 {"c": npc_g1})
    swd_sgt = captain.siege_wall_defense(conn, npc_tid, fort_id=npc_fort)
    wf_sgt = captain.watch_factor(conn, npc_fort)
    check(
        "1.6 legacy Guard Sergeant on NPC fort gives real band (+50 banners, 0.80 watch)",
        swd_sgt["holder_cid"] == npc_g1 and swd_sgt["banners"] == 50 and wf_sgt == 0.80,
        f"swd={swd_sgt} wf={wf_sgt}",
    )

    # -----------------------------------------------------------------------
    # 2. Sleep Draught `Drowsy` Watch Drop (Player & NPC)
    # -----------------------------------------------------------------------
    print("\n-- 2. Sleep Draught Drowsy Watch Hook --")
    tte.add_temp_trait(conn, npc_g1, "Drowsy", 240, now_min, source="witch_craft")
    wf_npc_drowsy = captain.watch_factor(conn, npc_fort)
    check(
        "2.1 Drowsy NPC captain multiplies watch_factor by 1.5x (0.80 -> 1.20)",
        abs(wf_npc_drowsy - 1.20) < 1e-4, f"wf={wf_npc_drowsy}",
    )
    # Expired Drowsy reverts to normal
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = $t",
                 {"c": npc_g1, "t": json.dumps([{"trait": "Drowsy", "until_min": now_min - 5, "source": "witch_craft"}])})
    check("2.2 expired Drowsy on NPC captain restores watch_factor to 0.80",
          captain.watch_factor(conn, npc_fort) == 0.80)

    # Player fort Drowsy + clamp <= 1.65
    p_cap = _mint_char(conn, "ch_wdw_pcap", "Wulf PlayerCap", ["Resident", "Household", "Guard"], p_keep, martial=15)
    captain.appoint(conn, pid, p_cap)
    captain.set_watch(conn, p_top, "steady")
    wf_p_base = captain.watch_factor(conn, p_fort)
    tte.add_temp_trait(conn, p_cap, "Drowsy", 240, now_min, source="witch_craft")
    wf_p_drowsy = captain.watch_factor(conn, p_fort)
    check(
        "2.3 Drowsy player captain multiplies watch_factor by 1.5x (0.80 -> 1.20)",
        wf_p_base == 0.80 and abs(wf_p_drowsy - 1.20) < 1e-4,
        f"base={wf_p_base} drowsy={wf_p_drowsy}",
    )
    captain.set_watch(conn, p_top, "lax")
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 3", {"c": p_cap})  # 1.30 * 1.10 = 1.43 -> *1.5 = 2.145 -> 1.65
    wf_p_clamp = captain.watch_factor(conn, p_fort)
    check(
        "2.4 Drowsy player captain clamps watch_factor at <= 1.65",
        wf_p_clamp == 1.65, f"wf_clamp={wf_p_clamp}",
    )
    captain.set_watch(conn, p_top, "steady")
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '[]'", {"c": p_cap})

    # -----------------------------------------------------------------------
    # 3. Castellan Siege Defense (O(1))
    # -----------------------------------------------------------------------
    print("\n-- 3. Castellan Siege Defense --")
    pre_cas_n = _char_count(conn)
    check(
        "3.1 castellan_siege_defense safe on None / empty / unassigned fin_state (zero minting)",
        castellans.castellan_siege_defense(conn, None, npc_fort) == {"cid": None, "banners": 0, "martial": 0, "opinion": 0, "betrayal_risk": False}
        and castellans.castellan_siege_defense(conn, {}, npc_fort)["cid"] is None
        and _char_count(conn) == pre_cas_n,
    )
    cas_cid = _mint_char(conn, "ch_wdw_cas", "Sir Baldwin Keeper", ["Resident", "Household", "Household Knight"],
                         npc_fort, martial=10, is_noble=True)
    _set_opinion(conn, cas_cid, npc_holder, 15)
    f_cas = {"castellans": {npc_fort: {"cid": cas_cid, "by": npc_holder}}}
    cd_mid = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    check(
        "3.2 living free castellan martial=10 gives +16 banners, opinion=15, betrayal_risk=False",
        cd_mid == {"cid": cas_cid, "banners": 16, "martial": 10, "opinion": 15, "betrayal_risk": False},
        str(cd_mid),
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 2", {"c": cas_cid})
    cd_lo = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 20", {"c": cas_cid})
    cd_hi = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    check(
        "3.3 castellan banners clamp cleanly to [-10, +40]",
        cd_lo["banners"] == -10 and cd_hi["banners"] == 40,
        f"lo={cd_lo} hi={cd_hi}",
    )
    _set_opinion(conn, cas_cid, npc_holder, -29)
    cd_m29 = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    _set_opinion(conn, cas_cid, npc_holder, -30)
    cd_m30 = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    check(
        "3.4 betrayal_risk triggers at opinion <= -30 (-29 False, -30 True)",
        cd_m29["betrayal_risk"] is False and cd_m30["betrayal_risk"] is True and cd_m30["opinion"] == -30,
        f"m29={cd_m29} m30={cd_m30}",
    )
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF]->(t)",
                 {"c": cas_cid, "t": p_top})
    cd_pr = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": cas_cid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": cas_cid})
    cd_dead = castellans.castellan_siege_defense(conn, f_cas, npc_fort)
    check(
        "3.5 captive or dead castellan gives 0 banners and betrayal_risk=False",
        cd_pr["banners"] == 0 and cd_pr["betrayal_risk"] is False
        and cd_dead["banners"] == 0 and cd_dead["betrayal_risk"] is False,
        f"pr={cd_pr} dead={cd_dead}",
    )

    # -----------------------------------------------------------------------
    # 4. Unwalled Rural Raid Work Damage (0 coin, exact unrest, walled spared)
    # -----------------------------------------------------------------------
    print("\n-- 4. Unwalled Rural Raid Work Damage --")
    orig_tier3 = god.ASSETS_TIER3_DIR
    god.ASSETS_TIER3_DIR = os.path.join(work_dir, "tier3_layouts")
    os.makedirs(god.ASSETS_TIER3_DIR, exist_ok=True)
    orig_beside = rb._castle_beside
    rb._castle_beside = lambda *_a, **_kw: None
    try:
        loc_types = {r[0]: r[1] for r in ph.rows(conn, "MATCH (l:LocationNode) RETURN l.id, l.type")}
        vills = ph.rows(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Village' RETURN c.id, s.id, s.blob ORDER BY c.id, s.id",
        )
        r_county, r_vil = None, None
        for cid_v, sid_v, raw_v in vills:
            b_v = json.loads(raw_v or "{}")
            if isinstance(b_v.get("setting"), dict):
                r_county, r_vil = cid_v, sid_v
                break
        check("4.0 found a county with a village for raid work damage", bool(r_county and r_vil))

        # Stamp village as v2 so raid_burn burns houses deterministically
        vb = json.loads(ph.rows(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": r_vil})[0][0] or "{}")
        st_set = dict(vb.get("setting") or {})
        st_set["v"] = 2
        st_set["seat"] = bool(vb.get("seat"))
        for rd in st_set.get("roads") or []:
            rd["to_type"] = loc_types.get(rd.get("to_id")) or ""
        if isinstance(st_set.get("river"), dict):
            st_set["river"]["width_m"] = round(ss.river_width_m(st_set["river"].get("width") or 1.5), 1)
        vb["setting"] = st_set
        vb["layout_version"] = 2
        vb.pop("walls_built", None)
        conn.execute("MATCH (s:LocationNode {id: $s}) SET s.blob = $b", {"s": r_vil, "b": json.dumps(vb)})

        def _set_county_works(cid_, built_map):
            cb = fw._county_blob(conn, cid_)
            cb["works"] = {"active": None, "built": dict(built_map), "corvee_month": None, "corvee_months": []}
            conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": cid_, "b": json.dumps(cb)})

        def _world_coin():
            est = econ.load(conn)
            folk = sum(int(c.get("folk_d") or 0) for c in (est.get("counties") or {}).values() if isinstance(c, dict))
            gold = sum(int(r[0] or 0) for r in ph.rows(conn, "MATCH (t:TitleNode) RETURN coalesce(t.gold, 0)"))
            return folk, gold

        def _unrest(cid_):
            ct = mp.title_of_county(conn, cid_) or cid_
            return int((fe._load_state(conn).get("unrest") or {}).get(ct, 0) or 0)

        today = tg._today(conn)
        _set_county_works(r_county, {
            "stables": {"condition": 100},
            "granary": {"condition": None},   # None must be guarded as 100
            "walls": {"condition": 100},      # fortified castle work must never be hit
        })
        coin0 = _world_coin()
        un0 = _unrest(r_county)
        got_r1 = rb.burn_for_raid(conn, {"id": "war_wdw_r1"}, 1, 1000, r_county, today,
                                  origin_loc=r_vil, by="Probe Raiders")
        coin1 = _world_coin()
        un1 = _unrest(r_county)
        built1 = fw.works_of(fw._county_blob(conn, r_county))["built"]
        dmg1 = (got_r1 or {}).get("damaged_work")
        check(
            "4.1 unwalled raid damages 1 rural work by -30 (condition None->100->70), keeps walls at 100",
            got_r1 is not None
            and dmg1 in ("stables", "granary")
            and built1[dmg1]["condition"] == 70
            and built1["walls"]["condition"] == 100,
            f"got={got_r1} built={built1}",
        )
        check(
            "4.2 unwalled raid keeps exact unrest delta (RAID_UNREST_BASE + per_house) and 0 coin moved",
            un1 - un0 == rb.RAID_UNREST_BASE + rb.RAID_UNREST_PER_HOUSE * got_r1["burnt"]
            and coin0 == coin1,
            f"un={un0}->{un1} burnt={got_r1['burnt']} coin={coin0} vs {coin1}",
        )

        # Test clamp >= 0 on low condition + condition=None guard explicitly
        _set_county_works(r_county, {"granary": {"condition": 15}, "walls": {"condition": 100}})
        got_r2 = rb.burn_for_raid(conn, {"id": "war_wdw_r2"}, 1, 1000, r_county, today,
                                  origin_loc=r_vil, by="Probe Raiders")
        built2 = fw.works_of(fw._county_blob(conn, r_county))["built"]
        check(
            "4.3 low condition rural work clamps cleanly at 0 (15 -> 0) and walls stay 100",
            got_r2 is not None and got_r2.get("damaged_work") == "granary"
            and built2["granary"]["condition"] == 0 and built2["walls"]["condition"] == 100,
            f"got={got_r2} built={built2}",
        )

        _set_county_works(r_county, {"stables": {"condition": None}})
        got_r3 = rb.burn_for_raid(conn, {"id": "war_wdw_r3"}, 1, 1000, r_county, today,
                                  origin_loc=r_vil, by="Probe Raiders")
        built3 = fw.works_of(fw._county_blob(conn, r_county))["built"]
        check(
            "4.4 condition=None rural work defaults to 100 and drops to 70",
            got_r3 is not None and got_r3.get("damaged_work") == "stables"
            and built3["stables"]["condition"] == 70,
            f"got={got_r3} built={built3}",
        )

        # Walled county: burns nothing, damages no works, raises no unrest
        county_places = [
            r[0] for r in ph.rows(
                conn,
                "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id",
                {"c": r_county},
            )
        ]
        for sid_w in county_places:
            bw = json.loads(ph.rows(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid_w})[0][0] or "{}")
            bw["walls_built"] = True
            conn.execute("MATCH (s:LocationNode {id: $s}) SET s.blob = $b", {"s": sid_w, "b": json.dumps(bw)})
        _set_county_works(r_county, {"mill": {"condition": 100}})
        un_w0 = _unrest(r_county)
        got_w = rb.burn_for_raid(conn, {"id": "war_wdw_walled"}, 1000, 0, r_county, today,
                                 origin_loc=r_vil, by="Probe Raiders")
        built_w = fw.works_of(fw._county_blob(conn, r_county))["built"]
        check(
            "4.5 walled county burns nothing, damages no works, and raises no unrest",
            got_w is None and _unrest(r_county) == un_w0 and built_w["mill"]["condition"] == 100,
            f"got={got_w} un={un_w0}->{_unrest(r_county)} built={built_w}",
        )
    finally:
        rb._castle_beside = orig_beside
        god.ASSETS_TIER3_DIR = orig_tier3

    # -----------------------------------------------------------------------
    # 5. Real NPC Knight Attrition & Desertion Parity (`manpower.py`)
    # -----------------------------------------------------------------------
    print("\n-- 5. Real NPC Knight Attrition & Desertion Parity --")
    # Pick a clean NPC Duke distinct from npc_fort (where we minted cas_cid as Household Knight!)
    duke2 = next(((t, h) for t, h in npc_dukes if t != npc_tid), (npc_tid, npc_holder))
    d2_tid, d2_holder = duke2
    d2_fort = knights.seat_fort_of(conn, d2_tid, holder_cid=d2_holder)
    d2_homes = list(knights.seat_homes(conn, d2_fort)) if d2_fort else []
    if d2_homes:
        conn.execute("MATCH (c:Character) WHERE c.home_id IN $h AND 'Household Knight' IN c.roles "
                     "SET c.roles = ['Resident']", {"h": d2_homes})
    # Also strip cas_cid from Household Knight so world baseline has 0 dead knights
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident']", {"c": cas_cid})

    cap_b = fm.base_retinue_cap("Duke") * mp.HOUSEHOLD_KNIGHT_BANNERS
    mp_st = mp.load_state(conn)
    mp.ensure_all(conn, mp_st)
    fst = fe._load_state(conn)
    fst.setdefault("npc_debt", {}).pop(d2_tid, None)
    fe._save_state(conn, fst)

    kb_fresh = mp._npc_knight_banners(conn, d2_tid, "Duke", fin_state=fst)
    hh_fresh = mp.household_strength(conn, mp_st, d2_tid, "Duke")
    mp_st["last_week"] = -1
    mp.week_step(conn, mp_st, 700)
    ms_fresh = int(ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": d2_tid})[0][0])
    check(
        "5.1 fresh NPC Duke with 0 deserted & 0 dead knights stays at exact base_retinue_cap * 10",
        kb_fresh == cap_b and hh_fresh == ms_fresh,
        f"kb={kb_fresh}/{cap_b} hh={hh_fresh} ms={ms_fresh}",
    )

    # Desertion via npc_debt["deserted"]
    fst["npc_debt"][d2_tid] = {"deserted": 2, "months_short": 0, "status": "indebted", "d": 100}
    fe._save_state(conn, fst)
    kb_des = mp._npc_knight_banners(conn, d2_tid, "Duke", fin_state=fst)
    hh_des = mp.household_strength(conn, mp_st, d2_tid, "Duke")
    mp_st["last_week"] = -1
    mp.week_step(conn, mp_st, 707)
    ms_des = int(ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": d2_tid})[0][0])
    check(
        "5.2 npc_debt['deserted']=2 subtracts 20 banners in _npc_knight_banners, household_strength, and week_step",
        kb_des == cap_b - 20 and hh_des == hh_fresh - 20 and ms_des == hh_des,
        f"kb={kb_des} hh={hh_des}/{hh_fresh - 20} ms={ms_des}",
    )

    kb_clamp = mp._npc_knight_banners(
        conn, d2_tid, "Duke", fin_state={"npc_debt": {d2_tid: {"deserted": 99}}}
    )
    check("5.3 excessive desertion clamps NPC knight banners cleanly at 0", kb_clamp == 0, str(kb_clamp))

    # Materialized NPC knights: living free stays at cap_b, dead/captive scales proportionally
    fst["npc_debt"].pop(d2_tid, None)
    fe._save_state(conn, fst)
    if d2_fort:
        k_ids = [
            _mint_char(conn, f"ch_wdw_nk{i}", f"Sir Knight {i}",
                       ["Resident", "Household", "Household Knight"], d2_fort, martial=10, is_noble=True)
            for i in range(4)
        ]
        check(
            "5.4 4 living free materialized NPC knights keep exact cap_banners",
            mp._npc_knight_banners(conn, d2_tid, "Duke", fin_state=fst) == cap_b,
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": k_ids[0]})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:PRISONER_OF]->(t)",
                     {"c": k_ids[1], "t": p_top})
        kb_half = mp._npc_knight_banners(conn, d2_tid, "Duke", fin_state=fst)
        hh_half = mp.household_strength(conn, mp_st, d2_tid, "Duke")
        mp_st["last_week"] = -1
        # Blocker 6 regression: week_step MUST resolve knight losses via 1 batched county->fort query, never per-title seat_fort_of
        orig_sfo = knights.seat_fort_of
        try:
            def _no_n_plus_1(*_a, **_kw):
                raise AssertionError("week_step must not call knights.seat_fort_of per title")
            knights.seat_fort_of = _no_n_plus_1
            mp.week_step(conn, mp_st, 714)
        finally:
            knights.seat_fort_of = orig_sfo
        ms_half = int(ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": d2_tid})[0][0])
        check(
            "5.5 1 dead + 1 captive of 4 materialized knights halves k_banners (household_strength == batched week_step, 0 seat_fort_of calls)",
            kb_half == int(round(cap_b * 0.5)) and hh_half == ms_half and hh_half == hh_fresh - (cap_b - kb_half),
            f"kb={kb_half}/{cap_b // 2} hh={hh_half} ms={ms_half}",
        )
        # Combined desertion + dead/captive
        fst["npc_debt"][d2_tid] = {"deserted": 2, "months_short": 0}
        fe._save_state(conn, fst)
        kb_both = mp._npc_knight_banners(conn, d2_tid, "Duke", fin_state=fst)
        check(
            "5.6 desertion + dead/captive attrition stack cleanly ((60 - 20) * 0.5 = 20)",
            kb_both == int(round((cap_b - 20) * 0.5)), f"kb_both={kb_both}",
        )


def main():
    work = tempfile.mkdtemp(prefix="war_depth_works_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "war_depth_works_probe"))
            ph.assert_single_identity()
            run(conn, work)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
