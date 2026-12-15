"""
captain_watch_probe.py — offline probe for Knights epic P4b (Captain of the Guard).

Covers (against an isolated world COPY):
  1. Watch round-trip (`watch_of`, `set_watch`, and `POST /api/knights/act`
     `action='watch'`).
  2. `watch_factor` ordering `lax > steady > hard` for the sneak, plus captain
     martial band bending `watch_factor`, plus `watch_wage_delta`.
  3. Siege garrison banners by martial band (`+0` green / `+25` seasoned /
     `+50` veteran), fallback to the best knight at home (`knights.roster`,
     `duty == 'hall'`) when the captain is captured/dead/away, and sortie gating.
  4. Road guard selection (`pick_road_guard`, `road_guard_cap`, `travel_api`):
     best men first by martial, captain leads when 4 or more ride, minimum
     watch kept at home, and literal role-string matches for
     `'captain of the guard'`.
  5. `appoint` and `dismiss` (guard or household knight becomes captain; old
     captain becomes a guard; undoctored `'Guard Sergeant'` fallback; API
     surface on `/api/knights`, `/api/knights/guests`, `/api/knights/lead`).
"""
import datetime
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import knights_api  # noqa: E402
import travel_api  # noqa: E402
from db import captain  # noqa: E402
from db import dungeon  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import guests  # noqa: E402
from db import knights  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import war_engine as we  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _open_world_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="captain_watch_probe_"
    )
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    return db_path


def _mint_char(conn, cid, name, roles, home_id, martial=10, is_noble=False):
    knights._ensure_home_col(conn)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        datetime.date(1038, 4, 12),
        "Male",
        is_noble=is_noble,
        roles=list(roles),
        dynasty="of Testwatch" if is_noble else "",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": home_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = $m",
        {"c": cid, "h": home_id, "m": int(martial)},
    )
    return cid


def _set_martial(conn, cid, m_val):
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.martial = $m",
        {"c": cid, "m": int(m_val)},
    )


def main():
    db_path = _open_world_copy()
    print(f"captain_watch_probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    fe.ensure_schema(conn)
    dungeon.ensure_schema(conn)
    we.ensure_schema(conn)
    knights_api.configure(conn)

    pid = knights.player_id(conn)
    top_tid = knights.top_title_of(conn, pid)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id) or fort_id
    knights.backfill_fort_knight_homes(conn, fort_id)

    # Ensure we have a clean single captain and known guards at the seat
    g1 = _mint_char(conn, "ch_probe_cw_g1", "Wat the Watchman", ["Resident", "Household", "Guard"], keep_id, martial=7)
    g2 = _mint_char(conn, "ch_probe_cw_g2", "Hob Pike", ["Resident", "Household", "Guard"], keep_id, martial=11)
    g3 = _mint_char(conn, "ch_probe_cw_g3", "Giles Bow", ["Resident", "Household", "Guard"], keep_id, martial=14)
    g4 = _mint_char(conn, "ch_probe_cw_g4", "Rolf Halberd", ["Resident", "Household", "Guard"], keep_id, martial=16)
    g5 = _mint_char(conn, "ch_probe_cw_g5", "Tom Gate", ["Resident", "Household", "Guard"], keep_id, martial=9)
    k1 = _mint_char(conn, "ch_probe_cw_k1", "Sir Aldous", ["Resident", "Household", "Household Knight"], keep_id, martial=10, is_noble=True)
    k2 = _mint_char(conn, "ch_probe_cw_k2", "Sir Berengar", ["Resident", "Household", "Household Knight"], keep_id, martial=17, is_noble=True)

    # -----------------------------------------------------------------------
    # 1. Appoint / dismiss + Guard Sergeant fallback
    # -----------------------------------------------------------------------
    print("\n1. Appoint / dismiss + Guard Sergeant fallback")
    captain.dismiss(conn, pid)
    check("dismiss leaves no captain when post is cleared", captain.captain_of(conn, fort_id) is None)

    # Undoctored world fallback: a Guard Sergeant is recognised when no Captain of the Guard exists
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r",
        {"c": g1, "r": ["Resident", "Household", "Guard Sergeant"]},
    )
    check(
        "captain_of falls back to Guard Sergeant on undoctored worlds",
        captain.captain_of(conn, fort_id) == g1,
    )

    # Appointing a guard promotes him to Captain of the Guard and demotes old sergeant to Guard
    ap_res = captain.appoint(conn, pid, g2)
    check("appoint(guard) succeeds", ap_res.get("ok") is True and captain.captain_of(conn, fort_id) == g2, str(ap_res))
    g1_roles = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": g1})[0]
    g2_roles = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": g2})[0]
    check(
        "old sergeant became a Guard and new captain holds Captain of the Guard",
        "Guard" in g1_roles
        and "Guard Sergeant" not in g1_roles
        and "Captain of the Guard" not in g1_roles
        and "Captain of the Guard" in g2_roles,
        f"g1={g1_roles}, g2={g2_roles}",
    )

    # Appointing a household knight makes him Captain and demotes previous captain to Guard
    ap_k_res = captain.appoint(conn, pid, k1)
    check("appoint(household knight) succeeds", ap_k_res.get("ok") is True and captain.captain_of(conn, fort_id) == k1, str(ap_k_res))
    g2_roles_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": g2})[0]
    k1_roles_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": k1})[0]
    check(
        "previous captain (g2) became a Guard and knight (k1) holds Captain of the Guard",
        "Guard" in g2_roles_after
        and "Captain of the Guard" not in g2_roles_after
        and "Captain of the Guard" in k1_roles_after,
        f"g2={g2_roles_after}, k1={k1_roles_after}",
    )

    # Restore g2 as captain and k1 as pure Household Knight for subsequent checks
    captain.appoint(conn, pid, g2)
    k1_roles_demoted = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": k1})[0]
    check(
        "demoting household knight captain leaves him a Household Knight without Guard role",
        "Household Knight" in k1_roles_demoted
        and "Guard" not in k1_roles_demoted
        and "Captain of the Guard" not in k1_roles_demoted,
        f"k1={k1_roles_demoted}",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r",
        {"c": k1, "r": ["Resident", "Household", "Household Knight"]},
    )
    knights.sync(conn, title_id=top_tid)

    # -----------------------------------------------------------------------
    # 2. Watch round-trip & watch_factor ordering (lax > steady > hard for sneak)
    # -----------------------------------------------------------------------
    print("\n2. Watch round-trip and watch_factor ordering")
    check("default watch is steady", captain.watch_of(conn, top_tid) == "steady")

    r_hard = captain.set_watch(conn, top_tid, "hard")
    check("set_watch('hard') round-trips", r_hard.get("ok") is True and captain.watch_of(conn, top_tid) == "hard")
    f_hard = captain.watch_factor(conn, fort_id)

    r_steady = captain.set_watch(conn, top_tid, "steady")
    check("set_watch('steady') round-trips", r_steady.get("ok") is True and captain.watch_of(conn, top_tid) == "steady")
    f_steady = captain.watch_factor(conn, fort_id)

    r_lax = captain.set_watch(conn, top_tid, "lax")
    check("set_watch('lax') round-trips", r_lax.get("ok") is True and captain.watch_of(conn, top_tid) == "lax")
    f_lax = captain.watch_factor(conn, fort_id)

    r_bad = captain.set_watch(conn, top_tid, "sleeping")
    check("set_watch rejects invalid watch level", r_bad.get("ok") is False)

    check(
        "watch_factor ordering lax > steady > hard for the sneak",
        f_lax > f_steady > f_hard,
        f"lax={f_lax}, steady={f_steady}, hard={f_hard}",
    )

    # Captain martial band bends watch_factor at a fixed watch level
    captain.set_watch(conn, top_tid, "steady")
    _set_martial(conn, g2, 6)   # green
    f_green = captain.watch_factor(conn, fort_id)
    _set_martial(conn, g2, 10)  # seasoned
    f_seasoned = captain.watch_factor(conn, fort_id)
    _set_martial(conn, g2, 15)  # veteran
    f_veteran = captain.watch_factor(conn, fort_id)
    check(
        "captain martial band bends watch_factor (green > seasoned > veteran for the sneak)",
        f_green > f_seasoned > f_veteran,
        f"green={f_green}, seasoned={f_seasoned}, veteran={f_veteran}",
    )

    # Guard wage delta ordering: hard > steady > lax
    captain.set_watch(conn, top_tid, "hard")
    w_hard = captain.watch_wage_delta(conn, top_tid)
    captain.set_watch(conn, top_tid, "steady")
    w_steady = captain.watch_wage_delta(conn, top_tid)
    captain.set_watch(conn, top_tid, "lax")
    w_lax = captain.watch_wage_delta(conn, top_tid)
    captain.set_watch(conn, top_tid, "steady")
    check(
        "hard watch costs more guard wages than steady and lax",
        w_hard > w_steady == 0 > w_lax,
        f"hard={w_hard}, steady={w_steady}, lax={w_lax}",
    )
    # scarcity v2.15 A: the watch's pay is struck on the guards the household is BILLED for
    # (ROLE_CATALOG['guard'] 4, 8, 13, 20, 27), not on 4 x tier (8, 12, 16, 20)
    from db.household_generator import ROLE_CATALOG as _RC
    captain.set_watch(conn, top_tid, "hard")
    sp_c = captain.watch_wage_split(conn, top_tid, "Count")
    sp_d = captain.watch_wage_split(conn, top_tid, "Duke")
    sp_k = captain.watch_wage_split(conn, top_tid, "King")
    captain.set_watch(conn, top_tid, "steady")
    check(
        "the watch's pay counts the guards on the household's quota: 8 at a county, 13 at a duchy, 20 in a kingdom",
        sp_c == (5, _RC["guard"]["counts"][1]) and sp_d == (5, _RC["guard"]["counts"][2])
        and sp_k == (5, _RC["guard"]["counts"][3]) and w_hard == sp_c[0] * sp_c[1],
        f"{sp_c} {sp_d} {sp_k} hard={w_hard}",
    )

    # -----------------------------------------------------------------------
    # 3. Siege garrison banners by band + fallback to best hall knight
    # -----------------------------------------------------------------------
    print("\n3. Siege banners by martial band and fallback to best knight at home")
    _set_martial(conn, g2, 6)  # green (+0)
    sg_green = we.siege_garrison_of(conn, top_tid, target_loc=fort_id)
    _set_martial(conn, g2, 10)  # seasoned (+25)
    sg_seasoned = we.siege_garrison_of(conn, top_tid, target_loc=fort_id)
    _set_martial(conn, g2, 15)  # veteran (+50)
    sg_veteran = we.siege_garrison_of(conn, top_tid, target_loc=fort_id)

    check(
        "green captain adds +0 siege banners and enables sortie",
        sg_green["captain_banners"] == 0
        and sg_green["wall_band"] == "green"
        and sg_green["wall_holder"] == g2
        and sg_green["can_sortie"] is True,
        str(sg_green),
    )
    check(
        "seasoned captain adds +25 siege banners over green",
        sg_seasoned["captain_banners"] == 25
        and sg_seasoned["garrison"] == sg_green["garrison"] + 25,
        str(sg_seasoned),
    )
    check(
        "veteran captain adds +50 siege banners over green",
        sg_veteran["captain_banners"] == 50
        and sg_veteran["garrison"] == sg_green["garrison"] + 50,
        str(sg_veteran),
    )

    # Make sure k2 (martial=17, veteran) is the highest-martial hall knight at home
    for k in knights.roster(conn, top_tid):
        if k["cid"] not in (k1, k2):
            _set_martial(conn, k["cid"], 8)
    _set_martial(conn, k1, 10)
    _set_martial(conn, k2, 14)   # veteran on the five-word scale (17 is master, +75)

    # Mark captain g2 dead -> walls fall back to best hall knight (k2, veteran, +50)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": g2})
    sg_fallback = we.siege_garrison_of(conn, top_tid, target_loc=fort_id)
    check(
        "when captain is dead/captive/away, best hall knight (k2) holds the walls (+50 banners, can_sortie=True)",
        sg_fallback["wall_holder"] == k2
        and sg_fallback["wall_holder_role"] == "knight"
        and sg_fallback["captain_banners"] == 50
        and sg_fallback["can_sortie"] is True,
        str(sg_fallback),
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": g2})
    _set_martial(conn, g2, 11)

    # Mark captain g2 captive -> PRISONER_OF TitleNode -> _is_captive True, walls fall back to k2
    conn.execute(
        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
        "CREATE (c)-[:PRISONER_OF]->(t)",
        {"c": g2, "t": top_tid},
    )
    check("captain._is_captive recognises PRISONER_OF TitleNode", captain._is_captive(conn, g2) is True)
    sg_captive = we.siege_garrison_of(conn, top_tid, target_loc=fort_id)
    check(
        "when captain is captive, best hall knight (k2) holds walls",
        sg_captive["wall_holder"] == k2 and sg_captive["wall_holder_role"] == "knight",
        str(sg_captive),
    )
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
        {"c": g2},
    )
    check("clearing captive restores captain._is_captive to False", captain._is_captive(conn, g2) is False)

    # -----------------------------------------------------------------------
    # 4. Road guard: best men first, captain leads when >= 4, min watch kept
    # -----------------------------------------------------------------------
    print("\n4. Road guard best-first, captain leads >= 4, minimum watch kept at home")
    # Set every other guard at the seat to low martial so our test guards dominate
    for r_cid, _rn, r_roles, _rd, _rh, _rc in captain._seat_residents(conn, fort_id):
        rlow = {str(x).strip().lower() for x in (r_roles or []) if x}
        if rlow & {"guard", "gate guard", "guard sergeant", "captain of the guard"}:
            if r_cid not in (g1, g2, g3, g4, g5):
                _set_martial(conn, r_cid, 3)
    _set_martial(conn, g1, 7)
    _set_martial(conn, g5, 9)
    _set_martial(conn, g2, 11)  # captain
    _set_martial(conn, g3, 14)
    _set_martial(conn, g4, 16)

    small_pool = [g1, g2, g3, g4, g5]  # 5 guards total (including captain g2)
    cap_5 = captain.road_guard_cap(conn, fort_id, small_pool, title_cap=10)
    check(
        "road_guard_cap keeps at least MIN_HOME_WATCH and half garrison at home",
        cap_5 <= len(small_pool) - captain.MIN_HOME_WATCH,
        f"cap_5={cap_5}",
    )

    # Requesting 10 from a pool of 5 leaves MIN_HOME_WATCH (2) at home -> at most 3 ride
    clamped = captain.pick_road_guard(conn, fort_id, 10, guards_present=small_pool)
    check(
        "pick_road_guard enforces minimum watch at home (<= 3 from pool of 5)",
        len(clamped) == len(small_pool) - captain.MIN_HOME_WATCH,
        f"clamped={clamped}",
    )

    # Picking 2 (< 4): best non-captain guards first (g4=16, g3=14)
    pick_2 = captain.pick_road_guard(conn, fort_id, 2, guards_present=small_pool)
    check(
        "pick_road_guard(2) picks best men first by martial (g4=16, g3=14) and keeps captain on walls",
        pick_2 == [g4, g3],
        f"pick_2={pick_2}",
    )

    # Picking 4 (>= 4) from a pool of 6+: captain leads (first), then g4=16, g3=14, g5=9
    g6 = _mint_char(conn, "ch_probe_cw_g6", "Dickon Spear", ["Resident", "Household", "Guard"], keep_id, martial=5)
    pool_6 = [g1, g2, g3, g4, g5, g6]
    pick_4 = captain.pick_road_guard(conn, fort_id, 4, guards_present=pool_6)
    check(
        "pick_road_guard(4) puts captain first and then best men by martial",
        pick_4 == [g2, g4, g3, g5],
        f"pick_4={pick_4}",
    )

    # travel_api literal role-string matches recognise 'Captain of the Guard'
    sample_roster = [
        (g2, "Hob Pike", ["Resident", "Household", "Captain of the Guard"], False),
        (g4, "Rolf Halberd", ["Resident", "Household", "Guard"], False),
    ]
    check(
        "travel_api._guards_of recognises 'Captain of the Guard'",
        [r[0] for r in travel_api._guards_of(sample_roster)] == [g2, g4],
    )

    # -----------------------------------------------------------------------
    # 5. knights_api surface (/api/knights, /api/knights/act, /guests, /lead)
    # -----------------------------------------------------------------------
    print("\n5. knights_api captain & ceremony guest/lead endpoints")
    payload = knights_api.get_knights()
    cap_obj = payload.get("captain") or {}
    check(
        "GET /api/knights returns captain {cid, name, gender, band_label, watch} and candidates",
        cap_obj.get("cid") == g2
        and bool(cap_obj.get("band_label"))
        and cap_obj.get("gender") == "Male"
        and cap_obj.get("watch") == "steady"
        and isinstance(payload.get("candidates"), list)
        and len(payload.get("candidates")) >= 1,
        str(cap_obj),
    )

    # Woman captain carries Female gender on payload
    g_fem = _mint_char(conn, "ch_probe_cw_fem", "Gwladys Carter", ["Resident", "Household", "Guard"], keep_id, martial=12)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gender = 'Female'", {"c": g_fem})
    captain.appoint(conn, pid, g_fem)
    fem_payload = knights_api.get_knights()
    check(
        "GET /api/knights reports Female gender for woman captain",
        (fem_payload.get("captain") or {}).get("gender") == "Female",
        str(fem_payload.get("captain")),
    )
    captain.appoint(conn, pid, g2)

    act_w = knights_api.post_knights_act(knights_api.KnightsActBody(action="watch", level="hard"))
    check(
        "POST /api/knights/act 'watch' updates captain.watch to 'hard'",
        act_w.get("ok") is True and act_w["knights"]["captain"]["watch"] == "hard",
        str(act_w),
    )

    act_ap = knights_api.post_knights_act(knights_api.KnightsActBody(action="appoint_captain", cid=g4))
    check(
        "POST /api/knights/act 'appoint_captain' appoints g4",
        act_ap.get("ok") is True and act_ap["knights"]["captain"]["cid"] == g4,
        str(act_ap),
    )

    act_dis = knights_api.post_knights_act(knights_api.KnightsActBody(action="dismiss_captain"))
    check(
        "POST /api/knights/act 'dismiss_captain' clears the captaincy",
        act_dis.get("ok") is True and act_dis["knights"]["captain"]["cid"] is None,
        str(act_dis),
    )
    captain.appoint(conn, pid, g2)
    captain.set_watch(conn, top_tid, "steady")

    guest_rows = knights_api.get_knights_guests()
    check(
        "GET /api/knights/guests returns outside nobles with road_days, ok, reason",
        isinstance(guest_rows, list)
        and len(guest_rows) >= 1
        and all({"cid", "name", "title_name", "road_days", "ok", "reason"} <= set(r.keys()) for r in guest_rows),
        str(guest_rows[:2]),
    )
    if guest_rows:
        sample_g = guest_rows[0]["cid"]
        lead_res = knights_api.get_knights_lead(guest_ids=sample_g)
        expected_mld = guests.min_lead_days(conn, fort_id, [sample_g])
        check(
            "GET /api/knights/lead matches guests.min_lead_days",
            lead_res.get("min_lead_days") == expected_mld
            and lead_res.get("earliest_day") >= expected_mld,
            str(lead_res),
        )

    conn.close()
    db.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
