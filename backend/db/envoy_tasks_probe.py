"""
envoy_tasks_probe.py - Epic C6 W2: RESIDENT ENVOYS GROWN UP (db/diplomacy.py).

  A. THE SPAN: envoy_max_of reads the seated chancellor's diplomacy
     (<=4 ->1, 5-9 ->2, 10-14 ->3, 15-17 ->4, 18+ ->5; no chancellor ->1) and
     the posting gate honours it.
  B. THE POOL: envoy_candidates names a noble courtier, a Town Clerk, an
     unseated Chaplain and a Household Knight - never the seated council
     chaplain - each with its pool, a skill word and a loyalty hint.
  C. THE SIX TASKS (period -> success / partial / failure -> continue?): each
     result rides the carrier (kind envoy_task) and is NOT learned before it is
     delivered; carry_gifts moves coin from the title chest OR the privy purse
     (the player chooses) and conserves it; the odds clamp (never auto-win,
     failure always reachable); the order rides the road; awaiting_continue.
  D. SIGHT: the 30-day report (known + the SIGNS of a war, never its aim) and
     the keyed overhear ('sure' with the aim).
  E. WAR: a non-dynasty envoy is sent home; a dynasty envoy stays (and an NPC
     host may hold him hostage). Envoys are never caught by the watch.
  F. DEFECTION: open (envoy_defected deed, state defected) and quiet (a double
     agent, false_report on the carrier).
  G. THE CHANCELLOR SUGGESTS: one open suggestion, nothing posts by itself,
     decline sets the cooldown, accept posts.
  H. NPC PARITY: an NPC ruler's envoy answers its own task and its reports
     commit on arrival; the AI posts through the same door.
  I. CATCH-UP: N daily steps equal one jump.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe envoy_tasks_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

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


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _rel(conn, table, a, b):
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                     f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(row[0]) if row and row[0] is not None else 0


def _set_rel(conn, a, b, table, v):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                 f"(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                 {"a": a, "b": b, "s": int(v)})


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def main_():
    import datetime
    import main as m
    conn = m.conn
    from db import officer_missions as om
    from db import diplomacy as dp
    from db import dungeon as dg
    from db import carriers
    from db import deeds
    from db import purse
    from db import realm_knowledge as rk
    from db import war_engine as we
    from db import drama_engine
    from db import placeholder_generator as pg
    from db import noble_travel as nt
    dg.ensure_schema(conn)
    rk.ensure_schema(conn)
    deeds.ensure_schema(conn)

    pid = dp.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    day0 = dp._today(conn)
    chan = om.seat_holder(conn, pid, "chancellor")
    chap = om.seat_holder(conn, pid, "chaplain")
    check("0. substrate: the lord, his seal, a chancellor", bool(pid and top and chan),
          f"{pid} {top} {chan}")
    if not (pid and top and chan):
        return
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50000", {"c": pid})
    g = om._graph(conn)
    targets = om.eligible_targets(conn, pid, "embassy", top, day0, g=g)
    far = []
    for t in targets:
        if not t.get("ruler"):
            continue
        far.append(t)
    check("0b. courts to send to", len(far) >= 2, str(targets[:3]))
    if len(far) < 2:
        return
    # a court whose road is more than a day, for the speed-of-word checks
    my_fort = om._fort_of(conn, pid)
    far.sort(key=lambda t: (-dp.courier_days(conn, my_fort, om._seat_fort(conn, t["ruler"]) or my_fort), t["id"]))
    T1, T2 = far[0], far[1]
    ruler, tid = T1["ruler"], T1["id"]
    road1 = dp.courier_days(conn, my_fort, om._seat_fort(conn, ruler) or my_fort)
    dest = om._seat_fort(conn, ruler)
    check("0c. the first court is a real road away", road1 >= 1 and bool(dest), f"{road1} {dest}")
    yr = int((drama_engine.game_clock(conn)[0] or datetime.date(1066, 9, 15)).year)
    adult = datetime.date(yr - 30, 3, 3)

    def chars(spec):
        pg.insert_placeholder_chars(conn, [
            {"char_id": cid, "name": f"probe {cid[-6:]}", "dob": adult, "gender": "Male",
             "roles": roles} for cid, roles in spec])

    def set_dip(cid, v):
        conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = $v",
                     {"c": cid, "v": int(v)})

    # ----------------------------------------------------------- A. the span
    print("\nA. the chancellor's span")
    old_dip = int(__import__("db.skills", fromlist=["skills"]).skill_of(conn, chan, "diplomacy"))
    got = {}
    for dipv, want in ((3, 1), (8, 2), (12, 3), (16, 4), (19, 5)):
        set_dip(chan, dipv)
        got[dipv] = dp.envoy_max_of(conn, pid)
    check("A.1 diplomacy 3/8/12/16/19 -> 1/2/3/4/5",
          got == {3: 1, 8: 2, 12: 3, 16: 4, 19: 5}, str(got))
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": chan})
    check("A.2 no seated chancellor -> 1", dp.envoy_max_of(conn, pid) == 1)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": chan, "p": pid})
    check("A.3 ENVOY_MAX stays exported", dp.ENVOY_MAX == 3)

    # ----------------------------------------------------------- B. the pool
    print("\nB. the widened pool")
    ids = {"noble": "ch_et_noble", "clerk": "ch_et_clerk", "chaplain": "ch_et_chap",
           "knight": "ch_et_knight"}
    chars([(ids["noble"], ["Courtier"]), (ids["clerk"], ["Town Clerk"]),
           (ids["chaplain"], ["Chaplain"]), (ids["knight"], ["Household Knight"])])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": ids["noble"]})
    for cid in ids.values():
        _place(conn, cid, my_fort)
    set_dip(chan, 12)
    cands = {c["cid"]: c for c in dp.envoy_candidates(conn, pid)}
    check("B.1 the four pools are all there",
          all(cid in cands for cid in ids.values()), str(sorted(cands))[:300])
    check("B.2 each is tagged with its pool",
          all(cands.get(ids[k], {}).get("pool") == k for k in ids),
          str({k: cands.get(v, {}).get("pool") for k, v in ids.items()}))
    check("B.3 the seated council chaplain is never offered",
          not chap or chap not in cands)
    one = cands.get(ids["noble"], {})
    check("B.4 a skill word and a loyalty hint ride with each",
          "diplomacy_word" in one and one.get("loyalty_hint")
          in ("devoted", "loyal", "uncertain", "disaffected"), str(one))

    # ------------------------------------------------------- A2. the posting
    print("\nA2. posting within the span")
    set_dip(chan, 3)
    _set_rel(conn, ruler, pid, "OPINION_OF", 10)
    _set_rel(conn, T2["ruler"], pid, "OPINION_OF", 10)
    r1 = dp.post_envoy(conn, pid, ids["noble"], tid, day0 + 900)
    check("A2.1 one envoy within a span of one", r1.get("ok"), str(r1))
    r2 = dp.post_envoy(conn, pid, ids["clerk"], T2["id"], day0 + 900)
    check("A2.2 a second beyond the span is refused", not r2.get("ok"), str(r2))
    set_dip(chan, 12)
    r3 = dp.post_envoy(conn, pid, ids["clerk"], T2["id"], day0 + 900)
    check("A2.3 the span grows with the chancellor's skill", r3.get("ok"), str(r3))
    book = om.council_book(conn, pid, day0 + 901)
    ev = book.get("envoys") or {}
    check("A2.4 the book shows the span, pools and tasks",
          ev.get("max") == 3 and ev.get("tasks") and "purses" in ev
          and all("pool" in c for c in ev.get("candidates") or []), str(ev)[:300])

    def drop_all():
        for e in list((dp.load_state(conn).get("envoys") or {}).values()):
            try:
                nt.drop_errand(e["id"])
            except Exception:
                pass
        dp.edit(conn, lambda s: s.__setitem__("envoys", {}))
        dp.edit(conn, lambda s: s.__setitem__("carriers", {}))
    drop_all()
    set_dip(chan, 15)

    # --------------------------------------------------------- helpers (C+)
    cur = {"d": day0 + 1000}

    def mk_env(by, cid, to_tid, d, task=None):
        def fn(st):
            gg = om._graph(conn)
            eid, _r = dp._post(conn, st, by, cid, to_tid, d, gg, physical=False)
            return eid
        eid = dp.edit(conn, fn)
        return eid

    def env(eid):
        return dp.load_state(conn)["envoys"][eid]

    def step_to(d):
        dp.daily_step(conn, d)

    def new_envoy(cid, to_t=None, by=None):
        """Post a non-physical envoy NOW and run to the day it is at court."""
        d = max(cur["d"], int(dp.load_state(conn)["cursor"]) + 1)
        cur["d"] = d
        eid = mk_env(by or pid, cid, to_t or tid, d)
        e = env(eid)
        step_to(int(e["arrive_day"]))
        cur["d"] = int(e["arrive_day"]) + 1
        return eid

    def items_of(kind, source=None):
        return [i for i in carriers.items(conn) if i["kind"] == kind
                and (source is None or i["source_cid"] == source)]

    # make sure the clock cursor is set
    step_to(cur["d"])
    host = ruler
    _set_rel(conn, host, pid, "OPINION_OF", 0)

    # ------------------------------------------------------ C0. the odds
    print("\nC. the six tasks")
    set_dip(ids["noble"], 20)
    fake = {"cid": ids["noble"], "by": pid, "id": "x"}
    ps, pp = dp._task_odds(conn, fake, "carry_gifts", host)
    check("C.0a never an auto-win: p_success <= 0.82, failure >= 0.10",
          ps <= 0.82 + 1e-9 and 1 - ps - pp >= 0.10 - 1e-9, f"{ps} {pp}")
    set_dip(ids["noble"], 0)
    ps0, pp0 = dp._task_odds(conn, fake, "ransom_captive", host)
    check("C.0b failure is reachable (p_failure >= 0.10) and success never zero",
          1 - ps0 - pp0 >= 0.10 - 1e-9 and ps0 >= 0.15 - 1e-9, f"{ps0} {pp0}")
    set_dip(ids["noble"], 8)

    real_odds = dp._task_odds

    def force(outcome):
        dp._task_odds = {"success": lambda *a: (1.0, 0.0),
                         "partial": lambda *a: (0.0, 1.0),
                         "failure": lambda *a: (0.0, 0.0)}[outcome]

    # -- improve_relations
    force("success")
    eid = new_envoy(ids["noble"])
    e = env(eid)
    check("C.1a the default task is improve_relations, 45 days from arrival",
          e["task"] == "improve_relations"
          and int(e["task_due_day"]) == int(e["arrive_day"]) + 45, str(e))
    op0 = _rel(conn, "OPINION_OF", host, pid)
    n_before = len(items_of("envoy_task"))
    due = int(e["task_due_day"])
    step_to(due)
    e = env(eid)
    check("C.1b success: host's opinion of the lord +8",
          _rel(conn, "OPINION_OF", host, pid) == min(100, op0 + 8)
          and e["last_outcome"] == "success", f"{op0} {e}")
    check("C.1c the lord's leave is awaited", e["awaiting_continue"] is True)
    its = items_of("envoy_task", ids["noble"])
    check("C.1d the result rides a carrier to the lord, not yet learned",
          len(its) == n_before + 1 and its[-1]["viewer_cid"] == pid
          and its[-1]["state"] != "committed"
          and (its[-1]["payload"].get("task_result") or {}).get("await_continue") is True,
          str(its[-1:])[:300])
    it = its[-1]
    # speed of word: the outcome stays on the carrier until the lord hears it
    m_pre = [x for x in dp.envoy_tasks_menu(conn, pid)["envoys"] if x["envoy_id"] == eid][0]
    check("C.1d2 before delivery the menu shows no outcome and no leave to continue",
          m_pre["awaiting_continue"] is False and m_pre["last_outcome"] == "", str(m_pre))
    pre = dp.continue_envoy_task(conn, pid, eid, True, day_ord=due + 1)
    check("C.1d3 ...and he cannot answer a report he has not heard", not pre.get("ok"), str(pre))
    res = carriers.commit_carrier(conn, it["id"], pid, how="letter", day_ord=due + 5)
    m_post = [x for x in dp.envoy_tasks_menu(conn, pid)["envoys"] if x["envoy_id"] == eid][0]
    check("C.1e2 once delivered the menu shows the outcome and the leave awaited",
          m_post["awaiting_continue"] is True and m_post["last_outcome"] == "success", str(m_post))
    check("C.1e delivered (the letter read), it is committed",
          res.get("committed") and carriers.get(conn, it["id"])["state"] == "committed", str(res))
    # continue
    cr = dp.continue_envoy_task(conn, pid, eid, True, day_ord=due + 6)
    e = env(eid)
    check("C.1f continue rides back and starts another period",
          cr.get("ok") and e["awaiting_continue"] is False
          and (e.get("task_pending") or e["task_started_day"] >= due), str(cr) + str(e)[:200])
    step_to(int(cr.get("effective_day") or due + 6))
    e = env(eid)
    check("C.1g the new period began when the rider reached him",
          int(e["task_due_day"]) == int(cr["effective_day"]) + dp.TASK_DAYS["improve_relations"]
          and e["task"] == "improve_relations", str(e)[:300])
    # unanswered: grace -> polite presence
    eid_b = new_envoy(ids["clerk"])
    eb = env(eid_b)
    step_to(int(eb["task_due_day"]))
    eb = env(eid_b)
    check("C.1h an unanswered envoy awaits", eb["awaiting_continue"] is True)
    step_to(int(eb["await_until"]) + 1)
    eb = env(eid_b)
    check("C.1i past the grace he keeps polite court presence",
          eb["awaiting_continue"] is False and eb["task"] == "improve_relations"
          and int(eb["task_due_day"]) > int(eb["await_until"]), str(eb)[:300])
    # partial and failure
    for outcome, delta in (("partial", 3), ("failure", -4)):
        force(outcome)
        drop_all()
        eid_c = new_envoy(ids["knight"])
        op0 = _rel(conn, "OPINION_OF", host, pid)
        step_to(int(env(eid_c)["task_due_day"]))
        check(f"C.1j improve_relations {outcome}: opinion {delta:+d}",
              _rel(conn, "OPINION_OF", host, pid) == max(-100, min(100, op0 + delta))
              and env(eid_c)["last_outcome"] == outcome,
              f"{op0} {_rel(conn, 'OPINION_OF', host, pid)} {env(eid_c)['last_outcome']}")
        dp.edit(conn, lambda s, _e=eid_c: s["envoys"].pop(_e, None))
    drop_all()

    # -- carry_gifts, from each purse, coin conserved
    def total(envc):
        return (purse.balance(conn, ("title", top)) + purse.balance(conn, ("char", pid))
                + purse.balance(conn, ("char", envc)) + purse.balance(conn, ("char", host)))

    for src_name, lbl in (("title", "the realm chest"), ("purse", "his privy purse")):
        force("success")
        drop_all()
        eid = new_envoy(ids["noble"])
        t0 = total(ids["noble"])
        title0, purse0 = purse.balance(conn, ("title", top)), purse.balance(conn, ("char", pid))
        hb0 = purse.balance(conn, ("char", host))
        op0 = _rel(conn, "OPINION_OF", host, pid)
        bad = dp.set_envoy_task(conn, pid, eid, "carry_gifts", arg={"gift_d": 10,
                                                                    "gift_from": src_name},
                                day_ord=cur["d"])
        check(f"C.2a [{src_name}] a gift under ten shillings is refused", not bad.get("ok"), str(bad))
        r = dp.set_envoy_task(conn, pid, eid, "carry_gifts",
                              arg={"gift_d": 480, "gift_from": src_name}, day_ord=cur["d"])
        check(f"C.2b [{src_name}] the order is taken", r.get("ok"), str(r))
        eff = int(r.get("effective_day") or cur["d"])
        check(f"C.2c [{src_name}] it rides the road (begins no sooner than the rider)",
              eff >= cur["d"] + (road1 if road1 else 0) - 0 and eff >= cur["d"]
              and (road1 == 0 or eff > cur["d"]), f"{eff} {cur['d']} {road1}")
        if eff > cur["d"]:
            step_to(eff - 1)
            check(f"C.2d [{src_name}] before the rider arrives nothing is spent",
                  purse.balance(conn, ("title", top)) == title0
                  and purse.balance(conn, ("char", pid)) == purse0)
        step_to(eff)
        spent_title = title0 - purse.balance(conn, ("title", top))
        spent_purse = purse0 - purse.balance(conn, ("char", pid))
        want_t, want_p = (480, 0) if src_name == "title" else (0, 480)
        check(f"C.2e [{src_name}] the coin leaves {lbl} when the rider reaches him",
              spent_title == want_t and spent_purse == want_p
              and env(eid)["gift_held"] == 480, f"{spent_title} {spent_purse} {env(eid)['gift_held']}")
        step_to(int(env(eid)["task_due_day"]))
        e = env(eid)
        check(f"C.2f [{src_name}] presented: the host holds it, opinion up, coin conserved",
              purse.balance(conn, ("char", host)) == hb0 + 480 and e["gift_held"] == 0
              and _rel(conn, "OPINION_OF", host, pid) > op0 and total(ids["noble"]) == t0,
              f"{purse.balance(conn, ('char', host)) - hb0} {total(ids['noble']) - t0}")
    # a recalled envoy returns what he still carries
    force("success")
    drop_all()
    eid = new_envoy(ids["noble"])
    r = dp.set_envoy_task(conn, pid, eid, "carry_gifts",
                          arg={"gift_d": 300, "gift_from": "title"}, day_ord=cur["d"])
    step_to(int(r["effective_day"]))
    t_before = purse.balance(conn, ("title", top))
    check("C.2g the gift is in his hands", env(eid)["gift_held"] == 300)

    def _end(st):
        dp._end_envoy(conn, st["envoys"][eid], "recalled", int(r["effective_day"]) + 1)
    dp.edit(conn, _end)
    check("C.2h recalled with the gift: it goes back, nothing burnt",
          purse.balance(conn, ("title", top)) == t_before + 300 and env(eid)["gift_held"] == 0)
    drop_all()

    # -- befriend_courtier
    force("success")
    friend = "ch_et_friend"
    chars([(friend, ["Courtier"])])
    _place(conn, friend, dest)
    eid = new_envoy(ids["noble"])
    r = dp.set_envoy_task(conn, pid, eid, "befriend_courtier", target_cid=friend, day_ord=cur["d"])
    check("C.3a befriend_courtier takes a courtier of that court", r.get("ok"), str(r))
    if r.get("ok"):
        step_to(int(r["effective_day"]))
        o_f = _rel(conn, "OPINION_OF", friend, ids["noble"])
        o_s = _rel(conn, "OPINION_OF", friend, pid)
        t_f = _rel(conn, "TRUST_OF", friend, ids["noble"])
        step_to(int(env(eid)["task_due_day"]))
        check("C.3b success: he likes the envoy (+12/+8) and thinks well of the lord (+6)",
              _rel(conn, "OPINION_OF", friend, ids["noble"]) == o_f + 12
              and _rel(conn, "TRUST_OF", friend, ids["noble"]) == t_f + 8
              and _rel(conn, "OPINION_OF", friend, pid) == o_s + 6)
    bad = dp.set_envoy_task(conn, pid, eid, "befriend_courtier", target_cid=pid, day_ord=cur["d"])
    check("C.3c a man not at that court cannot be befriended there", not bad.get("ok"), str(bad))
    drop_all()

    # -- sound_out_match / sound_out_alliance
    pair = {"ours": pid, "theirs": host}
    for outcome, bonus in (("success", 0.10), ("partial", 0.04), ("failure", 0.0)):
        force(outcome)
        drop_all()
        dp.edit(conn, lambda s: (s.__setitem__("sounded_matches", {}),
                                 s.__setitem__("sounded_alliances", {})))
        eid = new_envoy(ids["noble"])
        r = dp.set_envoy_task(conn, pid, eid, "sound_out_match", arg=pair, day_ord=cur["d"])
        if not r.get("ok"):
            check(f"C.4 sound_out_match order ({outcome})", False, str(r))
            continue
        step_to(int(r["effective_day"]))
        o0 = _rel(conn, "OPINION_OF", host, pid)
        step_to(int(env(eid)["task_due_day"]))
        key = f"{pid}|{host}|{pid}|{host}"
        check(f"C.4 sound_out_match {outcome}: bonus {bonus}",
              abs(dp.sounded_bonus(conn, "match", key, int(env(eid)["task_started_day"])) - bonus) < 1e-9,
              f"{dp.load_state(conn).get('sounded_matches')}")
        if outcome == "failure":
            check("C.4b failure leaks interest: opinion -3",
                  _rel(conn, "OPINION_OF", host, pid) == o0 - 3)
        drop_all()
        eid = new_envoy(ids["noble"])
        r = dp.set_envoy_task(conn, pid, eid, "sound_out_alliance", day_ord=cur["d"])
        step_to(int(r["effective_day"]))
        o0 = _rel(conn, "OPINION_OF", host, pid)
        step_to(int(env(eid)["task_due_day"]))
        akey = f"{top}|{tid}"
        check(f"C.5 sound_out_alliance {outcome}: bonus {bonus}",
              abs(dp.sounded_bonus(conn, "alliance", akey, int(env(eid)["task_started_day"])) - bonus) < 1e-9,
              f"{dp.load_state(conn).get('sounded_alliances')}")
        if outcome == "failure":
            check("C.5b failure: a clumsy overture, opinion -4",
                  _rel(conn, "OPINION_OF", host, pid) == o0 - 4)

    # -- ransom_captive
    cap = "ch_et_captive"
    chars([(cap, ["Courtier"])])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": cap})
    try:
        dg.capture(conn, cap, tid, cur["d"], "probe")
    except Exception as exc:
        print("capture failed", exc)
    for outcome, pct in (("success", 75), ("partial", 100), ("failure", 125)):
        force(outcome)
        drop_all()
        dp.edit(conn, lambda s: s.__setitem__("ransom_terms", {}))
        eid = new_envoy(ids["noble"])
        r = dp.set_envoy_task(conn, pid, eid, "ransom_captive", target_cid=cap, day_ord=cur["d"])
        if not r.get("ok"):
            check(f"C.6 ransom order ({outcome})", False, str(r))
            continue
        step_to(int(r["effective_day"]))
        step_to(int(env(eid)["task_due_day"]))
        check(f"C.6 ransom_captive {outcome}: {pct}% of his worth",
              dp.ransom_terms_of(conn, top, cap, int(env(eid)["task_started_day"])) == pct,
              str(dp.load_state(conn).get("ransom_terms")))
    # finding 2: dungeon's ransom fate looks the terms up by the PAYER's house, as the task wrote them
    seen_top = []
    real_terms, real_payer = dp.ransom_terms_of, dg._ransom_payer
    dp.ransom_terms_of = lambda c_, t_, cid_, day_=None: (seen_top.append(t_), None)[1]
    dg._ransom_payer = lambda c_, cid_, rec_=None: (pid, top)
    try:
        dg._fate_ransom(conn, host, cap, {"top": "captor_title_probe", "liege": ""}, "", cur["d"], "x")
    except Exception as exc:
        print("ransom fate raised", exc)
    finally:
        dp.ransom_terms_of, dg._ransom_payer = real_terms, real_payer
    check("C.6c the ransom fate reads the terms under the payer's house, not the captor's",
          seen_top == [top], str(seen_top))
    bad = dp.set_envoy_task(conn, pid, eid, "ransom_captive", target_cid=ids["clerk"], day_ord=cur["d"])
    check("C.6b a man not held there cannot be ransomed", not bad.get("ok"), str(bad))
    dp._task_odds = real_odds
    drop_all()

    # ---------------------------------------------------- D. sight, reports
    print("\nD. sight of the host court")
    drop_all()
    ws = we._load_state(conn)
    ws.setdefault("ambitions", {})[tid] = {
        "ruler": host, "target_top": top, "cause": "probe", "stage": "chest",
        "signs": {"chest": 0.4, "drill": "none", "companies": 0, "envoys": [],
                  "arms_bought": 0}}
    we._save_state(conn, ws)
    real_h01 = om.h01
    om.h01 = lambda k: 0.999 if str(k).startswith("envoy_overhear") else real_h01(k)
    try:
        eid = new_envoy(ids["noble"])
        e = env(eid)
        n0 = len(items_of("envoy_report", ids["noble"]))
        rep_day = int(e["arrive_day"]) + dp.ENVOY_REPORT_DAYS
        step_to(rep_day - 1)
        check("D.1 no report before the 30th day",
              len(items_of("envoy_report", ids["noble"])) == n0)
        step_to(rep_day)
        reps = items_of("envoy_report", ids["noble"])
        check("D.2 on the 30th day a report is dispatched through the carriers",
              len(reps) == n0 + 1 and reps[-1]["viewer_cid"] == pid
              and reps[-1]["payload"].get("known") is True, str(reps[-1:])[:300])
        rp = reps[-1]["payload"] if reps else {}
        it_ = rp.get("intent") or {}
        check("D.3 guest sight: the SIGNS of a war are seen, never its aim",
              it_.get("level") == "signs" and not it_.get("target_top")
              and "chest" in (it_.get("signs") or []), str(it_))
        check("D.4 not yet the lord's: nothing committed before delivery",
              reps[-1]["state"] != "committed")
        om.h01 = lambda k: 0.0 if str(k).startswith("envoy_overhear") else real_h01(k)
        step_to(rep_day + dp.ENVOY_REPORT_DAYS)
        reps = items_of("envoy_report", ids["noble"])
        it2 = (reps[-1]["payload"].get("intent") or {}) if reps else {}
        check("D.5 the keyed overhear catches the aim ('sure', with the target)",
              it2.get("level") == "sure" and it2.get("target_top") == top, str(it2))
        done = carriers.commit_carrier(conn, reps[-1]["id"], pid, how="letter",
                                       day_ord=rep_day + 40)
        ent = rk.intent_of(conn, pid, tid, day=rep_day + 41)
        check("D.6 on delivery the intent is written, with its provenance",
              done.get("committed") and ent and ent.get("level") == "sure", str(ent))
    finally:
        om.h01 = real_h01
        ws = we._load_state(conn)
        ws.get("ambitions", {}).pop(tid, None)
        we._save_state(conn, ws)

    # ------------------------------------------------- E. war, the watch
    print("\nE. war and the watch")
    drop_all()
    real_at_war = om._at_war
    real_hold = dp._host_holds_hostage
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": pid})
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dynasty", {"c": pid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.dynasty = $d, c.is_noble = true",
                 {"c": ids["knight"], "d": row[0] or "of Probe"})
    conn.execute("MATCH (c:Character {id: $c}) SET c.dynasty = $d", {"c": pid, "d": row[0] or "of Probe"})

    def run_war(who, hold):
        drop_all()
        eid = new_envoy(who)                 # he is at their court in peace
        om._at_war = lambda *a, **k: True    # ...and war breaks out
        dp._host_holds_hostage = lambda *a: hold
        try:
            for dd in range(cur["d"], cur["d"] + 8):
                step_to(dd)
            cur["d"] += 8
        finally:
            om._at_war = real_at_war
            dp._host_holds_hostage = real_hold
        return eid

    eid = run_war(ids["clerk"], False)
    check("E.1 at war a stranger's envoy is sent home", env(eid)["state"] == "expelled",
          str(env(eid).get("state")))
    eid = run_war(ids["knight"], False)
    check("E.2 one of the dynasty is not sent home (the host spares him)",
          env(eid)["state"] == "posted" and env(eid).get("hostage_weighed") == 1,
          str(env(eid).get("state")))
    eid = run_war(ids["knight"], True)
    check("E.3 ...or holds him hostage (PRISONER_OF their title)",
          env(eid)["state"] == "hostage" and bool(dg.edge_of(conn, ids["knight"])),
          str(env(eid).get("state")))
    # finding 5: the hostage is tied to the war, so its peace frees him
    dg.release(conn, ids["knight"], "probe")
    real_wb = dp.war_between
    dp.war_between = lambda *a, **k: "w_probe_hostage"
    try:
        eid = run_war(ids["knight"], True)
    finally:
        dp.war_between = real_wb
    wid = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) RETURN p.war_id",
               {"c": ids["knight"]})
    check("E.3b the envoy hostage carries the war's id", bool(wid) and wid[0] == "w_probe_hostage", str(wid))
    freed = dg.release_war_edges(conn, "w_probe_hostage")
    check("E.3c that war's peace frees him", ids["knight"] in freed and not dg.edge_of(conn, ids["knight"]),
          str(freed))
    drop_all()
    # the watch never takes an envoy
    real_wp = om.watch_p
    om.watch_p = lambda *a, **k: 1.0
    try:
        eid = new_envoy(ids["clerk"])
        mis = {"id": "m_probe", "kind": "spy_on_realm", "state": "running", "owner_pid": host,
               "officer_cid": ids["clerk"], "target_tid": top, "arrive_day": 0,
               "due_day": cur["d"] + 500}
        stt = {"missions": [dict(mis)], "tidings": [], "day": cur["d"]}
        caught = 0
        for dd in range(cur["d"], cur["d"] + 60):
            out = {"tidings": [], "events": []}
            om._watch(conn, stt, dd, pid, out)
            caught += len(out["events"])
        check("E.4 over 60 days the watch never takes a resident envoy",
              caught == 0 and stt["missions"][0]["state"] == "running", str(stt["missions"]))
    finally:
        om.watch_p = real_wp
    drop_all()

    # ------------------------------------------------------ F. defection
    print("\nF. defection")
    real_h01 = om.h01
    om.h01 = lambda k: 0.0 if str(k).startswith("envoy_turn") else real_h01(k)
    try:
        for who, label in ((ids["noble"], "open"), (ids["knight"], "quiet")):
            drop_all()
            eid = new_envoy(who)
            conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $t, "
                         "c.visible_traits = [], c.intrigue = $i",
                         {"c": who, "t": ["Deceitful"] if label == "quiet" else [],
                          "i": 0})
            _set_rel(conn, who, pid, "OPINION_OF", -60)
            _set_rel(conn, who, host, "OPINION_OF", 60)
            d = int(env(eid)["arrive_day"]) + dp.ENVOY_LOYALTY_OFFSET
            st_ = dp.load_state(conn)
            dp._envoy_loyalty(conn, st_, st_["envoys"][eid], d,
                              {"g": None, "ws": None, "pid": pid, "alive": {who}})
            dp.save_state(conn, st_)
            e = env(eid)
            if label == "open":
                dd = _rows(conn, "MATCH (x:Deed {kind: 'envoy_defected'}) RETURN x.id, x.victim_id")
                check("F.1 open defection: he leaves their service, a public deed is minted",
                      e["state"] == "defected" and e["defected"] == "open" and e["turned_by"] == host
                      and any(r[1] == pid for r in dd), f"{e.get('state')} {dd}")
            else:
                check("F.2 quiet defection: still posted, a double agent",
                      e["state"] == "posted" and e["defected"] == "quiet" and e["turned_by"] == host,
                      str({k: e.get(k) for k in ('state', 'defected')}))
                n0 = len(items_of("envoy_report"))
                st_ = dp.load_state(conn)
                dp._envoy_report(conn, st_, st_["envoys"][eid], d + 15,
                                 {"g": None, "ws": None, "pid": pid, "alive": {who}})
                dp.save_state(conn, st_)
                reps = items_of("envoy_report", who)
                check("F.3 his reports ride false and carry no intent",
                      len(reps) == n0 + 1 and reps[-1]["false_report"] is True
                      and "intent" not in reps[-1]["payload"], str(reps[-1:])[:200])
    finally:
        om.h01 = real_h01
    drop_all()

    # --------------------------------------------- G. the chancellor suggests
    print("\nG. the chancellor suggests")
    drop_all()
    set_dip(chan, 15)
    _set_rel(conn, ruler, pid, "OPINION_OF", 10)
    dp.edit(conn, lambda s: s.__setitem__("chancellor_envoy", {}))
    gday = cur["d"] + 400
    s1 = dp.chancellor_suggest(conn, day_ord=gday)
    sug = s1.get("suggestion") or {}
    check("G.1 a suggestion is tabled (a soul, a court, a task)",
          s1.get("ok") and sug.get("candidate_cid") and sug.get("target_tid")
          and sug.get("task") == "improve_relations"
          and int(sug["expires_day"]) == gday + 21, str(s1))
    s2 = dp.chancellor_suggest(conn, day_ord=gday)
    check("G.2 at most one is open", not s2.get("ok"), str(s2))
    check("G.3 nothing is posted by itself", not dp.envoys_of(conn, pid))
    dc = dp.decline_envoy_suggestion(conn, pid, day_ord=gday + 1)
    ce = dp.load_state(conn)["chancellor_envoy"]
    check("G.4 decline sets the cooldowns",
          dc.get("ok") and ce["open"] is None and ce["global_until"] == gday + 1 + 15
          and ce["cooldowns"].get(f"{sug['candidate_cid']}|{sug['target_tid']}") == gday + 31, str(ce))
    s3 = dp.chancellor_suggest(conn, day_ord=gday + 2)
    check("G.5 and the chancellor holds his tongue meanwhile", not s3.get("ok"), str(s3))
    dp.edit(conn, lambda s: s.__setitem__("chancellor_envoy", {}))
    s4 = dp.chancellor_suggest(conn, day_ord=gday + 50)
    if s4.get("ok"):
        ac = dp.accept_envoy_suggestion(conn, pid, day_ord=gday + 51)
        check("G.6 accepted, the envoy is posted through the one door",
              ac.get("ok") and len(dp.envoys_of(conn, pid)) == 1, str(ac))
    else:
        check("G.6 a second suggestion", False, str(s4))
    drop_all()
    dp.edit(conn, lambda s: s.__setitem__("chancellor_envoy", {}))
    s5 = dp.chancellor_suggest(conn, day_ord=gday + 100)
    dp.edit(conn, lambda s: None)
    dp.daily_step(conn, gday + 100 + 22 + 1)
    ce = dp.load_state(conn)["chancellor_envoy"]
    check("G.7 left unanswered it lapses after 21 days with a cooldown",
          s5.get("ok") and (ce["open"] is None or ce["open"].get("created_day") != gday + 100)
          and ce["global_until"] >= gday + 100 + 22, str(ce)[:300])
    drop_all()

    # ---------------------------------------------------- H. NPC parity
    print("\nH. NPC parity")
    drop_all()
    dp.edit(conn, lambda s: s.__setitem__("chancellor_envoy", {"open": None, "cooldowns": {},
                                                               "global_until": 10 ** 9}))
    npc_cid = ids["noble"]
    # an NPC lord (the court's ruler) sends one of his own to the player's court
    npc_by = ruler
    npc_top = om._top_title_of(om._graph(conn), npc_by)
    d_h = cur["d"] + 500
    eid = mk_env(npc_by, npc_cid, top, d_h)
    e = env(eid)
    force("success")
    step_to(int(e["arrive_day"]))
    due = int(env(eid)["task_due_day"])
    step_to(due)
    e = env(eid)
    check("H.1 an NPC lord's envoy answers its own task: no waiting on a lord",
          e["awaiting_continue"] is False and int(e["task_started_day"]) == due, str(e)[:300])
    dp._task_odds = real_odds
    # a report to the NPC commits on arrival, with no letter
    rday = int(e["arrive_day"]) + dp.ENVOY_REPORT_DAYS
    step_to(rday + 85)
    its = [i for i in carriers.items(conn) if i["source_cid"] == npc_cid and i["kind"] == "envoy_report"]
    check("H.2 the NPC's report is dispatched and committed by the pipeline (no letter)",
          its and its[0]["state"] in ("committed", "void") and not any(i["word_id"] for i in its),
          str([(i["state"], i["word_id"], i["sent_day"], i["arrive_day"], rday + 30) for i in its]))
    until = ((rk._load(conn)["p"].get(npc_by) or {}).get("k") or {}).get(top)
    check("H.3 and the NPC lord now knows the realm his envoy sits in", bool(until), str(until))
    # the AI posts through the same door
    drop_all()
    old = dp.AI_ENVOY_P
    dp.AI_ENVOY_P = 1.0
    try:
        stx = dp.load_state(conn)
        before = len(stx.get("envoys") or {})
        dp._ai_envoys(conn, stx, cur["d"] + 700, om._month_key(cur["d"] + 700), om._graph(conn))
        posted = [x for x in (stx.get("envoys") or {}).values()]
    finally:
        dp.AI_ENVOY_P = old
    check("H.4 the AI posts (capped) with task fields, under the span",
          len(posted) - before <= dp.AI_ENVOY_CAP
          and all("task" in x and "task_due_day" in x for x in posted), str(posted)[:200])
    drop_all()

    # --------------------------------------------------- I. catch-up
    print("\nI. N daily steps equal one jump")
    force("success")
    drop_all()
    dp.edit(conn, lambda s: s.__setitem__("chancellor_envoy", {"open": None, "cooldowns": {},
                                                               "global_until": 10 ** 9}))
    _set_rel(conn, host, pid, "OPINION_OF", 0)
    _set_rel(conn, host, pid, "TRUST_OF", 0)
    d_i = int(dp.load_state(conn)["cursor"])
    eid = mk_env(pid, ids["noble"], tid, d_i)
    e0 = env(eid)
    snap = dp.load_state(conn)
    import json
    snap_js = json.dumps(snap)
    last = int(e0["arrive_day"]) + dp.ENVOY_REPORT_DAYS + 1
    for dd in range(snap["cursor"] + 1, last + 1):
        dp.daily_step(conn, dd)
    a = dp.load_state(conn)
    ea = {k: a["envoys"][eid].get(k) for k in ("task", "task_due_day", "awaiting_continue",
                                               "last_outcome", "state", "landed")}
    ca = sorted((i["kind"], i["arrive_day"], i["sent_day"]) for i in a.get("carriers", {}).values()
                if i["source_cid"] == ids["noble"])
    ka = sorted((k, v["state"]) for k, v in a["envoys"].items())
    _set_rel(conn, host, pid, "OPINION_OF", 0)
    _set_rel(conn, host, pid, "TRUST_OF", 0)
    dp.save_state(conn, json.loads(snap_js))
    dp.daily_step(conn, last)
    b = dp.load_state(conn)
    eb = {k: b["envoys"][eid].get(k) for k in ea}
    cb = sorted((i["kind"], i["arrive_day"], i["sent_day"]) for i in b.get("carriers", {}).values()
                if i["source_cid"] == ids["noble"])
    kb = sorted((k, v["state"]) for k, v in b["envoys"].items())
    check("I.1 the envoy is where a month of days played left him", ea == eb, f"{ea} {eb}")
    check("I.2 the same reports are on the road", ca == cb and len(ca) >= 1, f"{ca} {cb}")
    check("I.3 the AI's monthly postings agree too (same envoys, same states)", ka == kb, f"{ka} {kb}")
    dp._task_odds = real_odds
    drop_all()

    set_dip(chan, old_dip)


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
