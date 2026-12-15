"""Offline probe for Epic C Phase C2 Part 1: keep plot recruitment (plot_recruit.py)."""
from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile
import threading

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


def _set_edge(conn, a: str, b: str, rel: str, score: int) -> None:
    conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel} {{score: $s}}]->(b)", {"a": a, "b": b, "s": int(score)})


def _edge_score(conn, a: str, b: str, rel: str) -> int:
    res = conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) RETURN r.score ORDER BY r.score DESC LIMIT 1", {"a": a, "b": b})
    return int(res.get_next()[0] or 0) if res.has_next() else 0


def run_probe() -> None:
    from db import deeds, drama_engine, idle_render, plots
    from db import null_insert_probe as nip
    from db import placeholder_generator as pg
    from db import plot_recruit as pr
    from db import probe_harness as ph

    found_v, unread_v, _, _ = nip.static_violations(_BACKEND)
    pr_v = [v for v in found_v if v[0] == "db/plot_recruit.py"]
    pr_u = [u for u in unread_v if u[0] == "db/plot_recruit.py"]
    check("null_insert_probe static scan clean on db/plot_recruit.py", not pr_v and not pr_u, f"{pr_v} {pr_u}")

    work = tempfile.mkdtemp(prefix="plot_rec_ans_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_recruit_answer_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        ph.assert_single_identity()

        p_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        player_id = str(p_rows[0][0]) if p_rows else "ch_prp_player"
        if not p_rows:
            pg.insert_placeholder_chars(conn, [{"char_id": player_id, "name": "probe Lord", "dob": datetime.date(1035, 1, 1), "gender": "Male", "roles": ["Player"]}])
        f_rows = ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id ASC LIMIT 1")
        fort_id = str(f_rows[0][0]) if f_rows else "fort_prp"
        rm_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' RETURN s.id, r.id ORDER BY r.id ASC LIMIT 4",
            {"f": fort_id},
        )
        struct_id = str(rm_rows[0][0]) if rm_rows else ""
        room_a = str(rm_rows[0][1]) if rm_rows else "room_prp_a"
        room_b = str(rm_rows[1][1]) if len(rm_rows) > 1 else "room_prp_b"

        g_date, _ = drama_engine.game_clock(conn)
        base_yr = int((g_date or datetime.date(1066, 9, 15)).year)
        t0 = drama_engine.now_abs(conn) or 561_000_000
        adult_dob, child_dob = datetime.date(base_yr - 28, 5, 10), datetime.date(base_yr - 10, 5, 10)

        leader, target, leader2, target2, leader3, child = "ch_prp_ldr", "ch_prp_tgt", "ch_prp_ldr2", "ch_prp_tgt2", "ch_prp_ldr3", "ch_prp_kid"
        ask_join, ask_ref, ask_unans, ask_mech = "ch_prp_join", "ch_prp_ref", "ch_prp_unans", "ch_prp_mech"
        ask_inf_far, ask_inf_same, ask_inf_plr = "ch_prp_inf1", "ch_prp_inf2", "ch_prp_inf3"
        ear_loud, ear_low, ear_stage = "ch_prp_ear1", "ch_prp_ear2", "ch_prp_ear3"

        cast = [
            {"char_id": leader, "name": "probe Aldric", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": target, "name": "probe Baldwin", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": leader2, "name": "probe Cedric", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": target2, "name": "probe Dunstan", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": leader3, "name": "probe Eadric", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": child, "name": "probe Youngling", "dob": child_dob, "gender": "Male", "roles": ["Page"]},
            {"char_id": ask_join, "name": "probe Oswin", "dob": adult_dob, "gender": "Male", "roles": ["Cook"]},
            {"char_id": ask_ref, "name": "probe Edith", "dob": adult_dob, "gender": "Female", "roles": ["Servant"]},
            {"char_id": ask_inf_far, "name": "probe Godiva", "dob": adult_dob, "gender": "Female", "roles": ["Servant"]},
            {"char_id": ask_inf_same, "name": "probe Hilda", "dob": adult_dob, "gender": "Female", "roles": ["Servant"]},
            {"char_id": ask_inf_plr, "name": "probe Mildrith", "dob": adult_dob, "gender": "Female", "roles": ["Servant"]},
            {"char_id": ask_unans, "name": "probe Wulfhild", "dob": adult_dob, "gender": "Female", "roles": ["Servant"]},
            {"char_id": ask_mech, "name": "probe Grimbald", "dob": adult_dob, "gender": "Male", "roles": ["Servant"]},
            {"char_id": ear_loud, "name": "probe EarLoud", "dob": adult_dob, "gender": "Male", "roles": ["Servant"]},
            {"char_id": ear_low, "name": "probe EarLow", "dob": adult_dob, "gender": "Male", "roles": ["Servant"]},
            {"char_id": ear_stage, "name": "probe EarStage", "dob": adult_dob, "gender": "Male", "roles": ["Servant"]},
        ]
        pg.insert_placeholder_chars(conn, cast)
        anchor_id = struct_id or (fort_id if f_rows else "")
        if anchor_id:
            for spec in cast:
                conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)", {"c": spec["char_id"], "s": anchor_id})

        for fr_cid in (ask_ref, ask_inf_far):
            conn.execute("MATCH (f:Character {id: $f}), (t:Character {id: $t}) CREATE (f)-[:IS_FRIEND]->(t)", {"f": fr_cid, "t": target})
            _set_edge(conn, fr_cid, target, "OPINION_OF", 65)
        _set_edge(conn, ask_mech, leader, "OPINION_OF", 75)
        _set_edge(conn, ask_mech, target, "OPINION_OF", -65)
        _set_edge(conn, ask_mech, leader, "TRUST_OF", 60)

        c2_det = {"c2_plot": True, "refused": [], "leaks": 0}
        pid = plots.create_plot(conn, kind="kill", aim="poison", leader_id=leader, target_id=target, court_id=fort_id, started_min=t0, strength=0, place_id=room_a, detail=dict(c2_det))
        begun_id = f"deed_plot_begun_{pid}"

        # 2. prepare_recruit_ctx guards + directives + defer_unspent_recruit
        check("prepare_recruit_ctx refuses player", pr.prepare_recruit_ctx(conn, pid, leader, player_id, t0, player_id=player_id) is None)
        check("prepare_recruit_ctx refuses target", pr.prepare_recruit_ctx(conn, pid, leader, target, t0, player_id=player_id) is None)
        check("prepare_recruit_ctx refuses child", pr.prepare_recruit_ctx(conn, pid, leader, child, t0, player_id=player_id) is None)
        check("prepare_recruit_ctx refuses existing member", pr.prepare_recruit_ctx(conn, pid, leader, leader, t0, player_id=player_id) is None)

        ctx_join = pr.prepare_recruit_ctx(conn, pid, leader, ask_join, t0 + 1, player_id=player_id)
        dirs = pr.recruit_scene_directives(conn, ctx_join or {})
        check("prepare_recruit_ctx accepts adult and directives render C1 aim phrase", ctx_join is not None and idle_render._PLOT_AIM_3P["kill"] in dirs.get(leader, "") and ask_join in dirs and "None" not in dirs.get(leader, ""), str(dirs))
        pr.defer_unspent_recruit(conn, ctx_join, t0 + 2)
        check("defer_unspent_recruit clears pending_recruit without marking refused", "pending_recruit" not in plots.get_plot(conn, pid)["detail_obj"] and not plots.get_plot(conn, pid)["detail_obj"]["refused"])

        # 3. 'joined' + idempotency
        ctx_join = pr.prepare_recruit_ctx(conn, pid, leader, ask_join, t0 + 3, player_id=player_id)
        base_str = plots.get_plot(conn, pid)["strength"]
        r_j1 = pr.apply_recruit_answer(conn, ctx_join, "joined", t0 + 4, room_id=room_a, player_id=player_id)
        mid_str, mems_after = plots.get_plot(conn, pid)["strength"], plots.members_of(conn, pid)
        check("'joined' adds recruit IN_PLOT and raises PlotNode.strength", r_j1.get("ok") and any(m["cid"] == ask_join and m["role"] == "recruit" for m in mems_after) and mid_str > base_str, f"{base_str}->{mid_str}")
        r_j2 = pr.apply_recruit_answer(conn, ctx_join, "joined", t0 + 5, room_id=room_a, player_id=player_id)
        check("applying 'joined' twice changes nothing the second time", r_j2.get("already_applied") is True and plots.get_plot(conn, pid)["strength"] == mid_str and plots.members_of(conn, pid) == mems_after)
        pr.close_recruit_scene(conn, ctx_join, t0 + 6, player_id=player_id)
        check("prepare_recruit_ctx refuses newly joined member", pr.prepare_recruit_ctx(conn, pid, leader, ask_join, t0 + 7, player_id=player_id) is None)

        # 4. 'refused' + natural witness stance + idempotency
        ctx_ref = pr.prepare_recruit_ctx(conn, pid, leader, ask_ref, t0 + 10, player_id=player_id)
        pr.apply_recruit_answer(conn, ctx_ref, "refused", t0 + 11, room_id=room_a, player_id=player_id)
        op_ref_1 = _edge_score(conn, ask_ref, leader, "OPINION_OF")
        kd_ref = ph.rows(conn, "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed {id: $d}) RETURN coalesce(kd.stance, ''), coalesce(kd.stance_why, '')", {"c": ask_ref, "d": begun_id})
        known_ref = plots.plots_known_by(conn, ask_ref)
        check("'refused' records refused in detail and teaches begun deed naturally (NOT plotter)", ask_ref in plots.get_plot(conn, pid)["detail_obj"]["refused"] and not any(m["cid"] == ask_ref for m in plots.members_of(conn, pid)) and bool(known_ref) and known_ref[0]["stance"] == "against" and bool(kd_ref) and kd_ref[0][1] != "plotter", f"{known_ref} {kd_ref}")
        r_ref2 = pr.apply_recruit_answer(conn, ctx_ref, "refused", t0 + 12, room_id=room_a, player_id=player_id)
        check("applying 'refused' twice is idempotent", r_ref2.get("already_applied") is True and plots.get_plot(conn, pid)["detail_obj"]["refused"].count(ask_ref) == 1 and _edge_score(conn, ask_ref, leader, "OPINION_OF") == op_ref_1)
        pr.close_recruit_scene(conn, ctx_ref, t0 + 13, player_id=player_id)

        # 5. 'informed': different rooms (Speed of Word) vs same room (instant for NPC, never instant for player)
        locs_far = {leader: room_a, ask_inf_far: room_a, target: room_b}
        ctx_inf1 = pr.prepare_recruit_ctx(conn, pid, leader, ask_inf_far, t0 + 20, player_id=player_id)
        r_inf1 = pr.apply_recruit_answer(conn, ctx_inf1, "informed", t0 + 21, room_id=room_a, locations=locs_far, player_id=player_id)
        inf_deed1 = deeds.get(conn, f"deed_informed_{pid}_{ask_inf_far}")
        kd_inf1 = ph.rows(conn, "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed {id: $d}) RETURN coalesce(kd.stance_why, '')", {"c": ask_inf_far, "d": begun_id})
        check("'informed' in different rooms records refused + informed deed while target does NOT yet know plot", ask_inf_far in plots.get_plot(conn, pid)["detail_obj"]["refused"] and inf_deed1 is not None and bool(kd_inf1) and kd_inf1[0][0] != "plotter" and plots.plots_known_by(conn, target) == [] and r_inf1.get("delivery") == "errand", str(r_inf1))
        r_inf1_dup = pr.apply_recruit_answer(conn, ctx_inf1, "informed", t0 + 22, room_id=room_a, locations=locs_far, player_id=player_id)
        check("applying 'informed' twice is idempotent", r_inf1_dup.get("already_applied") is True and plots.plots_known_by(conn, target) == [])
        pr.close_recruit_scene(conn, ctx_inf1, t0 + 23, player_id=player_id)

        pid2 = plots.create_plot(conn, kind="kill", aim="poison", leader_id=leader2, target_id=target2, court_id=fort_id, started_min=t0 + 25, detail=dict(c2_det))
        ctx_inf2 = pr.prepare_recruit_ctx(conn, pid2, leader2, ask_inf_same, t0 + 26, player_id=player_id)
        r_inf2 = pr.apply_recruit_answer(conn, ctx_inf2, "informed", t0 + 27, room_id=room_a, locations={leader2: room_a, ask_inf_same: room_a, target2: room_a}, player_id=player_id)
        check("'informed' in same room teaches non-player target at once", r_inf2.get("delivery") == "told" and pid2 in {p["id"] for p in plots.plots_known_by(conn, target2)}, str(r_inf2))
        pr.close_recruit_scene(conn, ctx_inf2, t0 + 28, player_id=player_id)

        pid_p = plots.create_plot(conn, kind="kill", aim="poison", leader_id=leader3, target_id=player_id, court_id=fort_id, started_min=t0 + 29, detail=dict(c2_det))
        ctx_infp = pr.prepare_recruit_ctx(conn, pid_p, leader3, ask_inf_plr, t0 + 30, player_id=player_id)
        pr.apply_recruit_answer(conn, ctx_infp, "informed", t0 + 31, room_id=room_a, locations={leader3: room_a, ask_inf_plr: room_a, player_id: room_a}, player_id=player_id)
        check("'informed' never grants instant KNOWS_DEED to player target even in same room", deeds.via_of(conn, player_id, f"deed_plot_begun_{pid_p}") == "")

        # 6. close_recruit_scene unanswered -> 'refused' + earshot leaks (loud vs low vs stage)
        ctx_unans = pr.prepare_recruit_ctx(conn, pid, leader, ask_unans, t0 + 40, player_id=player_id)
        r_close = pr.close_recruit_scene(
            conn, ctx_unans, t0 + 42, voiced=True, room_id=room_a,
            lines=["A word.", "Help me poison Baldwin's cup.", "Speak low.", "*steps aside*"],
            line_low=[True, False, True, False], line_ears=[[], [ear_loud], [ear_low], [ear_stage]],
            line_stage=[False, False, False, True], player_id=player_id,
        )
        check("close_recruit_scene unanswered applies 'refused' and clears pending_recruit", r_close.get("answer") == "refused" and ask_unans in plots.get_plot(conn, pid)["detail_obj"]["refused"] and "pending_recruit" not in plots.get_plot(conn, pid)["detail_obj"], str(r_close))
        check("earshot leak: non-low spoken line teaches ear plot_begun; low and stage lines do not", pid in {p["id"] for p in plots.plots_known_by(conn, ear_loud)} and deeds.via_of(conn, ear_loud, begun_id) == "saw" and plots.plots_known_by(conn, ear_low) == [] and plots.plots_known_by(conn, ear_stage) == [])

        # 7. voiced=False mechanical understudy determinism
        ctx_mech = pr.prepare_recruit_ctx(conn, pid, leader, ask_mech, t0 + 50, player_id=player_id)
        m1 = pr.resolve_recruit_mechanical(conn, ctx_mech, t0 + 51, commit=False)
        m2 = pr.resolve_recruit_mechanical(conn, ctx_mech, t0 + 51, commit=False)
        r_mv = pr.close_recruit_scene(conn, ctx_mech, t0 + 52, voiced=False, room_id=room_a, player_id=player_id)
        check("voiced=False gives deterministic mechanical answer and commits it", m1 == m2 and m1.get("answer") == "joined" and r_mv.get("answer") == m1.get("answer") and any(m["cid"] == ask_mech for m in plots.members_of(conn, pid)), f"{m1} {r_mv}")

        # 8. review fixes (C2 wave 2): a realm whose ai_client exists but SOVEREIGN_NO_LLM=1 must NOT
        # walk to a voiced scene (it would die voiceless and re-pick forever): the understudy answers.
        from db import idle_engine as ie, npc_scene as nsc
        ldr4, tgt4, mech2, warn2 = "ch_prp_ldr4", "ch_prp_tgt4", "ch_prp_mech2", "ch_prp_warn2"
        pg.insert_placeholder_chars(conn, [
            {"char_id": c4, "name": f"probe {c4[-5:]}", "dob": adult_dob, "gender": "Male", "roles": ["Servant"]}
            for c4 in (ldr4, tgt4, mech2, warn2)])
        if anchor_id:
            for c4 in (ldr4, tgt4, mech2, warn2):
                conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)", {"c": c4, "s": anchor_id})
        _set_edge(conn, mech2, ldr4, "OPINION_OF", 75)
        _set_edge(conn, mech2, tgt4, "OPINION_OF", -65)
        pid4 = plots.create_plot(conn, kind="kill", aim="poison", leader_id=ldr4, target_id=tgt4, court_id=fort_id, started_min=t0 + 60, detail=dict(c2_det))
        real_voice = ie._realm_has_voice
        ie._realm_has_voice = lambda: True
        prev_env = os.environ.get("SOVEREIGN_NO_LLM")
        os.environ["SOVEREIGN_NO_LLM"] = "1"
        try:
            applied4 = ie._execute_plot(conn, fort_id, {"cid": ldr4, "name": "probe Fulk", "plot_choices": ("recruit",)}, {},
                                        "recruit", {"cid": mech2, "name": "probe Mech"}, {ldr4: room_a, mech2: room_a}, player_id, [], t0 + 61)
        finally:
            ie._realm_has_voice = real_voice
            if prev_env is None:
                os.environ.pop("SOVEREIGN_NO_LLM", None)
            else:
                os.environ["SOVEREIGN_NO_LLM"] = prev_env
        check("recruit under SOVEREIGN_NO_LLM=1 with an ai_client resolves mechanically, not by a voiced walk", str(applied4).startswith("recruit:"), str(applied4))

        # 9. the informer's deed is taught when the walker SPEAKS (opening or a generated first line), once;
        # a walker with no voice teaches it on arrival
        sc_t = {"tell_deed": begun_id, "tell_from": ask_inf_far, "bystanders": []}
        nsc._teach_tell_deed(conn, sc_t, {"cid": ask_inf_far, "name": "probe Godiva"}, [{"cid": warn2, "name": "w"}], "", True, False, player_id, t0 + 70)
        check("a wordless turn teaches nothing and keeps the errand's deed", deeds.via_of(conn, warn2, begun_id) == "" and sc_t["tell_deed"] == begun_id)
        nsc._teach_tell_deed(conn, sc_t, {"cid": ask_inf_far, "name": "probe Godiva"}, [{"cid": warn2, "name": "w"}], "Beware.", True, False, player_id, t0 + 71)
        check("the walker's first spoken line teaches the recipient the deed ('told') and spends the errand", deeds.via_of(conn, warn2, begun_id) == "told" and not sc_t["tell_deed"])
        src_ns = open(os.path.join(_HERE, "npc_scene.py"), encoding="utf-8").read()
        check("the generated-turn path calls the same teaching (not only _speak_opening)", src_ns.count("_teach_tell_deed(") >= 3)
        ie._teach_on_arrival(conn, begun_id, ask_inf_far, mech2, t0 + 72)
        check("a voiceless walker teaches the deed on arrival", deeds.via_of(conn, mech2, begun_id) == "told")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plot_recruit_answer_probe ran without crashing", False, str(exc))
    finally:
        for t in threading.enumerate():
            if t is not threading.current_thread():
                t.join(timeout=1.0)
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
