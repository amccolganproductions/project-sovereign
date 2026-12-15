"""Epic C Phase C2 Part 5: the plots in the keep, END TO END over HTTP (no browser, SOVEREIGN_NO_LLM=1).

Two real uvicorn servers on world copies (scenario_harness.ScenarioServer, never port 8000). Plots are staged
through the REAL modules (plots.create_plot, plot_recruit.apply_recruit_answer) on the copy BEFORE the boot; the
player then acts only through the real doors: /api/dev/teleport (the stage), /api/act bolt_door (the lord's own
chip), /api/end-scene (sleep), /api/tick and /api/idle/pulse.

  World A  1. a ripe ('kill','blade') plot with the night ambush armed: sleep -> WOKEN into the fight at the
              ambush minute (surprise 'a', meta.plot_id), wake note first and not again on the next pulse, alive.
  World B  3. an informer's refuse-and-tell: the lord does not know at once; her word reaches him on real feet.
           2. the same armed plot, the chamber bolted from within: the night passes, scratched-bolt note, no fight.
           4. several days over /api/end-scene: plot_leaks runs once per day (last_leak_day -> the last day) and a
              brewing plot ripens after its ripe_min.

A scenario that cannot run on this world says SKIP with the reason; it never passes vacuously.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []
SKIPPED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def skip(name: str, why: str) -> None:
    SKIPPED.append(name)
    print(f"SKIP {name} - cannot run on this world: {why}", flush=True)


def _wake_note() -> str:
    from db import plot_strike
    return plot_strike.WAKE_AMBUSH_NOTE


def _stage(work_dir: str, fn):
    """Open the world copy with the real engines wired, run fn(conn, ph) and close it again (the server boots after)."""
    from db import conditions, deeds, door_state, fight, plots
    from db import probe_harness as ph
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        conditions.configure(conn)
        door_state.ensure_column(conn)
        fight.configure(conn)
        return fn(conn, ph)
    finally:
        ph.close_world(db, conn)


def _fort_cast(conn, ph, pid: str, fort: str, want: int) -> list[str]:
    """Adult, living, non-placeholder souls resident in the lord's own fort (never him, never his page)."""
    from db import plot_strike
    rows = ph.rows(conn, """
        MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
        WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false
          AND coalesce(c.is_placeholder, false) = false AND c.id <> $pid
          AND coalesce(c.serves_cid, '') <> $pid AND NOT 'Player' IN c.roles
        RETURN DISTINCT c.id ORDER BY c.id LIMIT 80""", {"fid": fort, "pid": pid})
    out = []
    for (cid,) in rows:
        info = plot_strike._char_info(conn, cid, 0)
        if info and info["adult"] and info["alive"]:
            out.append(str(cid))
        if len(out) >= want:
            break
    return out


def _chamber_candidates(conn, ph, fort: str) -> list[tuple[str, list[str]]]:
    """Rooms of the fort the lord can bar from inside: [(room, [exits whose bar hangs on this side])]."""
    from db import door_locks
    rooms = sorted({str(r[0]) for r in (
        ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                      "WHERE r.type = 'Room' RETURN r.id", {"f": fort})
        + ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) "
                        "WHERE r.type = 'Room' RETURN r.id", {"f": fort}))})
    out = []
    for room in rooms:
        exits = door_locks._room_exits(conn, room)
        mine = [str(o) for o, _is_rm, _lk in exits if door_locks.bar_side(conn, room, o) == room]
        if exits and mine and len(mine) == len(exits):      # every door of it can be barred from within
            row = door_locks._room_row(conn, room)
            owned = bool(((row or {}).get("blob") or {}).get("owner_cids"))
            out.append((owned, room, mine))
    # a chamber nobody else owns first: an owner abed inside would bar the leader herself (the night bar), which is
    # a different lesson from the one these scenarios teach
    return [(room, mine) for _o, room, mine in sorted(out)]


def _pick_chamber(conn, ph, fort: str, pid: str, leader: str, night_min: int, *, need_bolt_foils: bool):
    """-> (room, bar_exits, insider_needed) or None. The dry run is plot_strike's own read-only door verdict:
    the chamber must let the leader pass unbolted (so a bolted night is foiled BY THE BOLT, a control), and with
    every bar down must refuse him."""
    from db import door_state, plot_strike as ps
    fallback = None
    for room, mine in _chamber_candidates(conn, ph, fort):
        open_ok, why = ps._can_breach_room(conn, "dry_run", room, [leader], [leader], {pid: room}, night_min,
                                           fort_id=fort, roll=False)
        if need_bolt_foils:
            if not (open_ok and why == "open"):      # not "lockpick_possible": that one is a roll at the real strike
                continue
            for o in mine:
                door_state.set_state(conn, o, room, "bolted", pid, room, night_min)
            shut_ok, _w = ps._can_breach_room(conn, "dry_run", room, [leader], [leader], {pid: room}, night_min,
                                              fort_id=fort, roll=False)
            door_state.clear_into(conn, room)
            if not shut_ok:
                return (room, mine, False)
        else:
            if open_ok and why == "open":
                return (room, mine, False)
            if fallback is None:
                fallback = (room, mine, True)     # a plotter already inside the room opens it (insider_in_room)
    return fallback


def _create_blade_plot(conn, fort: str, leader: str, pid: str, now_abs: int) -> str:
    from db import plots
    return plots.create_plot(
        conn, kind="kill", aim="blade", leader_id=leader, target_id=pid, court_id=fort,
        started_min=now_abs - 6 * 1440, ripe_min=now_abs - 1440, state="ripe",
        detail={"c2_plot": True, "refused": [], "leaks": 0, "armed_night_ambush": True}, record_deed=True) or ""


def _setup_clock(conn, minute_of_day: int) -> int:
    conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": int(minute_of_day)})
    from db import drama_engine
    return int(drama_engine.now_abs(conn))


def _read_plot(work_dir: str, plot_id: str) -> dict:
    from db import plots
    return _stage(work_dir, lambda conn, ph: plots.get_plot(conn, plot_id) or {})


# ---------------------------------------------------------------------------------------------------------------
def world_a(src_db: str, root: str) -> None:
    from db import scenario_harness as sh
    work = os.path.join(root, "world_a")
    sh.copy_world(src_db, work)

    def stage(conn, ph):
        pid, fort = ph.world_ids(conn)
        cast = _fort_cast(conn, ph, pid, fort, 3)
        if not cast:
            return None
        now_abs = _setup_clock(conn, 21 * 60)
        night = (now_abs // 1440) * 1440 + 23 * 60
        pick = _pick_chamber(conn, ph, fort, pid, cast[0], night, need_bolt_foils=False)
        if not pick:
            return None
        plot_id = _create_blade_plot(conn, fort, cast[0], pid, now_abs)
        return {"pid": pid, "fort": fort, "leader": cast[0], "room": pick[0], "insider": pick[2], "plot": plot_id}

    st = _stage(work, stage)
    if not st or not st["plot"]:
        skip("scenario 1 (ripe blade plot wakes the sleeping lord into the fight)", "no fort cast / chamber / plot")
        return
    print(f"[scenario 1] leader={st['leader'][:8]} chamber={st['room']} insider={st['insider']} plot={st['plot'][:8]}", flush=True)

    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        server.room()                       # the world places its souls on the first room read
        tp = server.get(f"/api/dev/teleport/{st['room']}")
        if st["insider"]:
            server.get(f"/api/dev/place/{st['leader']}/{st['room']}")
        where = server.get(f"/api/dev/where/{st['pid']}")
        if not tp.get("ok") or where.get("room") != st["room"]:
            skip("scenario 1", f"cannot stand the lord in the chamber ({tp} / {where.get('room')})")
            return
        res = server.post("/api/end-scene", {}, timeout=120.0)
        events = [str(e) for e in (res.get("events") or [])]
        fight = res.get("fight") or {}
        woke = int(res.get("woke_at") if res.get("woke_at") is not None else -1)
        check("1a /api/end-scene sleep: woken_by_ambush true", res.get("woken_by_ambush") is True, str(res)[:300])
        check("1b the fight state: surprise 'a' and meta.plot_id is the plot",
              fight.get("surprise") == "a" and (fight.get("meta") or {}).get("plot_id") == st["plot"], str(fight)[:300])
        check("1c the clock stopped at the ambush minute, in the night hours (not the 08:00 morning)",
              woke >= 22 * 60 or woke < 5 * 60, f"woke_at={woke}")
        check("1d the wake note leads the events, once", bool(events) and events[0] == _wake_note()
              and events.count(_wake_note()) == 1, str(events))
        pulse = server.pulse(1)
        pulse_text = json.dumps(pulse.get("events") or [])
        check("1e the next pulse does NOT repeat the wake note", _wake_note() not in pulse_text, pulse_text[:300])
        check("1f the pulse carries the open fight and refresh (spec Part 4: the client opens its fight UI)",
              bool(pulse.get("fight")) and pulse.get("refresh") is True,
              f"fight={bool(pulse.get('fight'))} refresh={pulse.get('refresh')} keys={list(pulse.keys())}")
    plot = _read_plot(work, st["plot"])

    def alive(conn, ph):
        return ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": st["pid"]})[0][0]
    check("1g the player is alive and the plot struck (never killed asleep)",
          not _stage(work, alive) and plot.get("state") in ("struck", "exposed", "succeeded"),
          f"state={plot.get('state')}")


# ---------------------------------------------------------------------------------------------------------------
def world_b(src_db: str, root: str) -> None:
    from db import deeds, plot_keep, plot_recruit, plots
    from db import scenario_harness as sh
    work = os.path.join(root, "world_b")
    sh.copy_world(src_db, work)

    def stage(conn, ph):
        pid, fort = ph.world_ids(conn)
        cast = _fort_cast(conn, ph, pid, fort, 6)
        if len(cast) < 5:
            return None
        l2, l3, a3, l4, t4 = cast[:5]
        now_abs = _setup_clock(conn, 19 * 60)
        night = (now_abs // 1440) * 1440 + 23 * 60
        pick = _pick_chamber(conn, ph, fort, pid, l2, night, need_bolt_foils=True)
        chain = ph.fort_room_chain(conn, fort, want=3) or []
        out = {"stand": chain[0] if chain else "", "pid": pid, "fort": fort, "l2": l2, "l3": l3, "a3": a3, "l4": l4, "t4": t4,
               "day0": now_abs // 1440, "pick": pick, "plot2": "", "plot3": "", "plot4": "", "inform": None}
        if pick:
            out["plot2"] = _create_blade_plot(conn, fort, l2, pid, now_abs)
        # scenario 3: l3 plots against the lord; a3 is asked, and tells (the real apply_recruit_answer)
        out["plot3"] = plots.create_plot(
            conn, kind="kill", aim="poison", leader_id=l3, target_id=pid, court_id=fort,
            started_min=now_abs - 1440, ripe_min=now_abs + 12 * 1440, state="brewing",
            detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True) or ""
        if out["plot3"]:
            # her heart decides, as the voiceless understudy reads it (plot_recruit.resolve_recruit_mechanical):
            # she loves the lord and cannot abide the plotter -> she tells
            for rel, a, b, score in (("OPINION_OF", a3, pid, 100), ("OPINION_OF", a3, l3, -100),
                                     ("TRUST_OF", a3, l3, -100), ("FEAR_OF", a3, l3, 0)):
                conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{rel}]->(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
                conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) CREATE (x)-[:{rel} {{score: $s}}]->(y)",
                             {"a": a, "b": b, "s": score})
            out["begun3"] = plot_keep.begun_deed_id(out["plot3"])
            out["known_at_stage"] = deeds.via_of(conn, pid, out["begun3"]) or ""
        # scenario 4: a brewing NPC-vs-NPC plot that must ripen in about a day and a half, with no leak cursor yet
        out["plot4"] = plots.create_plot(
            conn, kind="kill", aim="poison", leader_id=l4, target_id=t4, court_id=fort,
            started_min=now_abs - 2 * 1440, ripe_min=now_abs + 1440 + 600, state="brewing",
            detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True) or ""
        return out

    st = _stage(work, stage)
    if not st:
        for n in ("scenario 3 (informer)", "scenario 2 (bolted door)", "scenario 4 (daily pass)"):
            skip(n, "fewer than five adult fort residents")
        return
    print(f"[world B] plots: blade={st['plot2'][:8]} poison={st['plot3'][:8]} npc={st['plot4'][:8]}", flush=True)

    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        server.room()                       # the world places its souls on the first room read
        stand = st.get("stand") or (st["pick"] or (None,))[0]
        if stand:                           # the lord stands in a known room, as a lord in play does
            server.get(f"/api/dev/teleport/{stand}")

        # ---- scenario 3: the informer's word travels on feet --------------------------------------------------
        if not st["plot3"]:
            skip("scenario 3 (informer)", "could not stage the plot")
        else:
            check("3a at the staging the lord holds no knowledge of the plot", st["known_at_stage"] == "",
                  f"via={st['known_at_stage']!r}")

            def where(cid: str):
                return server.get(f"/api/dev/where/{cid}").get("room")
            # crime-flow B2: the New Year revel now runs 17:30-20:30 and holds the hall (a beat pin), so an
            # informer asked at 19:00 is held at the feast and goes only when it lets out (her word waits:
            # idle_engine._abort_search -> _informer_word_if_lost). Spend the lord's time past it first, so
            # this scenario tests the walk on her feet, not the feast.
            server.tick(95)
            lord_room = where(st["pid"])
            # the plotter asks (the real idle verb on the probe lever); the realm has no voice, so the understudy
            # answers for the asked soul from her heart: she tells, and sets out for the lord on her own feet
            server.nudge(st["l3"], "recruit", target_cid=st["a3"])
            first = where(st["a3"])
            check("3b right after her telling the lord has not been told: she is not yet at his side (no notice)",
                  bool(first) and first != lord_room, f"informer={first} lord={lord_room}")
            # She is looked for at EVERY step of the clock, not only after the whole tick+pulse: where the lord has
            # another petitioner at hand she "waits" at his door, on no beat that pins her feet, and the keep's
            # placement pass may send her home within the same pulse - the arrival is real but a coarse poll
            # misses it (the 3d flake on a world whose lord stood with a live approach pending).
            arrived, ticks = False, 0
            while ticks < 180 and not arrived:
                server.tick(1)
                arrived = where(st["a3"]) == where(st["pid"])
                if not arrived:
                    server.pulse(1, gap_s=1.8)
                    arrived = where(st["a3"]) == where(st["pid"])
                ticks += 1
            print(f"[scenario 3] informer reached the lord's room: {arrived} after {ticks} minutes", flush=True)
            st["arrived3"] = arrived

        # ---- scenario 2: the chamber bolted from within ---------------------------------------------------------
        room2 = None
        if not st["pick"] or not st["plot2"]:
            skip("scenario 2 (bolted door foils the night blade)", "no chamber whose bolt foils the leader on this world")
        else:
            room, bars, _ins = st["pick"]
            room2 = room
            tp = server.get(f"/api/dev/teleport/{room}")
            bolted = []
            for other in bars:
                r = server.post("/api/act", {"act": "bolt_door", "door_to": other}, timeout=60.0)
                bolted.append(bool(r.get("ok")))
            if not tp.get("ok") or not all(bolted):
                skip("scenario 2", f"cannot bolt the chamber from within (teleport={tp}, bolts={bolted})")
            else:
                res = server.post("/api/end-scene", {}, timeout=120.0)
                events = [str(e) for e in (res.get("events") or [])]
                from db import plot_strike
                check("2a bolted chamber: the sleep runs to morning, woken_by_ambush false, no fight",
                      res.get("woken_by_ambush") is False and not res.get("fight") and int(res.get("woke_at", -1)) == 480,
                      str(res)[:300])
                check("2b the scratched-bolt note is in the events", plot_strike.BLOCKED_DOOR_NOTE in events, str(events))
                pulse = server.pulse(1)
                check("2c no fight follows on the pulse", not pulse.get("fight"))

        # ---- scenario 4: several days over the real sleep ---------------------------------------------------------
        sleeps = 0
        for _ in range(3):
            r = server.post("/api/end-scene", {}, timeout=120.0)
            if r.get("success"):
                sleeps += 1
        st["sleeps"] = sleeps
        clock = server.room() or {}
        print(f"[world B] clock after the nights: {clock.get('current_date') or clock.get('date')} sleeps={sleeps}", flush=True)

    # ---- read the world back (the server has shut down and checkpointed) ------------------------------------------
    def readback(conn, ph):
        g = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]
        fin_day = g[0].toordinal() if hasattr(g[0], "toordinal") else None
        p4 = plots.get_plot(conn, st["plot4"]) if st["plot4"] else None
        p2 = plots.get_plot(conn, st["plot2"]) if st["plot2"] else None
        knows = deeds.via_of(conn, st["pid"], st["begun3"]) if st.get("begun3") else ""
        p3 = plots.get_plot(conn, st["plot3"]) if st["plot3"] else None
        a3_knows = deeds.via_of(conn, st["a3"], st["begun3"]) if st.get("begun3") else ""
        return {"fin_day": fin_day, "p4": p4, "p2": p2, "knows": knows, "p3": p3, "a3_knows": a3_knows}

    rb = _stage(work, readback)
    if st["plot3"]:
        refused = (rb["p3"] or {}).get("detail_obj", {}).get("refused") or []
        check("3c the asked soul refused the plot and holds the deed herself (the understudy read her heart: informed)",
              st["a3"] in refused and bool(rb["a3_knows"]), f"refused={refused} a3_via={rb['a3_knows']!r}")
        if not st.get("arrived3"):
            check("3d the informer reached the lord on her own feet", False, "she never reached his room in 180 minutes")
        else:
            check("3d she reached him, and NOW the lord holds KNOWS_DEED on the begun deed (speed of word)",
                  bool(rb["knows"]), f"via={rb['knows']!r}")
    if st["plot2"] and rb["p2"] and st["pick"]:
        d2 = rb["p2"].get("detail_obj") or {}
        if rb["p2"].get("state") in ("ripe", "brewing") or st["pick"]:
            check("2d the foiled blade plot disarmed itself and did not strike", not d2.get("armed_night_ambush")
                  and rb["p2"].get("state") != "struck", f"state={rb['p2'].get('state')} detail={d2}")
    if not st["plot4"] or not rb["p4"] or st.get("sleeps", 0) < 3 or rb["fin_day"] is None:
        skip("scenario 4 (daily pass over several days)", f"plot={bool(st['plot4'])} sleeps={st.get('sleeps')}")
    else:
        d4 = rb["p4"].get("detail_obj") or {}
        last = d4.get("last_leak_day")
        check("4a plot_leaks ran each day: last_leak_day reached the last day crossed",
              last is not None and int(last) == int(rb["fin_day"]) and int(rb["fin_day"]) - st["day0"] >= 3,
              f"last_leak_day={last} final_day={rb['fin_day']} day0={st['day0']}")
        check("4b the brewing plot became ripe after its ripe_min (or went on to a later state)",
              rb["p4"].get("state") not in ("brewing", ""), f"state={rb['p4'].get('state')}")


def main() -> int:
    from db import probe_harness as ph
    src = ph.resolve_src_db(_BACKEND)
    if not os.path.exists(src):
        check("source world exists", False, f"missing {src}")
        return 1
    root = tempfile.mkdtemp(prefix="plot_keep_live_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    t0 = time.monotonic()
    try:
        world_a(src, root)
        world_b(src, root)
    except Exception as exc:     # a scenario crash is a FAIL, never silence
        import traceback
        traceback.print_exc()
        check("scenarios ran to the end", False, repr(exc))
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped ({time.monotonic() - t0:.0f}s)", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
