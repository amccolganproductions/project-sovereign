"""span_enemies_events_probe.py — Probe for hated courtiers, secret keep plots, and castle-life Span events.

Run through the probe runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_enemies_events_probe
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import kuzu  # noqa: E402
from db import ages, drama_engine as de, household_roles as hr, plots, schema, span_choice, span_engine, span_events  # noqa: E402

PASSED, FAILED = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q: str, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _set_opinion(conn, a: str, b: str, score: int) -> None:
    rows = _rows(
        conn,
        "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) RETURN coalesce(r.score, 0)",
        {"a": a, "b": b},
    )
    if rows:
        conn.execute(
            "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) SET r.score = $s",
            {"a": a, "b": b, "s": int(score)},
        )
    else:
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
            {"a": a, "b": b, "s": int(score)},
        )


def _ensure_has_met(conn, a: str, b: str) -> None:
    if not _rows(conn, "MATCH (x:Character {id: $a})-[:HAS_MET]-(:Character {id: $b}) RETURN x.id ORDER BY x.id LIMIT 1", {"a": a, "b": b}):
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)",
            {"a": a, "b": b},
        )


def main() -> None:
    wdir = os.environ["SOVEREIGN_WORLD_DIR"]
    db = kuzu.Database(os.path.join(wdir, "world.kuzu"))
    conn = kuzu.Connection(db)
    try:
        schema.ensure_migrations(conn)
        plots.ensure_schema(conn)
        span_engine._bind_conn(conn, force_reset=True)

        pid = span_engine.player_id(conn)
        fort_id = span_engine._fort_here(conn, pid)
        check("0. world has living player and fort", bool(pid and fort_id), f"pid={pid} fort={fort_id}")
        if not pid or not fort_id:
            return

        courtiers = span_events._living_courtiers(conn, fort_id, pid)
        check("0b. fort has at least 2 living adult courtiers", len(courtiers) >= 2, f"n={len(courtiers)}")
        if len(courtiers) < 2:
            return

        hated = courtiers[0]["cid"]
        rival = courtiers[1]["cid"]
        _ensure_has_met(conn, hated, pid)
        _ensure_has_met(conn, rival, pid)

        # 1. Hated courtier (opinion = -60): excluded from win_favour, allowed in undermine on lord_id.
        _set_opinion(conn, hated, pid, -60)
        d, t = span_engine._clock(conn)
        now_min = d.toordinal() * 1440 + int(t)
        stub_span = {"id": "sp_enemy_test", "fort_id": fort_id, "lord_id": pid, "start_day": d.toordinal(), "days": 14}
        menu = span_choice.menu_for(conn, hated, stub_span, league_cids=[c["cid"] for c in courtiers], lord_id=pid)
        by_id = {m["id"]: m for m in menu}
        wf_targets = [p[0] for p in (by_id.get("win_favour") or {}).get("people") or []]
        um_targets = [p[0] for p in (by_id.get("undermine") or {}).get("people") or []]
        check("1a. hated courtier (-60) has NO lord_id in win_favour", pid not in wf_targets, f"wf={wf_targets}")
        check("1b. hated courtier (-60) HAS lord_id in undermine", pid in um_targets, f"um={um_targets}")

        # 1c. Rival at neutral opinion (0) is also excluded from win_favour.
        _set_opinion(conn, rival, pid, 0)
        if not _rows(conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]-(:Character {id: $b}) RETURN x.id ORDER BY x.id LIMIT 1", {"a": rival, "b": pid}):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": rival, "b": pid})
        menu_r = span_choice.menu_for(conn, rival, stub_span, league_cids=[c["cid"] for c in courtiers], lord_id=pid)
        wf_r = [p[0] for p in ({m["id"]: m for m in menu_r}.get("win_favour") or {}).get("people") or []]
        check("1c. rival courtier (0 opinion) has NO lord_id in win_favour", pid not in wf_r, f"wf_r={wf_r}")

        # 1d. Hostile courtier can pick undermine targeting lord_id via fallback_pick.
        picked_um = False
        for k in range(30):
            pk = span_choice.fallback_pick(conn, hated, {**stub_span, "id": f"sp_um_{k}"}, menu)
            if pk.get("pursuit") == "undermine" and pk.get("target") == pid:
                picked_um = True
                break
        check("1d. hostile courtier can pick undermine on lord_id", picked_um)

        # 2. maybe_hatch_keep_plots hatches a real PlotNode via plot_keep for a wronged courtier (and stays secret).
        _set_opinion(conn, hated, pid, -70)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.visible_traits = ['Vengeful', 'Deceitful']",
            {"c": hated},
        )
        # Clear any pre-existing active plots led by hated
        for p in plots.plots_of(conn, hated, roles=("leader",), active_only=True):
            plots.set_state(conn, p["id"], "abandoned", now_min=now_min)
        hatched = []
        hatch_min = now_min
        for off in range(40):
            res = span_events.maybe_hatch_keep_plots(conn, fort_id, pid, 30, now_min + off * 1440)
            if res:
                hatched = res
                hatch_min = now_min + off * 1440
                break
        check("2a. maybe_hatch_keep_plots hatches a plot for wronged courtier", len(hatched) == 1, f"hatched={hatched}")
        if hatched:
            h0 = hatched[0]
            p_row = plots.get_plot(conn, h0["plot_id"])
            courtier_ids = {c["cid"] for c in courtiers}
            check(
                "2b. hatched PlotNode exists in Kuzu with expected leader/target/secret",
                bool(
                    p_row
                    and p_row.get("leader_id") == h0.get("leader_id")
                    and h0.get("leader_id") in courtier_ids
                    and p_row.get("target_id") == h0.get("target_id")
                    and p_row.get("state") == "brewing"
                    and h0.get("secret") is True
                ),
                f"p_row={p_row} h0={h0}",
            )
            # Second call when that leader already leads an active plot must not hatch a duplicate for them.
            res2 = span_events.maybe_hatch_keep_plots(conn, fort_id, pid, 30, hatch_min)
            same_leader = any(x.get("leader_id") == h0.get("leader_id") for x in res2)
            check("2c. courtier with active led plot does not hatch a second plot", not same_leader, f"res2={res2}")

        # 3. roll_castle_life_events: bounded, deterministic, varied, valid lines.
        ev_1day = span_events.roll_castle_life_events(conn, fort_id, pid, 1, now_min)
        check("3a. 1-day span rolls 0 castle-life events", ev_1day == [], f"got={ev_1day}")

        seen_kinds = set()
        all_bounded = True
        all_valid = True
        sample_day_min = None
        sample_first = None
        for off in range(40):
            evs = span_events.roll_castle_life_events(conn, fort_id, pid, 30, now_min + off * 1440)
            if not (0 <= len(evs) <= 2):
                all_bounded = False
            for e in evs:
                if not (isinstance(e, dict) and e.get("kind") and isinstance(e.get("line"), str) and len(e["line"]) > 10 and isinstance(e.get("delta"), dict)):
                    all_valid = False
                seen_kinds.add(e.get("kind"))
            if evs and sample_day_min is None:
                sample_day_min = now_min + off * 1440
                sample_first = [e["kind"] for e in evs]
        check("3b. 30-day spans return 0..2 events per roll", all_bounded)
        check("3c. every castle-life event has valid kind, line, delta", all_valid)
        check("3d. multiple distinct castle-life event kinds fire across seeds", len(seen_kinds) >= 4, f"kinds={sorted(seen_kinds)}")
        if sample_day_min is not None:
            replay = [e["kind"] for e in span_events.roll_castle_life_events(conn, fort_id, pid, 30, sample_day_min)]
            check("3e. roll_castle_life_events is deterministic for same seed", replay == sample_first, f"{replay} != {sample_first}")

        # 4. End-to-end _finish integration: castle-life lines land in house chronicle; secret plots do NOT leak.
        if sample_day_min is not None:
            st = span_engine.load(conn)
            st["open_span"] = {
                "id": "sp_e2e_events",
                "status": "open",
                "pid": pid,
                "lord_id": pid,
                "fort_id": fort_id,
                "start_day": d.toordinal(),
                "days": 30,
                "done": 30,
                "slots": [],
                "league": [c["cid"] for c in courtiers[:4]],
                "beat_log": [],
                "headlines": [],
                "home_deeds": [],
                "letters_in": [],
                "npc_picks": {},
                "petitions": [],
            }
            closed = span_engine._finish(conn, pid, st, sample_day_min)
            house_lines = list((closed or {}).get("house") or [])
            check("4a. _finish appends castle-life event lines into house chronicle", len(house_lines) >= 1, f"house={house_lines}")
            leaked_plot = any("plot" in ln.lower() or "poison" in ln.lower() or "murder" in ln.lower() for ln in house_lines)
            check("4b. secret hatched plot is NOT revealed in house chronicle", not leaked_plot, f"house={house_lines}")
    finally:
        conn.close()
        db.close()

    print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        sys.exit(1)


if __name__ == "__main__":
    main()
