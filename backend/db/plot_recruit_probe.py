"""
EPIC C2 PART 2 - the spoken recruitment scene and the blade ambush, pinned.

  A. THE SCENE: open_scene(tone='recruit', recruit_ctx=...) refuses a minor, is private
     (can_join refuses), is never dressed as a date, bars lovers, carries the plot's
     directives APPENDED to the tone's, whispers its opening when bystanders stand by,
     and a close before a word is spoken defers (nothing refused).
  B. THE ANSWER IS AN ACT: `answer_plot` is offered to the ASKED soul only (never the
     recruiter), only until an answer is recorded; its line is said only then. The asked
     soul's committed turn joins / refuses / warns through the real scene; a talk that
     ends with lines and no act is a refusal; a 'warn' ends the talk. A bystander in
     earshot of an unwhispered line learns the plot; a whisper teaches nothing.
  C. THE BLADE AMBUSH: fight.add_end_hook + `meta` reach plot_strike end to end: struck ->
     succeeded on the target's death, struck -> exposed on survival.
  D. A SLEEPING PASTIME is woken into the ambush (pastime_interrupt 'ambushed'), or the
     barred door holds and only the scratch note is left.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe plot_recruit_probe
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import dialogue_actions as dax  # noqa: E402
import parley_session as ps  # noqa: E402
import parley_turn as pt  # noqa: E402
from db import (deed_menu, deeds, door_locks, door_state, drama_engine as de,  # noqa: E402
                fight, npc_scene, pastime_engine, plot_recruit as pr,
                plot_strike, plots, probe_harness as ph)
from db import placeholder_generator as pg  # noqa: E402
from db import plot_keep  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

fort, _n = pick_fort(conn)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
chain = ph.fort_room_chain(conn, fort, want=2) if fort else None
if not fort or not prow or not chain or len(chain) < 2:
    print("SKIP: no staffed fort with two connected rooms and a player in this world.")
    sys.exit(0)
player_id = prow[0][0]
R0, R1 = chain[0], chain[-1]
roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60
souls = [m for m in roster if not m["is_placeholder"] and m["cid"] != player_id
         and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])]
if len(souls) < 4:
    print("SKIP: fewer than four enriched souls fit to speak.")
    sys.exit(0)
A, B, T, E = (souls[i]["cid"] for i in range(4))     # recruiter, asked, mark, bystander
SA = {"cid": A, "name": souls[0]["name"]}
SB = {"cid": B, "name": souls[1]["name"]}
ST = {"cid": T, "name": souls[2]["name"]}
plots.ensure_schema(conn)
deeds.ensure_schema(conn)
fight.configure(conn)

locations = main.character_locations
LOC = {}


def stand(rooms):
    for cid, rm in rooms.items():
        LOC[cid] = rm
    locations.update(LOC)


# --- stand-ins: the model's turns (through the REAL menu and executor) --------
MODE = {"b": None, "menus": []}          # what the asked soul's act is: join/refuse/warn/None
_TURN = {"n": 0}
_orig_resolve, _orig_reck, _orig_mem = pt.resolve_turn, main.fire_reckoning, main.generate_single_character_memory


def _fake_resolve(*a, **kw):
    winner = a[7]
    sess = kw["sess"]
    player, npcs = main.fetch_characters(conn, scene_ids={A, B, T, E})
    speaker = next(c for c in [player] + npcs if c["id"] == winner["id"])
    menu = deed_menu.build_deed_menu(conn, speaker, [player] + npcs, sess, locations=locations,
                                     room_id=locations.get(winner["id"]), now_min=NOW)
    MODE["menus"].append((winner["id"], menu, deed_menu.menu_prompt_lines(menu)["people"]))
    acts = []
    if winner["id"] == B and MODE["b"]:
        acts = [{"verb": "answer_plot", "do": MODE["b"]}]
    results = dax.execute_structured(conn, speaker, {"acts": acts}, menu)
    _TURN["n"] += 1
    speech = f"Turn {_TURN['n']}, spoken plainly and in full."
    sess.history.append((winner["name"], speech))
    for mid in list(getattr(sess, "members", []) or []):
        sess.witnessed.setdefault(mid, []).append((winner["name"], speech))
    return {"speech": speech, "action": "", "actions": results, "leave_room": False}


_PLOTS = {"n": 0}


def _mk_plot(kind="kill", aim="poison", target=T, leader=A):
    _PLOTS["n"] += 1       # the plot id is made of its minute: one minute apiece
    for (old,) in rows("MATCH (p:PlotNode) WHERE p.leader_id = $l AND p.state IN ['brewing', 'ripe'] RETURN p.id ORDER BY p.id", {"l": leader}):
        plots.set_state(conn, old, "abandoned", now_min=NOW)      # one led plot at a time
    return plots.create_plot(conn, kind=kind, aim=aim, leader_id=leader, target_id=target, court_id=fort,
                             started_min=NOW - _PLOTS["n"], strength=0, place_id=R0,
                             detail={"c2_plot": True, "refused": [], "leaks": 0})


def _open(pid, asked=B, opening=None):
    ps.release_background()
    npc_scene._scene = None
    for c in (A, B, T, E):
        main.ie_notes = None
    MODE["menus"].clear()
    _TURN["n"] = 0
    ctx = pr.prepare_recruit_ctx(conn, pid, A, asked, NOW, player_id=player_id)
    ok = npc_scene.open_scene(conn, fort, SA, SB if asked == B else {"cid": asked, "name": asked}, R0, NOW,
                              opening=opening, reason="probe", tone="recruit", locations=locations,
                              recruit_ctx=ctx)
    sc_ = npc_scene.live()
    if sc_ is not None:
        sc_["labels"] = {}
        sc_["sess"].label_maps = {}
    return ctx, ok, sc_


def _run_out(limit=60):
    for _ in range(limit):
        npc_scene.advance(conn, fort, locations, roster, player_id, [], object(), NOW)
        if npc_scene.live() is None:
            return True
    return False


def _detail(pid):
    return (plots.get_plot(conn, pid) or {}).get("detail_obj") or {}


def _members(pid):
    return {m["cid"]: m["role"] for m in plots.members_of(conn, pid)}


try:
    pt.resolve_turn = _fake_resolve
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    main.active_parley_members = set()
    _dl_orig = door_locks.shut_in
    door_locks.shut_in = lambda *a, **kw: False
    stand({A: R0, B: R0, T: R1, E: "probe_elsewhere", player_id: "probe_lord_elsewhere"})

    # =====================================================================
    # A. THE SCENE
    # =====================================================================
    print("\n--- A. the recruit scene ---")
    pidA = _mk_plot()
    ctx, ok, sc = _open(pidA)
    check("A1 a recruit scene opens, tone recruit, ctx kept, bar_lover, no date",
          ok and sc and sc["tone"] == "recruit" and sc["recruit_ctx"]["asked_id"] == B
          and sc["sess"].bar_lover is True and not sc.get("date") and sc["max_turns"] == 6,
          str(sc and {k: sc.get(k) for k in ("tone", "date", "max_turns")}))
    te = (sc or {}).get("tone_extra") or {}
    check("A2 tone text first, plot directive APPENDED (never over it), per speaker",
          te.get(A, "").startswith(npc_scene.SCENE_TONE_RECRUIT_MOVER) and len(te.get(A, "")) > len(npc_scene.SCENE_TONE_RECRUIT_MOVER)
          and te.get(B, "").startswith(npc_scene.SCENE_TONE_RECRUIT_OTHER) and len(te.get(B, "")) > len(npc_scene.SCENE_TONE_RECRUIT_OTHER),
          str(te)[:300])
    check("A3 private: is_private true and a third party cannot join",
          bool(sc) and npc_scene.is_private(sc) is True
          and npc_scene.can_join(conn, sc, E, {**locations, E: R0})[0] is not None)
    check("A4 the length rule follows the tone", npc_scene.length_rule("recruit") == npc_scene.LENGTH_RULE_RECRUIT)
    # closed before a word: deferred, nothing refused
    npc_scene.close("probe: before a word", conn=conn)
    check("A5 a close before any real line defers: pending cleared, nobody refused",
          "pending_recruit" not in _detail(pidA) and not _detail(pidA).get("refused") and npc_scene.live() is None, str(_detail(pidA)))

    # the minor fence
    kid = "ch_prc_kid"
    g_date, _ = de.game_clock(conn)
    pg.insert_placeholder_chars(conn, [{"char_id": kid, "name": "probe Youngling",
                                        "dob": datetime.date(g_date.year - 10, 5, 10), "gender": "Male", "roles": ["Page"]}])
    ps.release_background()
    npc_scene._scene = None
    bad = npc_scene.open_scene(conn, fort, SA, {"cid": kid, "name": "probe Youngling"}, R0, NOW, tone="recruit",
                               locations=locations, recruit_ctx={"plot_id": pidA, "asked_id": kid, "recruiter_id": A})
    ok_after = npc_scene.open_scene(conn, fort, SA, SB, R0, NOW, tone="recruit", locations=locations,
                                    recruit_ctx={"plot_id": pidA, "asked_id": B, "recruiter_id": A})
    check("A6 a minor is refused before the slot is claimed (the next scene opens)", bad is False and ok_after is True)
    npc_scene.close("probe", conn=conn)

    # whispered opening when bystanders stand by
    stand({E: R0})
    pidW = _mk_plot()
    ctx, ok, sc = _open(pidW, opening="A word, in your ear.")
    npc_scene.advance(conn, fort, locations, roster, player_id, [], object(), NOW)
    sc = npc_scene.live()
    check("A7 the opening is whispered when a bystander is in the room",
          bool(sc) and sc.get("line_low") and sc["line_low"][0] is True, str(sc and sc.get("line_low")))
    npc_scene.close("probe", conn=conn)
    stand({E: "probe_elsewhere"})

    # =====================================================================
    # B. THE ANSWER IS AN ACT
    # =====================================================================
    print("\n--- B. the answer is an act ---")
    # offered to the asked soul only, gone once answered
    MODE["b"] = None
    pidJ = _mk_plot()
    ctx, ok, sc = _open(pidJ)
    pl_p, npcs_p = main.fetch_characters(conn, scene_ids={A, B, T, E})
    allc = [pl_p] + npcs_p
    spk = {c["id"]: c for c in allc}
    m_b = deed_menu.build_deed_menu(conn, spk[B], allc, sc["sess"], locations=locations, room_id=R0, now_min=NOW)
    m_a = deed_menu.build_deed_menu(conn, spk[A], allc, sc["sess"], locations=locations, room_id=R0, now_min=NOW)
    acts_b = [x["properties"]["verb"]["const"] for x in deed_menu.act_variants(m_b)]
    acts_a = [x["properties"]["verb"]["const"] for x in deed_menu.act_variants(m_a)]
    line_b = deed_menu.menu_prompt_lines(m_b)["people"]
    line_a = deed_menu.menu_prompt_lines(m_a)["people"]
    check("B1 the asked soul is offered answer_plot and its line; the recruiter is offered neither",
          "answer_plot" in acts_b and "answer_plot" not in acts_a
          and "'answer_plot' act" in line_b and "answer_plot" not in line_a, f"{acts_a} / {acts_b}")
    check("B2 the line names the asker as this soul sees them",
          bool(m_b.get("answer_plot")) and m_b["answer_plot"]["asker"] in line_b)
    pr.apply_recruit_answer(conn, ctx, "refused", NOW, room_id=R0, player_id=player_id)
    m_b2 = deed_menu.build_deed_menu(conn, spk[B], allc, sc["sess"], locations=locations, room_id=R0, now_min=NOW)
    check("B3 once an answer is recorded the act is no longer offered",
          not m_b2.get("answer_plot")
          and "answer_plot" not in [x["properties"]["verb"]["const"] for x in deed_menu.act_variants(m_b2)])
    npc_scene.close("probe", conn=conn)
    # the executor drops a stray answer_plot from a soul who was not offered it
    stray = dax.execute_structured(conn, spk[A], {"acts": [{"verb": "answer_plot", "do": "join"}]}, m_a)
    check("B4 a stray answer_plot from the recruiter is dropped, never run",
          not any(r.get("kind") == "answer_plot" for r in stray))

    # JOIN, through the scene
    MODE["b"] = "join"
    pid1 = _mk_plot()
    ctx, ok, sc = _open(pid1)
    done = _run_out()
    seen = [(cid, bool(mm.get("answer_plot"))) for cid, mm, _l in MODE["menus"]]
    check("B5 'join' act through the scene: B sworn in as recruit, recruiter never offered the act",
          done and _members(pid1).get(B) == "recruit" and all(not off for cid, off in seen if cid == A)
          and any(off for cid, off in seen if cid == B), f"{_members(pid1)} {seen[:6]}")
    check("B6 after the join the act is not offered again to B in the same scene",
          [off for cid, off in seen if cid == B][-1:] == [False] if sum(1 for cid, _ in seen if cid == B) > 1 else True)
    check("B7 pending_recruit cleared at close", "pending_recruit" not in _detail(pid1))

    # REFUSE by act
    MODE["b"] = "refuse"
    pid2 = _mk_plot()
    ctx, ok, sc = _open(pid2)
    done = _run_out()
    check("B8 'refuse' act: refused recorded, no IN_PLOT, no informer deed",
          done and B in _detail(pid2).get("refused", []) and B not in _members(pid2)
          and deeds.get(conn, f"deed_informed_{pid2}_{B}") is None, f"{done} {_detail(pid2)} {_members(pid2)} ctx={ctx}")

    # NO ACT AT ALL: lines, no answer = refused
    MODE["b"] = None
    pid3 = _mk_plot()
    ctx, ok, sc = _open(pid3)
    done = _run_out()
    check("B9 a scene closed with lines and no act is a refusal", done and B in _detail(pid3).get("refused", []) and B not in _members(pid3), f"{done} {_detail(pid3)} ctx={ctx}")

    # WARN: informs and ends the talk after that turn
    MODE["b"] = "warn"
    pid4 = _mk_plot()
    ctx, ok, sc = _open(pid4)
    n_pulses = 0
    for _ in range(20):
        npc_scene.advance(conn, fort, locations, roster, player_id, [], object(), NOW)
        n_pulses += 1
        if npc_scene.live() is None:
            break
    check("B10 'warn' act: informed deed minted, refused recorded, the talk ended early (not run to its budget)",
          npc_scene.live() is None and deeds.get(conn, f"deed_informed_{pid4}_{B}") is not None
          and B in _detail(pid4).get("refused", []) and n_pulses <= 4, f"pulses={n_pulses}")

    # EARSHOT: unwhispered line teaches a bystander; a whisper teaches nothing
    MODE["b"] = None
    stand({E: R0})
    pid5 = _mk_plot()
    ctx, ok, sc = _open(pid5)
    sc["sess"].whispering = False
    _run_out()
    check("B11 an unwhispered recruitment talk teaches a bystander in earshot the plot",
          deeds.via_of(conn, E, plot_keep.begun_deed_id(pid5)) in ("saw", "overheard"),
          deeds.via_of(conn, E, plot_keep.begun_deed_id(pid5)) or "nothing")
    pid6 = _mk_plot()
    ctx, ok, sc = _open(pid6)
    sc["sess"].whispering = True
    _run_out()
    check("B12 a whispered talk teaches the bystander nothing",
          deeds.via_of(conn, E, plot_keep.begun_deed_id(pid6)) == "")
    stand({E: "probe_elsewhere"})

    # =====================================================================
    # C. THE BLADE AMBUSH - the end hook, end to end
    # =====================================================================
    print("\n--- C. blade ambush end hook ---")
    check("C0 plot_strike's hook is registered on fight and fight carries meta",
          callable(getattr(fight, "add_end_hook", None)) and "meta" in fight.start.__code__.co_varnames)
    dob = datetime.date(g_date.year - 30, 4, 12)
    old_dob = datetime.date(g_date.year - 72, 4, 12)
    cast = []
    for i in range(10):
        cast += [{"char_id": f"ch_prc_l{i}", "name": f"probe Ldr{i}", "dob": dob, "gender": "Male", "roles": ["Knight"]},
                 {"char_id": f"ch_prc_k{i}", "name": f"probe Kni{i}", "dob": dob, "gender": "Male", "roles": ["Knight"]},
                 {"char_id": f"ch_prc_j{i}", "name": f"probe Jon{i}", "dob": dob, "gender": "Male", "roles": ["Knight"]},
                 {"char_id": f"ch_prc_v{i}", "name": f"probe Vic{i}", "dob": old_dob, "gender": "Male", "roles": ["Courtier"]}]
    pg.insert_placeholder_chars(conn, cast)
    seen_end = {"succeeded": 0, "exposed": 0, "wrong": []}
    for i in range(10):
        l, v = f"ch_prc_l{i}", f"ch_prc_v{i}"
        pid = plots.create_plot(conn, kind="kill", aim="blade", leader_id=l, target_id=v, court_id=fort,
                                started_min=NOW - 5000, ripe_min=NOW - 100, state="ripe", detail={"c2_plot": True})
        for extra in (f"ch_prc_k{i}", f"ch_prc_j{i}"):
            plots.add_member(conn, pid, extra, role="recruit", job="blade", since_min=NOW - 200)
        locs = {l: R0, v: R0, f"ch_prc_k{i}": R0, f"ch_prc_j{i}": R0}
        plot = plots.get_plot(conn, pid)
        res = plot_strike._launch_blade_ambush(conn, fort, plot, plots.members_of(conn, pid), NOW + i * 7,
                                               locations=locs, player_id=player_id)
        st = plots.get_plot(conn, pid)["state"]
        dead = bool(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": v})[0][0])
        if st == "succeeded" and dead:
            seen_end["succeeded"] += 1
        elif st == "exposed" and not dead:
            seen_end["exposed"] += 1
        else:
            seen_end["wrong"].append((i, st, dead, str(res)[:80]))
    check("C1 every quick ambush settles by its end: target dead -> succeeded, alive -> exposed (never left 'struck' or 'abandoned')",
          not seen_end["wrong"] and (seen_end["succeeded"] + seen_end["exposed"]) == 10, str(seen_end))
    check("C2 both branches were reached (else the probe proved only one)",
          seen_end["succeeded"] >= 1 and seen_end["exposed"] >= 1, str(seen_end))

    # =====================================================================
    # D. A SLEEPING PASTIME IS WOKEN INTO THE AMBUSH
    # =====================================================================
    print("\n--- D. sleeping pastime ---")
    cast2 = [{"char_id": "ch_prc_pb", "name": "probe Thurstan", "dob": dob, "gender": "Male", "roles": ["Courtier"]}]
    pg.insert_placeholder_chars(conn, cast2)
    chamber = next((r for r in chain if door_locks._room_exits(conn, r)), R0)
    hall = next((r for r in chain if r != chamber), R1)
    day = de.now_abs(conn) // 1440
    conn.execute("MATCH (g:GameState) SET g.fight_state = '', g.current_mode = 'solo', g.current_time = 1380")
    night = day * 1440 + 1380
    bpid = plots.create_plot(conn, kind="kill", aim="blade", leader_id="ch_prc_pb", target_id=player_id, court_id=fort,
                             started_min=night - 5000, ripe_min=night - 100, state="ripe",
                             detail={"c2_plot": True, "armed_night_ambush": True})
    stand({player_id: chamber, "ch_prc_pb": hall})
    door_state.clear_into(conn, chamber)
    pastime_engine.begin_from_deed(conn, player_id, "sleep the night through", 480, night)
    out = {}
    pastime_engine.on_tick(conn, 60, [], out)
    pi = out.get("pastime_interrupt") or {}
    check("D1 a sleeping pastime is interrupted 'ambushed' with the wake note, and a fight is live",
          pi.get("kind") == "ambushed" and pi.get("note") == plot_strike.WAKE_AMBUSH_NOTE
          and bool((fight.current(conn) or {}).get("fight_id"))
          and (fight.current(conn) or {}).get("surprise") == "a", str(pi))
    check("D2 the live fight's public state carries the plot meta (the client can tell an ambush)",
          (fight.current(conn) or {}).get("meta", {}).get("plot_id") == bpid, str((fight.current(conn) or {}).get("meta")))
    # a fight already running breaks a later span the same way
    pastime_engine.begin_from_deed(conn, player_id, "read by the fire", 120, night + 30)
    out2 = {}
    pastime_engine.on_tick(conn, 30, [], out2)
    check("D3 a fight already running interrupts any pastime as 'ambushed'",
          (out2.get("pastime_interrupt") or {}).get("kind") == "ambushed", str(out2))
    fight.abandon(conn, night + 40, [], locations=locations)
    conn.execute("MATCH (g:GameState) SET g.fight_state = ''")

    # the barred door holds: a note, no fight
    pastime_engine._save(conn, None)
    bpid2 = plots.create_plot(conn, kind="kill", aim="blade", leader_id="ch_prc_pb", target_id=player_id, court_id=fort,
                              started_min=night - 4000, ripe_min=night - 100, state="ripe",
                              detail={"c2_plot": True, "armed_night_ambush": True})
    stand({"ch_prc_pb": hall})
    for other, _is_rm, _lk in door_locks._room_exits(conn, chamber):
        door_state.set_state(conn, other, chamber, "bolted", player_id, chamber, night + 100)
    pastime_engine.begin_from_deed(conn, player_id, "sleep till dawn", 480, night + 100)
    out3 = {}
    pastime_engine.on_tick(conn, 60, [], out3)
    blob3 = pastime_engine._load(conn) or {}
    check("D4 a bolted door: no ambush, no fight, the scratch note kept for the vignette",
          (out3.get("pastime_interrupt") or {}).get("kind") != "ambushed" and not (fight.current(conn) or {}).get("fight_id")
          and plot_strike.BLOCKED_DOOR_NOTE in (blob3.get("notes") or []), str((out3, blob3.get("notes"))))
finally:
    pt.resolve_turn = _orig_resolve
    main.fire_reckoning = _orig_reck
    main.generate_single_character_memory = _orig_mem
    try:
        door_locks.shut_in = _dl_orig
    except NameError:
        pass
    ps.release_background()
    npc_scene._scene = None

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
