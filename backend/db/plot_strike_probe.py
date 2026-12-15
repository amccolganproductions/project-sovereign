"""Offline probe for Epic C Phase C2 Part 1 (Builder S): plot_strike.py."""
from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def run_probe() -> None:
    from db import (
        conditions, deeds, door_locks, door_state, fight, finance_engine,
        null_insert_probe as nip, placeholder_generator as pg,
        plot_strike as ps, plots, probe_harness as ph,
    )
    # --- 0. Static & frozen-API surface checks ------------------------------
    found_v, unreadable_v, _, _ = nip.static_violations(_BACKEND)
    ps_v = [v for v in found_v if v[0] == "db/plot_strike.py"]
    ps_u = [u for u in unreadable_v if u[0] == "db/plot_strike.py"]
    check("null_insert_probe static scan clean on db/plot_strike.py", not ps_v and not ps_u, f"{ps_v} {ps_u}")
    check(
        "fixed narration constants match C2 spec verbatim",
        ps.WAKE_AMBUSH_NOTE == "A boot scrapes the rushes in the dark. You wake to steel beside your bed."
        and ps.BLOCKED_DOOR_NOTE == "In the night someone tried your door and could not pass. There are fresh scratches at the bolt."
        and ps.SICKNESS_NOTE == "A sudden, violent sickness takes you in the gut.",
    )
    required_syms = (
        "can_strike_now", "_can_breach_room", "strike_plot", "_launch_blade_ambush",
        "on_fight_ended", "check_night_ambush_on_sleep", "trigger_night_ambush",
        "maybe_trigger_pastime_sleep_ambush", "council_plot_vote_side",
        "withheld_dues_mult", "sync_withheld_dues_state", "note_withheld_aid",
    )
    check("frozen API symbols present on db.plot_strike", all(callable(getattr(ps, s, None)) for s in required_syms))
    work = tempfile.mkdtemp(prefix="plot_strike_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_strike_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        conditions.configure(conn)
        door_state.ensure_column(conn)
        fight.configure(conn)
        conn.execute("MATCH (g:GameState) SET g.fight_state = '', g.current_mode = 'solo'")
        p_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        player_id = str(p_rows[0][0]) if p_rows else ""
        f_rows = (ph.rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' AND r.type = 'Room' "
                         "RETURN f.id, count(r) ORDER BY count(r) DESC, f.id ASC LIMIT 1")
                  or ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id ASC LIMIT 1"))
        fort_id = str(f_rows[0][0]) if f_rows else ""
        s_rows = ph.rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id ASC LIMIT 1",
            {"f": fort_id},
        )
        keep_id = str(s_rows[0][0]) if s_rows else fort_id
        r_rows = [[rid] for rid in sorted({str(r[0]) for r in (
            ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id ASC", {"f": fort_id})
            + ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id ASC", {"f": fort_id}))})]
        rooms_with_exits = [str(r[0]) for r in r_rows if door_locks._room_exits(conn, str(r[0]))]
        chamber_id = rooms_with_exits[0] if rooms_with_exits else (str(r_rows[0][0]) if r_rows else "")
        hall_id = next((r for r in rooms_with_exits if r != chamber_id), chamber_id)
        g_rows = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = int(g_rows[0][0].toordinal()) if (g_rows and g_rows[0][0] and hasattr(g_rows[0][0], "toordinal")) else datetime.date(1066, 9, 15).toordinal()
        day_min = day_ord * 1440 + 14 * 60
        night_min = day_ord * 1440 + 23 * 60
        # Mint isolated fixture cast anchored at Structure keep_id (never a Room)
        dob = datetime.date(1034, 4, 12)
        cast_specs = [
            {"char_id": "ch_psp_pldr", "name": "probe Osric", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_ptgt", "name": "probe Ranulf", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_cook", "name": "probe Maud", "dob": dob, "gender": "Female", "roles": ["Cook"]},
            {"char_id": "ch_psp_bldr", "name": "probe Thurstan", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_att", "name": "probe Edith", "dob": dob, "gender": "Female", "roles": ["Courtier"]},
            {"char_id": "ch_psp_cldr", "name": "probe Gervase", "dob": dob, "gender": "Male", "roles": ["Steward"]},
            {"char_id": "ch_psp_clrd", "name": "probe Hugh", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_drec", "name": "probe Ivo", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_dsup", "name": "probe Jocelin", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_sldr", "name": "probe Wymond", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_stgt", "name": "probe Roger", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_outs", "name": "probe Anselm", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_gos1", "name": "probe Bertha", "dob": dob, "gender": "Female", "roles": ["Courtier"]},
            {"char_id": "ch_psp_gos2", "name": "probe Cecily", "dob": dob, "gender": "Female", "roles": ["Courtier"]},
            {"char_id": "ch_psp_gos3", "name": "probe Drogo", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_psp_stwd", "name": "probe Walter", "dob": dob, "gender": "Male", "roles": ["Steward"]},
            {"char_id": "ch_psp_cook2", "name": "probe Agnes", "dob": dob, "gender": "Female", "roles": ["Cook"]},
        ]
        pg.insert_placeholder_chars(conn, cast_specs)
        for sp in cast_specs:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": sp["char_id"]})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": sp["char_id"], "l": keep_id})
        # --- 1. Unripe plot cannot strike & 2. Poison plot ------------------
        poison_pid = plots.create_plot(
            conn, kind="kill", aim="poison", leader_id="ch_psp_pldr", target_id="ch_psp_ptgt",
            court_id=fort_id, started_min=day_min - 1440, ripe_min=day_min + 1440,
            state="brewing", detail={"c2_plot": True},
        )
        ok_unripe, why_unripe = ps.can_strike_now(
            conn, fort_id, plots.get_plot(conn, poison_pid), plots.members_of(conn, poison_pid),
            {}, player_id, day_min,
        )
        res_unripe = ps.strike_plot(conn, fort_id, poison_pid, day_min, player_id=player_id)
        check("unripe plot cannot strike", not ok_unripe and why_unripe == "not_ripe" and not res_unripe.get("ok"))
        plots.set_state(conn, poison_pid, "ripe", now_min=day_min)
        ok_nofood, why_nofood = ps.can_strike_now(
            conn, fort_id, plots.get_plot(conn, poison_pid), plots.members_of(conn, poison_pid),
            {}, player_id, day_min,
        )
        res_nofood = ps.strike_plot(conn, fort_id, poison_pid, day_min, player_id=player_id)
        check("poison plot with no food-job member cannot strike", not ok_nofood and why_nofood == "no_food_access" and not res_nofood.get("ok"))
        plots.add_member(conn, poison_pid, "ch_psp_cook", role="recruit", job="food", since_min=day_min)
        res_poison = ps.strike_plot(conn, fort_id, poison_pid, day_min, player_id=player_id)
        t_conds = conditions.conditions_of(conn, "ch_psp_ptgt")
        p_cond = next((c for c in t_conds if (c.get("cond") or {}).get("kind") == "poison"), None)
        poison_did = str(res_poison.get("deed_id") or "")
        vis_blob = " ".join([
            str((p_cond or {}).get("trait") or ""), str((p_cond or {}).get("source") or ""),
            str((p_cond or {}).get("detail") or ""), ps.SICKNESS_NOTE,
        ]).lower()
        check(
            "poison with food-job member lays C1 treatable poison without naming poison to target",
            bool(res_poison.get("ok")) and res_poison.get("outcome") == "poisoned"
            and p_cond is not None and p_cond.get("trait") == "Ill"
            and (day_ord + 4) <= int(p_cond["cond"].get("doom_day") or 0) <= (day_ord + 6)
            and "poison" not in vis_blob,
            str(p_cond),
        )
        check(
            "poison plot is 'succeeded', poisoner holds poison deed, and TARGET does not",
            plots.get_plot(conn, poison_pid)["state"] == "succeeded"
            and bool(poison_did)
            and deeds.via_of(conn, "ch_psp_cook", poison_did) == "did"
            and deeds.via_of(conn, "ch_psp_ptgt", poison_did) == "",
        )
        # A second poison on the already-poisoned target is refused (a second -50 would erase the treatable illness)
        pz_pid = plots.create_plot(
            conn, kind="kill", aim="poison", leader_id="ch_psp_gos1", target_id="ch_psp_ptgt",
            court_id=fort_id, started_min=day_min - 2880, ripe_min=day_min - 60, state="ripe", detail={"c2_plot": True},
        )
        plots.add_member(conn, pz_pid, "ch_psp_cook", role="recruit", job="food", since_min=day_min)
        ok_twice, why_twice = ps.can_strike_now(conn, fort_id, plots.get_plot(conn, pz_pid), plots.members_of(conn, pz_pid), {}, player_id, day_min)
        res_twice = ps.strike_plot(conn, fort_id, pz_pid, day_min, player_id=player_id)
        check("no second poison on an already-poisoned target", not ok_twice and why_twice == "already_poisoned"
              and res_twice.get("reason") == "already_poisoned")
        # A cook under a live gaol sentence cannot lay the cup (imprisonment = dungeon edge OR gaoled_until_day)
        if ph.rows(conn, "CALL table_info('Character') RETURN *") and any(r[1] == "gaoled_until_day" for r in ph.rows(conn, "CALL table_info('Character') RETURN *")):
            pg_pid = plots.create_plot(
                conn, kind="kill", aim="poison", leader_id="ch_psp_gos2", target_id="ch_psp_outs",
                court_id=fort_id, started_min=day_min - 2880, ripe_min=day_min - 60, state="ripe", detail={"c2_plot": True},
            )
            plots.add_member(conn, pg_pid, "ch_psp_cook2", role="recruit", job="food", since_min=day_min)
            ok_free, _w = ps.can_strike_now(conn, fort_id, plots.get_plot(conn, pg_pid), plots.members_of(conn, pg_pid), {}, player_id, day_min)
            conn.execute("MATCH (c:Character {id: 'ch_psp_cook2'}) SET c.gaoled_until_day = $d", {"d": day_ord + 10})
            ok_gaol, why_gaol = ps.can_strike_now(conn, fort_id, plots.get_plot(conn, pg_pid), plots.members_of(conn, pg_pid), {}, player_id, day_min)
            check("a gaoled cook (gaoled_until_day) cannot poison; the free cook can", ok_free and not ok_gaol and why_gaol == "no_food_access", f"{ok_free} {ok_gaol} {why_gaol}")
            plots.set_state(conn, pg_pid, "abandoned", now_min=day_min)
        else:
            check("SKIPPED - Character has no gaoled_until_day column on this world", True)
        # --- 3. Blade on player attended by day -> arm_night ----------------
        blade_pid = plots.create_plot(
            conn, kind="kill", aim="blade", leader_id="ch_psp_bldr", target_id=player_id,
            court_id=fort_id, started_min=day_min - 2880, ripe_min=day_min - 60,
            state="ripe", detail={"c2_plot": True},
        )
        locs_day = {player_id: chamber_id, "ch_psp_att": chamber_id, "ch_psp_bldr": hall_id}
        ok_arm, why_arm = ps.can_strike_now(
            conn, fort_id, plots.get_plot(conn, blade_pid), plots.members_of(conn, blade_pid),
            locs_day, player_id, day_min,
        )
        res_arm = ps.strike_plot(conn, fort_id, blade_pid, day_min, locations=locs_day, player_id=player_id)
        check(
            "blade on player attended by day returns arm_night and arms flag",
            ok_arm and why_arm == "arm_night" and res_arm.get("outcome") == "armed_night"
            and bool(plots.get_plot(conn, blade_pid)["detail_obj"].get("armed_night_ambush")),
        )
        # --- 4. Night ambush on sleep: bolted vs unbolted + pastime + fight -
        locs_night = {player_id: chamber_id, "ch_psp_bldr": hall_id}
        for other, _is_rm, _lk in door_locks._room_exits(conn, chamber_id):
            door_state.set_state(conn, other, chamber_id, "bolted", player_id, chamber_id, night_min)
        chk_blk = ps.check_night_ambush_on_sleep(conn, player_id, night_min, night_min + 480, locations=locs_night)
        check(
            "check_night_ambush_on_sleep with chamber bolted from within and no insider returns blocked and clears flag",
            isinstance(chk_blk, dict) and chk_blk.get("blocked") is True
            and chk_blk.get("note") == ps.BLOCKED_DOOR_NOTE
            and not plots.get_plot(conn, blade_pid)["detail_obj"].get("armed_night_ambush"),
            str(chk_blk),
        )
        next_night = night_min + 1440
        door_state.clear_into(conn, chamber_id)
        # THE NIGHT BAR: the player's own chamber, himself abed inside, no bolt thrown: no key/insider/tie = foiled
        orig_blob = ph.rows(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": chamber_id})[0][0]
        import json as _json
        bl = _json.loads(orig_blob) if isinstance(orig_blob, str) and orig_blob else {}
        conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                     {"r": chamber_id, "b": _json.dumps(dict(bl, room_role="solar", owner_cids=[player_id]))})
        for other, _is_rm, has_lk in door_locks._room_exits(conn, chamber_id):
            if has_lk:
                door_state.set_lock(conn, other, chamber_id, True, player_id, next_night)
        door_locks._KEYS_MEMO.clear()
        bar_plot = plots.get_plot(conn, blade_pid)
        bar_ok, bar_why = ps._can_breach_room(conn, blade_pid, chamber_id, ["ch_psp_bldr"], ["ch_psp_bldr"], locs_night, next_night, fort_id=fort_id)
        check("night bar of a bedchamber with its owner abed stops an assassin with no key, pick or tie", not bar_ok and bar_why == "door_barred", f"{bar_ok} {bar_why}")
        plots.add_member(conn, blade_pid, "ch_psp_stwd", role="recruit", job="key", since_min=day_min)
        key_ok, key_why = ps._can_breach_room(conn, blade_pid, chamber_id, ["ch_psp_bldr"], ["ch_psp_bldr", "ch_psp_stwd"], locs_night, next_night, fort_id=fort_id)
        # the door law: a bar has no keyhole - a steward's key answers iron, never the owner's night bar
        check("a Title-Case 'Steward' recruit (chamber key role) does NOT lift the night bar", not key_ok and key_why == "door_barred", f"{key_ok} {key_why}")
        plots.remove_member(conn, blade_pid, "ch_psp_stwd")
        conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": chamber_id, "b": orig_blob or ""})
        # AWAY: a lord abed at a village/settlement is not in his keep, whatever his SLEEPS_AT says
        away_rows = ph.rows(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] RETURN l.id ORDER BY l.id ASC LIMIT 1")
        if away_rows:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": player_id})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": player_id, "l": str(away_rows[0][0])})
            det_away = dict(plots.get_plot(conn, blade_pid)["detail_obj"])
            det_away["armed_night_ambush"] = True
            det_away["last_strike_try_day"] = 0
            ps._save_detail(conn, blade_pid, det_away, next_night - 60)
            ok_away, why_away = ps.can_strike_now(conn, fort_id, plots.get_plot(conn, blade_pid), plots.members_of(conn, blade_pid), {}, player_id, day_min)
            chk_away = ps.check_night_ambush_on_sleep(conn, player_id, next_night, next_night + 480, locations={})
            check("a player who has ridden away is not struck: target_away and no night ambush at his inn", not ok_away and why_away == "target_away" and chk_away is None, f"{why_away} {chk_away}")
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": player_id})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": player_id, "l": keep_id})
        else:
            check("SKIPPED - no Settlement/Village node on this world to ride the player to", True)
        for other, _is_rm, has_lk in door_locks._room_exits(conn, chamber_id):
            if has_lk:
                door_state.set_lock(conn, other, chamber_id, True, player_id, next_night)
        det_rearm = dict(plots.get_plot(conn, blade_pid)["detail_obj"])
        det_rearm["armed_night_ambush"] = True
        ps._save_detail(conn, blade_pid, det_rearm, next_night - 60)
        chk_open = ps.check_night_ambush_on_sleep(conn, player_id, next_night, next_night + 480, locations=locs_night)
        amb_abs = int((chk_open or {}).get("ambush_abs") or 0)
        check(
            "check_night_ambush_on_sleep unbolted returns ambush_abs strictly inside sleep span",
            isinstance(chk_open, dict) and chk_open.get("blocked") is False and next_night < amb_abs < (next_night + 480),
            str(chk_open),
        )
        check(
            "maybe_trigger_pastime_sleep_ambush ignores daytime hours",
            ps.maybe_trigger_pastime_sleep_ambush(conn, player_id, day_min + 1440, locations=locs_night) is None,
        )
        trig_res = ps.maybe_trigger_pastime_sleep_ambush(conn, player_id, next_night, locations=locs_night)
        anchor_row = ph.rows(conn, "MATCH (c:Character {id: 'ch_psp_bldr'})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id ASC LIMIT 1")
        fid = str((trig_res or {}).get("fight_id") or "")
        check(
            "night ambush launches headless fight.start, moves attacker in locations only, and sets plot 'struck'",
            isinstance(trig_res, dict) and trig_res.get("ok") is True and bool(fid) and trig_res.get("kind") == "ambushed" and trig_res.get("state") is not None
            and locs_night.get("ch_psp_bldr") == chamber_id
            and (anchor_row and str(anchor_row[0][0]) == keep_id)
            and plots.get_plot(conn, blade_pid)["state"] == "struck"
            and ps.WAKE_AMBUSH_NOTE in (trig_res.get("events") or []),
            str(trig_res),
        )
        ps.on_fight_ended(
            conn,
            {"fight_id": fid, "room_id": chamber_id,
             "fighters": {"ch_psp_bldr": {"side": "a", "dead": False}, player_id: {"side": "b", "dead": False}}},
            next_night + 5, locations=locs_night,
        )
        conn.execute("MATCH (g:GameState) SET g.fight_state = ''")
        check(
            "on_fight_ended transitions surviving target's 'struck' plot to 'exposed' and teaches plot deed",
            plots.get_plot(conn, blade_pid)["state"] == "exposed"
            and deeds.via_of(conn, player_id, f"deed_plot_begun_{blade_pid}") == "saw",
        )
        # --- 5. Council strike & council_plot_vote_side ---------------------
        conn.execute("MATCH (c:Character {id: 'ch_psp_cldr'}) SET c.council_of = 'ch_psp_clrd'")
        coup_pid = plots.create_plot(
            conn, kind="undermine", aim="council", leader_id="ch_psp_cldr", target_id="ch_psp_clrd",
            court_id=fort_id, started_min=day_min - 1440, ripe_min=day_min - 60,
            state="ripe", detail={"c2_plot": True},
        )
        # a RIPE plot already bends the vote (before any strike); the lord is the target here
        ripe_vote = ps.council_plot_vote_side(conn, "ch_psp_clrd", "title_probe", {"kind": "steward_ask"}, "ch_psp_cldr")
        res_coup = ps.strike_plot(conn, fort_id, coup_pid, day_min, player_id=player_id)
        check(
            "council strike stamps bloc and council_plot_vote_side returns 'against' for member and None for non-member",
            bool(res_coup.get("ok")) and plots.get_plot(conn, coup_pid)["state"] == "succeeded"
            and bool(plots.get_plot(conn, coup_pid)["detail_obj"].get("bloc_active"))
            and ripe_vote == "against"
            and ps.council_plot_vote_side(conn, "ch_psp_clrd", "title_probe", {"kind": "steward_ask"}, "ch_psp_cldr") == "against"
            and ps.council_plot_vote_side(conn, "ch_psp_clrd", "title_probe", {"kind": "steward_ask"}, "ch_psp_outs") is None,
            f"ripe_vote={ripe_vote}",
        )
        # NPC-rival parity + pardon direction (seat holder and case stubbed: they need a whole council to build)
        from db import justice_engine as je
        real_seat, real_case = ps.officer_missions.seat_holder, je.case_of
        try:
            ps.officer_missions.seat_holder = lambda c, lord, seat: "ch_psp_clrd"
            dismiss_rival = ps.council_plot_vote_side(conn, player_id, "title_probe", {"kind": "dismiss_officer", "args": {"office": "steward"}}, "ch_psp_cldr")
            ps.officer_missions.seat_holder = real_seat
            je.case_of = lambda c, cid: {"accused_id": "ch_psp_clrd", "victim_id": "ch_psp_stgt"}
            press_rival = ps.council_plot_vote_side(conn, player_id, "title_probe", {"kind": "press_case", "args": {"case_id": "x"}}, "ch_psp_cldr")
            pardon_rival = ps.council_plot_vote_side(conn, player_id, "title_probe", {"kind": "pardon_case", "args": {"case_id": "x"}}, "ch_psp_cldr")
            je.case_of = lambda c, cid: {"accused_id": "ch_psp_stgt", "victim_id": "ch_psp_clrd"}
            pardon_wronged = ps.council_plot_vote_side(conn, "ch_psp_clrd", "title_probe", {"kind": "pardon_case", "args": {"case_id": "x"}}, "ch_psp_cldr")
            press_wronged = ps.council_plot_vote_side(conn, "ch_psp_clrd", "title_probe", {"kind": "press_case", "args": {"case_id": "x"}}, "ch_psp_cldr")
        finally:
            ps.officer_missions.seat_holder, je.case_of = real_seat, real_case
        check("council plot bends votes on an NPC rival (dismiss for, press for, pardon against) and a pardon for a wronged lord goes FOR",
              (dismiss_rival, press_rival, pardon_rival, pardon_wronged, press_wronged) == ("for", "for", "against", "for", "against"),
              str((dismiss_rival, press_rival, pardon_rival, pardon_wronged, press_wronged)))
        # --- 6. Withhold dues strike, multipliers, window & fin_state -------
        v_pair = ph.rows(
            conn,
            "MATCH (v:Character)-[:HOLDS_TITLE]->(vt:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
            "(lt:TitleNode)<-[:HOLDS_TITLE]-(l:Character) "
            "WHERE coalesce(v.is_dead, false) = false AND coalesce(l.is_dead, false) = false AND v.id <> l.id "
            "RETURN v.id, l.id ORDER BY v.id ASC, l.id ASC LIMIT 1",
        )
        if v_pair:
            d_ldr, d_lord = str(v_pair[0][0]), str(v_pair[0][1])
            for bp in plots.plots_of(conn, d_ldr, active_only=True):
                plots.set_state(conn, bp["id"], "abandoned", now_min=day_min)
        else:
            d_ldr, d_lord = "ch_psp_drec", "ch_psp_clrd"
            conn.execute("MATCH (c:Character {id: $v}) SET c.serves_cid = $l", {"v": d_ldr, "l": d_lord})
        dues_pid = plots.create_plot(
            conn, kind="undermine", aim="dues", leader_id=d_ldr, target_id=d_lord,
            court_id=fort_id, started_min=day_min - 1440, ripe_min=day_min - 60,
            state="ripe", detail={"c2_plot": True},
        )
        if d_ldr != "ch_psp_drec":
            plots.add_member(conn, dues_pid, "ch_psp_drec", role="recruit", job="payer", since_min=day_min)
        plots.add_member(conn, dues_pid, "ch_psp_dsup", role="supporter", since_min=day_min)
        res_dues = ps.strike_plot(conn, fort_id, dues_pid, day_min, player_id=player_id)
        ps.note_withheld_aid(conn, "ch_psp_drec", d_lord, 120, "knighting_aid", day_ord)
        aids_before = list((finance_engine._load_state(conn) or {}).get("plot_withheld_aids") or [])
        m_rec = ps.withheld_dues_mult(conn, "ch_psp_drec", d_lord, day_ord)
        m_sup = ps.withheld_dues_mult(conn, "ch_psp_dsup", d_lord, day_ord)
        m_str = ps.withheld_dues_mult(conn, "ch_psp_outs", d_lord, day_ord)
        m_exp = ps.withheld_dues_mult(conn, "ch_psp_drec", d_lord, day_ord + 95)
        ps.sync_withheld_dues_state(conn, day_ord + 95)
        pruned_map = (finance_engine._load_state(conn) or {}).get("plot_withheld_dues") or {}
        check(
            "dues strike sets mult 0.0 recruit, 0.5 supporter, 1.0 stranger, 1.0 after window, records aid, and prunes",
            bool(res_dues.get("ok")) and m_rec == 0.0 and m_sup == 0.5 and m_str == 1.0 and m_exp == 1.0
            and any(a.get("shortfall_d") == 120 for a in aids_before) and pruned_map == {},
            f"rec={m_rec} sup={m_sup} str={m_str} exp={m_exp} pruned={pruned_map}",
        )
        # --- 7. Slander with a true shameful deed ---------------------------
        shame_did = deeds.record(conn, "theft", "ch_psp_stgt", victim_id="ch_psp_outs", fort_id=fort_id, minute=day_min - 180)
        deeds.learn(conn, "ch_psp_sldr", shame_did, "saw", day_min - 120, queue=False)
        slan_pid = plots.create_plot(
            conn, kind="undermine", aim="slander", leader_id="ch_psp_sldr", target_id="ch_psp_stgt",
            court_id=fort_id, started_min=day_min - 1440, ripe_min=day_min - 60,
            state="ripe", detail={"c2_plot": True},
        )
        res_slan = ps.strike_plot(conn, fort_id, slan_pid, day_min, player_id=player_id)
        gossips = list(res_slan.get("gossips") or [])
        check(
            "slander with true shameful deed succeeds and teaches it to court gossips",
            bool(res_slan.get("ok")) and res_slan.get("outcome") == "slander_true"
            and plots.get_plot(conn, slan_pid)["state"] == "succeeded"
            and len(gossips) >= 2 and all(deeds.via_of(conn, g, shame_did) == "told" for g in gossips),
            str(res_slan),
        )
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plot_strike_probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
