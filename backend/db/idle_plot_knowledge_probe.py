"""Offline probe for Epic C Phase C1 Part 4: Idle Prompt Integration.

Checks:
  1. Succession (`snapshot_facts.heir_lines_of` + `_snapshot_context` +
     `idle_render.render`): ruler + heir #1 + heir #2 via
     `death_engine.refresh_heirs`; heir #2 snapshot carries `place == 2`,
     `title_rank` (from `TitleNode.tier`), `holder_shown`, and
     `ahead == [{"place": 1, ...}]`; `WHO YOU ARE` renders exact Opus prose
     with zero `None` / `[]` / `{}` (plus `place == 1`, `> 3` ahead, and
     `place > 10`).
  2. Claims (`snapshot_facts.claim_lines_of` + `_snapshot_context` +
     `idle_render.render`): active `CLAIM_ON` vs expired `CLAIM_ON` vs
     `CLAIM_ON` on a title the soul already holds; `ctx["claim_lines"]` carries
     only the active unheld claim with its current holder and expiry span,
     rendered inside `WHO YOU ARE`.
  3. Known active plots (`snapshot_facts.known_plots_of` + `_deeds_known_lines`
     + `idle_render.render`): active plot `P` (`plots.create_plot`); rival of
     target -> `stance == 'for'`, `would_be_supporter == True`; friend of
     target -> `stance == 'against'`; target learning `P` ->
     `target_is_self == True`; recruit & supporter roles + `'ripe'` state;
     leader sees `P` in `known_plots` once, as "You are plotting against" (C4); active plot deeds are NOT
     duplicated in `ctx["deeds_known"]`; stranger plotter's true name is masked
     via `deeds.viewer_namer`.
  4. `IDLE_STATIC_RULES` SHA-256 prefix `f934a980eff4b21d` is unchanged.
  5. `advance_plot` on a `PlotNode`-backed arc updates `PlotNode.last_step_min`
     via `plots.step_plot`, and `_untreated_ailments` / `_physician_offer`
     unlock daily poison-antidote retries on Day 1 despite 72h `treated_until`.
"""
from __future__ import annotations

import datetime
import hashlib
import json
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


def _place_at(conn, cid: str, loc_id: str) -> None:
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"c": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id},
    )


def _mint_fallback_fort(conn) -> tuple[str, str, str, str]:
    """Mint a minimal Fortification -> Structure -> 2 Rooms tree when running
    against a bare schema-only DB with no materializable keeps. Explicitly
    writes every LocationNode STRING column non-NULL (Kuzu Law 10)."""
    fid = "fort_ipkp_fallback"
    sid = "struct_ipkp_keep"
    hall_id = "room_ipkp_hall"
    bed_id = "room_ipkp_bed"
    nodes = [
        (fid, "Probe Keep", "Fortification", "{}"),
        (sid, "Probe Keep Hall", "Structure", "{}"),
        (hall_id, "Great Hall", "Room", json.dumps({"room_role": "great_hall"})),
        (bed_id, "Upper Chamber", "Room", json.dumps({"room_role": "bedchamber"})),
    ]
    for nid, nm, tp, blob in nodes:
        conn.execute(
            "MATCH (l:LocationNode {id: $id}) DETACH DELETE l",
            {"id": nid},
        )
        conn.execute(
            "CREATE (:LocationNode {"
            "id: $id, name: $nm, type: $tp, "
            "x: 0.0, y: 0.0, elevation: 0.0, "
            "local_x: 0.0, local_y: 0.0, width: 10.0, height: 10.0, z_level: 0, "
            "polygon: '', footprint: '', blob: $blob, "
            "visual_buildings: '', visual_roads: ''"
            "})",
            {"id": nid, "nm": nm, "tp": tp, "blob": blob},
        )
    for parent_id, child_id in ((fid, sid), (sid, hall_id), (sid, bed_id)):
        conn.execute(
            "MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
            "CREATE (p)-[:CONTAINS]->(c)",
            {"p": parent_id, "c": child_id},
        )
    return fid, sid, hall_id, bed_id


def _discover_fort_and_rooms(conn, ph, fresh_fixtures, sm) -> tuple[str, str, str, str]:
    """Discover (or materialize via fresh_fixtures, matching drama_probe.pick_fort
    / plot_facade_probe) a Fortification with a Structure and at least one Room
    plus castle pools on ANY world. Uses explicit 1-hop and 2-hop CONTAINS walks
    (never variable-length CONTAINS*1..3 - Kuzu Law 2 & 3)."""
    p_fort = str(fresh_fixtures.materialize_player_fort(conn) or "")
    candidates: list[str] = []
    if p_fort:
        candidates.append(p_fort)
    for (fid,) in ph.rows(
        conn,
        "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
        "RETURN f.id ORDER BY f.id ASC",
    ):
        fid_s = str(fid or "")
        if fid_s and fid_s not in candidates:
            candidates.append(fid_s)

    built = 0
    fallback_pick: tuple[str, str, str, str] | None = None
    for fid in candidates:
        by_role, chambers = sm.build_castle_pools(conn, fid)
        if not by_role and built < 12:
            if fresh_fixtures.materialize_fort(conn, fid):
                built += 1
            by_role, chambers = sm.build_castle_pools(conn, fid)

        s_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id ASC LIMIT 1",
            {"f": fid},
        )
        if not s_rows:
            continue
        struct_id = str(s_rows[0][0])

        r_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' "
            "RETURN r.id ORDER BY s.id ASC, r.id ASC LIMIT 16",
            {"f": fid},
        )
        if not r_rows:
            continue
        room_ids = [str(r[0]) for r in r_rows if r[0]]
        if not room_ids:
            continue

        halls = [str(h) for h in (by_role.get("great_hall") or ()) if h]
        room_id = halls[0] if halls else room_ids[0]
        bed_candidates = [
            str(x) for x in list(chambers or ()) + room_ids
            if x and str(x) != room_id
        ]
        bed_room_id = bed_candidates[0] if bed_candidates else room_id

        if by_role:
            return fid, struct_id, room_id, bed_room_id
        if fallback_pick is None:
            fallback_pick = (fid, struct_id, room_id, bed_room_id)

    if fallback_pick is not None:
        return fallback_pick
    return _mint_fallback_fort(conn)


def _mint_title(
    conn,
    tid: str,
    name: str,
    tier: str = "county",
    law: str = "Primogeniture",
) -> None:
    # Kuzu Law 10: explicitly write every STRING column on TitleNode (never NULL).
    conn.execute(
        "CREATE (:TitleNode {"
        "id: $id, name: $nm, tier: $tr, gold: 0, military_strength: 0, "
        "succession_law: $law, polygon: '', arms: ''"
        "})",
        {"id": tid, "nm": name, "tr": tier, "law": law},
    )


def _section_text(rendered: str, heading: str) -> str:
    blocks = rendered.split("\n\n")
    prefix = heading + "\n"
    for b in blocks:
        if b.startswith(prefix):
            return b[len(prefix):]
    return ""


def _clean_prose(text: str) -> bool:
    return (
        re.search(r"\bNone\b", text) is None
        and "[]" not in text
        and "{}" not in text
    )


def run_probe() -> None:
    from db import conditions
    from db import death_engine
    from db import deeds
    from db import drama_engine as de
    from db import fresh_fixtures
    from db import idle_engine as ie
    from db import idle_render as ir
    from db import name_knowledge as nk
    from db import placeholder_generator as pg
    from db import plots
    from db import probe_harness as ph
    from db import schedule_model as sm
    from db import war_engine

    # --- Check 4 (static): IDLE_STATIC_RULES SHA-256 prefix ------------------
    # Re-pinned 2026-12-07 (after S1b commit 53e46e9f removed retired "hunger, " /
    # "hunger sickens, " / "Answers hunger. " wording from IDLE_STATIC_RULES; old
    # prefix 443b8f57f310d0af). Guards byte-stability of the shared static prefix.
    rules_sha = hashlib.sha256(ie.IDLE_STATIC_RULES.encode("utf-8")).hexdigest()
    check(
        "IDLE_STATIC_RULES SHA-256 prefix f934a980eff4b21d is unchanged",
        rules_sha.startswith("f934a980eff4b21d"),
        rules_sha,
    )

    work = tempfile.mkdtemp(
        prefix="idle_plot_knowledge_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(
            ph.fresh_world(work, src, "idle_plot_knowledge_probe")
        )
        de.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        nk.ensure_schema(conn)
        war_engine.ensure_schema(conn)
        conditions.configure(conn)
        ph.assert_single_identity()

        # Resolve player, fort, structure, and two rooms on ANY world
        p_rows = ph.rows(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id ASC LIMIT 1",
        )
        player_id = str(p_rows[0][0]) if p_rows else ""

        fort_id, struct_id, room_id, bed_room_id = _discover_fort_and_rooms(
            conn, ph, fresh_fixtures, sm
        )
        check(
            "resolved fort and room on copied world",
            bool(fort_id and struct_id and room_id),
            f"fort={fort_id!r}, struct={struct_id!r}, room={room_id!r}",
        )
        if not (fort_id and struct_id and room_id):
            return

        # Sync GameState clock to 14:30 so de.now_abs(conn) == now_min
        g_date, _g_min = de.game_clock(conn)
        if g_date is None:
            g_date = datetime.date(1066, 10, 14)
        clock_time = 14 * 60 + 30
        gs_rows = ph.rows(conn, "MATCH (g:GameState) RETURN g.id ORDER BY g.id ASC LIMIT 1")
        if gs_rows:
            conn.execute(
                "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                {"d": g_date, "t": clock_time},
            )
        else:
            conn.execute(
                "CREATE (:GameState {"
                "id: 'gs_1', current_date: $d, current_time: $t, "
                "current_mode: 'interior', world_name: 'probe', "
                "country_style: 'norman', span_state: '', "
                "weather_state: '', matters_state: '', war_state: ''"
                "})",
                {"d": g_date, "t": clock_time},
            )
        now_min = int(de.now_abs(conn))
        today = de.date_of_abs(now_min)
        day_ord = today.toordinal()

        # Mint isolated fixture cast on the copied world
        ruler = "ch_ipkp_ruler"
        heir1 = "ch_ipkp_heir1"
        heir2 = "ch_ipkp_heir2"
        leader = "ch_ipkp_leader"
        target = "ch_ipkp_target"
        rival = "ch_ipkp_rival"
        friend = "ch_ipkp_friend"
        recruit = "ch_ipkp_recruit"
        supp = "ch_ipkp_supp"
        stranger_ldr = "ch_ipkp_stranger"
        phys = "ch_ipkp_phys"
        patient = "ch_ipkp_patient"

        cast_specs = [
            {
                "char_id": ruler,
                "name": "probe Earl Harald",
                "dob": datetime.date(1020, 3, 10),
                "gender": "Male",
                "roles": ["Lord"],
            },
            {
                "char_id": heir1,
                "name": "probe Heir Aethelred",
                "dob": datetime.date(1044, 4, 12),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": heir2,
                "name": "probe Second Edmund",
                "dob": datetime.date(1046, 6, 18),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": leader,
                "name": "probe Godwin",
                "dob": datetime.date(1034, 2, 5),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": target,
                "name": "probe Odo",
                "dob": datetime.date(1033, 8, 9),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": rival,
                "name": "probe Eadric",
                "dob": datetime.date(1035, 1, 20),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": friend,
                "name": "probe Leofric",
                "dob": datetime.date(1035, 9, 14),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": recruit,
                "name": "probe Cuthbert",
                "dob": datetime.date(1038, 11, 2),
                "gender": "Male",
                "roles": ["Servant"],
            },
            {
                "char_id": supp,
                "name": "probe Dunstan",
                "dob": datetime.date(1032, 7, 25),
                "gender": "Male",
                "roles": ["Courtier"],
            },
            {
                "char_id": stranger_ldr,
                "name": "probe Masked Wulfric",
                "dob": datetime.date(1037, 5, 3),
                "gender": "Male",
                "roles": ["Servant"],
            },
            {
                "char_id": phys,
                "name": "probe Master Anselm",
                "dob": datetime.date(1028, 10, 10),
                "gender": "Male",
                "roles": ["Physician"],
            },
            {
                "char_id": patient,
                "name": "probe Lady Edith",
                "dob": datetime.date(1040, 12, 1),
                "gender": "Female",
                "roles": ["Courtier"],
            },
        ]
        pg.insert_placeholder_chars(conn, cast_specs)

        all_minted = [s["char_id"] for s in cast_specs]
        minted_set = set(all_minted)
        conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "SET c.is_placeholder = false",
            {"ids": all_minted},
        )
        # Ensure stranger_ldr is commoner so heraldry does not auto-reveal him.
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.is_noble = false",
            {"c": stranger_ldr},
        )

        # Anchor household members at struct_id (type == 'Structure') so
        # de._load_roster / roster.fort_roster(deep=False) finds every soul,
        # while locs maps each soul to their live Room id.
        for cid in all_minted:
            _place_at(conn, cid, struct_id)
        room_of_minted = {
            cid: (bed_room_id if cid in (patient, stranger_ldr) else room_id)
            for cid in all_minted
        }

        # Teach KNOWS_NAME among named cast, deliberately omitting stranger_ldr!
        named_group = [
            ruler, heir1, heir2, leader, target, rival, friend, recruit, supp
        ]
        for a in named_group:
            for b in named_group:
                if a != b:
                    nk.ensure_knows_name(conn, a, b, "spoken", now_min)

        def build_stage():
            roster_now = de._load_roster(conn, fort_id)
            by_cid = {m["cid"]: m for m in roster_now}
            locs = {
                m["cid"]: room_of_minted.get(m["cid"], room_id)
                for m in roster_now
            }
            if player_id:
                locs.setdefault(player_id, room_id)
            return roster_now, by_cid, locs

        def snap_and_render(cid_s: str, at_min: int = now_min):
            roster_now, by_cid, locs = build_stage()
            mem = by_cid[cid_s]
            ctx = ie._snapshot_context(
                conn, fort_id, mem, roster_now, locs, player_id, at_min
            )
            txt = ir.render(ctx)
            return ctx, txt

        # =====================================================================
        # 1. Succession (heir_lines_of + _snapshot_context + idle_render)
        # =====================================================================
        tid_main = "title_ipkp_earl"
        _mint_title(conn, tid_main, "Earldom of Probe", "county", "Primogeniture")
        conn.execute(
            "MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) "
            "CREATE (h)-[:HOLDS_TITLE]->(t)",
            {"h": ruler, "t": tid_main},
        )
        for child in (heir1, heir2):
            conn.execute(
                "MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                "CREATE (p)-[:IS_PARENT_OF]->(c)",
                {"p": ruler, "c": child},
            )
        wrote_ranks = death_engine.refresh_heirs(conn, tid_main)
        check(
            "refresh_heirs wrote succession ranks for ruler's two children",
            wrote_ranks >= 2,
            f"wrote_ranks={wrote_ranks}",
        )

        ctx_h2, txt_h2 = snap_and_render(heir2)
        hl_h2 = [
            h for h in (ctx_h2.get("heir_lines") or [])
            if h.get("title_id") == tid_main
        ]
        check(
            "heir #2 ctx['heir_lines'] carries place==2, tier, holder_shown, and ahead",
            len(hl_h2) == 1
            and hl_h2[0]["place"] == 2
            and hl_h2[0]["title_rank"] == "county"
            and hl_h2[0]["holder_shown"] == "probe Earl Harald"
            and hl_h2[0]["ahead"] == [
                {"place": 1, "cid": heir1, "shown": "probe Heir Aethelred"}
            ],
            str(hl_h2),
        )
        who_h2 = _section_text(txt_h2, "WHO YOU ARE")
        expected_h2_line = (
            "You stand second in line to Earldom of Probe, held now by "
            "probe Earl Harald; ahead of you stand probe Heir Aethelred."
        )
        check(
            "heir #2 WHO YOU ARE renders exact Opus succession line with clean prose",
            expected_h2_line in who_h2 and _clean_prose(who_h2),
            who_h2,
        )
        check(
            "heir_lines is JSON-serialisable",
            bool(json.dumps(ctx_h2["heir_lines"])),
        )

        ctx_h1, txt_h1 = snap_and_render(heir1)
        who_h1 = _section_text(txt_h1, "WHO YOU ARE")
        expected_h1_line = (
            "You stand first in line to Earldom of Probe, held now by "
            "probe Earl Harald."
        )
        check(
            "heir #1 WHO YOU ARE renders 'first in line' without 'ahead of you'",
            expected_h1_line in who_h1
            and "ahead of you" not in who_h1
            and _clean_prose(who_h1),
            who_h1,
        )

        # Pure render edge checks: >3 ahead ('and others') and place > 10 ('far down')
        syn_ctx = dict(
            ctx_h2,
            heir_lines=[
                {
                    "title_id": "t_many",
                    "title_name": "Duchy of Many",
                    "title_rank": "duchy",
                    "place": 5,
                    "holder_cid": ruler,
                    "holder_shown": "probe Earl Harald",
                    "ahead": [
                        {"place": 1, "cid": "c1", "shown": "Aldric"},
                        {"place": 2, "cid": "c2", "shown": "Baldwin"},
                        {"place": 3, "cid": "c3", "shown": "Cuthbert"},
                        {"place": 4, "cid": "c4", "shown": "Dunstan"},
                    ],
                },
                {
                    "title_id": "t_far",
                    "title_name": "Kingdom of Far",
                    "title_rank": "kingdom",
                    "place": 12,
                    "holder_cid": ruler,
                    "holder_shown": "probe Earl Harald",
                    "ahead": [],
                },
            ],
        )
        syn_who = _section_text(ir.render(syn_ctx), "WHO YOU ARE")
        check(
            "succession render handles >3 ahead ('and others') and >10 ('far down')",
            (
                "You stand fifth in line to Duchy of Many, held now by "
                "probe Earl Harald; ahead of you stand Aldric, Baldwin, "
                "Cuthbert and others."
            ) in syn_who
            and (
                "You stand far down in line to Kingdom of Far, held now by "
                "probe Earl Harald."
            ) in syn_who
            and _clean_prose(syn_who),
            syn_who,
        )

        # =====================================================================
        # 2. Claims (claim_lines_of + _snapshot_context + idle_render)
        # =====================================================================
        tid_act = "title_ipkp_active"
        tid_exp = "title_ipkp_expired"
        tid_hld = "title_ipkp_held"
        _mint_title(conn, tid_act, "Barony of Active", "barony")
        _mint_title(conn, tid_exp, "Barony of Expired", "barony")
        _mint_title(conn, tid_hld, "Barony of Held", "barony")

        conn.execute(
            "MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) "
            "CREATE (h)-[:HOLDS_TITLE]->(t)",
            {"h": ruler, "t": tid_act},
        )
        conn.execute(
            "MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) "
            "CREATE (h)-[:HOLDS_TITLE]->(t)",
            {"h": ruler, "t": tid_exp},
        )
        conn.execute(
            "MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) "
            "CREATE (h)-[:HOLDS_TITLE]->(t)",
            {"h": heir2, "t": tid_hld},
        )

        # Active temporary claim (45 days left -> 'the season')
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $s, expires_day: $e}]->(t)",
            {"c": heir2, "t": tid_act, "s": day_ord - 10, "e": day_ord + 45},
        )
        # Expired claim (expires_day < day_ord)
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $s, expires_day: $e}]->(t)",
            {"c": heir2, "t": tid_exp, "s": day_ord - 100, "e": day_ord - 1},
        )
        # Claim on a title heir2 already holds
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: 'de_jure', since_day: $s, expires_day: 0}]->(t)",
            {"c": heir2, "t": tid_hld, "s": day_ord - 20},
        )

        ctx_cl, txt_cl = snap_and_render(heir2)
        cl_list = ctx_cl.get("claim_lines") or []
        check(
            "ctx['claim_lines'] contains ONLY the active unheld claim with holder and expiry",
            len(cl_list) == 1
            and cl_list[0]["title_id"] == tid_act
            and cl_list[0]["title_rank"] == "barony"
            and cl_list[0]["holder_cid"] == ruler
            and cl_list[0]["holder_shown"] == "probe Earl Harald"
            and cl_list[0]["expires_days"] == 45,
            str(cl_list),
        )
        who_cl = _section_text(txt_cl, "WHO YOU ARE")
        expected_cl_line = (
            "You hold a claim on Barony of Active, held now by "
            "probe Earl Harald. It lapses within the season."
        )
        check(
            "WHO YOU ARE renders active claim and omits expired and self-held claims",
            expected_cl_line in who_cl
            and "Barony of Expired" not in who_cl
            and "Barony of Held" not in who_cl
            and _clean_prose(who_cl),
            who_cl,
        )
        # Falsy-zero guard: expires_days == 0 renders 'within the month'
        check(
            "claim_line renders expires_days==0 as 'within the month' (no falsy-zero drop)",
            ir._claim_line({
                "title_name": "Barony of Today",
                "holder_shown": "probe Earl Harald",
                "expires_days": 0,
            }).endswith("It lapses within the month."),
        )

        # =====================================================================
        # 3. Known plots, stances, deduplication, and viewer_namer masking
        # =====================================================================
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

        pid = plots.create_plot(
            conn,
            kind="kill",
            aim="poison",
            leader_id=leader,
            target_id=target,
            court_id=fort_id,
            secrecy=80,
            started_min=now_min,
            ripe_min=now_min + 1440,
        )
        deed_begun = f"deed_plot_begun_{pid}"
        plots.add_member(
            conn, pid, recruit, "recruit", job="cupbearer",
            since_min=now_min + 1,
        )
        plots.add_member(
            conn, pid, supp, "supporter", job="",
            since_min=now_min + 2,
        )

        for listener in (rival, friend, target):
            deeds.learn(conn, listener, deed_begun, "told", minute=now_min + 5)

        # 3a. Rival of target -> stance 'for', would_be_supporter True, no dup
        ctx_rv, txt_rv = snap_and_render(rival, now_min + 10)
        kp_rv = [p for p in (ctx_rv.get("known_plots") or []) if p["plot_id"] == pid]
        know_rv = _section_text(txt_rv, "WHAT YOU KNOW OF OTHERS")
        check(
            "rival of target sees plot P with stance=='for' and would_be_supporter==True",
            len(kp_rv) == 1
            and kp_rv[0]["stance"] == "for"
            and kp_rv[0]["would_be_supporter"] is True,
            str(kp_rv),
        )
        check(
            "rival WHAT YOU KNOW OF OTHERS renders exact Opus line without deeds_known duplicate",
            (
                "- You know that probe Godwin plots against probe Odo to see "
                "them dead. You would see it succeed."
            ) in know_rv
            and "plotted against probe Odo" not in know_rv
            and _clean_prose(know_rv),
            know_rv,
        )

        # 3b. Friend of target -> stance 'against', would_be_supporter False, no dup
        ctx_fr, txt_fr = snap_and_render(friend, now_min + 10)
        kp_fr = [p for p in (ctx_fr.get("known_plots") or []) if p["plot_id"] == pid]
        know_fr = _section_text(txt_fr, "WHAT YOU KNOW OF OTHERS")
        check(
            "friend of target sees plot P with stance=='against' and would_be_supporter==False",
            len(kp_fr) == 1
            and kp_fr[0]["stance"] == "against"
            and kp_fr[0]["would_be_supporter"] is False,
            str(kp_fr),
        )
        check(
            "friend WHAT YOU KNOW OF OTHERS renders 'You would see it fail.' without duplicate",
            (
                "- You know that probe Godwin plots against probe Odo to see "
                "them dead. You would see it fail."
            ) in know_fr
            and "plotted against probe Odo" not in know_fr
            and _clean_prose(know_fr),
            know_fr,
        )

        # 3c. Target himself -> target_is_self True, 2nd-person 'against you to see you dead'
        ctx_tg, txt_tg = snap_and_render(target, now_min + 10)
        kp_tg = [p for p in (ctx_tg.get("known_plots") or []) if p["plot_id"] == pid]
        know_tg = _section_text(txt_tg, "WHAT YOU KNOW OF OTHERS")
        check(
            "target himself sees target_is_self==True and 'plots against you to see you dead'",
            len(kp_tg) == 1
            and kp_tg[0]["target_is_self"] is True
            and kp_tg[0]["target_shown"] == "you"
            and "You know that probe Godwin plots against you to see you dead." in know_tg
            and _clean_prose(know_tg),
            know_tg,
        )

        # 3d. C4 rule (snapshot_facts.known_plots_of, a2b7235b; court_plots_handoff_probe H4.1): a
        # modern plt_ plot the soul LEADS is told to him in known_plots, once, as "You are plotting
        # against ...". Never duplicated, and never as a stranger's plot.
        ctx_ld, _txt_ld = snap_and_render(leader, now_min + 10)
        kp_ld = [p for p in (ctx_ld.get("known_plots") or []) if p.get("plot_id") == pid]
        ln_ld = [ln for ln in ir._know({"known_plots": kp_ld}) if ln]
        check(
            "plot leader sees own led plt_ plot once in ctx['known_plots'] as 'You are plotting against'",
            len(kp_ld) == 1 and len(ln_ld) == 1 and "You are plotting against" in ln_ld[0],
            str(ctx_ld.get("known_plots")),
        )

        # 3e. Step plot to 'ripe'; recruit and supporter render member roles + 'It is ready to strike.'
        plots.step_plot(conn, pid, now_min + 1440)
        _ctx_rc, txt_rc = snap_and_render(recruit, now_min + 1445)
        know_rc = _section_text(txt_rc, "WHAT YOU KNOW OF OTHERS")
        check(
            "recruit sees sworn member line + 'It is ready to strike.' (no onlooker stance)",
            (
                "- You are sworn into probe Godwin's plot against probe Odo "
                "to see them dead. It is ready to strike."
            ) in know_rc
            and "You would see it" not in know_rc,
            know_rc,
        )
        _ctx_sp, txt_sp = snap_and_render(supp, now_min + 1445)
        know_sp = _section_text(txt_sp, "WHAT YOU KNOW OF OTHERS")
        check(
            "supporter sees pledged member line + 'It is ready to strike.' (no onlooker stance)",
            (
                "- You have pledged your support to probe Godwin's plot "
                "against probe Odo to see them dead. It is ready to strike."
            ) in know_sp
            and "You would see it" not in know_sp,
            know_sp,
        )

        # 3f. Stranger plotter's true name is masked via viewer_namer
        pid_stranger = plots.create_plot(
            conn,
            kind="undermine",
            aim="council",
            leader_id=stranger_ldr,
            target_id=target,
            court_id=fort_id,
            secrecy=80,
            started_min=now_min + 20,
        )
        deeds.learn(
            conn, friend, f"deed_plot_begun_{pid_stranger}",
            "told", minute=now_min + 25,
        )
        ctx_mask, txt_mask = snap_and_render(friend, now_min + 30)
        kp_mask = [
            p for p in (ctx_mask.get("known_plots") or [])
            if p["plot_id"] == pid_stranger
        ]
        know_mask = _section_text(txt_mask, "WHAT YOU KNOW OF OTHERS")
        check(
            "stranger plotter's true name is masked via viewer_namer in known_plots and prose",
            len(kp_mask) == 1
            and "Wulfric" not in kp_mask[0]["leader_shown"]
            and "Wulfric" not in txt_mask
            and "plots against probe Odo to bring them low." in know_mask
            and _clean_prose(know_mask),
            f"kp={kp_mask}, know={know_mask}",
        )

        # =====================================================================
        # 5. advance_plot on PlotNode + sickbed poison daily retry
        # =====================================================================
        started_ago = now_min - 2 * 1440
        pid_adv = plots.create_plot(
            conn,
            kind="kill",
            aim="poison",
            leader_id=heir1,
            target_id=target,
            court_id=fort_id,
            secrecy=80,
            started_min=started_ago,
            ripe_min=now_min + 3 * 1440,
            detail={"cast": {"a_name": "probe Heir Aethelred", "b_name": "probe Odo"}},
        )
        ctx_adv, _ = snap_and_render(heir1, now_min)
        ctx_adv["arc"] = {"id": pid_adv, "key": "poison_plot"}
        _, _, locs_adv = build_stage()
        applied_adv = ie._execute(
            conn,
            fort_id,
            ctx_adv,
            {
                "intent": "advance_plot",
                "target": None,
                "opening": None,
                "note_to_self": None,
                "doing": "probe Heir Aethelred presses on with his design.",
            },
            locs_adv,
            player_id,
            [],
        )
        p_after = plots.get_plot(conn, pid_adv)
        check(
            "advance_plot stages beat from PlotNode without EventNode thread and steps plot",
            applied_adv == "advance_plot"
            and p_after is not None
            and int(p_after["last_step_min"]) == int(now_min),
            f"applied={applied_adv}, p_after={p_after}",
        )

        # Sickbed poison Day-1 retry check (fix_2B Blocker #2):
        # Assign bed in bed_room_id to patient, add sev-4 doomed poison on Day 0,
        # simulate a failed Day-0 visit (treated_until = now_min + 3*1440,
        # doom_roll_day = day0_ord, doom_day = day0_ord + 4), and verify Day 1
        # offers seek_physician!
        conn.execute(
            "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
            "CREATE (c)-[:SLEEPS_AT]->(r)",
            {"c": patient, "r": bed_room_id},
        )
        d0_ord = conditions._day_ord_from_min(conn, now_min)
        conditions.add(
            conn,
            patient,
            "poison",
            4,
            now_min,
            source="a poisoned cup",
            doom_day=d0_ord + 4,
        )
        # Stamp Day-0 non-curing physician treatment (72h treated_until)
        p_conds = conditions.conditions_of(conn, patient)
        for it in p_conds:
            if isinstance(it.get("cond"), dict) and it["cond"].get("kind") == "poison":
                it["cond"]["treated_until"] = int(now_min + 3 * 1440)
                it["cond"]["tended_day"] = int(d0_ord)
                it["cond"]["doom_roll_day"] = int(d0_ord)
                it["cond"]["abed"] = True
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.temp_traits = $j",
            {"c": patient, "j": json.dumps(p_conds)},
        )
        ie._PHYSICIAN_TREATED[(patient, "Ill")] = de.date_of_abs(now_min).isoformat()

        roster_now, _, locs_now = build_stage()
        minted_roster = [m for m in roster_now if m["cid"] in minted_set]
        check(
            "poisoned patient treated on Day 0 has no second offer on Day 0",
            ie._physician_offer(conn, patient, minted_roster, locs_now, now_min + 60)
            is None,
        )
        day1_min = now_min + 1440
        offer_d1 = ie._physician_offer(
            conn, patient, minted_roster, locs_now, day1_min
        )
        check(
            "bed-pinned poisoned patient gets Day-1 physician offer despite 72h treated_until",
            offer_d1 is not None
            and offer_d1.get("cid") == phys
            and "Ill" in (offer_d1.get("ailments") or ())
            and ie._held_by_sickbed(conn, fort_id, patient, day1_min) is True,
            f"offer_d1={offer_d1}",
        )
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("idle_plot_knowledge_probe ran without crashing", False, str(exc))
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
