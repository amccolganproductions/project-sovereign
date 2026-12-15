"""Offline probe for Epic C Phase C1 Part 3 (Builder 2A):
Drama/Matters/Death PlotNode facade & revision-18 boot migration.

Scenarios verified:
  0. Static & registration invariants:
     - world_doctors registers Doctor("threads-to-plots", MIGRATION,
       _mig_threads_to_plots, revision=18), WORLD_REVISION == 18, and
       ("db.plots", "ensure_schema") in _birth_schema.
     - rumour_retire_probe AST rule holds (zero "KNOWS_RUMOR" string literals
       in world_doctors.py, drama_actions.py, matters.py, death_engine.py).
     - null_insert_probe static check finds zero violations across all five
       touched engine modules, and world_doctors.py's PlotNode CREATE writes
       all 13 columns explicitly.
  1. Thread creation routing:
     - create_willed_thread for "poison_plot" writes PlotNode (kind='kill',
       aim='poison', secrecy=80) + IN_PLOT (role='leader', job='poisoner') +
       deed_plot_begun_{id}, and zero EventNode(type='drama_thread').
     - create_willed_thread for "feud" writes PlotNode (kind='undermine',
       aim='feud', secrecy=0) + IN_PLOT (role='leader') + zero EventNode
       (type='drama_thread'), and NO deed_plot_begun_{id} (open feud is public).
     - create_willed_thread for "courtship", "affair", "embezzlement" still
       writes EventNode(type='drama_thread') and zero PlotNode.
  2. Stepping poison_plot through _thread_daily + advance_states:
     - Beats (_b0.._b3) stage on EventNode(type='drama_beat') with
       thread_id == plot['id'], and plots.step_plot advances last_step_min
       and transitions 'brewing' -> 'ripe' at day 6.
     - Evidence-discovery exposure triggers _thread_exposure (PlotNode.state ==
       'exposed', CaseNode minted); justice_engine.apply_doom(..., 'gaol')
       loads the PlotNode carrier via drama_actions._load_event and writes
       detail_obj['gaol'] onto PlotNode; live_overrides holds the prisoner in
       gaol and idle_engine._held_by_sickbed returns False even if ill.
     - Unexposed culmination triggers apply_gravely_ill + deed_poison_{id}
       and sets PlotNode.state == 'succeeded'.
  3. drama_actions.resolve_verb(..., "gaol", ...) on a poison_plot beat:
     - Marks PlotNode.state == 'exposed', writes detail_obj['gaol'] onto
       PlotNode, and holds the prisoner in live_overrides.
  4. matters.docket (_adapt_feuds) + matters.settle_feud on a PlotNode feud:
     - Surfaces feud:{id} when a beat is witnessed by the lord; settle_feud
       stales scheduled beats, sets PlotNode.state == 'succeeded' and
       outcome == 'lord_peace', bumps OPINION_OF by FEUD_PEACE_REGARD, and
       refuses a second settle_feud.
  5. Boot migration world_doctors._mig_threads_to_plots:
     - Migrates raw legacy EventNode(type='drama_thread', template_key in
       ['feud', 'poison_plot']) rows (including abs_minute=0, created_date=NULL)
       onto PlotNode + IN_PLOT, deletes legacy thread EventNodes while keeping
       drama_beat EventNodes intact.
     - Mints deed_plot_begun_{id} + deduplicated KNOWS_DEED for poison_plot
       beat witnesses (upgrading 'told' + 'eyewitness' -> 'saw'), mints NO
       plot_begun deed for feud, leaves OPINION_OF / TRUST_OF / ESTEEM_OF 100%
       unchanged (zero reactions replayed), is idempotent on re-run, and lets
       migrated active plots continue stepping cleanly.
  6. death_engine.kill integration:
     - Killing a recruit removes their IN_PLOT edge while the plot stays active;
       killing the target sets PlotNode.state == 'abandoned', stales scheduled
       drama_beats, and commits kill() cleanly.
"""
from __future__ import annotations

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


def _set_clock(conn, d: datetime.date, minutes: int) -> None:
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": d, "t": int(minutes)},
    )


def _edge_score(conn, a: str, b: str, table: str) -> int:
    res = conn.execute(
        f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) "
        f"RETURN r.score ORDER BY r.score DESC LIMIT 1",
        {"a": a, "b": b},
    )
    return int(res.get_next()[0] or 0) if res.has_next() else 0


def _set_edge_score(conn, a: str, b: str, table: str, score: int) -> None:
    conn.execute(
        f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) DELETE r",
        {"a": a, "b": b},
    )
    conn.execute(
        f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
        f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
        {"a": a, "b": b, "s": int(score)},
    )


def _regard_snapshot(conn, cids: list[str]) -> dict:
    snap = {"opinion": {}, "trust": {}, "esteem": {}}
    for x, y, sc in _qrows(
        conn,
        "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
        "WHERE a.id IN $ids OR b.id IN $ids "
        "RETURN a.id, b.id, coalesce(r.score, 0) ORDER BY a.id, b.id",
        {"ids": cids},
    ):
        snap["opinion"][(x, y)] = int(sc or 0)
    for x, y, sc in _qrows(
        conn,
        "MATCH (a:Character)-[r:TRUST_OF]->(b:Character) "
        "WHERE a.id IN $ids OR b.id IN $ids "
        "RETURN a.id, b.id, coalesce(r.score, 0) ORDER BY a.id, b.id",
        {"ids": cids},
    ):
        snap["trust"][(x, y)] = int(sc or 0)
    for x, y, sc, rp, ad, ro in _qrows(
        conn,
        "MATCH (a:Character)-[e:ESTEEM_OF]->(b:Character) "
        "WHERE a.id IN $ids OR b.id IN $ids "
        "RETURN a.id, b.id, coalesce(e.score, 0), coalesce(e.reproach, false), "
        "coalesce(e.admires, false), coalesce(e.rolled, '') ORDER BY a.id, b.id",
        {"ids": cids},
    ):
        snap["esteem"][(x, y)] = (int(sc or 0), bool(rp), bool(ad), str(ro or ""))
    return snap


def _qrows(conn, query: str, params: dict | None = None) -> list:
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def run_probe() -> None:
    from db import conditions
    from db import death_engine
    from db import deeds
    from db import drama_actions
    from db import drama_engine as de
    from db import fresh_fixtures
    from db import idle_engine as ie
    from db import justice_engine as je
    from db import matters
    from db import name_knowledge as nk
    from db import null_insert_probe as nip
    from db import placeholder_generator as pg
    from db import plots
    from db import probe_harness as ph
    from db import rumour_retire_probe as rrp
    from db import schedule_model as sm
    from db import world_doctors as wd

    # --- 0. Static & registration invariants --------------------------------
    check(
        "world_doctors PLOTS_MIGRATION_REVISION == 18 and WORLD_REVISION >= 18",
        getattr(wd, "PLOTS_MIGRATION_REVISION", None) == 18
        and wd.WORLD_REVISION >= 18,     # later doctors raise it; the plots one stays 18
        f"rev={getattr(wd, 'PLOTS_MIGRATION_REVISION', None)} world={wd.WORLD_REVISION}",
    )
    doc_match = [
        d for d in wd.REGISTRY
        if d.name == "threads-to-plots"
        and d.phase == wd.MIGRATION
        and d.revision == 18
    ]
    check(
        "Doctor('threads-to-plots', MIGRATION, revision=18) registered in REGISTRY",
        len(doc_match) == 1,
        str(doc_match),
    )

    touched_rel = {
        "db/drama_engine.py",
        "db/drama_actions.py",
        "db/matters.py",
        "db/death_engine.py",
        "db/world_doctors.py",
    }
    found_v, unread_v, _sites, _risky = nip.static_violations(_BACKEND)
    our_v = [v for v in found_v if v[0] in touched_rel]
    our_u = [u for u in unread_v if u[0] in touched_rel]
    check(
        "null_insert_probe static check finds zero violations in touched modules",
        not our_v and not our_u,
        f"violations={our_v} unreadable={our_u}",
    )

    wd_src = nip._read(os.path.join(_HERE, "world_doctors.py"))
    wd_plot_creates = [
        (ln, tbl, keys)
        for ln, tbl, keys in nip.find_creates(wd_src)
        if tbl == "PlotNode"
    ]
    expected_plot_cols = {
        "id", "kind", "aim", "target_id", "leader_id", "court_id", "state",
        "started_min", "ripe_min", "last_step_min", "strength", "secrecy",
        "detail",
    }
    check(
        "world_doctors.py CREATE (:PlotNode {...}) explicitly writes all 13 columns",
        len(wd_plot_creates) == 1
        and wd_plot_creates[0][2] is not None
        and expected_plot_cols <= set(wd_plot_creates[0][2]),
        str(wd_plot_creates),
    )

    check(
        "world_doctors._birth_schema registers ('db.plots', 'ensure_schema')",
        '"db.plots"' in wd_src and '"ensure_schema"' in wd_src,
    )

    kr_offenders, _drift_offenders = rrp._scan_text_checks()
    rumour_hits = [h for h in kr_offenders if h.split(":", 1)[0] in touched_rel]
    check(
        "rumour_retire_probe AST rule holds across all touched modules",
        not rumour_hits,
        str(rumour_hits),
    )

    # --- Open copied world ---------------------------------------------------
    work = tempfile.mkdtemp(
        prefix="plot_facade_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_facade"))
        de.ensure_schema(conn)
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        je.ensure_schema(conn)
        nk.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        ph.assert_single_identity()

        player_fort = fresh_fixtures.materialize_player_fort(conn)

        p_rows = _qrows(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id, coalesce(c.name, 'Lord') ORDER BY c.id ASC LIMIT 1",
        )
        player_id = str(p_rows[0][0]) if p_rows else ""
        player_name = str(p_rows[0][1]) if p_rows else "Lord"
        check("player character exists", bool(player_id))

        # Pick player's own fort (or any fort with castle pools)
        fort_id = ""
        # The player's own fort (already built above) is tried FIRST: the scan
        # below built every keep in id order until it reached his (64 keeps on
        # the 11-03 testbed, ~95% of this probe's run - the 600 s gate timeout
        # on 11-06). Only when his fort has no pools or is not his lordship
        # does the old scan run, unchanged.
        if player_fort and player_id:
            pools_try = sm.build_castle_pools(conn, player_fort)
            if pools_try[0] and drama_actions._lordship(conn, player_id, player_fort):
                fort_id = str(player_fort)
        for (fid,) in ([] if fort_id else _qrows(
            conn,
            "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
            "RETURN f.id ORDER BY f.id ASC",
        )):
            fresh_fixtures.materialize_fort(conn, str(fid))
            pools_try = sm.build_castle_pools(conn, fid)
            if not pools_try[0]:
                continue
            if player_id and drama_actions._lordship(conn, player_id, fid):
                fort_id = str(fid)
                break
            if not fort_id:
                fort_id = str(fid)
        check("materialized fort with castle pools found", bool(fort_id), fort_id)
        pools = sm.build_castle_pools(conn, fort_id)

        # Round hall-and-tower keeps can materialize without a gaol/guard_room/cell
        # (fresh_fixtures.py:59-60); ensure one room carries work_role='guard_room'
        # on the probe copy so apply_gaol always resolves a real room id.
        if fort_id and not (
            pools[0].get("gaol")
            or pools[0].get("guard_room")
            or pools[0].get("cell")
        ):
            rm_rows = _qrows(
                conn,
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) "
                "WHERE b.type = 'Structure' AND r.type = 'Room' "
                "RETURN r.id, coalesce(r.blob, '{}') ORDER BY r.id ASC",
                {"f": fort_id},
            )
            chosen_rid, chosen_blob = "", {}
            for rid_cand, raw_b in rm_rows:
                try:
                    b_obj = json.loads(raw_b or "{}") or {}
                except (TypeError, ValueError):
                    b_obj = {}
                if not chosen_rid or b_obj.get("room_role") != "great_hall":
                    chosen_rid, chosen_blob = str(rid_cand), b_obj
                    if b_obj.get("room_role") != "great_hall":
                        break
            if chosen_rid:
                chosen_blob["work_role"] = "guard_room"
                conn.execute(
                    "MATCH (r:LocationNode {id: $id}) SET r.blob = $b",
                    {"id": chosen_rid, "b": json.dumps(chosen_blob)},
                )
                pools = sm.build_castle_pools(conn, fort_id)

        struct_rows = _qrows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id ASC LIMIT 1",
            {"f": fort_id},
        )
        struct_id = str(struct_rows[0][0]) if struct_rows else fort_id

        d0, m0 = de.game_clock(conn)
        if not d0:
            d0, m0 = datetime.date(1066, 10, 14), 480
            _set_clock(conn, d0, m0)

        # Clear any pre-existing active threads/plots at fort_id so caps are clean
        conn.execute(
            "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.type = 'drama_thread' "
            "DETACH DELETE e",
            {"f": fort_id},
        )
        conn.execute(
            "MATCH (p:PlotNode) WHERE p.court_id = $f DETACH DELETE p",
            {"f": fort_id},
        )

        # Mint isolated adult household fixture cast located inside struct_id.
        # Every char_id has a unique 8-char prefix because create_willed_thread
        # keys th_id on a['cid'][:8] (drama_engine.py:3507).
        dob = datetime.date(max(1000, d0.year - 32), 4, 12)
        specs = [
            {"char_id": "ch_p1_pfp", "name": "probe Osric", "dob": dob, "gender": "Male", "roles": ["Household", "Steward"]},
            {"char_id": "ch_t1_pfp", "name": "probe Wulfstan", "dob": dob, "gender": "Male", "roles": ["Household", "Butler"]},
            {"char_id": "ch_f1_pfp", "name": "probe Godwine", "dob": dob, "gender": "Male", "roles": ["Household", "Marshal"]},
            {"char_id": "ch_c1_pfp", "name": "probe Aelfric", "dob": dob, "gender": "Male", "roles": ["Household", "Courtier"]},
            {"char_id": "ch_c2_pfp", "name": "probe Eadgyth", "dob": dob, "gender": "Female", "roles": ["Household", "Lady-in-Waiting"]},
            {"char_id": "ch_a1_pfp", "name": "probe Leofric", "dob": dob, "gender": "Male", "roles": ["Household", "Courtier"]},
            {"char_id": "ch_a2_pfp", "name": "probe Mildgyth", "dob": dob, "gender": "Female", "roles": ["Household", "Lady-in-Waiting"]},
            {"char_id": "ch_e1_pfp", "name": "probe Thurstan", "dob": dob, "gender": "Male", "roles": ["Household", "Pantler"]},
            {"char_id": "ch_e2_pfp", "name": "probe Ordgar", "dob": dob, "gender": "Male", "roles": ["Household", "Courtier"]},
            {"char_id": "ch_p2_pfp", "name": "probe Grimbald", "dob": dob, "gender": "Male", "roles": ["Household", "Steward"]},
            {"char_id": "ch_t2_pfp", "name": "probe Hereward", "dob": dob, "gender": "Male", "roles": ["Household", "Courtier"]},
            {"char_id": "ch_w1_pfp", "name": "probe Cyneburg", "dob": dob, "gender": "Female", "roles": ["Household", "Maid"]},
            {"char_id": "ch_p3_pfp", "name": "probe Stigand", "dob": dob, "gender": "Male", "roles": ["Household", "Cook"]},
            {"char_id": "ch_t3_pfp", "name": "probe Morcar", "dob": dob, "gender": "Male", "roles": ["Household", "Courtier"]},
            {"char_id": "ch_p4_pfp", "name": "probe Tostig", "dob": dob, "gender": "Male", "roles": ["Household", "Steward"]},
            {"char_id": "ch_m1_pfp", "name": "probe Sweyn", "dob": dob, "gender": "Male", "roles": ["Household", "Steward"]},
            {"char_id": "ch_m2_pfp", "name": "probe Gyrth", "dob": dob, "gender": "Male", "roles": ["Household", "Butler"]},
            {"char_id": "ch_m3_pfp", "name": "probe Leofwine", "dob": dob, "gender": "Male", "roles": ["Household", "Marshal"]},
            {"char_id": "ch_dl_pfp", "name": "probe Waltheof", "dob": dob, "gender": "Male", "roles": ["Household", "Steward"]},
            {"char_id": "ch_dr_pfp", "name": "probe Eadric", "dob": dob, "gender": "Male", "roles": ["Household", "Servant"]},
            {"char_id": "ch_dt_pfp", "name": "probe Edwin", "dob": dob, "gender": "Male", "roles": ["Household", "Courtier"]},
        ]
        pg.insert_placeholder_chars(conn, specs)
        for sp in specs:
            cid = sp["char_id"]
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r",
                {"c": cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": cid, "l": struct_id},
            )

        def _actor(cid: str) -> dict:
            nm = next(s["name"] for s in specs if s["char_id"] == cid)
            return {"cid": cid, "name": nm}

        # =====================================================================
        # 1. Thread creation routing (PlotNode vs EventNode)
        # =====================================================================
        pid_poison = de.create_willed_thread(
            conn, fort_id, "poison_plot", _actor("ch_p1_pfp"), _actor("ch_t1_pfp"), d0
        )
        p_row = plots.get_plot(conn, pid_poison or "")
        ev_poison = _qrows(
            conn,
            "MATCH (e:EventNode {id: $id}) WHERE e.type = 'drama_thread' RETURN e.id",
            {"id": pid_poison or ""},
        )
        mems_poison = plots.members_of(conn, pid_poison or "")
        deed_poison_begun = deeds.get(conn, f"deed_plot_begun_{pid_poison}")
        check(
            "1a create_willed_thread('poison_plot') writes PlotNode + IN_PLOT + plot_begun and zero drama_thread EventNode",
            bool(pid_poison)
            and p_row is not None
            and p_row["kind"] == "kill"
            and p_row["aim"] == "poison"
            and p_row["state"] == "brewing"
            and p_row["secrecy"] == 80
            and not ev_poison
            and len(mems_poison) == 1
            and mems_poison[0]["cid"] == "ch_p1_pfp"
            and mems_poison[0]["role"] == "leader"
            and mems_poison[0]["job"] == "poisoner"
            and deed_poison_begun is not None
            and deed_poison_begun["ref_id"] == pid_poison,
            f"pid={pid_poison} p={p_row} mems={mems_poison} deed={deed_poison_begun}",
        )

        pid_feud = de.create_willed_thread(
            conn, fort_id, "feud", _actor("ch_f1_pfp"), {"cid": player_id, "name": player_name}, d0
        )
        f_row = plots.get_plot(conn, pid_feud or "")
        ev_feud = _qrows(
            conn,
            "MATCH (e:EventNode {id: $id}) WHERE e.type = 'drama_thread' RETURN e.id",
            {"id": pid_feud or ""},
        )
        deed_feud_begun = deeds.get(conn, f"deed_plot_begun_{pid_feud}")
        check(
            "1b create_willed_thread('feud') writes PlotNode(secrecy=0) + IN_PLOT and NO plot_begun conspiracy deed",
            bool(pid_feud)
            and f_row is not None
            and f_row["kind"] == "undermine"
            and f_row["aim"] == "feud"
            and f_row["secrecy"] == 0
            and not ev_feud
            and deed_feud_begun is None,
            f"pid={pid_feud} f={f_row} deed={deed_feud_begun}",
        )

        # Create/verify/clean each non-plot template one at a time so
        # ACTIVE_THREAD_CAP == 3 (2 active plots + 1 non-plot thread) and
        # DARK_THREAD_CAP == 2 (1 dark plot + 1 dark thread) are respected.
        non_plot_results = {}
        non_plot_ok = True
        for expected_tkey, act_a, act_b in (
            ("courtship", _actor("ch_c1_pfp"), _actor("ch_c2_pfp")),
            ("affair", _actor("ch_a1_pfp"), _actor("ch_a2_pfp")),
            ("embezzlement", _actor("ch_e1_pfp"), _actor("ch_e2_pfp")),
        ):
            tid_np = de.create_willed_thread(conn, fort_id, expected_tkey, act_a, act_b, d0)
            non_plot_results[expected_tkey] = tid_np
            ev_np = _qrows(
                conn,
                "MATCH (e:EventNode {id: $id}) "
                "WHERE e.type = 'drama_thread' AND e.template_key = $k RETURN e.id",
                {"id": tid_np or "", "k": expected_tkey},
            )
            if not tid_np or not ev_np or plots.get_plot(conn, tid_np) is not None:
                non_plot_ok = False
            if tid_np:
                conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": tid_np})
        check(
            "1c courtship, affair, embezzlement remain on EventNode(type='drama_thread')",
            non_plot_ok,
            str(non_plot_results),
        )

        # =====================================================================
        # 2a. Stepping poison_plot -> evidence exposure + doom/gaol + sickbed
        # =====================================================================
        roster = de._load_roster(conn, fort_id)
        for off in (0, 2):
            day_k = d0 + datetime.timedelta(days=off)
            _set_clock(conn, day_k, 480)
            de._thread_daily(conn, fort_id, day_k, 3, roster, pools)
            de.advance_states(conn, fort_id, de.abs_of(day_k, 1439), roster=roster, pools=pools)

        beats_p1 = de._load_thread_beats(conn, pid_poison)
        p1_after_d2 = plots.get_plot(conn, pid_poison)
        check(
            "2a poison_plot stages EventNode beats (_b0, _b1) and step_plot updates last_step_min",
            len(beats_p1) >= 2
            and beats_p1[0]["id"] == f"{pid_poison}_b0"
            and beats_p1[1]["id"] == f"{pid_poison}_b1"
            and p1_after_d2["last_step_min"] == (d0 + datetime.timedelta(days=2)).toordinal() * 1440 + 360,
            f"beats={[b['id'] for b in beats_p1]} last_step={p1_after_d2['last_step_min']}",
        )

        # Pin evidence discovery on _b1 (plot_procure) to trigger _thread_exposure
        b1_ev = next(b for b in beats_p1 if b["id"] == f"{pid_poison}_b1")
        exp_min = b1_ev["abs_minute"] + b1_ev["duration_min"] + 30
        b1_ev["detail_obj"].setdefault("evidence", {})["found_by"] = "ch_w1_pfp"
        b1_ev["detail_obj"]["evidence"]["found_minute"] = exp_min
        de._save_detail(conn, b1_ev)
        if b1_ev["state"] == "scheduled":
            de._set_state(conn, b1_ev, "occurred", rumor_t0=exp_min)

        _set_clock(conn, de.date_of_abs(exp_min), exp_min % 1440)
        de.advance_states(conn, fort_id, exp_min + 60, roster=roster, pools=pools)

        p1_exp = plots.get_plot(conn, pid_poison)
        kase_p1 = je.case_of(conn, f"case_{pid_poison}")
        check(
            "2b evidence discovery exposes poison_plot (PlotNode.state == 'exposed') and mints CaseNode",
            p1_exp is not None
            and p1_exp["state"] == "exposed"
            and kase_p1 is not None,
            f"p1={p1_exp and p1_exp['state']} case={kase_p1}",
        )

        # If soke deferred doom to the lord's moot/shire, speak 'gaol' doom through justice_engine
        # (proves Finding 2: justice_engine._load_carrier -> drama_actions._load_event -> PlotNode)
        if p1_exp and not p1_exp["detail_obj"].get("gaol") and kase_p1:
            doom_by = "shire" if kase_p1.get("state") == "bound_over" else "lord"
            doom_res = je.apply_doom(conn, kase_p1, "gaol", by=doom_by, at_abs=exp_min + 60)
            p1_exp = plots.get_plot(conn, pid_poison)
            check(
                "2c justice_engine.apply_doom('gaol') loads PlotNode carrier and writes gaol pin",
                bool(doom_res.get("ok")) and bool(p1_exp["detail_obj"].get("gaol")),
                f"doom_res={doom_res} detail={p1_exp['detail_obj']}",
            )
        else:
            check(
                "2c summary exposure wrote gaol pin directly onto PlotNode",
                bool(p1_exp and p1_exp["detail_obj"].get("gaol")),
                str(p1_exp and p1_exp["detail_obj"]),
            )

        gaol_rec = (p1_exp or {}).get("detail_obj", {}).get("gaol") or {}
        check_min = exp_min + 120
        _set_clock(conn, de.date_of_abs(check_min), check_min % 1440)
        ov_p1 = de.live_overrides(conn, fort_id)
        # Add a bed-pinning illness condition to prove _held_by_sickbed stays False
        try:
            conditions.add(
                conn, "ch_p1_pfp", "poison", 4, check_min,
                source="probe", detail="probe fever", hp_cost=10, doom_day=0,
            )
        except Exception:
            pass
        held_sick = ie._held_by_sickbed(conn, fort_id, "ch_p1_pfp", check_min)
        check(
            "2d live_overrides pins gaoled PlotNode leader in cell and _held_by_sickbed returns False",
            bool(gaol_rec.get("room"))
            and ov_p1.get("ch_p1_pfp") == gaol_rec.get("room")
            and held_sick is False,
            f"gaol={gaol_rec} ov={ov_p1.get('ch_p1_pfp')} held_sick={held_sick}",
        )

        # =====================================================================
        # 2e. Unexposed poison_plot culmination -> gravely ill + poison deed
        # =====================================================================
        pid_culm = de.create_willed_thread(
            conn, fort_id, "poison_plot", _actor("ch_p2_pfp"), _actor("ch_t2_pfp"), d0
        )
        t2_hp_before = de._char_row(conn, "ch_t2_pfp")["health"]
        # Step days 0, 2, 4, 6; force beats to complete unexposed (no witness/evidence)
        for off in (0, 2, 4, 6):
            day_k = d0 + datetime.timedelta(days=off)
            _set_clock(conn, day_k, 480)
            de._thread_daily(conn, fort_id, day_k, 3, roster, pools)
            if off == 6:
                p_ripe = plots.get_plot(conn, pid_culm)
                check(
                    "2e step_plot transitions poison_plot to 'ripe' at day 6 while facade keeps it 'active'",
                    p_ripe is not None
                    and p_ripe["state"] == "ripe"
                    and de._load_thread_or_plot_ev(conn, pid_culm)["state"] == "active",
                    str(p_ripe),
                )
            for bev in de._load_thread_beats(conn, pid_culm):
                if bev["state"] == "scheduled":
                    de._set_state(conn, bev, "occurred", rumor_t0=0)

        last_b3 = next(
            b for b in de._load_thread_beats(conn, pid_culm)
            if b["id"] == f"{pid_culm}_b3"
        )
        culm_min = last_b3["abs_minute"] + last_b3["duration_min"] + 10
        _set_clock(conn, de.date_of_abs(culm_min), culm_min % 1440)
        de._advance_threads(conn, fort_id, culm_min, pools)

        p_culm_after = plots.get_plot(conn, pid_culm)
        t2_hp_after = de._char_row(conn, "ch_t2_pfp")["health"]
        poison_deed = deeds.get(conn, f"deed_poison_{pid_culm}")
        check(
            "2f unexposed poison_plot culminates -> PlotNode.state == 'succeeded', target stricken, deed_poison_{id} recorded",
            p_culm_after is not None
            and p_culm_after["state"] == "succeeded"
            and t2_hp_after < t2_hp_before
            and poison_deed is not None
            and poison_deed["kind"] == "poison",
            f"state={p_culm_after and p_culm_after['state']} hp={t2_hp_before}->{t2_hp_after} deed={poison_deed}",
        )

        # =====================================================================
        # 3. drama_actions._load_event + resolve_verb(..., 'gaol', ...)
        # =====================================================================
        _set_clock(conn, d0, 600)
        pid_verb = de.create_willed_thread(
            conn, fort_id, "poison_plot", _actor("ch_p3_pfp"), _actor("ch_t3_pfp"), d0
        )
        loaded_plot_ev = drama_actions._load_event(conn, pid_verb)
        de._thread_daily(conn, fort_id, d0, 3, roster, pools)
        b0_verb_id = f"{pid_verb}_b0"
        verb_beats = de._load_thread_beats(conn, pid_verb)
        if verb_beats:
            de._set_state(conn, verb_beats[0], "occurred", rumor_t0=0)
        now_v = de.abs_of(d0, 900)
        _set_clock(conn, d0, 900)
        de.mark_event_seen(conn, player_id, b0_verb_id, now_v, "eyewitness")
        verb_res = drama_actions.resolve_verb(
            conn,
            {"id": player_id, "name": player_name},
            {"id": "ch_p3_pfp", "name": "probe Stigand"},
            "gaol",
            b0_verb_id,
            fort_id,
        )
        p_verb_after = plots.get_plot(conn, pid_verb)
        b0_verb_after = drama_actions._load_event(conn, b0_verb_id)
        ov_verb = de.live_overrides(conn, fort_id)
        v_gaol = (
            (p_verb_after or {}).get("detail_obj", {}).get("gaol")
            or (b0_verb_after or {}).get("detail_obj", {}).get("gaol")
            or {}
        )
        check(
            "3 drama_actions._load_event resolves PlotNode and resolve_verb('gaol') pins prisoner in live_overrides",
            loaded_plot_ev is not None
            and loaded_plot_ev.get("_is_plot") is True
            and loaded_plot_ev.get("template_key") == "poison_plot"
            and bool(verb_res.get("ok"))
            and verb_res.get("applied") == "gaol"
            and p_verb_after is not None
            and bool(v_gaol.get("room"))
            and ov_verb.get("ch_p3_pfp") == v_gaol.get("room"),
            f"loaded={loaded_plot_ev} verb_res={verb_res} p={p_verb_after} gaol={v_gaol} ov={ov_verb.get('ch_p3_pfp')}",
        )
        if p_verb_after and p_verb_after["state"] in ("brewing", "ripe"):
            plots.set_state(conn, pid_verb, "exposed", now_min=now_v)

        # =====================================================================
        # 4. matters.docket (_adapt_feuds) + matters.settle_feud on PlotNode feud
        # =====================================================================
        _set_clock(conn, d0, 720)
        now_f = de.now_abs(conn)
        nk.ensure_knows_name(conn, player_id, "ch_f1_pfp", "probe", now_f)
        de._thread_daily(conn, fort_id, d0, 3, roster, pools)
        de._thread_daily(conn, fort_id, d0 + datetime.timedelta(days=2), 3, roster, pools)
        de._thread_daily(conn, fort_id, d0 + datetime.timedelta(days=4), 3, roster, pools)
        feud_beats = de._load_thread_beats(conn, pid_feud)
        fb0 = feud_beats[0]
        if fb0["state"] == "scheduled":
            de._set_state(conn, fb0, "occurred", rumor_t0=now_f)
        de.mark_event_seen(conn, player_id, fb0["id"], now_f, "eyewitness")
        _set_clock(conn, d0, 780)
        matters.bump_epoch()

        dk_before = {m["id"]: m for m in matters.docket(conn, player_id)}
        feud_card = dk_before.get(f"feud:{pid_feud}")
        check(
            "4a matters.docket surfaces active PlotNode feud targeting the lord once a beat is known",
            feud_card is not None
            and feud_card.get("kind") == "feud"
            and feud_card.get("ref", {}).get("thread_id") == pid_feud,
            str(feud_card),
        )

        had_scheduled_feud_beat = any(b["state"] == "scheduled" for b in feud_beats)
        op_before_peace = _edge_score(conn, "ch_f1_pfp", player_id, "OPINION_OF")
        peace_res = matters.settle_feud(conn, player_id, pid_feud)
        op_after_peace = _edge_score(conn, "ch_f1_pfp", player_id, "OPINION_OF")
        f_settled = plots.get_plot(conn, pid_feud)
        fb_after = de._load_thread_beats(conn, pid_feud)
        peace_again = matters.settle_feud(conn, player_id, pid_feud)
        dk_after = {m["id"]: m for m in matters.docket(conn, player_id)}
        check(
            "4b matters.settle_feud sets PlotNode.state == 'succeeded', stales scheduled beats, bumps OPINION_OF, and is one-shot",
            bool(peace_res.get("ok"))
            and f_settled is not None
            and f_settled["state"] == "succeeded"
            and f_settled["detail_obj"].get("flags", {}).get("outcome") == "lord_peace"
            and had_scheduled_feud_beat
            and all(b["state"] != "scheduled" for b in fb_after)
            and op_after_peace == op_before_peace + matters.FEUD_PEACE_REGARD
            and not peace_again.get("ok")
            and f"feud:{pid_feud}" not in dk_after,
            f"res={peace_res} plot={f_settled} beats={[b['state'] for b in fb_after]} again={peace_again}",
        )

        # =====================================================================
        # 5. Boot migration world_doctors._mig_threads_to_plots
        # =====================================================================
        leg_poison_id = f"th_leg_poison_{fort_id}"
        leg_null_id = f"th_leg_null_{fort_id}"
        leg_feud_id = f"th_leg_feud_{fort_id}"
        leg_start = d0.toordinal() * 1440 + 360

        # Active legacy poison_plot thread with two beats & duplicate witness pins
        conn.execute(
            """
            CREATE (e:EventNode {id: $id, description: 'arc:poison_plot',
                type: 'drama_thread', fort_id: $fort, room_id: '', room_name: '',
                subject_id: 'ch_m1_pfp', target_id: 'ch_m2_pfp', thread_id: '',
                template_key: 'poison_plot', state: 'active', juiciness: 8,
                is_public: false, abs_minute: $abs, duration_min: 0,
                created_date: $day, rumor_t0: 0, detail: $det})
            """,
            {
                "id": leg_poison_id,
                "fort": fort_id,
                "abs": leg_start,
                "day": d0,
                "det": json.dumps({
                    "cast": {"a": "ch_m1_pfp", "a_name": "probe Sweyn",
                             "b": "ch_m2_pfp", "b_name": "probe Gyrth"},
                    "flags": {},
                    "skimmed": 0,
                }),
            },
        )
        for bi, (src_w1, lmin_off) in enumerate((("ch_m3_pfp", 40), ("eyewitness", 90))):
            bid = f"{leg_poison_id}_b{bi}"
            conn.execute(
                """
                CREATE (e:EventNode {id: $id, description: 'beat',
                    type: 'drama_beat', fort_id: $fort, room_id: '', room_name: '',
                    subject_id: 'ch_m1_pfp', target_id: 'ch_m2_pfp', thread_id: $th,
                    template_key: 'plot_brood', state: 'occurred', juiciness: 6,
                    is_public: false, abs_minute: $abs, duration_min: 30,
                    created_date: $day, rumor_t0: $abs, detail: '{}'})
                """,
                {
                    "id": bid,
                    "fort": fort_id,
                    "th": leg_poison_id,
                    "abs": leg_start + bi * 60,
                    "day": d0,
                },
            )
            de.mark_event_seen(conn, "ch_w1_pfp", bid, leg_start + lmin_off, src_w1)
            de.mark_event_seen(conn, "ch_m3_pfp", bid, leg_start + lmin_off, "hearsay")

        # Legacy poison_plot with abs_minute=0 and NULL created_date (Finding 4.1)
        conn.execute(
            """
            CREATE (e:EventNode {id: $id, description: 'arc:poison_plot',
                type: 'drama_thread', fort_id: $fort, room_id: '', room_name: '',
                subject_id: 'ch_p4_pfp', target_id: 'ch_m2_pfp', thread_id: '',
                template_key: 'poison_plot', state: 'exposed', juiciness: 8,
                is_public: false, abs_minute: 0, duration_min: 0,
                rumor_t0: 0, detail: '{}'})
            """,
            {"id": leg_null_id, "fort": fort_id},
        )

        # Legacy open feud thread + beat witness (Finding 3: must NOT mint plot_begun)
        conn.execute(
            """
            CREATE (e:EventNode {id: $id, description: 'arc:feud',
                type: 'drama_thread', fort_id: $fort, room_id: '', room_name: '',
                subject_id: 'ch_m3_pfp', target_id: 'ch_m2_pfp', thread_id: '',
                template_key: 'feud', state: 'culminated', juiciness: 6,
                is_public: true, abs_minute: $abs, duration_min: 0,
                created_date: $day, rumor_t0: 0, detail: '{}'})
            """,
            {"id": leg_feud_id, "fort": fort_id, "abs": leg_start, "day": d0},
        )
        conn.execute(
            """
            CREATE (e:EventNode {id: $id, description: 'feud beat',
                type: 'drama_beat', fort_id: $fort, room_id: '', room_name: '',
                subject_id: 'ch_m3_pfp', target_id: 'ch_m2_pfp', thread_id: $th,
                template_key: 'insult_beat', state: 'occurred', juiciness: 5,
                is_public: true, abs_minute: $abs, duration_min: 30,
                created_date: $day, rumor_t0: $abs, detail: '{}'})
            """,
            {"id": f"{leg_feud_id}_b0", "fort": fort_id, "th": leg_feud_id, "abs": leg_start, "day": d0},
        )
        de.mark_event_seen(conn, "ch_w1_pfp", f"{leg_feud_id}_b0", leg_start + 15, "eyewitness")

        # Seed explicit regard edges so we can verify zero mutation during migration
        _set_edge_score(conn, "ch_w1_pfp", "ch_m1_pfp", "OPINION_OF", 25)
        _set_edge_score(conn, "ch_w1_pfp", "ch_m1_pfp", "TRUST_OF", 20)
        _set_edge_score(conn, "ch_m3_pfp", "ch_m1_pfp", "OPINION_OF", -10)
        _set_edge_score(conn, "ch_m3_pfp", "ch_m1_pfp", "TRUST_OF", 5)
        mig_cast = ["ch_m1_pfp", "ch_m2_pfp", "ch_m3_pfp", "ch_p4_pfp", "ch_w1_pfp"]
        regard_pre = _regard_snapshot(conn, mig_cast)

        wd._mig_threads_to_plots(conn)
        regard_post = _regard_snapshot(conn, mig_cast)

        rem_threads = _qrows(
            conn,
            "MATCH (e:EventNode) WHERE e.id IN $ids RETURN e.id",
            {"ids": [leg_poison_id, leg_null_id, leg_feud_id]},
        )
        rem_beats = _qrows(
            conn,
            "MATCH (e:EventNode) WHERE e.thread_id = $tid AND e.type = 'drama_beat' "
            "RETURN e.id ORDER BY e.id",
            {"tid": leg_poison_id},
        )
        mp_active = plots.get_plot(conn, leg_poison_id)
        mp_null = plots.get_plot(conn, leg_null_id)
        mp_feud = plots.get_plot(conn, leg_feud_id)
        check(
            "5a _mig_threads_to_plots migrates rows (including NULL created_date), deletes thread EventNodes, preserves drama_beats",
            not rem_threads
            and len(rem_beats) == 2
            and mp_active is not None and mp_active["state"] == "brewing"
            and mp_null is not None and mp_null["state"] == "exposed" and mp_null["started_min"] == 0
            and mp_feud is not None and mp_feud["state"] == "succeeded" and mp_feud["secrecy"] == 0
            and len(plots.members_of(conn, leg_poison_id)) == 1,
            f"rem={rem_threads} beats={rem_beats} active={mp_active} null={mp_null} feud={mp_feud}",
        )

        mig_begun = deeds.get(conn, f"deed_plot_begun_{leg_poison_id}")
        mig_feud_deed = deeds.get(conn, f"deed_plot_begun_{leg_feud_id}")
        w1_kds = _qrows(
            conn,
            "MATCH (c:Character {id: 'ch_w1_pfp'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN r.via, r.minute",
            {"d": f"deed_plot_begun_{leg_poison_id}"},
        )
        m3_kds = _qrows(
            conn,
            "MATCH (c:Character {id: 'ch_m3_pfp'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN r.via, r.minute",
            {"d": f"deed_plot_begun_{leg_poison_id}"},
        )
        check(
            "5b migration records plot_begun + deduplicated KNOWS_DEED for poison_plot and NO plot_begun for feud",
            mig_begun is not None
            and mig_feud_deed is None
            and len(w1_kds) == 1 and w1_kds[0][0] == "saw"
            and len(m3_kds) == 1 and m3_kds[0][0] == "told",
            f"begun={mig_begun} feud_deed={mig_feud_deed} w1={w1_kds} m3={m3_kds}",
        )

        check(
            "5c migration replays ZERO reactions (OPINION_OF, TRUST_OF, ESTEEM_OF unchanged)",
            regard_post == regard_pre,
            f"pre={regard_pre} post={regard_post}",
        )

        # Idempotent second run + continued stepping of migrated active plot
        wd._mig_threads_to_plots(conn)
        day_d4 = d0 + datetime.timedelta(days=4)
        _set_clock(conn, day_d4, 480)
        de._thread_daily(conn, fort_id, day_d4, 3, roster, pools)
        beats_after_mig = [b["id"] for b in de._load_thread_beats(conn, leg_poison_id)]
        check(
            "5d _mig_threads_to_plots is idempotent on re-run and migrated active plot continues staging beats",
            plots.get_plot(conn, leg_poison_id) is not None
            and _regard_snapshot(conn, mig_cast) == regard_pre
            and f"{leg_poison_id}_b2" in beats_after_mig,
            f"beats={beats_after_mig}",
        )
        plots.set_state(conn, leg_poison_id, "abandoned", now_min=de.now_abs(conn))

        # 5e. Dead or missing leader/target on legacy 'active' threads migrate as
        # terminal 'abandoned' (never live 'brewing'), and _rt_plot_cast cleans orphans
        pg.insert_placeholder_chars(
            conn,
            [
                {
                    "char_id": "ch_md_pfp",
                    "name": "probe DeadLeader",
                    "dob": dob,
                    "gender": "Male",
                    "roles": ["Household", "Courtier"],
                },
                {
                    "char_id": "ch_td_pfp",
                    "name": "probe DeadTarget",
                    "dob": dob,
                    "gender": "Male",
                    "roles": ["Household", "Courtier"],
                },
            ],
        )
        conn.execute(
            "MATCH (c:Character) WHERE c.id IN ['ch_md_pfp', 'ch_td_pfp'] "
            "SET c.is_dead = true"
        )
        leg_dead_ldr_id = f"th_leg_dldr_{fort_id}"
        leg_miss_ldr_id = f"th_leg_mldr_{fort_id}"
        leg_dead_trg_id = f"th_leg_dtrg_{fort_id}"
        leg_miss_trg_id = f"th_leg_mtrg_{fort_id}"
        for bad_id, bad_tkey, bad_subj, bad_targ, is_pub in (
            (leg_dead_ldr_id, "poison_plot", "ch_md_pfp", "ch_m2_pfp", False),
            (leg_miss_ldr_id, "feud", "ch_no_such_leader_pfp", "ch_m2_pfp", True),
            (leg_dead_trg_id, "poison_plot", "ch_m1_pfp", "ch_td_pfp", False),
            (leg_miss_trg_id, "feud", "ch_m3_pfp", "", True),
        ):
            conn.execute(
                """
                CREATE (e:EventNode {id: $id, description: 'arc:dead_or_missing',
                    type: 'drama_thread', fort_id: $fort, room_id: '', room_name: '',
                    subject_id: $subj, target_id: $targ, thread_id: '',
                    template_key: $tkey, state: 'active', juiciness: 6,
                    is_public: $pub, abs_minute: $abs, duration_min: 0,
                    created_date: $day, rumor_t0: 0, detail: '{}'})
                """,
                {
                    "id": bad_id,
                    "fort": fort_id,
                    "subj": bad_subj,
                    "targ": bad_targ,
                    "tkey": bad_tkey,
                    "pub": bool(is_pub),
                    "abs": leg_start,
                    "day": d0,
                },
            )
        conn.execute(
            """
            CREATE (e:EventNode {id: $id, description: 'scheduled dead beat',
                type: 'drama_beat', fort_id: $fort, room_id: '', room_name: '',
                subject_id: 'ch_md_pfp', target_id: 'ch_m2_pfp', thread_id: $th,
                template_key: 'plot_brood', state: 'scheduled', juiciness: 6,
                is_public: false, abs_minute: $abs, duration_min: 30,
                created_date: $day, rumor_t0: 0, detail: '{}'})
            """,
            {
                "id": f"{leg_dead_ldr_id}_b0",
                "fort": fort_id,
                "th": leg_dead_ldr_id,
                "abs": leg_start + 120,
                "day": d0,
            },
        )
        wd._mig_threads_to_plots(conn)
        bad_migrated = [
            plots.get_plot(conn, bid)
            for bid in (leg_dead_ldr_id, leg_miss_ldr_id, leg_dead_trg_id, leg_miss_trg_id)
        ]
        dead_ldr_beats = de._load_thread_beats(conn, leg_dead_ldr_id)
        orphan_pid = plots.create_plot(
            conn,
            kind="undermine",
            aim="feud",
            leader_id="ch_m1_pfp",
            target_id="ch_td_pfp",
            court_id=fort_id,
            started_min=leg_start,
            record_deed=False,
        )
        wd._rt_plot_cast(conn)
        orphan_after = plots.get_plot(conn, orphan_pid or "")
        check(
            "5e dead/missing leader or target on legacy 'active' threads migrates as terminal 'abandoned' (plus _rt_plot_cast net)",
            all(
                p is not None
                and p["state"] == "abandoned"
                and p["state"] in plots.TERMINAL_STATES
                for p in bad_migrated
            )
            and plots.members_of(conn, leg_miss_ldr_id) == []
            and len(dead_ldr_beats) == 1
            and dead_ldr_beats[0]["state"] == "stale"
            and "plot-cast" in wd.names(wd.RUNTIME)
            and orphan_after is not None
            and orphan_after["state"] == "abandoned"
            and _regard_snapshot(conn, mig_cast) == regard_pre,
            f"bad={bad_migrated} beats={dead_ldr_beats} orphan={orphan_after}",
        )

        # =====================================================================
        # 6. death_engine.kill integration (post-commit, transaction-safe)
        # =====================================================================
        _set_clock(conn, d0, 600)
        pid_death = de.create_willed_thread(
            conn, fort_id, "poison_plot",
            _actor("ch_dl_pfp"), _actor("ch_dt_pfp"), d0,
        )
        plots.add_member(
            conn, pid_death, "ch_dr_pfp", "recruit",
            job="cupbearer", since_min=de.now_abs(conn),
        )
        de._thread_daily(conn, fort_id, d0, 3, roster, pools)
        d_beats_pre = de._load_thread_beats(conn, pid_death)

        kill_rec = death_engine.kill(conn, "ch_dr_pfp", "illness", at_minute=de.now_abs(conn))
        mems_after_rec_death = [m["cid"] for m in plots.members_of(conn, pid_death)]
        p_after_rec_death = plots.get_plot(conn, pid_death)
        check(
            "6a death_engine.kill on recruit removes IN_PLOT edge while plot stays active",
            bool(kill_rec and kill_rec.get("dead") == "ch_dr_pfp")
            and "ch_dr_pfp" not in mems_after_rec_death
            and "ch_dl_pfp" in mems_after_rec_death
            and p_after_rec_death is not None
            and p_after_rec_death["state"] == "brewing",
            f"kill={kill_rec} mems={mems_after_rec_death} p={p_after_rec_death}",
        )

        kill_trg = death_engine.kill(conn, "ch_dt_pfp", "illness", at_minute=de.now_abs(conn) + 10)
        p_after_trg_death = plots.get_plot(conn, pid_death)
        d_beats_post = de._load_thread_beats(conn, pid_death)
        check(
            "6b death_engine.kill on target abandons PlotNode and marks scheduled beats 'stale'",
            bool(kill_trg and kill_trg.get("dead") == "ch_dt_pfp")
            and p_after_trg_death is not None
            and p_after_trg_death["state"] == "abandoned"
            and bool(d_beats_pre)
            and all(b["state"] == "stale" for b in d_beats_post),
            f"kill={kill_trg} p={p_after_trg_death} beats={[b['state'] for b in d_beats_post]}",
        )

        # =====================================================================
        # 7. Dynamic NULL-column scan across all PlotNode rows (Kuzu Law 10)
        # =====================================================================
        all_pids = [
            r[0] for r in _qrows(conn, "MATCH (p:PlotNode) RETURN p.id ORDER BY p.id ASC")
        ]
        bad_nulls = nip._null_columns(conn, "PlotNode", all_pids)
        check(
            "7 zero NULL values on any PlotNode STRING column across all created/migrated rows",
            bool(all_pids) and not bad_nulls,
            str(bad_nulls),
        )
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plot_facade_probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
