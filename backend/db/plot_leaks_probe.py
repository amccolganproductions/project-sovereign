"""Offline world-copy probe for Epic C Phase C2 Part 1: plot_leaks + drama_engine C2 hooks."""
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


class _CountingConn:
    def __init__(self, inner) -> None:
        self._inner = inner
        self.calls = 0

    def execute(self, *args, **kwargs):
        self.calls += 1
        return self._inner.execute(*args, **kwargs)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def _set_opinion(conn, a: str, b: str, score: int) -> None:
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
        {"a": a, "b": b, "s": int(score)},
    )


def run_probe() -> None:
    from db import deeds, drama_engine as de, placeholder_generator as pg
    from db import plot_keep, plot_leaks, plots, probe_harness as ph

    check("drama_engine.SEED_NEW_THREADS is False", de.SEED_NEW_THREADS is False)

    work = tempfile.mkdtemp(prefix="plot_leaks_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_leaks_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        ph.assert_single_identity()

        f_rows = ph.rows(
            conn,
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) "
            "WHERE f.type = 'Fortification' AND s.type = 'Structure' "
            "RETURN f.id, s.id ORDER BY f.id ASC, s.id ASC LIMIT 1",
        )
        fort_id = str(f_rows[0][0]) if f_rows else "fort_plkprobe"
        struct_id = str(f_rows[0][1]) if f_rows else ""

        p_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        player_id = str(p_rows[0][0]) if p_rows else ""

        dob = datetime.date(1036, 5, 10)
        cast_specs = [
            {"char_id": "ch_plkp_leg_a", "name": "probe Ealdred", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_leg_b", "name": "probe Osgar", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_ldr1", "name": "probe Thurstan", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_tgt1", "name": "probe Wulfstan", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_jldr", "name": "probe Grimbald", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_jsup", "name": "probe Ranulf", "dob": dob, "gender": "Male", "roles": ["Courtier"],
             "visible_traits": ["Honest", "Drunkard", "Gregarious"]},
            {"char_id": "ch_plkp_ildr", "name": "probe Sweyn", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_itgt", "name": "probe Stige", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_irec", "name": "probe Morcar", "dob": dob, "gender": "Male", "roles": ["Servant"],
             "visible_traits": ["Honest", "Drunkard"]},
            {"char_id": "ch_plkp_dldr", "name": "probe Tostig", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_drec", "name": "probe Gyrth", "dob": dob, "gender": "Male", "roles": ["Servant"]},
            {"char_id": "ch_plkp_dsup", "name": "probe Leofwine", "dob": dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": "ch_plkp_ear1", "name": "probe Aelfgifu", "dob": dob, "gender": "Female", "roles": ["Servant"]},
            {"char_id": "ch_plkp_ear2", "name": "probe Edith", "dob": dob, "gender": "Female", "roles": ["Servant"]},
        ]
        if not player_id:
            player_id = "ch_plkp_player"
            cast_specs.append({"char_id": player_id, "name": "probe Lord", "dob": dob, "gender": "Male", "roles": ["Player", "Lord"], "is_noble": True})
        pg.insert_placeholder_chars(conn, cast_specs)
        if struct_id:
            for spec in cast_specs:
                if spec["char_id"] != player_id:
                    conn.execute(
                        "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                        {"c": spec["char_id"], "s": struct_id},
                    )

        d0_date = datetime.date(1067, 2, 1)
        d0 = d0_date.toordinal()

        # 1. Quiet world (no C2 plots, even with a legacy plot present) -> 1 query.
        leg_id = de._create_thread(
            conn, fort_id, d0_date, "poison_plot",
            {"cid": "ch_plkp_leg_a", "name": "probe Ealdred"},
            {"cid": "ch_plkp_leg_b", "name": "probe Osgar"},
        )
        cc = _CountingConn(conn)
        quiet_res = plot_leaks.daily_pass(cc, d0)
        check(
            "daily_pass on world with no C2 plots issues exactly 1 query",
            cc.calls == 1 and quiet_res == {"checked": 0, "ripened": 0, "leaks": 0},
            f"calls={cc.calls}, res={quiet_res}",
        )

        # 2. _load_threads skips C2 plot while loading legacy plot.
        c2_pid = plots.create_plot(
            conn, kind="kill", aim="poison", leader_id="ch_plkp_ldr1", target_id="ch_plkp_tgt1",
            court_id=fort_id, started_min=d0 * 1440 + 360, ripe_min=(d0 + 4) * 1440,
            detail={"c2_plot": True, "refused": [], "leaks": 0},
        )
        loaded_ids = {t["id"] for t in de._load_threads(conn, fort_id)}
        check(
            "_load_threads loads legacy plot and skips C2 plot",
            bool(leg_id) and leg_id in loaded_ids and bool(c2_pid) and c2_pid not in loaded_ids,
            f"leg={leg_id}, c2={c2_pid}",
        )

        # 3. Ripeness promotion & same-day idempotence.
        r1 = plot_leaks.daily_pass(conn, d0 + 4)
        p1 = plots.get_plot(conn, c2_pid)
        check("brewing C2 plot whose ripe_min has passed becomes ripe", p1 is not None and p1["state"] == "ripe" and r1["ripened"] == 1)
        snap1 = (p1["state"], p1["secrecy"], p1["strength"], p1["last_step_min"], p1["detail"], deeds.knowers(conn, plot_keep.begun_deed_id(c2_pid)))
        r2 = plot_leaks.daily_pass(conn, d0 + 4)
        p2 = plots.get_plot(conn, c2_pid)
        snap2 = (p2["state"], p2["secrecy"], p2["strength"], p2["last_step_min"], p2["detail"], deeds.knowers(conn, plot_keep.begun_deed_id(c2_pid)))
        check("running daily_pass twice for the same day changes nothing", r2 == {"checked": 0, "ripened": 0, "leaks": 0} and snap1 == snap2)
        plots.set_state(conn, c2_pid, "abandoned", now_min=(d0 + 4) * 1440 + 600)

        # 4. 5-day jump replays all 5 days and advances last_leak_day to the last.
        jump_start = (d0 + 10) * 1440 + 360
        jump_pid = plots.create_plot(
            conn, kind="undermine", aim="slander", leader_id="ch_plkp_jldr", target_id="ch_plkp_tgt1",
            court_id=fort_id, started_min=jump_start, ripe_min=jump_start + 4 * 1440,
            detail={"c2_plot": True, "refused": [], "leaks": 0},
        )
        plots.add_member(conn, jump_pid, "ch_plkp_jsup", "supporter", job="", since_min=jump_start + 10)
        base_d = next(
            bd for bd in range(d0 + 20, d0 + 400000)
            if de.h01(f"c2_leak|{jump_pid}|ch_plkp_jsup|{bd + 2}") < 0.02
            and de.h01(f"c2_leak|{jump_pid}|ch_plkp_jsup|{bd + 5}") > 0.90
            and de.h01(f"c2_leak|{jump_pid}|ch_plkp_jldr|{bd + 5}") > 0.90
        )
        plots.save_detail(conn, jump_pid, {"c2_plot": True, "refused": [], "leaks": 0, "last_leak_day": base_d})
        j_res = plot_leaks.daily_pass(conn, base_d + 5)
        jp = plots.get_plot(conn, jump_pid)
        check(
            "5-day jump rolls intermediate days and advances last_leak_day",
            jp is not None and j_res["leaks"] >= 1 and jp["secrecy"] < 100 and jp["detail_obj"].get("last_leak_day") == base_d + 5,
            f"j_res={j_res}, det={jp['detail_obj'] if jp else None}",
        )
        plots.set_state(conn, jump_pid, "abandoned", now_min=(base_d + 5) * 1440 + 600)

        # 5. Member with regard >= 50 who leaks turns informer (Speed of Word).
        _set_opinion(conn, "ch_plkp_irec", "ch_plkp_itgt", 65)
        inf_start = (d0 + 15) * 1440 + 360
        inf_pid = plots.create_plot(
            conn, kind="kill", aim="blade", leader_id="ch_plkp_ildr", target_id="ch_plkp_itgt",
            court_id=fort_id, started_min=inf_start, ripe_min=inf_start + 4 * 1440,
            detail={"c2_plot": True, "refused": [], "leaks": 0},
        )
        plots.add_member(conn, inf_pid, "ch_plkp_irec", "recruit", job="blade", since_min=inf_start + 15)
        leak_d = next(
            ld for ld in range(d0 + 7000, d0 + 12000)
            if de.h01(f"c2_leak|{inf_pid}|ch_plkp_irec|{ld}") < 0.04
            and de.h01(f"c2_leak|{inf_pid}|ch_plkp_ildr|{ld}") > 0.90
        )
        plots.save_detail(conn, inf_pid, {"c2_plot": True, "refused": [], "leaks": 0, "last_leak_day": leak_d - 1})
        inf_res = plot_leaks.daily_pass(conn, leak_d)
        rem_members = {m["cid"] for m in plots.members_of(conn, inf_pid)}
        inf_deed_rows = ph.rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.id", {"d": f"deed_informed_{inf_pid}_ch_plkp_irec"})
        tgt_knows = bool(deeds.via_of(conn, "ch_plkp_itgt", plot_keep.begun_deed_id(inf_pid)))
        check(
            "high-regard leaking recruit turns informer without teleporting target knowledge",
            inf_res["leaks"] == 1 and "ch_plkp_irec" not in rem_members and bool(inf_deed_rows) and not tgt_knows,
            f"res={inf_res}, members={rem_members}, deed={inf_deed_rows}, tgt_knows={tgt_knows}",
        )
        plots.set_state(conn, inf_pid, "abandoned", now_min=leak_d * 1440 + 600)

        # 6. conspirator_directive active while player does not know begun deed, None once he does.
        dir_start = (d0 + 20) * 1440 + 360
        dir_pid = plots.create_plot(
            conn, kind="kill", aim="blade", leader_id="ch_plkp_dldr", target_id=player_id,
            court_id=fort_id, started_min=dir_start, ripe_min=dir_start + 4 * 1440,
            detail={"c2_plot": True, "refused": [], "leaks": 0},
        )
        plots.add_member(conn, dir_pid, "ch_plkp_drec", "recruit", job="blade", since_min=dir_start + 10)
        plots.add_member(conn, dir_pid, "ch_plkp_dsup", "supporter", job="", since_min=dir_start + 20)
        check(
            "conspirator_directive returns _C2_CONSPIRATOR_DIRECTIVE for leader and sworn recruit",
            de.conspirator_directive(conn, "ch_plkp_drec", fort_id) == de._C2_CONSPIRATOR_DIRECTIVE
            and de.conspirator_directive(conn, "ch_plkp_dldr", fort_id) == de._C2_CONSPIRATOR_DIRECTIVE
            and de.conspirator_directive(conn, "ch_plkp_dsup", fort_id) is None,
        )
        deeds.learn(conn, player_id, plot_keep.begun_deed_id(dir_pid), "told", dir_start + 60, queue=False)
        check(
            "conspirator_directive stops once player knows plot begun deed",
            de.conspirator_directive(conn, "ch_plkp_drec", fort_id) is None
            and de.conspirator_directive(conn, "ch_plkp_dldr", fort_id) is None,
        )
    finally:
        ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    run_probe()
    print(f"\nplot_leaks_probe: {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
