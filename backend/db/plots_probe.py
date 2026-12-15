"""Offline probe for Epic C Phase C1 Part 1: PlotNode + IN_PLOT + one-store knowledge.

Checks:
  1. Schema & NULL-insert invariants: PlotNode and IN_PLOT exist after
     plots.ensure_schema(conn); static scan over db/plots.py finds explicit
     13-column CREATE (:PlotNode {...}) (no $props map); dynamic check proves
     zero NULL STRING columns on every created PlotNode row; no @pass_memo.memo
     decorator on plots.py readers (keyword-only args and mutable detail_obj
     isolation work cleanly).
  2. Plot CRUD & membership: mint_id, create_plot, idempotent plot_id,
     one-active-led-plot guard, simultaneous recruit/supporter membership in
     another leader's plot, open feud (secrecy=0, no secret plot_begun deed),
     add_member (recruit -> conspired; supporter -> pledged without casting
     leader as victim or 'against'), remove_member (refuses leader),
     get_plot, plots_by_ids, members_of, members_bulk, plots_of,
     plots_at_court, plots_targeting.
  3. One-store knowledge: outsider has plots_known_by == [] until deeds.learn;
     rival of target (IS_RIVAL + OPINION_OF <= -40) takes stance 'approving' ->
     'for' and appears in would_be_supporters(conn, pid) with NO IN_PLOT edge
     (no auto-join); friend of target takes stance 'against'; multiple deeds of
     the same plot collapse by plot_id with latest heard_min; disbelieved
     hearsay and rumour deeds do not count as knowing the plot.
  4. Lifecycle & reporting: record_informed (NPC target warned -> 'approving'
     even when a plotter is kin; plotters learning informed -> 'aggrieved';
     player recipient does not get teleported KNOWS_DEED before delivery),
     step_plot ('brewing' -> 'ripe' at ripe_min), and on_character_death
     (killing recruit removes IN_PLOT edge while plot lives; killing target
     abandons plot; safe inside an open Kuzu transaction with zero DDL).
"""
from __future__ import annotations

import datetime
import os
import re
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


def _edge_score(conn, a: str, b: str, rel: str) -> int:
    res = conn.execute(
        f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) "
        f"RETURN r.score ORDER BY r.score DESC LIMIT 1",
        {"a": a, "b": b},
    )
    return int(res.get_next()[0] or 0) if res.has_next() else 0


def _set_edge_score(conn, a: str, b: str, rel: str, score: int) -> None:
    conn.execute(
        f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) DELETE r",
        {"a": a, "b": b},
    )
    conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
        f"CREATE (a)-[:{rel} {{score: $s}}]->(b)",
        {"a": a, "b": b, "s": int(score)},
    )


def run_probe() -> None:
    from db import deeds
    from db import null_insert_probe as nip
    from db import placeholder_generator as pg
    from db import plots
    from db import probe_harness as ph
    from db import skills

    # --- 1a. Static AST / CREATE map checks over plots.py -------------------
    plots_path = os.path.join(_HERE, "plots.py")
    plots_src = nip._read(plots_path)
    check(
        "plots.py holds no module-global _conn and no @pass_memo.memo decorator",
        "@pass_memo.memo" not in plots_src
        and not re.search(r"^_conn\s*=", plots_src, re.MULTILINE),
    )
    creates = [
        (ln, tbl, keys)
        for ln, tbl, keys in nip.find_creates(plots_src)
        if tbl == "PlotNode"
    ]
    expected_plot_cols = {
        "id", "kind", "aim", "target_id", "leader_id", "court_id", "state",
        "started_min", "ripe_min", "last_step_min", "strength", "secrecy",
        "detail",
    }
    check(
        "plots.py CREATE (:PlotNode {...}) explicitly writes all 13 columns",
        len(creates) == 1
        and creates[0][2] is not None
        and expected_plot_cols <= set(creates[0][2]),
        str(creates),
    )
    found_v, unreadable_v, _sites, _risky = nip.static_violations(_BACKEND)
    plots_violations = [v for v in found_v if v[0] == "db/plots.py"]
    plots_unreadable = [u for u in unreadable_v if u[0] == "db/plots.py"]
    check(
        "null_insert_probe static scan finds zero violations in db/plots.py",
        not plots_violations and not plots_unreadable,
        f"violations={plots_violations}, unreadable={plots_unreadable}",
    )

    # --- 1b. Open copied world & verify schema ------------------------------
    work = tempfile.mkdtemp(
        prefix="plots_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plots_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        ph.assert_single_identity()

        tables = {
            str(r[0])
            for r in ph.rows(conn, "CALL show_tables() RETURN name, type")
        }
        check(
            "PlotNode and IN_PLOT exist after plots.ensure_schema",
            "PlotNode" in tables and "IN_PLOT" in tables,
            str(sorted(tables)),
        )

        # Resolve player & fort on ANY world
        p_rows = ph.rows(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id ASC LIMIT 1",
        )
        player_id = str(p_rows[0][0]) if p_rows else ""
        f_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
            "RETURN f.id ORDER BY f.id ASC LIMIT 1",
        )
        fort_id = str(f_rows[0][0]) if f_rows else "fort_pltprobe"
        r_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id ASC LIMIT 1",
            {"f": fort_id},
        )
        room_id = str(r_rows[0][0]) if r_rows else ""

        # Mint isolated fixture cast on the copied world
        dob = datetime.date(1036, 5, 10)
        cast_specs = [
            {"char_id": "ch_pltp_leader", "name": "probe Aldric", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_pltp_target", "name": "probe Baldwin", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_pltp_recruit", "name": "probe Cuthbert", "dob": dob, "gender": "Male", "roles": ["Servant"]},
            {"char_id": "ch_pltp_supp", "name": "probe Dunstan", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_pltp_rival", "name": "probe Eadric", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_pltp_friend", "name": "probe Leofric", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_pltp_inform", "name": "probe Godric", "dob": dob, "gender": "Male", "roles": ["Servant"]},
            {"char_id": "ch_pltp_lead2", "name": "probe Hereward", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_pltp_kinldr", "name": "probe Wulfric", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
        ]
        pg.insert_placeholder_chars(conn, cast_specs)

        leader = "ch_pltp_leader"
        target = "ch_pltp_target"
        recruit = "ch_pltp_recruit"
        supp = "ch_pltp_supp"
        rival = "ch_pltp_rival"
        friend = "ch_pltp_friend"
        informer = "ch_pltp_inform"
        leader2 = "ch_pltp_lead2"
        kin_leader = "ch_pltp_kinldr"

        # Wire rival (IS_RIVAL + OPINION_OF -60) and friend (IS_FRIEND + OPINION_OF +60)
        # BEFORE create_plot so deeds.benefit_for attaches victim_rivals on plot_begun.
        conn.execute(
            "MATCH (r:Character {id: $r}), (t:Character {id: $t}) "
            "CREATE (r)-[:IS_RIVAL]->(t)",
            {"r": rival, "t": target},
        )
        _set_edge_score(conn, rival, target, "OPINION_OF", -60)

        conn.execute(
            "MATCH (f:Character {id: $f}), (t:Character {id: $t}) "
            "CREATE (f)-[:IS_FRIEND]->(t)",
            {"f": friend, "t": target},
        )
        _set_edge_score(conn, friend, target, "OPINION_OF", 60)

        # Make kin_leader a sibling of target (shared parent) to prove informed
        # makes warned target 'approving' EVEN when a plotter is close kin.
        pg.insert_placeholder_char(
            conn, "ch_pltp_parent", "probe Sire", datetime.date(1012, 1, 1), "Male"
        )
        for child_cid in (target, kin_leader):
            conn.execute(
                "MATCH (p:Character {id: 'ch_pltp_parent'}), (c:Character {id: $c}) "
                "CREATE (p)-[:IS_PARENT_OF]->(c)",
                {"c": child_cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (p:Character {id: 'ch_pltp_parent'}) "
                "CREATE (c)-[:IS_CHILD_OF]->(p)",
                {"c": child_cid},
            )

        # --- 2. CRUD, one-led-plot guard, open feud, add/remove_member ------
        t0 = 10_000
        m1 = plots.mint_id("kill", "poison", leader, target, t0)
        m2 = plots.mint_id("kill", "poison", leader, target, t0)
        check(
            "mint_id is deterministic plt_<8hex>",
            m1 == m2 and bool(re.fullmatch(r"plt_[0-9a-f]{8}", m1)),
            m1,
        )

        pid = plots.create_plot(
            conn,
            kind="kill",
            aim="poison",
            leader_id=leader,
            target_id=target,
            court_id=fort_id,
            started_min=t0,
            place_id=room_id,
            detail={"note": "bitter draught"},
            leader_job="poisoner",
        )
        check("create_plot returns deterministic plot_id", pid == m1, str(pid))

        # Idempotent re-call with explicit plot_id
        pid_idem = plots.create_plot(
            conn,
            kind="kill",
            aim="poison",
            leader_id=leader,
            target_id=target,
            court_id=fort_id,
            started_min=t0,
            plot_id=pid,
        )
        check("create_plot with existing plot_id is idempotent", pid_idem == pid)

        # One-active-led-plot guard
        blocked = plots.create_plot(
            conn,
            kind="undermine",
            aim="slander",
            leader_id=leader,
            target_id=friend,
            court_id=fort_id,
            started_min=t0 + 15,
        )
        check(
            "one-led-plot rule blocks second active plot by same leader",
            blocked is None,
            str(blocked),
        )

        # Open feud ruling: secrecy defaults to 0 and must NOT mint plot_begun
        feud_pid = plots.create_plot(
            conn,
            kind="undermine",
            aim="feud",
            leader_id=leader2,
            target_id=target,
            court_id=fort_id,
            started_min=t0 + 5,
        )
        feud_row = plots.get_plot(conn, feud_pid or "")
        check(
            "open feud defaults secrecy=0 and mints NO secret plot_begun deed",
            bool(feud_pid)
            and feud_row is not None
            and feud_row["secrecy"] == 0
            and deeds.get(conn, f"deed_plot_begun_{feud_pid}") is None,
            str(feud_row),
        )

        # Leader of pid CAN join leader2's plot as recruit/supporter
        joined_other = plots.add_member(
            conn, feud_pid, leader, "supporter", since_min=t0 + 10, record_deed=False
        )
        leader_plots = plots.plots_of(conn, leader)
        check(
            "a plot leader can simultaneously be supporter/recruit in another plot",
            joined_other and {p["id"]: p["my_role"] for p in leader_plots} == {
                pid: "leader",
                feud_pid: "supporter",
            },
            str(leader_plots),
        )

        p_obj = plots.get_plot(conn, pid)
        exp_intrigue = int(skills.skill_of(conn, leader, "intrigue") or 0)
        check(
            "get_plot parses detail_obj, default ripe_min (+4d), secrecy=80, strength=intrigue",
            p_obj is not None
            and p_obj["ripe_min"] == t0 + 4 * 1440
            and p_obj["secrecy"] == 80
            and p_obj["strength"] == exp_intrigue
            and p_obj["detail_obj"].get("note") == "bitter draught",
            str(p_obj),
        )
        # Ensure detail_obj mutation does not leak across calls
        p_obj["detail_obj"]["note"] = "mutated_in_place"
        check(
            "mutating returned detail_obj never corrupts subsequent get_plot reads",
            plots.get_plot(conn, pid)["detail_obj"].get("note") == "bitter draught",
        )

        begun_deed = deeds.get(conn, f"deed_plot_begun_{pid}")
        check(
            "secret create_plot mints deed_plot_begun_{pid} with ref_id=pid",
            begun_deed is not None
            and begun_deed["kind"] == "plot_begun"
            and begun_deed["ref_id"] == pid
            and begun_deed["victim_id"] == target,
            str(begun_deed),
        )

        # Add recruit -> conspired deed; re-add updates job without duplicate edge
        ok_rec = plots.add_member(
            conn, pid, recruit, "recruit", job="server", since_min=t0 + 20, place_id=room_id
        )
        ok_rec_upd = plots.add_member(
            conn, pid, recruit, "recruit", job="cupbearer", since_min=t0 + 25, place_id=room_id
        )
        consp_deed = deeds.get(conn, f"deed_conspired_{pid}_{recruit}")
        rec_edges = ph.rows(
            conn,
            "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
            "RETURN r.role, r.job",
            {"c": recruit, "p": pid},
        )
        check(
            "add_member(recruit) mints conspired deed and updates in place with no duplicate IN_PLOT",
            ok_rec
            and ok_rec_upd
            and consp_deed is not None
            and consp_deed["ref_id"] == pid
            and len(rec_edges) == 1
            and rec_edges[0] == ["recruit", "cupbearer"],
            f"deed={consp_deed}, edges={rec_edges}",
        )

        # Add supporter -> pledged deed; verify leader is NOT victim and NOT 'against'
        _set_edge_score(conn, leader, supp, "OPINION_OF", 10)
        _set_edge_score(conn, leader, supp, "TRUST_OF", 10)
        ok_sup = plots.add_member(
            conn, pid, supp, "supporter", since_min=t0 + 30, place_id=room_id
        )
        pledged_id = f"deed_pledged_{pid}_{supp}"
        pledged_deed = deeds.get(conn, pledged_id)
        pledged_inv = dict(deeds.involved(conn, pledged_id)) if pledged_deed else {}
        ldr_kd = ph.rows(
            conn,
            "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN coalesce(kd.via, ''), coalesce(kd.stance, '')",
            {"c": leader, "d": pledged_id},
        )
        ldr_op_after = _edge_score(conn, leader, supp, "OPINION_OF")
        ldr_tr_after = _edge_score(conn, leader, supp, "TRUST_OF")
        check(
            "add_member(supporter) mints pledged; leader uses known DOER role (never victim/'against', no opinion drop)",
            ok_sup
            and pledged_deed is not None
            and pledged_inv.get(supp) == "actor"
            and pledged_inv.get(leader) == "partner"
            and bool(ldr_kd)
            and ldr_kd[0][1] != "against"
            and ldr_op_after >= 10
            and ldr_tr_after >= 10,
            f"inv={pledged_inv}, kd={ldr_kd}, op={ldr_op_after}, tr={ldr_tr_after}",
        )
        # Recruit (existing member before supporter joined? No, recruit joined at t0+20)
        # Let's check members_of ordering & members_bulk & plots_by_ids
        mems = plots.members_of(conn, pid)
        check(
            "members_of orders leader -> recruit -> supporter",
            [m["cid"] for m in mems] == [leader, recruit, supp]
            and [m["role"] for m in mems] == ["leader", "recruit", "supporter"],
            str(mems),
        )
        mbulk = plots.members_bulk(conn, [pid, feud_pid])
        pbulk = plots.plots_by_ids(conn, [pid, feud_pid])
        check(
            "members_bulk and plots_by_ids return batched results",
            set(mbulk.keys()) == {pid, feud_pid}
            and len(mbulk[pid]) == 3
            and set(pbulk.keys()) == {pid, feud_pid},
        )

        # remove_member refuses leader, removes supporter, then we re-add supporter
        check(
            "remove_member refuses removing leader",
            plots.remove_member(conn, pid, leader) is False,
        )
        check(
            "remove_member deletes supporter IN_PLOT edge",
            plots.remove_member(conn, pid, supp) is True
            and len(plots.members_of(conn, pid)) == 2,
        )
        plots.add_member(conn, pid, supp, "supporter", since_min=t0 + 35, record_deed=False)

        # Keyword-only calls on plots_at_court and plots_targeting
        at_court = plots.plots_at_court(conn, fort_id, include_ended=False)
        targeting = plots.plots_targeting(
            conn, target, kind="kill", aim="poison", active_only=True
        )
        check(
            "plots_at_court and plots_targeting filter and order cleanly",
            pid in {p["id"] for p in at_court}
            and [p["id"] for p in targeting] == [pid],
            f"court={[p['id'] for p in at_court]}, targeting={[p['id'] for p in targeting]}",
        )

        # --- 3. One-store knowledge (plots_known_by & would_be_supporters) --
        check(
            "outsider has plots_known_by == [] before learning any plot deed",
            plots.plots_known_by(conn, rival, active_only=True, include_led=False) == []
            and plots.plots_known_by(conn, friend, active_only=True, include_led=False) == [],
        )
        check(
            "leader's own plot excluded when include_led=False and included when include_led=True",
            pid not in {p["id"] for p in plots.plots_known_by(conn, leader, include_led=False)}
            and pid in {p["id"] for p in plots.plots_known_by(conn, leader, include_led=True)},
        )

        # Teach rival and friend the plot_begun deed
        deeds.learn(conn, rival, f"deed_plot_begun_{pid}", "told", t0 + 40, queue=False)
        deeds.learn(conn, friend, f"deed_plot_begun_{pid}", "told", t0 + 45, queue=False)

        rival_known = plots.plots_known_by(conn, rival)
        friend_known = plots.plots_known_by(conn, friend)
        wbs = plots.would_be_supporters(conn, pid)
        rival_in_plot = ph.rows(
            conn,
            "MATCH (c:Character {id: $c})-[:IN_PLOT]->(p:PlotNode {id: $p}) RETURN c.id",
            {"c": rival, "p": pid},
        )
        check(
            "target's rival takes stance 'for' (approving) and is a would_be_supporter WITHOUT auto-joining IN_PLOT",
            len(rival_known) == 1
            and rival_known[0]["id"] == pid
            and rival_known[0]["raw_stance"] == "approving"
            and rival_known[0]["stance"] == "for"
            and rival_known[0]["would_be_supporter"] is True
            and rival in wbs
            and not rival_in_plot,
            f"rival_known={rival_known}, wbs={wbs}, in_plot={rival_in_plot}",
        )
        check(
            "target's friend takes stance 'against' and is NOT in would_be_supporters",
            len(friend_known) == 1
            and friend_known[0]["id"] == pid
            and friend_known[0]["stance"] == "against"
            and friend_known[0]["would_be_supporter"] is False
            and friend not in wbs,
            f"friend_known={friend_known}, wbs={wbs}",
        )

        # Collapse multiple deeds of the same plot & pick latest heard_min
        deeds.learn(
            conn, rival, f"deed_conspired_{pid}_{recruit}", "told", t0 + 90, queue=False
        )
        rival_collapsed = plots.plots_known_by(conn, rival)
        check(
            "plots_known_by collapses multiple deeds of same plot with latest heard_min",
            len(rival_collapsed) == 1
            and rival_collapsed[0]["heard_min"] == t0 + 90
            and len(rival_collapsed[0]["deed_ids"]) == 2,
            str(rival_collapsed),
        )

        # Disbelieved hearsay & rumour deeds do NOT count as knowing the plot
        pg.insert_placeholder_char(
            conn, "ch_pltp_skeptic", "probe Oswin", dob, "Male"
        )
        deeds.learn(
            conn,
            "ch_pltp_skeptic",
            f"deed_plot_begun_{pid}",
            "told",
            t0 + 95,
            feel=False,
            queue=False,
            belief="disbelieved",
        )
        conn.execute(
            "CREATE (:Deed {id: 'deed_rumour_pltp', kind: 'plot_begun', "
            "place_id: '', fort_id: $f, county_id: '', minute: $m, "
            "since_year: 0, ongoing: false, crime_key: '', forum: '', "
            "victim_id: $t, severity: 2, facts: '', ref_id: $pid, "
            "punishment: '', absolved: false, absolved_by: '', origin: 'play', "
            "text: '', since_text: '', end_minute: 0, part_of: '', "
            "rumour: true, rumour_of: '', rumour_origin: '', rumour_by: ''})",
            {"f": fort_id, "m": t0 + 96, "t": target, "pid": pid},
        )
        deeds.learn(
            conn, "ch_pltp_skeptic", "deed_rumour_pltp", "told",
            t0 + 96, feel=False, queue=False,
        )
        check(
            "disbelieved hearsay and rumour=True deeds do not count as knowing the plot",
            plots.plots_known_by(conn, "ch_pltp_skeptic") == [],
        )

        # --- 4. record_informed, step_plot, on_character_death --------------
        # Kin-plotter conspiracy to test informed reaction even when plotter is kin of target
        kin_pid = plots.create_plot(
            conn,
            kind="kill",
            aim="blade",
            leader_id=kin_leader,
            target_id=target,
            court_id=fort_id,
            started_min=t0 + 100,
            place_id=room_id,
        )
        plots.add_member(
            conn, kin_pid, recruit, "recruit", job="blade", since_min=t0 + 105
        )
        _set_edge_score(conn, target, informer, "OPINION_OF", 0)
        _set_edge_score(conn, target, informer, "TRUST_OF", 0)
        _set_edge_score(conn, kin_leader, informer, "OPINION_OF", 0)
        _set_edge_score(conn, kin_leader, informer, "TRUST_OF", 0)
        _set_edge_score(conn, recruit, informer, "OPINION_OF", 0)
        _set_edge_score(conn, recruit, informer, "TRUST_OF", 0)

        inf_did = plots.record_informed(
            conn, kin_pid, informer, target, minute=t0 + 110, place_id=room_id
        )
        tgt_inf_kd = ph.rows(
            conn,
            "MATCH (c:Character {id: $c})-[kd:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN coalesce(kd.stance, '')",
            {"c": target, "d": inf_did or ""},
        )
        check(
            "record_informed teaches NPC target plot + informed; target is approving (+15/+8) even against kin plotter",
            bool(inf_did)
            and kin_pid in {p["id"] for p in plots.plots_known_by(conn, target)}
            and bool(tgt_inf_kd)
            and tgt_inf_kd[0][0] == "approving"
            and _edge_score(conn, target, informer, "OPINION_OF") == 15
            and _edge_score(conn, target, informer, "TRUST_OF") == 8,
            f"did={inf_did}, stance={tgt_inf_kd}, op={_edge_score(conn, target, informer, 'OPINION_OF')}, tr={_edge_score(conn, target, informer, 'TRUST_OF')}",
        )

        # Both leader and non-leader co-plotter learn informed -> aggrieved (-30/-25)
        deeds.learn(conn, kin_leader, inf_did, "told", t0 + 115, queue=False)
        deeds.learn(conn, recruit, inf_did, "told", t0 + 116, queue=False)
        check(
            "both plot leader and co-plotter take 'aggrieved' (-30/-25) on learning informed",
            _edge_score(conn, kin_leader, informer, "OPINION_OF") == -30
            and _edge_score(conn, kin_leader, informer, "TRUST_OF") == -25
            and _edge_score(conn, recruit, informer, "OPINION_OF") == -30
            and _edge_score(conn, recruit, informer, "TRUST_OF") == -25,
        )

        # Speed-of-Word check: player recipient does NOT get teleported KNOWS_DEED
        if player_id:
            lord_inf_did = plots.record_informed(
                conn, pid, informer, player_id, minute=t0 + 120, place_id=room_id
            )
            lord_kd = ph.rows(
                conn,
                "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) "
                "WHERE d.id IN $ids RETURN d.id",
                {"p": player_id, "ids": [f"deed_plot_begun_{pid}", lord_inf_did or ""]},
            )
            check(
                "record_informed with player recipient mints informed WITHOUT teleporting KNOWS_DEED to player",
                bool(lord_inf_did) and not lord_kd,
                f"did={lord_inf_did}, lord_kd={lord_kd}",
            )

        # Self-informing guard: plot leader cannot mint an informed deed on their own plot
        self_inf_did = plots.record_informed(
            conn, kin_pid, kin_leader, target, minute=t0 + 122, place_id=room_id
        )
        check(
            "record_informed refuses informer_cid == plot['leader_id'] (no self-informing deed)",
            self_inf_did is None
            and deeds.get(conn, f"deed_informed_{kin_pid}_{kin_leader}") is None,
            str(self_inf_did),
        )

        # Reporting 'conspired' or 'pledged' fires deeds.react() and virtues.judge() ONCE
        from db import deed_witness
        from db import virtues as V

        pg.insert_placeholder_chars(
            conn,
            [
                {"char_id": "ch_pltp_ref_l", "name": "probe RefLead", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_ref_r", "name": "probe RefRec", "dob": dob, "gender": "Male", "roles": ["Servant"]},
                {"char_id": "ch_pltp_ref_t", "name": "probe RefTgt", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_c_l", "name": "probe ConLead", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_c_r", "name": "probe ConRec", "dob": dob, "gender": "Male", "roles": ["Servant"]},
                {"char_id": "ch_pltp_c_t", "name": "probe ConTgt", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_c_w", "name": "probe ConWit", "dob": dob, "gender": "Male", "roles": ["Servant"]},
                {"char_id": "ch_pltp_p_l", "name": "probe PlgLead", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_p_s", "name": "probe PlgSup", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_p_t", "name": "probe PlgTgt", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
                {"char_id": "ch_pltp_p_w", "name": "probe PlgWit", "dob": dob, "gender": "Male", "roles": ["Servant"]},
            ],
        )
        for v_cid in ("ch_pltp_ref_t", "ch_pltp_c_t", "ch_pltp_p_t"):
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.values = $v",
                {"c": v_cid, "v": ["Honest", "Loyal"]},
            )
        ref_d = deeds.record(
            conn,
            "conspired",
            "ch_pltp_ref_l",
            partner_ids=["ch_pltp_ref_r"],
            victim_id="ch_pltp_ref_t",
            place_id=room_id,
            fort_id=fort_id,
            minute=t0 + 125,
            ref_id="plt_pltp_ref_only",
            deed_id="deed_pltp_ref_consp",
        )
        deeds.learn(conn, "ch_pltp_ref_t", ref_d, "told", t0 + 126, queue=False)
        single_es = V.esteem_row(conn, "ch_pltp_ref_t", "ch_pltp_ref_l")["score"]

        c_rep_pid = plots.create_plot(
            conn,
            kind="kill",
            aim="poison",
            leader_id="ch_pltp_c_l",
            target_id="ch_pltp_c_t",
            court_id=fort_id,
            started_min=t0 + 130,
            place_id=room_id,
        )
        plots.add_member(
            conn, c_rep_pid, "ch_pltp_c_r", "recruit", job="cupbearer",
            since_min=t0 + 131, place_id=room_id,
        )
        c_consp_id = f"deed_conspired_{c_rep_pid}_ch_pltp_c_r"
        deeds.learn(conn, "ch_pltp_c_w", c_consp_id, "saw", t0 + 131, feel=False, queue=False)
        deed_witness._tell(
            conn, "ch_pltp_c_w", deeds.get(conn, c_consp_id),
            ["ch_pltp_c_l", "ch_pltp_c_r"], t0 + 132, live=None,
        )
        check(
            "reporting 'conspired' fires deeds.react() and virtues.judge() once (-30/-25, single esteem move)",
            _edge_score(conn, "ch_pltp_c_t", "ch_pltp_c_l", "OPINION_OF") == -30
            and _edge_score(conn, "ch_pltp_c_t", "ch_pltp_c_l", "TRUST_OF") == -25
            and single_es < 0
            and V.esteem_row(conn, "ch_pltp_c_t", "ch_pltp_c_l")["score"] == single_es
            and deeds.via_of(conn, "ch_pltp_c_t", f"deed_plot_begun_{c_rep_pid}") == "told"
            and _edge_score(conn, "ch_pltp_c_t", "ch_pltp_c_w", "OPINION_OF") == 15,
            f"op={_edge_score(conn, 'ch_pltp_c_t', 'ch_pltp_c_l', 'OPINION_OF')} "
            f"tr={_edge_score(conn, 'ch_pltp_c_t', 'ch_pltp_c_l', 'TRUST_OF')} "
            f"es={V.esteem_row(conn, 'ch_pltp_c_t', 'ch_pltp_c_l')['score']} vs {single_es}",
        )

        p_rep_pid = plots.create_plot(
            conn,
            kind="kill",
            aim="poison",
            leader_id="ch_pltp_p_l",
            target_id="ch_pltp_p_t",
            court_id=fort_id,
            started_min=t0 + 140,
            place_id=room_id,
        )
        plots.add_member(
            conn, p_rep_pid, "ch_pltp_p_s", "supporter",
            since_min=t0 + 141, place_id=room_id,
        )
        p_plg_id = f"deed_pledged_{p_rep_pid}_ch_pltp_p_s"
        deeds.learn(conn, "ch_pltp_p_w", p_plg_id, "saw", t0 + 141, feel=False, queue=False)
        deed_witness._tell(
            conn, "ch_pltp_p_w", deeds.get(conn, p_plg_id),
            ["ch_pltp_p_s", "ch_pltp_p_l"], t0 + 142, live=None,
        )
        check(
            "reporting 'pledged' reacts once on pledged without double-firing react/esteem on plot_begun",
            _edge_score(conn, "ch_pltp_p_t", "ch_pltp_p_s", "OPINION_OF") == -30
            and _edge_score(conn, "ch_pltp_p_t", "ch_pltp_p_s", "TRUST_OF") == -25
            and _edge_score(conn, "ch_pltp_p_t", "ch_pltp_p_l", "OPINION_OF") == 0
            and V.esteem_row(conn, "ch_pltp_p_t", "ch_pltp_p_l")["score"] == 0
            and deeds.via_of(conn, "ch_pltp_p_t", f"deed_plot_begun_{p_rep_pid}") == ""  # ring compartmentalised: the pledge is learned, not the leader's beginning
            and deeds.via_of(conn, "ch_pltp_p_t", p_plg_id) == "told"
            and _edge_score(conn, "ch_pltp_p_t", "ch_pltp_p_w", "OPINION_OF") == 15,
            f"sup_op={_edge_score(conn, 'ch_pltp_p_t', 'ch_pltp_p_s', 'OPINION_OF')} "
            f"ldr_op={_edge_score(conn, 'ch_pltp_p_t', 'ch_pltp_p_l', 'OPINION_OF')} "
            f"ldr_es={V.esteem_row(conn, 'ch_pltp_p_t', 'ch_pltp_p_l')['score']}",
        )

        # step_plot transitions brewing -> ripe at ripe_min
        ripe_at = plots.get_plot(conn, pid)["ripe_min"]
        plots.step_plot(conn, pid, ripe_at - 60, strength=14, secrecy=72)
        p_mid = plots.get_plot(conn, pid)
        plots.step_plot(conn, pid, ripe_at)
        p_ripe = plots.get_plot(conn, pid)
        check(
            "step_plot updates strength/secrecy/last_step_min and transitions brewing -> ripe at ripe_min",
            p_mid["state"] == "brewing"
            and p_mid["strength"] == 14
            and p_mid["secrecy"] == 72
            and p_ripe["state"] == "ripe"
            and p_ripe["last_step_min"] == ripe_at,
            f"mid={p_mid}, ripe={p_ripe}",
        )

        # on_character_death inside an explicit transaction:
        # 1) recruit dies -> IN_PLOT edge deleted, plot stays ripe
        conn.execute("BEGIN TRANSACTION")
        ab_rec = plots.on_character_death(conn, recruit, ripe_at + 10)
        conn.execute("COMMIT")
        check(
            "on_character_death on recruit deletes IN_PLOT edge inside open txn without abandoning plot",
            ab_rec == []
            and plots.get_plot(conn, pid)["state"] == "ripe"
            and recruit not in {m["cid"] for m in plots.members_of(conn, pid)},
        )

        # 2) target dies -> active plots targeting target become abandoned
        conn.execute("BEGIN TRANSACTION")
        ab_tgt = plots.on_character_death(conn, target, ripe_at + 20)
        conn.execute("COMMIT")
        check(
            "on_character_death on target abandons all active plots targeting them",
            set(ab_tgt) >= {pid, feud_pid, kin_pid}
            and plots.get_plot(conn, pid)["state"] == "abandoned"
            and plots.get_plot(conn, kin_pid)["state"] == "abandoned",
            f"ab_tgt={ab_tgt}",
        )

        # Once pid is terminal ('abandoned'), leader CAN create and lead a new active plot
        new_pid = plots.create_plot(
            conn,
            kind="undermine",
            aim="council",
            leader_id=leader,
            target_id=friend,
            court_id=fort_id,
            started_min=ripe_at + 30,
            detail=None,
            leader_job="",
            place_id="",
        )
        check(
            "leader can lead a new active plot once prior plot reaches TERMINAL_STATES",
            bool(new_pid) and plots.get_plot(conn, new_pid)["state"] == "brewing",
            str(new_pid),
        )

        # --- 5. Dynamic NULL-column scan across all created PlotNode rows ---
        all_pids = [
            r[0] for r in ph.rows(conn, "MATCH (p:PlotNode) RETURN p.id ORDER BY p.id ASC")
        ]
        bad_nulls = nip._null_columns(conn, "PlotNode", all_pids)
        check(
            "zero NULL values on any PlotNode STRING column across all created rows",
            bool(all_pids) and not bad_nulls,
            str(bad_nulls),
        )
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plots_probe ran without crashing", False, str(exc))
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
