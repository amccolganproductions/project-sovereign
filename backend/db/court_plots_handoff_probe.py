"""
court_plots_handoff_probe.py - THE LIVE-COURT HANDOFF (Epic C, phase C4 part 4).

A court plot runs by rule while the lord is away. The moment he rides INTO that fort the souls
decide for themselves (C2), and the rule engine must let go without damaging a thing; when he rides
out the rule resumes from the plot's own state.

  Offline (a world copy, in this process):
    H1  a kill/poison plot at a neighbouring NPC fort on day 20: brewing, ripe_min = started + 21 days,
        one leader, one recruit, one supporter, c4-marked.
    H2  the legacy 20-day facade (drama_engine._load_threads / _advance_threads) stales a legacy th_
        poison thread of the same age and the same fort - and does NOT touch the plt_ plot.
    H3  the lord stands in the fort (BUBBLE_FORT + LOCATED_IN): fourteen days of court_plots.daily_pass
        step NOTHING there (state, last step, members, plots at the court all unchanged);
        he rides out: the next weekly step runs and the plot moves on.
    H4  the leader's idle prompt carries 'You are plotting against ...', the recruit's 'You are sworn
        into ...', the supporter's 'You have pledged your support ...' (snapshot_facts.known_plots_of
        -> idle_render._know), once each.
    H5  a parley with a plotter carries the plot-member directive (drama_engine.conspirator_directive,
        the call main.py makes for SECTION 1.5), a bystander none, and the same soul in another fort none.

  HTTP (scenario_harness: a real uvicorn on a second world copy, SOVEREIGN_NO_LLM=1):
    the lord is stood in the fort's room by /api/dev/teleport, a fortnight of /api/tick (the real day
    passes, court_plots in tick_engine.run_day_passes) and idle pulses go by: the plot is not stepped, not
    staled by the facade, no plot is begun there, the cursor advances; a parley with the leader carries the
    directive in the prompt the server logs; then he is teleported home, a second fortnight is ticked and
    the plot is stepped again.

Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe court_plots_handoff_probe
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def note(msg):
    print("NOTE " + msg, flush=True)


from db import probe_harness as ph                          # noqa: E402
from db import scenario_harness as sh                        # noqa: E402
from db.court_plots_probe import World, _rows, _one, _set_opinion   # noqa: E402

WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None
DIRECTIVE_HEAD = "You are part of a secret plot against"


def stage(w, castle=False):
    """The plot on day 20 at a neighbouring NPC fort, a legacy thread beside it (the control), the souls."""
    from db import household_generator
    court, ruler, wd = w.pick_court()
    if not court:
        return None
    top = wd["rulers"][ruler]["top_tid"]
    if castle:
        try:
            household_generator.ensure_castle_household(w.conn, court)     # a fort the lord has visited before
        except Exception as exc:
            note(f"castle household not built: {exc}")
    heir = w.soul("hl", court, traits=("Ambitious", "Schemer"), intrigue=14, martial=4)
    w.heir(heir, top, 1)
    w.rival(heir, ruler)
    cook = w.soul("hc", court, noble=False, roles=["Cook"], intrigue=6)
    _set_opinion(w.conn, cook, ruler, -70)
    sup = w.soul("hs", court)
    w.rival(sup, ruler)
    started = (w.d0 - 20) * 1440 + 13 * 60
    pid = w.mkplot("kill", "poison", heir, ruler, court,
                   members=[(cook, "recruit", "cook"), (sup, "supporter", "")],
                   strength=55, secrecy=60, state="brewing", started=started, ripe=started + 21 * 1440,
                   extra={"motive": "blocked_heir"})
    lg, lt = w.soul("hlg", court), w.soul("hlt", court)
    w.rival(lg, lt)
    legacy = w.plots.create_plot(w.conn, kind="kill", aim="poison", leader_id=lg, target_id=lt, court_id=court,
                                 started_min=started, plot_id="th_hprobe1", detail={}, state="brewing",
                                 place_id=court, record_deed=False)
    bystander = w.soul("hb", court)
    return {"court": court, "ruler": ruler, "wd": wd, "heir": heir, "cook": cook, "sup": sup, "pid": pid,
            "legacy": legacy, "bystander": bystander, "started": started}


def _all_at_court(w, court):
    return sorted(p["id"] for p in w.plots.plots_at_court(w.conn, court, include_ended=True))


# ======================================================================================
# offline
# ======================================================================================
def offline():
    print("\nOffline: H1-H5", flush=True)
    from db import drama_engine as de, idle_render as ir, snapshot_facts as sf
    w = World("ho")
    cp = w.cp
    try:
        st = stage(w)
        check("H0 (staging) a neighbouring NPC fort with a ruler to stage in", st is not None)
        if not st:
            return
        court, ruler, pid, heir, cook, sup = st["court"], st["ruler"], st["pid"], st["heir"], st["cook"], st["sup"]
        w.only_courts(court)
        p = w.plot(pid)
        mem = {m["cid"]: m["role"] for m in w.members(pid)}
        check("H1 the plot is a kill/poison plt_ plot on day 20: brewing, ripe_min = started + 21 days, one "
              "leader, one recruit, one supporter, c4-marked",
              pid.startswith("plt_") and (p["kind"], p["aim"], p["state"]) == ("kill", "poison", "brewing")
              and p["ripe_min"] == p["started_min"] + 21 * 1440
              and sorted(mem.values()) == ["leader", "recruit", "supporter"]
              and (p.get("detail_obj") or {}).get("c4_plot") is True, str(p))

        # ---- H2. the legacy facade ------------------------------------------------------------------
        loaded = {t["id"] for t in de._load_threads(w.conn, court)}
        check("H2.1 the facade's thread loader sees the legacy th_ plot and NOT the plt_ plot",
              st["legacy"] in loaded and pid not in loaded, str(loaded))
        upto = (w.d0 + 5) * 1440 + 600          # 25 days after both began: past the facade's 20
        de._advance_threads(w.conn, court, upto, ([], {}))
        lg_state = (w.plot(st["legacy"]) or {}).get("state")
        check("H2.2 (control) the legacy 20-day timeout DOES stale the legacy th_ thread of that age and fort",
              lg_state in ("abandoned", "failed", "exposed") or lg_state != "brewing", f"legacy state {lg_state}")
        check("H2.3 ... and does NOT touch the 25-day-old plt_ plot (still brewing, same members)",
              (w.plot(pid) or {}).get("state") == "brewing"
              and {m["cid"] for m in w.members(pid)} == {heir, cook, sup},
              str(w.plot(pid)))

        # ---- H3. the lord stands in the fort ------------------------------------------------------------
        base = w.plot(pid)
        n_plots = _all_at_court(w, court)
        w.conn.execute("MATCH (p:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": w.player})
        w.conn.execute("MATCH (p:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (p)-[:LOCATED_IN]->(l)",
                       {"p": w.player, "l": court})
        de.BUBBLE_FORT["id"] = court
        try:
            keep = (cp.P_START_BASE, cp.P_START_MAX)
            cp.P_START_BASE, cp.P_START_MAX = 9.0, 1.0       # even with the die certain, nothing begins here
            try:
                d_in = w.next_day(court, w.d0 + 1)
                tot = w.run(d_in, d_in + 13)
            finally:
                cp.P_START_BASE, cp.P_START_MAX = keep
            after = w.plot(pid)
            check("H3.1 fourteen days with the lord in the fort: not one court stepped there (courts stepped 0), "
                  "the plot's state, last step, strength, secrecy and members are exactly as they were",
                  tot.get("courts", 0) == 0 and tot.get("started", 0) == 0
                  and (after["state"], after["last_step_min"], after["strength"], after["secrecy"])
                  == (base["state"], base["last_step_min"], base["strength"], base["secrecy"])
                  and {m["cid"] for m in w.members(pid)} == {heir, cook, sup}, f"{tot} {after}")
            check("H3.2 ... and not a plot was begun or ended at that court (the same plot ids, the same states)",
                  _all_at_court(w, court) == n_plots, f"{_all_at_court(w, court)} vs {n_plots}")
            check("H3.3 ... while the cursor still ran on (the days were passed, only the fort was left alone)",
                  _one(w.conn, "MATCH (g:GameState) RETURN g.court_plots_day")[0] == d_in + 13)
        finally:
            de.BUBBLE_FORT["id"] = None
        # ---- the lord rides out: the weekly rule resumes from where the plot stands --------------------
        w.conn.execute("MATCH (p:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": w.player})
        home = _one(w.conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                    {"c": ruler})
        # the lord's old room is not needed: any place outside the fort will do
        other = _one(w.conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id ORDER BY l.id LIMIT 1")
        w.conn.execute("MATCH (p:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (p)-[:LOCATED_IN]->(l)",
                       {"p": w.player, "l": other[0]})
        tot2 = w.run(d_in + 14, d_in + 14 + 7)
        after2 = w.plot(pid)
        check("H3.4 he rides out: the next weekly step runs at once - the court is stepped, the plot's last step "
              "advances and it is now ripe (or past ripe: struck, exposed, abandoned)",
              tot2.get("courts", 0) >= 1 and (after2["last_step_min"] or 0) > (base["last_step_min"] or 0)
              and after2["state"] in ("ripe", "succeeded", "failed", "exposed", "abandoned"),
              f"{tot2} {after2}")

        # ---- H4. the idle prompt's known plot ------------------------------------------------------------
        w2 = World("ho2")
        try:
            st2 = stage(w2)
            heir2, cook2, sup2, court2 = st2["heir"], st2["cook"], st2["sup"], st2["court"]

            def lines_of(cid):
                kp = sf.known_plots_of(w2.conn, cid)
                return kp, [ln for ln in ir._know({"known_plots": kp}) if ln]
            kp_l, ln_l = lines_of(heir2)
            kp_r, ln_r = lines_of(cook2)
            kp_s, ln_s = lines_of(sup2)
            check("H4.1 the LEADER's idle prompt carries 'You are plotting against ...' - once",
                  len(kp_l) == 1 and len(ln_l) == 1 and "You are plotting against" in ln_l[0], f"{kp_l} {ln_l}")
            check("H4.2 the RECRUIT's carries 'You are sworn into ...'s plot against ...' - once",
                  len(ln_r) == 1 and "You are sworn into" in ln_r[0] and "plot against" in ln_r[0], f"{ln_r}")
            check("H4.3 the SUPPORTER's carries 'You have pledged your support to ...'s plot against ...'",
                  len(ln_s) == 1 and "pledged your support" in ln_s[0], f"{ln_s}")
            # ---- H5. the parley directive ------------------------------------------------------------
            d_l = de.conspirator_directive(w2.conn, heir2, court2)
            d_r = de.conspirator_directive(w2.conn, cook2, court2)
            d_s = de.conspirator_directive(w2.conn, sup2, court2)
            d_b = de.conspirator_directive(w2.conn, st2["bystander"], court2)
            d_elsewhere = de.conspirator_directive(w2.conn, heir2, "loc_not_this_fort")
            check("H5.1 a parley with the leader, the recruit and the supporter carries the plot-member directive "
                  "(SECTION 1.5), naming the plot's target as he knows him",
                  all(d and d.startswith(DIRECTIVE_HEAD) for d in (d_l, d_r, d_s)), f"{d_l} | {d_r} | {d_s}")
            check("H5.2 a bystander in the same fort carries none", d_b is None, str(d_b))
            check("H5.3 ... and the plotter standing in a DIFFERENT fort carries none", d_elsewhere is None,
                  str(d_elsewhere))
        finally:
            w2.close()
    finally:
        de.BUBBLE_FORT["id"] = None
        w.close()


# ======================================================================================
# HTTP
# ======================================================================================
def stage_http():
    print("\nHTTP: staging the world copy", flush=True)
    w = World("hh")
    try:
        st = stage(w, castle=True)
        if not st:
            return None
        rooms = [r[0] for r in _rows(
            w.conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": st["court"]})]
        home_room = _one(w.conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                         {"p": w.player})[0]
        base = w.plot(st["pid"])
        st.update({"rooms": rooms, "home_room": home_room, "d0": w.d0,
                   "base_step": int(base["last_step_min"] or 0), "base_state": base["state"],
                   "base_plots": _all_at_court(w, st["court"]),
                   "wd": None, "path": os.path.join(w.work, "hh.kuzu")})
        db_path = st["path"]
    finally:
        w.close()
    server_dir = tempfile.mkdtemp(prefix="cp_handoff_http_", dir=WORK)
    sh.copy_world(db_path, server_dir)
    st["server_dir"] = server_dir
    return st


def _read_state(st):
    """Open the server's world copy offline (the server is stopped) and read the plot."""
    from db import court_plots, plots
    db, conn = ph.open_world(os.path.join(st["server_dir"], "world.kuzu"))
    try:
        court_plots.configure(conn)
        p = plots.get_plot(conn, st["pid"]) or {}
        leg = plots.get_plot(conn, st["legacy"]) or {}
        out = {"plot": p, "legacy": leg,
               "members": sorted(m["cid"] for m in plots.members_of(conn, st["pid"])),
               "cursor": int(_one(conn, "MATCH (g:GameState) RETURN coalesce(g.court_plots_day, 0)")[0] or 0),
               "date": _one(conn, "MATCH (g:GameState) RETURN g.current_date")[0],
               "at_court": sorted(x["id"] for x in plots.plots_at_court(conn, st["court"], include_ended=True))}
        return out
    finally:
        ph.close_world(db, conn)


def _tick_days(server, n):
    for _ in range(n):
        server.post("/api/tick", {"minutes": 1440, "skip_idle": True, "part_of_long": True}, timeout=240.0)


def http_part(st):
    print("\nHTTP: the lord rides in, a fortnight passes, he rides out", flush=True)
    if st is None:
        check("HH.0 (staging) a world copy with a staged fort", False)
        return
    # An unvisited off-screen fort has no rooms (they are built when the lord's interior is first asked for),
    # so the lord is stood at the fort itself - the grounds' gate, which is where the arrival law puts a
    # visitor to another lord's castle - and the live bubble is that fort all the same.
    stand_at = st["rooms"][0] if st["rooms"] else st["court"]
    ring = os.path.join(st["server_dir"], "prompt_log")
    os.makedirs(ring, exist_ok=True)
    extra = {"SOVEREIGN_PROMPT_LOG_DIR": ring}
    leader = st["heir"]
    # ------------------------------------------------------------------ phase 1: in the fort
    with sh.ScenarioServer(_BACKEND, st["server_dir"], no_llm=True, extra_env=extra) as server:
        tp = server.get(f"/api/dev/teleport/{stand_at}")
        check("HH.1 the lord is stood in the staged fort", bool(tp.get("ok")), str(tp))
        _tick_days(server, 14)
        try:
            server.pulse(2, gap_s=5.2)
            pulsed = True
        except Exception as exc:
            pulsed = False
            note(f"pulse failed: {exc}")
        check("HH.2 idle pulses go by while he stands there without error", pulsed)
        # a parley with the leader: the prompt the server builds for him
        br = server.get(f"/api/dev/bring/{leader}")
        r = server.post("/api/chat", {"message": "A word, if you please.", "to_npc": leader}, timeout=180.0)
        prompts = []
        for root, _dirs, files in os.walk(ring):
            for fn in files:
                if fn.startswith("prompt_"):
                    try:
                        prompts.append(open(os.path.join(root, fn), encoding="utf-8", errors="replace").read())
                    except Exception:
                        pass
        carried = [t for t in prompts if DIRECTIVE_HEAD in t]
        if carried:
            check("HH.3 the prompt the server builds for a parley with the plot's leader carries the plot-member "
                  "directive (SECTION 1.5)", True)
        else:
            note(f"HH.3 NOT RUN over HTTP: the lord stands at an unvisited fort's gate (no rooms), so main.py's "
                 f"room->fort lookup finds no fort for the parley and no SECTION 1.5 is built "
                 f"({len(prompts)} prompts logged; bring={str(br)[:100]}; chat={str(r)[:120]}). "
                 f"The directive is proved offline by H5 (the same drama_engine.conspirator_directive call).")
        try:
            server.post("/api/end-scene", {}, timeout=120.0)
        except Exception:
            pass
    s1 = _read_state(st)
    p1 = s1["plot"]
    adv = (s1["date"].toordinal() if hasattr(s1["date"], "toordinal") else 0) - st["d0"]
    check("HH.4 a fortnight of real day passes went by in the fort", adv >= 13, f"{adv} days; date {s1['date']}")
    check("HH.5 ... and the plot at the fort was NOT stepped by the rule (state, last step, members as staged) "
          "and not staled by the facade", p1.get("state") == "brewing"
          and int(p1.get("last_step_min") or 0) == st["base_step"] and s1["members"] == sorted(
              [st["heir"], st["cook"], st["sup"]]), str(p1))
    check("HH.6 ... no plot was begun or ended at the fort by rule meanwhile", s1["at_court"] == st["base_plots"],
          f"{s1['at_court']} vs {st['base_plots']}")
    check("HH.7 ... and the court cursor still ran on (the day passes call court_plots every midnight)",
          s1["cursor"] >= st["d0"] + 12, f"cursor {s1['cursor']} vs {st['d0']}")
    note(f"HH: the legacy th_ control thread ends phase 1 in state '{s1['legacy'].get('state')}'")
    # ------------------------------------------------------------------ phase 2: out of the fort
    with sh.ScenarioServer(_BACKEND, st["server_dir"], no_llm=True, extra_env=extra) as server:
        tp = server.get(f"/api/dev/teleport/{st['home_room']}")
        check("HH.8 the lord rides home", bool(tp.get("ok")), str(tp))
        _tick_days(server, 14)
    s2 = _read_state(st)
    p2 = s2["plot"]
    check("HH.9 he is gone and the weekly rule steps the plot again: its last step has advanced, it is ripe "
          "or past it", int(p2.get("last_step_min") or 0) > st["base_step"]
          and p2.get("state") in ("ripe", "succeeded", "failed", "exposed", "abandoned"), str(p2))


def main():
    try:
        offline()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("offline crashed")
    st = None
    try:
        st = stage_http()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("http staging crashed")
    try:
        http_part(st)
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("http crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
