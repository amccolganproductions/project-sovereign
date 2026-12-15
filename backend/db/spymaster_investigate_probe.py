"""
spymaster_investigate_probe.py - THE SPYMASTER SWEEPS HIS OWN COURT (Epic C,
phase C3 part 2, checked by part 5).

  A. THE MISSION: investigate_court starts at home (no road), costs a folk-
     routed 36d a month, can be stood down at once, and the spymaster stays
     'at home watching' (dungeon._spymaster_at_home, the book's duty line).
  B. NO OMNISCIENCE: the odds word in the book and contest() are identical
     with and without a secret plot in the court.
  C. THE DAY'S ODDS (investigate_plot_p): his intrigue up, hers down, a looser
     plot up, more mouths up, a spymaster who despises the lord cuts it.
  D. CATCH-UP: N daily passes and one N-day jump find the same deeds on the
     same days (the roll is keyed on mission|plot|day).
  E. A TRAITOR SPYMASTER (himself in the ring) finds nothing of it in 90 days
     - and the same plot WITHOUT him in it is found (not a vacuous pass).
  F. SPEED OF WORD: the find reaches the lord only as word - his KNOWS_DEED is
     absent until the spymaster is heard (word.deliver_for_bearer), then it is
     'told' and 'certain', outer ring first, and no spurious 'informed' deed.
  G. NPC PARITY: an AI ruler with a plot at his court sets his spymaster to
     sweep it (own cap and cursor: AI_MONTH_CAP untouched); a hit teaches the
     AI ruler (told, certain) and his counterplay fires.

Fixtures are built here (an unplayed world has no plots): plots.create_plot /
add_member and edges set directly. Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe spymaster_investigate_probe
"""
import copy
import datetime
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


def _set_edge(conn, a, b, table, v):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                 f"(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                 {"a": a, "b": b, "s": int(v)})


_seq = {"i": 0}


def main_():
    import main as m
    conn = m.conn
    from db import council_engine  # noqa: F401  (loads the council schema)
    from db import deeds, diplomacy as dp, dungeon as dg, plots, word
    from db import finance_engine as fe
    from db import officer_missions as om
    from db import war_engine as we
    from db.placeholder_generator import insert_placeholder_char
    dg.ensure_schema(conn)

    pid = dp.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    day0 = dp._today(conn)
    spy = om.seat_holder(conn, pid, "spymaster")
    check("0. substrate: the lord, his seal and a spymaster",
          bool(pid and top and spy), f"{pid} {top} {spy}")
    if not (pid and top and spy):
        return
    court = om._seat_fort(conn, pid)
    room = (_one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                       "(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                       "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
                 {"f": court}) or [""])[0]
    check("0b. the lord's court has a room to stage in", bool(court and room),
          f"{court}/{room}")
    if not (court and room):
        return
    year = datetime.date.fromordinal(day0).year
    now_min = day0 * 1440 + 500
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})
    st0 = fe._load_state(conn)
    st0["missions"] = []
    st0["tidings"] = []
    fe._save_state(conn, st0)

    def mk_soul(tag, loc=room, intrigue=None):
        _seq["i"] += 1
        cid = f"sip_{tag}_{_seq['i']}"
        insert_placeholder_char(conn, cid, f"Probe {tag}{_seq['i']}",
                                datetime.date(year - 30, 4, 12), "Male",
                                roles=["Noble"])
        if loc:
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
        if intrigue is not None:
            conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = $v",
                         {"c": cid, "v": int(intrigue)})
        return cid

    def stage_plot(tag, target, court_id, t0, *, n_sup=3, secrecy=5,
                   leader_intrigue=0, extra=()):
        ldr = mk_soul(tag + "ldr", intrigue=leader_intrigue)
        p = plots.create_plot(conn, kind="kill", aim="poison", leader_id=ldr,
                              target_id=target, court_id=court_id,
                              started_min=t0, place_id=room, secrecy=secrecy)
        rec = mk_soul(tag + "rec")
        plots.add_member(conn, p, rec, "recruit", since_min=t0 + 1, place_id=room)
        sups = []
        for _i in range(n_sup):
            s = mk_soul(tag + "sup")
            plots.add_member(conn, p, s, "supporter", since_min=t0 + 2,
                             place_id=room)
            sups.append(s)
        for cid, role in extra:
            plots.add_member(conn, p, cid, role, since_min=t0 + 3, place_id=room)
        return p, ldr, rec, sups

    def retire(*plot_ids):
        for p in plot_ids:
            plots.set_state(conn, p, "abandoned", now_min=now_min)

    def mission(mid):
        return next((x for x in fe._load_state(conn)["missions"]
                     if x["id"] == mid), None)

    # keep the world quiet: the AI's monthly passes never fire in our steps
    mk_end = om._month_key(day0 + 400)

    def quiet(s):
        s["mission_month"] = mk_end
        s["ai_inv_month"] = mk_end
        return s

    # the only plots in this world are the ones this probe stages
    pre_plots = _rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing', "
                            "'ripe'] RETURN p.id ORDER BY p.id")
    for (p,) in pre_plots:
        plots.set_state(conn, p, "abandoned", now_min=now_min)

    # ----------------------------------------------------------- A. mission
    print("\nA. the mission")
    r = om.start_mission(conn, pid, top, "investigate_court", spy, top, day0)
    check("A.1 the sweep starts at home on the lord's own seal", r.get("ok"),
          str(r))
    mid = r.get("id")
    mm = mission(mid) or {}
    check("A.2 no road: not a travelling matter, 90 days, 36d a month",
          not om.is_travel(mm) and mm.get("due_day") == day0 + 90
          and mm.get("cost_month") == 36 and mm.get("state") == "running",
          str(mm))
    r2 = om.start_mission(conn, pid, top, "investigate_court", spy, top, day0)
    check("A.3 one sweep at a time", not r2.get("ok"), str(r2))
    ms = om.month_step(conn, fe._load_state(conn),
                       {"id": top, "holder_cid": pid}, {})
    line = (ms.get("lines") or [{}])[0]
    check("A.4 the month's 36d rides one folk-routed Missions line (coin goes to "
          "the county's folk, never burned)",
          ms.get("gold_delta") == -36 and line.get("amount") == -36
          and line.get("folk") is True and line.get("step") == "missions", str(ms))
    check("A.5 a sweeping spymaster is still 'at home watching' the court "
          "(escape odds and foreign-spy watch keep full strength)",
          dg._spymaster_at_home(conn, pid))
    book = om.council_book(conn, pid)
    seat = next(s for s in book["seats"] if s["seat"] == "spymaster")
    check("A.6 the book's duty line stays 'watches the court' and the task shows",
          seat["duty"] == "watches the court"
          and (seat.get("task") or {}).get("kind") == "investigate_court",
          str(seat.get("duty")))

    # ------------------------------------------------- B. no omniscience
    print("\nB. the odds say nothing of what is in the court")
    g = om._graph(conn)
    mrow = mission(mid)
    c_before = om.contest(conn, mrow, fe._load_state(conn), g)
    word_before = seat["task"]["odds"]
    p_a, ldr_a, _rec_a, _sup_a = stage_plot("a", pid, court, now_min - 3000)
    book2 = om.council_book(conn, pid)
    seat2 = next(s for s in book2["seats"] if s["seat"] == "spymaster")
    c_after = om.contest(conn, mrow, fe._load_state(conn), g)
    check("B.1 contest() and the book's odds word are identical before and "
          "after a secret plot is minted at the lord's court",
          c_before["p"] == c_after["p"] and c_before["word"] == c_after["word"]
          and word_before == seat2["task"]["odds"],
          f"{c_before} {c_after} {word_before} {seat2['task']['odds']}")
    check("B.2 and the sweep's odds are not drawn against the plot's leader",
          c_after.get("counterpart") == "", str(c_after))

    # ------------------------------------------------------ C. day's odds
    print("\nC. a day's odds (investigate_plot_p)")

    def ip(plot, members, spy_i=None, opinion=None):
        if spy_i is not None:
            conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = $v",
                         {"c": spy, "v": int(spy_i)})
        if opinion is not None:
            _set_edge(conn, spy, pid, "OPINION_OF", opinion)
        return om.investigate_plot_p(conn, spy, pid, plot, members)

    old_int = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.intrigue",
                   {"c": spy})[0]
    old_op = _one(conn, "MATCH (:Character {id: $s})-[r:OPINION_OF]->"
                        "(:Character {id: $p}) RETURN r.score",
                  {"s": spy, "p": pid})
    lead_hi = mk_soul("lh", loc="", intrigue=18)
    lead_lo = mk_soul("ll", loc="", intrigue=2)
    mem1 = [{"cid": "x"}]
    mem4 = [{"cid": "x"}] * 4
    plot_lo = {"leader_id": lead_lo, "secrecy": 80}
    plot_hi = {"leader_id": lead_hi, "secrecy": 80}
    p_skill_hi = ip(plot_lo, mem1, spy_i=14, opinion=40)
    p_skill_lo = ip(plot_lo, mem1, spy_i=6)
    check("C.1 his intrigue raises the day's chance", p_skill_hi > p_skill_lo,
          f"{p_skill_hi} {p_skill_lo}")
    p_lead_lo = ip(plot_lo, mem1, spy_i=10)
    p_lead_hi = ip(plot_hi, mem1)
    check("C.2 the leader's intrigue lowers it", p_lead_hi < p_lead_lo,
          f"{p_lead_hi} {p_lead_lo}")
    p_sec_hi = ip({"leader_id": lead_lo, "secrecy": 90}, mem1)
    p_sec_lo = ip({"leader_id": lead_lo, "secrecy": 30}, mem1)
    check("C.3 a plot kept less secret is found sooner", p_sec_lo > p_sec_hi,
          f"{p_sec_lo} {p_sec_hi}")
    p_m1 = ip(plot_lo, mem1)
    p_m4 = ip(plot_lo, mem4)
    check("C.4 every plotter beyond the leader is a loose mouth", p_m4 > p_m1,
          f"{p_m4} {p_m1}")
    p_loyal = ip(plot_lo, mem4, opinion=30)
    p_betray = ip(plot_lo, mem4, opinion=-60)
    check("C.5 a spymaster who despises the lord soft-pedals it (x0.25)",
          abs(p_betray - p_loyal * 0.25) < 0.0006 and p_betray < p_loyal,
          f"{p_betray} vs {p_loyal}")
    conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = $v",
                 {"c": spy, "v": int(old_int or 0)})
    if old_op is not None:
        _set_edge(conn, spy, pid, "OPINION_OF", int(old_op[0]))
    _set_edge(conn, spy, pid, "OPINION_OF", 30)   # a loyal man for the rest
    retire(p_a)

    # ------------------------------------------------------ D. catch-up
    print("\nD. catch-up: N daily passes == one N-day jump")
    conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 20", {"c": spy})
    om.cancel_mission(conn, pid, mid, day0)
    r = om.start_mission(conn, pid, top, "investigate_court", spy, top, day0)
    mid = r.get("id")
    p_d, ldr_d, rec_d, sup_d = stage_plot("d", pid, court, now_min - 2000,
                                          n_sup=3, secrecy=5)
    base = quiet(copy.deepcopy(fe._load_state(conn)))
    n_days = 60

    def finds(out):
        return [(e["plot_id"], e["deed_id"], e["day"]) for e in out["events"]
                if e.get("kind") == "investigate_find"]

    st_a = copy.deepcopy(base)
    got_a = []
    for d in range(day0 + 1, day0 + n_days + 1):
        got_a += finds(om.daily_step(conn, st_a, d))
    st_b = copy.deepcopy(base)
    got_b = finds(om.daily_step(conn, st_b, day0 + n_days))
    ma = next(x for x in st_a["missions"] if x["id"] == mid)
    mb = next(x for x in st_b["missions"] if x["id"] == mid)
    check("D.1 the sweep finds something to compare (5 plot deeds in the ring)",
          len(got_a) >= 2, str(got_a))
    check("D.2 N daily passes and one N-day jump find the same deeds on the "
          "same days", got_a == got_b, f"{got_a} vs {got_b}")
    check("D.3 ... and leave the same report ledger and sweep cursor",
          ma.get("reported_deeds") == mb.get("reported_deeds")
          and ma.get("swept_day") == mb.get("swept_day") == day0 + n_days,
          f"{ma.get('reported_deeds')} {mb.get('reported_deeds')}")
    order = [d for (_p, d, _day) in got_a]
    kinds = [(deeds.get(conn, d) or {}).get("kind") for d in order]
    rank = {"pledged": 0, "conspired": 1, "plot_begun": 2}
    check("D.4 the outer ring is found first (pledged, conspired, plot_begun)",
          [rank[k] for k in kinds] == sorted(rank[k] for k in kinds), str(kinds))
    check("D.5 one deed a day at most", len({x[2] for x in got_a}) == len(got_a))

    # ------------------------------------------------- F. speed of word
    # (before E: the plot above is still the live one with word queued)
    print("\nF. the find reaches the lord as word, never as a written fact")
    check("F.1 the lord KNOWS none of it yet (no KNOWS_DEED written onto him)",
          all(deeds.via_of(conn, pid, d) == "" for d in order),
          str([(d, deeds.via_of(conn, pid, d)) for d in order]))
    check("F.2 the spymaster learned the first by 'evidence'",
          bool(order) and deeds.via_of(conn, spy, order[0]) == "evidence",
          str(deeds.via_of(conn, spy, order[0]) if order else ""))
    open_items = [(ev, w) for ev, _det, w in word._open_items(conn)
                  if w.get("kind") == "spymaster_find"
                  and w.get("deed_id") == order[0]]
    w0 = open_items[0][1] if open_items else {}
    check("F.3 the finding is queued as an URGENT household word by the "
          "spymaster, carrying a 'certain' belief for delivery",
          bool(open_items) and w0.get("scope") == word.HOUSEHOLD
          and w0.get("urgent") is True and w0.get("bearer") == spy
          and (w0.get("belief") or {}).get(order[0]) == "certain", str(w0))
    check("F.4 'Hear his news' would offer it",
          bool(word.pending_for_bearer(conn, pid, spy)))
    res = word.deliver_for_bearer(conn, pid, spy, now_min=now_min + 10)
    check("F.5 heard, the lord KNOWS it 'told' and holds it 'certain'",
          res.get("ok") and order[0] in (res.get("deed_ids") or [])
          and deeds.via_of(conn, pid, order[0]) == "told"
          and (_one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN r.belief",
                    {"c": pid, "d": order[0]}) or [""])[0] == "certain",
          str(res))
    informed = _rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' "
                           "AND d.ref_id = $p RETURN d.id", {"p": p_d})
    check("F.6 a spymaster's find mints no spurious 'informed' deed",
          not informed, str(informed))
    retire(p_d)

    # ------------------------------------------------ E. traitor spymaster
    print("\nE. a spymaster who is himself in the plot")
    om.cancel_mission(conn, pid, mid, day0)
    r = om.start_mission(conn, pid, top, "investigate_court", spy, top, day0)
    mid = r.get("id")
    p_e, ldr_e, _rec_e, _sup_e = stage_plot("e", pid, court, now_min - 1000,
                                            n_sup=3, secrecy=5,
                                            extra=[(spy, "supporter")])
    check("E.1 the spymaster is in the ring",
          spy in [x["cid"] for x in plots.members_of(conn, p_e)])
    left = [x for x in plots.undiscovered_plot_deeds(
        conn, pid, court, exclude_member_cid=spy) if x["plot"]["id"] == p_e]
    check("E.2 undiscovered_plot_deeds(exclude_member_cid=spy) hides the plot",
          not left)
    base = quiet(copy.deepcopy(fe._load_state(conn)))
    st_e = copy.deepcopy(base)
    got_e = []
    for d in range(day0 + 1, day0 + 91):
        got_e += finds(om.daily_step(conn, st_e, d))
    me = next((x for x in st_e["missions"] if x["id"] == mid), {})
    check("E.3 ninety daily passes uncover nothing of his own ring",
          not got_e and not me.get("reported_deeds"), str(got_e))
    plots.remove_member(conn, p_e, spy)
    st_e2 = copy.deepcopy(base)
    got_e2 = finds(om.daily_step(conn, st_e2, day0 + 90))
    check("E.4 control: the same plot WITHOUT him in it is found by the same "
          "sweep (the empty result above is not vacuous)", len(got_e2) >= 1,
          str(got_e2))
    retire(p_e)
    om.cancel_mission(conn, pid, mid, day0)

    # ------------------------------------------------------ G. NPC parity
    print("\nG. an AI ruler's spymaster sweeps his own court")
    held = set(om._graph(conn)["holder"].values())
    rulers = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
              "AND NOT coalesce(c.is_dead, false) RETURN DISTINCT c.council_of")})
    ai_ruler = next((r for r in rulers if r and r != pid and r in held
                     and om.seat_holder(conn, r, "spymaster")
                     and om._seat_fort(conn, r)), "")
    check("G.0 an AI ruler with a spymaster and a seat exists on this world",
          bool(ai_ruler))
    if not ai_ruler:
        return
    ai_spy = om.seat_holder(conn, ai_ruler, "spymaster")
    ai_fort = om._seat_fort(conn, ai_ruler)
    p_g, ldr_g, _r, _s = stage_plot("g", ai_ruler, ai_fort, now_min - 500,
                                    n_sup=3, secrecy=5)
    conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 20", {"c": ai_spy})
    _set_edge(conn, ai_spy, ai_ruler, "OPINION_OF", 40)
    st_g = fe._load_state(conn)
    st_g["mission_month"] = om._month_key(day0)     # ai_month stays unasked
    started = 0
    for _i in range(8):
        st_g["ai_inv_month"] = 0
        started += om.ai_investigate_month(conn, st_g, day0, pid)
        if any(x.get("officer_cid") == ai_spy for x in st_g["missions"]):
            break
    mg = next((x for x in st_g["missions"]
               if x.get("officer_cid") == ai_spy
               and x.get("kind") == "investigate_court"), None)
    check("G.1 a ruler with a secret plot at his seat sets his spymaster to "
          "sweep it (an AI sweep, no coin charged)",
          bool(mg) and mg.get("ai") is True and mg.get("cost_month") == 0
          and not om.is_travel(mg), str(mg))
    check("G.2 the AI sweeps keep their own cursor: the foreign-mission month "
          "and AI_MONTH_CAP are untouched",
          st_g.get("mission_month") == om._month_key(day0)
          and st_g.get("ai_inv_month") == om._month_key(day0)
          and not [x for x in st_g["missions"] if x.get("ai")
                   and x.get("kind") != "investigate_court"], str(started))
    if not mg:
        return
    st_g["mission_month"] = mk_end
    st_g["ai_inv_month"] = mk_end
    got_g = []
    for d in range(day0 + 1, day0 + 91):
        got_g += finds(om.daily_step(conn, st_g, d))
        if got_g:
            break
    check("G.3 the AI spymaster's sweep turns up a deed of the plot",
          bool(got_g) and got_g[0][0] == p_g, str(got_g))
    if got_g:
        did = got_g[0][1]
        check("G.4 the AI ruler is TOLD at once (told, certain) - no walk-up "
              "for an off-screen court",
              deeds.via_of(conn, ai_ruler, did) == "told"
              and (_one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                              "(d:Deed {id: $d}) RETURN r.belief",
                        {"c": ai_ruler, "d": did}) or [""])[0] == "certain")
        exposed = plots.exposed_doers_of_deed(conn, deeds.get(conn, did))
        cases = _rows(conn, "MATCH (k:CaseNode) WHERE k.accused_id IN $e "
                            "RETURN k.id ORDER BY k.id", {"e": exposed})
        held_ = [c for c in exposed if dg.edge_of(conn, c)]
        pl = plots.get_plot(conn, p_g)
        alerted = (pl or {}).get("detail_obj", {}).get("alerted_min")
        check("G.5 his counterplay fires (a charge laid, a man seized, or the "
              "ring put on its guard)",
              bool(cases or held_ or alerted),
              f"cases={cases} held={held_} plot={pl}")
    retire(p_g)


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
