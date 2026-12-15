"""Offline probe for Epic C Phase C2 Part 4: the undermine hooks (council vote, withheld dues),
the daily tick call and the sleeping lord's wake hook."""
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
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" - {detail}"))


def run_probe() -> None:
    from db import (
        deeds, door_locks, door_state, feudal_dues, fight, finance_engine, matters,
        placeholder_generator as pg, plot_leaks, plot_strike as ps, plots, probe_harness as ph, purse,
    )
    import tick_engine

    # --- 0. wiring that cannot run offline: the end-scene hooks stand in the source -------------
    main_src = open(os.path.join(_BACKEND, "main.py"), encoding="utf-8").read()
    es = main_src[main_src.index("def post_end_scene"):main_src.index("# ----------------- FastAPI REST Endpoints")]
    check("end-scene calls the night-ambush check and the trigger, and answers woken_by_ambush + fight",
          "check_night_ambush_on_sleep" in es and "trigger_night_ambush" in es
          and '"woken_by_ambush"' in es and '"fight"' in es, "hook missing")
    work = tempfile.mkdtemp(prefix="plot_undermine_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_undermine_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        door_state.ensure_column(conn)
        fight.configure(conn)
        conn.execute("MATCH (g:GameState) SET g.fight_state = '', g.current_mode = 'solo'")
        p_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        player_id = str(p_rows[0][0]) if p_rows else ""
        f_rows = ph.rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' AND r.type = 'Room' "
                               "RETURN f.id, count(r) ORDER BY count(r) DESC, f.id ASC LIMIT 1")
        fort_id = str(f_rows[0][0]) if f_rows else ""
        s_rows = ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id ASC LIMIT 1", {"f": fort_id})
        keep_id = str(s_rows[0][0]) if s_rows else fort_id
        rooms = sorted({str(r[0]) for r in (
            ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id", {"f": fort_id})
            + ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id", {"f": fort_id}))})
        with_exits = [r for r in rooms if door_locks._room_exits(conn, r)]
        chamber_id = with_exits[0] if with_exits else (rooms[0] if rooms else "")
        hall_id = next((r for r in with_exits if r != chamber_id), chamber_id)
        g = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = int(g[0][0].toordinal()) if (g and g[0][0] and hasattr(g[0][0], "toordinal")) else datetime.date(1066, 9, 15).toordinal()
        day_min, night_min = day_ord * 1440 + 14 * 60, day_ord * 1440 + 23 * 60
        dob = datetime.date(1034, 4, 12)
        names = {"lord": "Hugh", "cons": "Gervase", "stranger": "Anselm", "bldr": "Thurstan"}
        specs = [{"char_id": f"ch_pum_{k}", "name": f"probe {n}", "dob": dob, "gender": "Male", "roles": ["Courtier"]}
                 for k, n in names.items()]
        pg.insert_placeholder_chars(conn, specs)
        for sp in specs:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": sp["char_id"]})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": sp["char_id"], "l": keep_id})
        lord, cons, stranger = "ch_pum_lord", "ch_pum_cons", "ch_pum_stranger"

        # --- 1. council vote: a conspirator votes with the plot, even holding the lord dear ------
        plots.create_plot(conn, kind="undermine", aim="council", leader_id=cons, target_id=lord,
                          court_id=fort_id, started_min=day_min - 1440, ripe_min=day_min - 60,
                          state="ripe", detail={"c2_plot": True})
        spec = {"kind": "steward_ask"}
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: 90}]->(b)", {"a": cons, "b": lord})
        v_cons = matters.council_stake_side(conn, lord, "title_probe", spec, cons)
        v_str = matters.council_stake_side(conn, lord, "title_probe", spec, stranger)
        check("council_stake_side: a member of a ripe council plot votes against the lord (before the loyalty bar); a stranger is not bent",
              v_cons == "against" and v_str is None, f"cons={v_cons} stranger={v_str}")

        # --- 2. withheld dues: the payment falls by the mult; the lord hears bare coffers ----------
        sent: list = []
        real_send = ps._send_word_safe
        ps._send_word_safe = lambda conn_, facts, *a, **k: sent.append(list(facts))
        try:
            pair = None
            for (lord_cid,) in ph.rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE coalesce(c.is_dead, false) = false "
                                             "RETURN DISTINCT c.id ORDER BY c.id ASC LIMIT 400"):
                if str(lord_cid) == player_id:
                    continue
                for vt_id, _tier, v_holder in feudal_dues._direct_vassal_titles(conn, str(lord_cid)):
                    if v_holder and str(v_holder) != str(lord_cid) and purse.balance(conn, ("title", vt_id)) > 0:
                        pair = (str(lord_cid), vt_id, str(v_holder))
                        break
                if pair:
                    break
            if not pair:
                check("SKIPPED - no NPC lord with a funded direct vassal on this world", True)
            else:
                d_lord, vt_id, v_holder = pair
                plot_id = plots.create_plot(conn, kind="undermine", aim="dues", leader_id=v_holder, target_id=d_lord,
                                            court_id=fort_id, started_min=day_min - 1440, ripe_min=day_min - 60,
                                            state="succeeded", detail={"c2_plot": True, "dues_active_until_day": day_ord + 90})
                ps.sync_withheld_dues_state(conn, day_ord)
                mult = ps.withheld_dues_mult(conn, v_holder, d_lord, day_ord)
                conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000000", {"t": vt_id})   # well over any reserve
                chest0 = purse.balance(conn, ("title", vt_id))
                res = feudal_dues.ask_aid(conn, d_lord, "knighting", "pum_plot", day_ord)
                chest1 = purse.balance(conn, ("title", vt_id))
                aids = (finance_engine._load_state(conn) or {}).get("plot_withheld_aids") or []
                check("ask_aid: a withholding vassal pays by the mult (leader 0.0: his chest is untouched)",
                      mult == 0.0 and chest1 == chest0,
                      f"mult={mult} chest0={chest0} chest1={chest1} res={res}")
                check("ask_aid records the shortfall against the payer, and no word says plot or conspiracy",
                      any(a.get("payer_cid") == v_holder for a in aids)
                      and not any(re.search(r"plot|conspir", " ".join(f), re.I) for f in sent),
                      f"aids={aids} sent={sent}")
                due = {vt_id: {"liege_tid": "lt_pum", "owed_d": 120, "inst_d": 10}}

                def wh(mult_):
                    return {"relief_due": due, "plot_withheld_dues": {"lt_pum": {f"title:{vt_id}": {"mult": mult_, "until_day": day_ord + 5}}}}
                check("relief_instalments: the withheld mult scales the instalment (10 -> 5; 0.0 skips it)",
                      feudal_dues.relief_instalments({"relief_due": due}) == [(vt_id, "lt_pum", 10)]
                      and feudal_dues.relief_instalments(wh(0.5)) == [(vt_id, "lt_pum", 5)]
                      and feudal_dues.relief_instalments(wh(0.0)) == [], "scaling wrong")
                plots.set_state(conn, plot_id, "abandoned", now_min=day_min)
        finally:
            ps._send_word_safe = real_send

        # --- 3. the daily tick: plot_leaks once per day, not twice on a re-tick -----------------------
        calls: list[int] = []
        sync_calls: list[int] = []
        real_leaks, real_sync = plot_leaks.daily_pass, ps.sync_withheld_dues_state
        plot_leaks.daily_pass = lambda c, d, events=None: calls.append(int(d)) or {}
        ps.sync_withheld_dues_state = lambda c, d: sync_calls.append(int(d))
        tick_engine._conn = conn
        try:
            tick_engine.run_day_passes(day_ord + 1, [])
        finally:
            plot_leaks.daily_pass, ps.sync_withheld_dues_state = real_leaks, real_sync
        check("run_day_passes calls plot_leaks.daily_pass and the withheld-dues sync with today's day",
              calls == [day_ord + 1] and sync_calls == [day_ord + 1], f"{calls} {sync_calls}")
        lp = plots.create_plot(conn, kind="kill", aim="blade", leader_id="ch_pum_bldr", target_id=lord,
                               court_id=fort_id, started_min=(day_ord + 1) * 1440, ripe_min=(day_ord + 40) * 1440,
                               state="brewing", detail={"c2_plot": True})
        r1 = plot_leaks.daily_pass(conn, day_ord + 1, [])
        r2 = plot_leaks.daily_pass(conn, day_ord + 1, [])
        check("plot_leaks.daily_pass on a day it already swept does nothing (no double-run on a re-tick)",
              int(r1.get("checked", 0)) >= 1 and int(r2.get("checked", 0)) == 0, f"{r1} {r2}")
        plots.set_state(conn, lp, "abandoned", now_min=day_min)

        # --- 4. the sleep hook: a barred door only scratches; an armed ambush wakes him into a fight ---
        if not chamber_id:
            check("SKIPPED - no room on this world for the sleep hook", True)
        else:
            blade = plots.create_plot(conn, kind="kill", aim="blade", leader_id="ch_pum_bldr", target_id=player_id,
                                      court_id=fort_id, started_min=day_min - 2880, ripe_min=day_min - 60,
                                      state="ripe", detail={"c2_plot": True, "armed_night_ambush": True})
            locs = {player_id: chamber_id, "ch_pum_bldr": hall_id}
            for other, _rm, _lk in door_locks._room_exits(conn, chamber_id):
                door_state.set_state(conn, other, chamber_id, "bolted", player_id, chamber_id, night_min)
            blk = ps.check_night_ambush_on_sleep(conn, player_id, night_min, night_min + 480, locations=locs)
            check("sleep hook: a bolted door answers blocked, with the scratched-bolt note for the wake narration",
                  isinstance(blk, dict) and blk.get("blocked") is True and ps.BLOCKED_DOOR_NOTE in (blk.get("events") or []), str(blk))
            door_state.clear_into(conn, chamber_id)
            det = dict(plots.get_plot(conn, blade)["detail_obj"])
            det["armed_night_ambush"] = True
            ps._save_detail(conn, blade, det, night_min)
            n2 = night_min + 1440
            chk = ps.check_night_ambush_on_sleep(conn, player_id, n2, n2 + 480, locations=locs)
            if not (isinstance(chk, dict) and chk.get("blocked") is False):
                check("sleep hook: an unbarred, armed ambush is offered", False, str(chk))
            else:
                evs: list = []
                trig = ps.trigger_night_ambush(conn, chk["plot_id"], int(chk["ambush_abs"]), locations=locs,
                                               player_id=player_id, events_out=evs)
                check("sleep hook: the ambush minute lies inside the sleep and the trigger opens a live fight with state",
                      n2 < int(chk["ambush_abs"]) < n2 + 480 and bool(trig.get("ok")) and trig.get("state") is not None
                      and fight.current(conn) is not None and trig.get("note") == ps.WAKE_AMBUSH_NOTE, str(trig))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plot_undermine_probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
