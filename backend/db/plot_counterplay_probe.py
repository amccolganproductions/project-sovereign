"""
plot_counterplay_probe.py - THE LORD'S COUNTERPLAY AGAINST A PLOT (Epic C,
phase C3, parts 1-4, checked by part 5).

Every fixture is built here (an unplayed world has no plots and no grudges):
plots.create_plot / add_member, KNOWS_DEED through deeds.learn, edges set
directly. Offline sections A-I run on the world copy in this process; section J
boots a real uvicorn on a SECOND copy (scenario_harness, SOVEREIGN_NO_LLM=1) and
drives the parley chips over HTTP.

  A. PRESSING a plot deed (deeds.press / justice_api.accuse): told, letter,
     confessed and evidence all press, a disbelieved holding does not; a
     commoner is charged at the moot, a noble bound over to the shire; a
     pledge charges only the supporter.
  B. PUT IT TO (confrontable_deeds, on_plot_deed_confronted): the plot deed is
     offered even 1-on-1 (tellable is empty), a deny/put_to bleeds secrecy and
     alerts the ring, a recruit's admission leaves the ring and gives the
     leader's beginning, a leader's admission exposes the plot.
  C. ARREST (dungeon.can_arrest / arrest): a known plot deed is a LAWFUL arrest
     (cell, council seat vacated, leader exposes / member leaves the ring); bare
     suspicion is tyranny, with its price paid through the real edges
     (prisoner -45/-35, kin -25/-15, councillors and direct vassals -10/-10 and
     +8 fear); a soul beyond the hall, or a foreign ruler, is out of reach.
  D. THE DEEDS SHEET: a plotter at his own distant seat is 'not here to seize;
     lay it before the court'; a pledge lists the supporter only.
  E. NPC RULER PARITY (dungeon.npc_ruler_counterplay): the ruthless, or a ripe
     plot, with the plotter in his hall -> arrest; the honourable -> press;
     out of reach -> press.
  F. TORTURE of a treason prisoner yields the plot deeds he knows ('confessed'),
     on a keyed roll that a bold man passes more often.
  G. HOUSEHOLD WITNESSES (ruling c3.0 A): a servant who sees a plot against
     her own lord is never to 'press'; a witness of another house still may.
  H. RING COMPARTMENTALISATION end to end: catching, pressing, confronting and
     arresting on a pledged deed never expose the leader.
  J. HTTP: the 1-on-1 'Put it to' list and the arrest chip over a real server.

Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe plot_counterplay_probe
"""
import datetime
import json
import os
import sys
import tempfile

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


def _score(conn, table, a, b):
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                     f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(row[0] or 0) if row else 0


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
    from db import council_engine  # noqa: F401
    from db import deed_witness, deeds, diplomacy as dp, dungeon as dg
    from db import justice_engine as je, lieges, name_knowledge as nk, plots
    from db import temperament, war_engine as we
    import deeds_api
    import justice_api
    from db.placeholder_generator import insert_placeholder_char
    dg.ensure_schema(conn)

    pid = dp.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    day0 = dp._today(conn)
    year = datetime.date.fromordinal(day0).year
    now_min = day0 * 1440 + 500
    hall = dg._loc_of(conn, pid)
    fort = dg._fort_of_here(conn, pid)
    check("0. substrate: the lord, his seal, and his hall",
          bool(pid and top and hall and fort), f"{pid} {top} {hall} {fort}")
    if not (pid and top and hall and fort):
        return
    own_forts = {f for f in (we._county_fort(conn, t) for t in dg._titles_of(conn, pid)
                             + [top]) if f}
    check("0b. the lord stands in a hall of his own (the arrest reach)",
          fort in own_forts, f"{fort} not in {own_forts}")
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})
    # the only plots in this world are the ones staged here
    for (p,) in _rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing', "
                            "'ripe'] RETURN p.id ORDER BY p.id"):
        plots.set_state(conn, p, "abandoned", now_min=now_min)

    def mk_soul(tag, loc=None, traits=(), noble=True, intrigue=None, serves=""):
        _seq["i"] += 1
        cid = f"pcp_{tag}_{_seq['i']}"
        insert_placeholder_char(conn, cid, f"Probe {tag}{_seq['i']}",
                                datetime.date(year - 30, 4, 12), "Male",
                                is_noble=noble, roles=["Noble" if noble else "Servant"],
                                visible_traits=list(traits))
        where = hall if loc is None else loc
        if where:
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": where})
        if intrigue is not None:
            conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = $v",
                         {"c": cid, "v": int(intrigue)})
        if serves:
            conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $s",
                         {"c": cid, "s": serves})
        return cid

    def meet(a, b):
        nk.ensure_knows_name(conn, a, b, "met", now_min)

    def stage(tag, target, *, n_rec=1, n_sup=0, state="brewing", aim="poison",
              noble=True, where=None, t0=None, court_id=None):
        """A plot with a leader, `n_rec` recruits and `n_sup` supporters, all
        standing in `where` (the lord's hall by default)."""
        t0 = t0 if t0 is not None else now_min - 4000
        ldr = mk_soul(tag + "L", loc=where, noble=noble)
        p = plots.create_plot(conn, kind="kill", aim=aim, leader_id=ldr,
                              target_id=target, court_id=court_id or fort,
                              started_min=t0, place_id=hall, secrecy=60,
                              state=state)
        recs, sups = [], []
        for _i in range(n_rec):
            r = mk_soul(tag + "R", loc=where, noble=noble)
            plots.add_member(conn, p, r, "recruit", since_min=t0 + 1, place_id=hall)
            recs.append(r)
        for _i in range(n_sup):
            s = mk_soul(tag + "S", loc=where, noble=noble)
            plots.add_member(conn, p, s, "supporter", since_min=t0 + 2,
                             place_id=hall)
            sups.append(s)
        for c in [ldr] + recs + sups:
            meet(pid, c)
        return {"plot": p, "ldr": ldr, "rec": recs, "sup": sups,
                "begun": f"deed_plot_begun_{p}",
                "cons": [f"deed_conspired_{p}_{r}" for r in recs],
                "pled": [f"deed_pledged_{p}_{s}" for s in sups]}

    def lord_learns(did, via="told", belief=None):
        return deeds.learn(conn, pid, did, via, now_min, feel=False, queue=False,
                           belief=belief)

    def held(cid):
        return dg.edge_of(conn, cid)

    def case_rows(did):
        return _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                           "RETURN coalesce(k.accused_id, ''), k.state, k.court, "
                           "k.crime ORDER BY k.id", {"d": did})

    # ------------------------------------------------------------ A. press
    print("\nA. pressing a plot deed at court")
    for via in ("told", "letter", "confessed", "evidence"):
        s = stage("pv" + via, pid)
        lord_learns(s["begun"], via)
        rows = [r for r in justice_api.accusable_deeds(conn, pid, [s["ldr"]])
                if r["deed_id"] == s["begun"]]
        check(f"A.1 a plot deed learned '{via}' can be laid before the court "
              "as treason",
              len(rows) == 1 and rows[0]["pressable"]
              and rows[0]["matter"] == justice_api.matter_of("treason"),
              str(rows))
    s = stage("pdis", pid)
    lord_learns(s["begun"], "told", belief="disbelieved")
    # crime-flow C2.4: belief gates nothing the player may do - a deed he disbelieves
    # stays on the list (still his to press), the row carrying his belief
    _a2 = [r for r in justice_api.accusable_deeds(conn, pid, [s["ldr"]])
           if r["deed_id"] == s["begun"]]
    check("A.2 a deed the lord DISBELIEVES stays on the list, marked disbelieved",
          len(_a2) == 1 and _a2[0].get("belief") == "disbelieved", str(_a2))
    check("A.3 treason is the plot deeds' crime key",
          (deeds.get(conn, s["begun"]) or {}).get("crime_key") == "treason"
          and justice_api.matter_of("treason") == "treason")
    s = stage("pcom", pid, noble=False)
    lord_learns(s["begun"], "told")
    res = justice_api.accuse(conn, pid, s["ldr"], s["begun"], minute=now_min)
    kase = je.case_of(conn, res.get("case_id")) if res.get("ok") else {}
    check("A.4 a commoner plotter is charged at the lord's own moot ('hall', "
          "accused)", res.get("ok") and kase.get("court") == "hall"
          and kase.get("state") == "accused" and kase.get("crime") == "treason",
          f"{res} {kase}")
    check("A.5 pressing the LEADER exposes the plot",
          (plots.get_plot(conn, s["plot"]) or {}).get("state") == "exposed")
    s = stage("pnob", pid, noble=True)
    lord_learns(s["begun"], "told")
    res = justice_api.accuse(conn, pid, s["ldr"], s["begun"], minute=now_min)
    kase = je.case_of(conn, res.get("case_id")) if res.get("ok") else {}
    check("A.6 a noble plotter is bound over to the shire court",
          res.get("ok") and kase.get("court") == "shire"
          and kase.get("state") == "bound_over", f"{res} {kase}")
    # a pact has two accusable doers: pressing the recruit leaves the leader
    s = stage("ppact", pid, n_rec=1)
    lord_learns(s["cons"][0], "told")
    r1 = justice_api.accuse(conn, pid, s["rec"][0], s["cons"][0], minute=now_min)
    left = [r for r in justice_api.accusable_deeds(conn, pid, [s["ldr"]])
            if r["deed_id"] == s["cons"][0]]
    check("A.7 pressing the recruit of a pact leaves the leader pressable on "
          "the same deed", r1.get("ok") and len(left) == 1, f"{r1} {left}")
    check("A.8 ... and the recruit left the ring, the plot still stands",
          s["rec"][0] not in [x["cid"] for x in plots.members_of(conn, s["plot"])]
          and (plots.get_plot(conn, s["plot"]) or {}).get("state") == "brewing")
    r2 = justice_api.accuse(conn, pid, s["ldr"], s["cons"][0], minute=now_min)
    check("A.9 then pressing the leader exposes it",
          r2.get("ok")
          and (plots.get_plot(conn, s["plot"]) or {}).get("state") == "exposed",
          str(r2))

    # ----------------------------------------------------------- B. put to
    print("\nB. put it to him (1-on-1)")
    s = stage("pb", pid, n_rec=1, n_sup=1)
    lord_learns(s["begun"], "told")
    lord_learns(s["pled"][0], "told")
    tell = justice_api.tellable_deeds(conn, pid, [s["ldr"]])
    conf = justice_api.confrontable_deeds(conn, pid, [s["ldr"]])
    check("B.1 1-on-1 with the leader: his own plot deed is not 'tellable' (he "
          "knows it: fresh 0) but it IS confrontable",
          all(r.get("fresh", 0) == 0 for r in tell if r["deed_id"] == s["begun"])
          and [r["deed_id"] for r in conf if r["is_plot"]] == [s["begun"]]
          and [r["doer_id"] for r in conf if r["is_plot"]] == [s["ldr"]],
          f"{[r for r in tell if r['deed_id'] == s['begun']]} {conf}")
    conf_s = justice_api.confrontable_deeds(conn, pid, [s["sup"][0]])
    conf_both = justice_api.confrontable_deeds(conn, pid, [s["sup"][0], s["ldr"]])
    check("B.2 a pledge offers only the SUPPORTER, never the leader behind it",
          [(r["deed_id"], r["doer_id"]) for r in conf_s]
          == [(s["pled"][0], s["sup"][0])]
          and (s["pled"][0], s["ldr"]) not in
          [(r["deed_id"], r["doer_id"]) for r in conf_both],
          f"{conf_s} {conf_both}")
    tell_both = justice_api.tellable_deeds(conn, pid, [s["sup"][0], s["ldr"]])
    check("B.2b a pledge's tellable doers hold the supporter, never the "
          "hidden leader",
          all(s["ldr"] not in r["doers"] for r in tell_both
              if r["deed_id"] == s["pled"][0]), str(tell_both))
    p0 = plots.get_plot(conn, s["plot"])
    out = plots.on_plot_deed_confronted(conn, s["begun"], pid, s["ldr"], "deny",
                                        minute=now_min)
    p1 = plots.get_plot(conn, s["plot"])
    check("B.3 a denial bleeds 10 secrecy and alerts the ring",
          out.get("changed") and p1["secrecy"] == p0["secrecy"] - 10
          and p1["detail_obj"].get("alerted_min") == now_min
          and p1["state"] == "brewing", f"{p0['secrecy']} -> {p1['secrecy']} {out}")
    out = plots.on_plot_deed_confronted(conn, s["begun"], pid, s["ldr"], "put_to",
                                        minute=now_min + 1)
    p2 = plots.get_plot(conn, s["plot"])
    check("B.4 'put_to' (no answer yet) alerts the ring and costs no secrecy "
          "(the soul's own deny/admit carries the cost, once)",
          p2["secrecy"] == p1["secrecy"]
          and p2["detail_obj"].get("alerted_min") == now_min + 1,
          str(p2["secrecy"]))
    s5 = stage("pb5", pid, n_rec=1)
    q0 = plots.get_plot(conn, s5["plot"])["secrecy"]
    plots.on_plot_deed_confronted(conn, s5["cons"][0], pid, s5["rec"][0],
                                  "put_to", minute=now_min)
    plots.on_plot_deed_confronted(conn, s5["cons"][0], pid, s5["rec"][0],
                                  "deny", minute=now_min)
    q1 = plots.get_plot(conn, s5["plot"])["secrecy"]
    check("B.4b the chip then the soul's own denial cost ONE ten, not two",
          q1 == q0 - 10, f"{q0} -> {q1}")
    rec = s["rec"][0]
    check("B.5 before he speaks the lord knows nothing of the leader's beginning "
          "from the recruit",
          deeds.via_of(conn, pid, s["begun"]) == "told")   # learnt above
    s2 = stage("pb2", pid, n_rec=1)
    out = plots.on_plot_deed_confronted(conn, s2["cons"][0], pid, s2["rec"][0],
                                        "admit", minute=now_min)
    check("B.6 a recruit who admits leaves the ring and gives the lord the "
          "leader's beginning ('confessed', certain)",
          out.get("changed") and s2["rec"][0] not in
          [x["cid"] for x in plots.members_of(conn, s2["plot"])]
          and deeds.via_of(conn, pid, s2["begun"]) == "confessed"
          and (_one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN r.belief",
                    {"c": pid, "d": s2["begun"]}) or [""])[0] == "certain",
          f"{out} {deeds.via_of(conn, pid, s2['begun'])}")
    s3 = stage("pb3", pid, n_rec=1)
    out = plots.on_plot_deed_confronted(conn, s3["begun"], pid, s3["ldr"],
                                        "admit", minute=now_min)
    check("B.7 a leader who admits exposes the plot",
          out.get("exposed_leader") and
          (plots.get_plot(conn, s3["plot"]) or {}).get("state") == "exposed", str(out))
    s4 = stage("pb4", pid, n_rec=0, n_sup=1)
    out = plots.on_plot_deed_confronted(conn, s4["pled"][0], pid, s4["sup"][0],
                                        "admit", minute=now_min)
    check("B.8 a supporter who admits leaves the ring but the leader stays "
          "hidden (no plot_begun given)",
          out.get("changed") and s4["sup"][0] not in
          [x["cid"] for x in plots.members_of(conn, s4["plot"])]
          and s4["ldr"] in [x["cid"] for x in plots.members_of(conn, s4["plot"])]
          and deeds.via_of(conn, pid, s4["begun"]) == "", str(out))

    # ------------------------------------------------------------ C. arrest
    print("\nC. arrest")
    s = stage("ca", pid, n_rec=1, n_sup=1)
    lord_learns(s["begun"], "told", belief="believed")  # crime-flow C2.2: a lawful arrest needs the deed BELIEVED (heard only = tyranny)
    lord_learns(s["cons"][0], "told", belief="believed")
    gate = dg.can_arrest(conn, pid, s["ldr"], deed_id=s["begun"])
    check("C.1 a known plot deed makes it a LAWFUL arrest for treason",
          gate.get("ok") and gate["lawful"] and gate["cause"] == "treason"
          and gate["deed_id"] == s["begun"] and not gate["warning"], str(gate))
    # seat the recruit on the lord's council: the seat must be vacated
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p, "
                 "c.roles = ['Noble', 'Marshal']", {"c": s["rec"][0], "p": pid})
    op0 = _score(conn, "OPINION_OF", s["rec"][0], pid)
    tr0 = _score(conn, "TRUST_OF", s["rec"][0], pid)
    ar = dg.arrest(conn, pid, s["rec"][0], deed_id=s["cons"][0], minute=now_min)
    rec_row = dg.load_state(conn)["p"].get(s["rec"][0]) or {}
    check("C.2 the recruit is in a cell: PRISONER_OF, cause treason, the deed "
          "on the record",
          ar.get("ok") and ar["lawful"] and ar["cause"] == "treason"
          and held(s["rec"][0]) and rec_row.get("cause") == "treason"
          and rec_row.get("deed_id") == s["cons"][0] and bool(ar.get("room")),
          str(ar))
    check("C.3 he leaves the ring, and his council seat is vacated",
          s["rec"][0] not in [x["cid"] for x in plots.members_of(conn, s["plot"])]
          and (_one(conn, "MATCH (c:Character {id: $c}) RETURN "
                          "coalesce(c.council_of, '')", {"c": s["rec"][0]}) or ["x"])[0]
          == "", "")
    check("C.4 a lawful arrest costs the prisoner's regard only (-25/-20)",
          _score(conn, "OPINION_OF", s["rec"][0], pid) - op0 == dg.ARREST_LAWFUL_OPINION
          and _score(conn, "TRUST_OF", s["rec"][0], pid) - tr0 == dg.ARREST_LAWFUL_TRUST,
          f"{_score(conn, 'OPINION_OF', s['rec'][0], pid)} {op0}")
    again = dg.arrest(conn, pid, s["rec"][0], deed_id=s["cons"][0])
    check("C.5 a man already held cannot be seized twice",
          not again.get("ok") and again.get("reason") == "already held", str(again))
    ar = dg.arrest(conn, pid, s["ldr"], deed_id=s["begun"], minute=now_min)
    check("C.6 arresting the LEADER exposes the plot (treason)",
          ar.get("ok") and held(s["ldr"])
          and (plots.get_plot(conn, s["plot"]) or {}).get("state") == "exposed",
          str(ar))
    # ---- bare suspicion: tyranny, through the real edges
    kin_t = mk_soul("tyrT")
    spouse = mk_soul("tyrW")
    for a, b in ((kin_t, spouse), (spouse, kin_t)):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
                     {"a": a, "b": b})
    meet(pid, kin_t)
    council = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.council_of = $p AND "
              "NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id", {"p": pid})]
    from db import feudal_dues
    vassals = sorted({v[2] for v in feudal_dues._direct_vassal_titles(conn, pid)
                      if v[2]})
    court = [c for c in dict.fromkeys(council + vassals) if c not in (pid, kin_t)]
    check("C.8 the lord has a council or vassals to feel it (tyranny's court)",
          bool(court), f"council={council} vassals={vassals}")
    fixed = [kin_t] + [spouse] + court
    for c in fixed:
        for tbl in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
            _set_edge(conn, c, pid, tbl, 0)
    gate = dg.can_arrest(conn, pid, kin_t)
    check("C.9 no known crime: allowed, but it is TYRANNY with a warning",
          gate.get("ok") and not gate["lawful"] and gate["cause"] == "tyranny"
          and bool(gate["warning"]), str(gate))
    ar = dg.arrest(conn, pid, kin_t, minute=now_min)
    check("C.10 the prisoner is held for 'tyranny' and loses -45 opinion, "
          "-35 trust",
          ar.get("ok") and not ar["lawful"] and held(kin_t)
          and _score(conn, "OPINION_OF", kin_t, pid) == dg.ARREST_TYRANNY_OPINION == -45
          and _score(conn, "TRUST_OF", kin_t, pid) == dg.ARREST_TYRANNY_TRUST == -35,
          f"{ar} {_score(conn, 'OPINION_OF', kin_t, pid)}")
    check("C.11 his kin lose -25 opinion, -15 trust",
          _score(conn, "OPINION_OF", spouse, pid) == dg.ARREST_TYRANNY_KIN_OPINION == -25
          and _score(conn, "TRUST_OF", spouse, pid) == dg.ARREST_TYRANNY_KIN_TRUST == -15,
          f"{_score(conn, 'OPINION_OF', spouse, pid)} {_score(conn, 'TRUST_OF', spouse, pid)}")
    bad = [(c, _score(conn, "OPINION_OF", c, pid), _score(conn, "TRUST_OF", c, pid),
            _score(conn, "FEAR_OF", c, pid)) for c in court
           if (_score(conn, "OPINION_OF", c, pid), _score(conn, "TRUST_OF", c, pid),
               _score(conn, "FEAR_OF", c, pid)) != (-10, -10, 8)]
    check("C.12 every councillor and direct vassal: -10 opinion, -10 trust, "
          "+8 fear", not bad, str(bad))
    # ---- out of reach
    # (a soul is staged AT the other castle itself: other forts have no rooms)
    far_room = _one(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                          "AND f.id <> $f RETURN f.id ORDER BY f.id LIMIT 1",
                    {"f": fort})
    check("C.13 another fortification exists to stage a distant seat",
          bool(far_room))
    far = mk_soul("far", loc=far_room[0] if far_room else None)
    gate = dg.can_arrest(conn, pid, far)
    check("C.14 a soul at another castle is beyond your reach (court only)",
          not gate.get("ok") and gate.get("reason") == "beyond your reach"
          and gate.get("court_only") is True, str(gate))
    # a foreign ruler: a titled soul of higher tier than the lord, or any NPC
    # ruler away from the lord's hall, is never seized
    npc_rulers = [r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id <> $p "
              "AND NOT coalesce(c.is_dead, false) RETURN DISTINCT c.id ORDER BY c.id "
              "LIMIT 40", {"p": pid})]
    foreign = next((c for c in npc_rulers if dg._fort_of_here(conn, c) != fort), "")
    if foreign:
        gate = dg.can_arrest(conn, pid, foreign)
        check("C.15 a foreign ruler in his own seat is beyond your reach",
              not gate.get("ok"), str(gate))
    else:
        check("C.15 a foreign ruler away from the lord's hall exists", False,
              "no NPC title-holder found outside the lord's fort")
    check("C.16 you cannot seize yourself", not dg.can_arrest(conn, pid, pid)["ok"])

    # ----------------------------------------------------- D. the deeds sheet
    print("\nD. the deeds sheet's counterplay")
    s = stage("dd", pid, n_rec=0, n_sup=1, where=far_room[0] if far_room else None)
    lord_learns(s["begun"], "told")
    lord_learns(s["pled"][0], "told")
    det = deeds_api.detail(conn, pid, s["begun"])
    cp = {c["cid"]: c for c in det.get("counterplay") or []}
    mine = cp.get(s["ldr"]) or {}
    check("D.1 a plotter at his own distant seat: cannot be seized - 'He is not "
          "here to seize; lay it before the court.'",
          mine.get("court_can_arrest") is False
          and mine.get("arrest_why_not")
          == "Not here to seize; lay it before the court.", str(mine))
    check("D.2 ... but the charge can still be laid before the court",
          mine.get("can_accuse") is True and mine.get("matter") == "treason",
          str(mine))
    det_p = deeds_api.detail(conn, pid, s["pled"][0])
    cp_p = {c["cid"] for c in det_p.get("counterplay") or []}
    check("D.3 a pledge lists the supporter only - never the leader",
          cp_p == {s["sup"][0]}, str(cp_p))
    s_here = stage("dh", pid, n_rec=0, n_sup=0)
    lord_learns(s_here["begun"], "told", belief="believed")  # crime-flow C2.2: a lawful arrest needs the deed BELIEVED (heard only = tyranny)
    det_h = deeds_api.detail(conn, pid, s_here["begun"])
    here = {c["cid"]: c for c in det_h.get("counterplay") or []}.get(s_here["ldr"], {})
    check("D.4 contrast: a plotter in the lord's hall CAN be seized, lawfully",
          here.get("court_can_arrest") is True and here.get("arrest_lawful") is True
          and here.get("arrest_cause") == "treason"
          and here.get("arrest_why_not") == "", str(here))

    # ------------------------------------------------------- E. NPC rulers
    print("\nE. an NPC ruler's counterplay")
    # a titled NPC ruler whose own county fort is where we put him
    cand = None
    for rid in npc_rulers:
        titles = dg._titles_of(conn, rid)
        cf = next((f for f in (we._county_fort(conn, t) for t in titles) if f), "")
        if cf and cf != fort and dg._captor_top(conn, rid):
            cand = (rid, cf, cf)       # he and the plotter stand IN his castle
            break
    check("E.0 an NPC ruler with a county fort exists to stage the scene",
          cand is not None)
    if cand:
        ruler, rfort, rroom = cand
        far_other = _one(conn, "MATCH (f:LocationNode) WHERE f.type = "
                               "'Fortification' AND f.id <> $f RETURN f.id "
                               "ORDER BY f.id LIMIT 1", {"f": rfort})

        def set_nature(traits):
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, "
                         "c.hidden_traits = [], c.values = []",
                         {"c": ruler, "t": list(traits)})
            conn.execute("MATCH (c:Character {id: $c})-[e:LOCATED_IN]->"
                         "(:LocationNode) DELETE e", {"c": ruler})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": ruler, "l": rroom})
            v = temperament.values_of(conn, ruler)
            return v.get("vengefulness", 0) - v.get("honour", 0)

        def npc_scene(tag, traits, *, state="brewing", aim="poison", away=False):
            gap = set_nature(traits)
            sc = stage(tag, ruler, n_rec=0, state=state, aim=aim,
                       where=(far_other[0] if (away and far_other) else rroom),
                       court_id=rfort)
            deeds.learn(conn, ruler, sc["begun"], "told", now_min, feel=False,
                        queue=False, belief="certain")
            return sc, gap

        sc, gap = npc_scene("ea", ["Vengeful", "Deceitful"])
        out = dg.npc_ruler_counterplay(conn, ruler, sc["begun"], day=day0,
                                       minute=now_min)
        check("E.1 a RUTHLESS ruler (vengefulness - honour >= 15) with the plotter "
              "in his hall seizes him: lawful, treason",
              gap >= 15 and out["acted"] == [{"cid": sc["ldr"], "action": "arrest",
                                             "cause": "treason"}]
              and held(sc["ldr"]) is not None
              and (plots.get_plot(conn, sc["plot"]) or {}).get("state") == "exposed",
              f"gap={gap} {out}")
        sc, gap = npc_scene("eb", ["Forgiving", "Honest"])
        out = dg.npc_ruler_counterplay(conn, ruler, sc["begun"], day=day0,
                                       minute=now_min)
        check("E.2 an HONOURABLE ruler against a plot that is not yet ripe lays "
              "a charge at court instead of seizing him",
              gap < 15 and len(out["acted"]) == 1
              and out["acted"][0]["action"] == "press" and not held(sc["ldr"])
              and bool(case_rows(sc["begun"])), f"gap={gap} {out}")
        sc, gap = npc_scene("ec", ["Forgiving", "Honest"], state="ripe")
        out = dg.npc_ruler_counterplay(conn, ruler, sc["begun"], day=day0,
                                       minute=now_min)
        check("E.3 ... but a RIPE plot is urgent: even he seizes the plotter",
              gap < 15 and [a["action"] for a in out["acted"]] == ["arrest"]
              and held(sc["ldr"]) is not None, f"gap={gap} {out}")
        sc, gap = npc_scene("ed", ["Vengeful", "Deceitful"], away=True)
        out = dg.npc_ruler_counterplay(conn, ruler, sc["begun"], day=day0,
                                       minute=now_min)
        check("E.4 a ruthless ruler cannot seize a man at another castle: he "
              "presses the charge",
              [a["action"] for a in out["acted"]] == ["press"]
              and not held(sc["ldr"]), f"{out}")
        sc, gap = npc_scene("ee", ["Vengeful", "Deceitful"])
        out = dg.npc_ruler_counterplay(conn, ruler, sc["begun"], day=day0,
                                       minute=now_min)
        out2 = dg.npc_ruler_counterplay(conn, ruler, sc["begun"], day=day0,
                                        minute=now_min)
        check("E.5 a plotter already held is left alone (no second action)",
              out["acted"] and not out2["acted"], f"{out} {out2}")
        sc, gap = npc_scene("ef", ["Vengeful", "Deceitful"])
        deeds.learn(conn, pid, sc["begun"], "told", now_min, feel=False, queue=False)
        # a plot that exposes the PLAYER as a doer is pressed, never seized
        out = dg.npc_ruler_counterplay(conn, pid, sc["begun"], day=day0,
                                       minute=now_min)
        check("E.6 the player is never an NPC ruler: his deed is not acted on "
              "for him", out == {"acted": []}, str(out))

    # ------------------------------------------------------------ F. torture
    print("\nF. torture of a treason prisoner")

    def prisoner(tag, traits):
        sc = stage(tag, pid, n_rec=1)
        cid = sc["rec"][0]
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, "
                     "c.hidden_traits = [], c.values = []",
                     {"c": cid, "t": list(traits)})
        ok = dg.capture(conn, cid, dg._captor_top(conn, pid), day0, "treason")
        return sc, cid, ok

    sc_t, timid, ok1 = prisoner("ft", ["Craven"])
    sc_b, bold, ok2 = prisoner("fb", ["Brave", "Wrathful"])
    check("F.0 two treason prisoners taken at the lord's keep", ok1 and ok2
          and held(timid) and held(bold))
    bt = int(dg._values(conn, timid).get("boldness") or 0)
    bb = int(dg._values(conn, bold).get("boldness") or 0)
    pt = dg._clamp(0.5 - bt / 250.0, 0.1, 0.85)
    pb = dg._clamp(0.5 - bb / 250.0, 0.1, 0.85)
    check("F.1 the craven man is bolder-by-measure LESS than the brave one",
          bt < bb and pt > pb, f"{bt} {bb} {pt} {pb}")
    plot_deeds = {sc_t["begun"], sc_t["cons"][0], sc_b["begun"], sc_b["cons"][0]}
    day = next((d for d in range(day0 + 1, day0 + 4000)
                if dg.h01(f"torture|{timid}|{d}") < pt
                and dg.h01(f"torture|{bold}|{d}") >= pb), None)
    check("F.2 a keyed day exists where the craven man's roll falls under his "
          "odds and the brave man's does not", day is not None)
    if day is not None:
        st = dg.load_state(conn)
        res_t = dg._fate_torture(conn, pid, timid, st["p"][timid], "", day, "T")
        res_b = dg._fate_torture(conn, pid, bold, st["p"][bold], "", day, "B")
        known_t = [d for d in (sc_t["begun"], sc_t["cons"][0])
                   if deeds.via_of(conn, pid, d)]
        known_b = [d for d in (sc_b["begun"], sc_b["cons"][0])
                   if deeds.via_of(conn, pid, d)]
        check("F.3 the craven man gives up the plot he knows: the lord learns "
              "its deeds 'confessed'",
              res_t.get("yielded") == "secret" and known_t
              and all(deeds.via_of(conn, pid, d) == "confessed" for d in known_t),
              f"{res_t} {known_t}")
        check("F.4 the brave man, same day, gives up nothing",
              res_b.get("yielded") == "" and not known_b, f"{res_b} {known_b}")
        check("F.5 the torture is the prisoner's cost: his health fell",
              (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.health",
                    {"c": timid}) or [100])[0] < 100)
    # a pledge-holder gives up only what he knows: the leader's beginning is
    # not his to give unless he was taught it
    sc_p = stage("fp", pid, n_rec=0, n_sup=1)
    sup = sc_p["sup"][0]
    dg.capture(conn, sup, dg._captor_top(conn, pid), day0, "treason")
    y = dg._torture_plot_yield(conn, pid, sup)
    got = {d for d in (sc_p["begun"], sc_p["pled"][0]) if deeds.via_of(conn, pid, d)}
    knew = {d for d in (sc_p["begun"], sc_p["pled"][0])
            if deeds.via_of(conn, sup, d) and not
            (deeds.get(conn, d) or {}).get("rumour")}
    check("F.6 what the torturer learns is exactly what the prisoner knew of "
          "the plot's deeds (nothing invented)",
          y == "secret" and got == knew and bool(knew), f"{y} {got} {knew}")

    # ------------------------------------------------------ G. household witness
    print("\nG. a household witness of a plot against her own lord")
    sc_w = stage("gw", pid, n_rec=0)
    deed_w = deeds.get(conn, sc_w["begun"])
    minute_w = now_min + 5
    found, ctl = None, None
    for i in range(80):
        servant = mk_soul(f"srv{i}", noble=False, serves=pid)
        deeds.learn(conn, servant, sc_w["begun"], "saw", minute_w, feel=False,
                    queue=False)
        if deeds.witness_choice(conn, servant, deed_w) == "press":
            found = servant
            break
    check("G.0 a servant whose own roll would be to PRESS exists (so the "
          "ruling has something to forbid)", found is not None)
    if found:
        check("G.1 her liege is the lord she serves",
              lieges.ruler_of_subject(conn, found) == pid)
        r = deed_witness.resolve(conn, found, sc_w["begun"], minute_w, live=None)
        check("G.2 ruling c3.0 A: she does NOT press it behind his back",
              r.get("choice") != "press" and not r.get("case_id")
              and not case_rows(sc_w["begun"]), str(r))
    # control: a witness of ANOTHER house may still press the same deed
    other_lord = mk_soul("gwo", noble=True)
    for i in range(120):
        # (away from the lord's keep: whoever holds the keep is the household
        # lord of a soul who lives in it - ruler_of_subject's last resort)
        w2 = mk_soul(f"oth{i}", loc=far_room[0] if far_room else None,
                     noble=False, serves=other_lord)
        deeds.learn(conn, w2, sc_w["begun"], "saw", minute_w, feel=False,
                    queue=False)
        if deeds.witness_choice(conn, w2, deed_w) == "press":
            ctl = w2
            break
    if ctl:
        r2 = deed_witness.resolve(conn, ctl, sc_w["begun"], minute_w, live=None)
        check("G.3 control: a witness of another house, same deed, may still "
              "press it", r2.get("choice") == "press" and bool(r2.get("case_id")),
              str(r2))
    else:
        check("G.3 control: a press-prone witness of another house exists",
              False, "none in 120 tries")

    # --------------------------------------------------------- H. the ring
    print("\nH. ring compartmentalisation end to end")
    sc = stage("hr", pid, n_rec=0, n_sup=2)
    s1, s2 = sc["sup"]
    pl1 = sc["pled"][0]
    check("H.1 the doers of a pledge, to a witness, are the supporter only",
          deed_witness.doers_of(conn, pl1) == [s1], str(deed_witness.doers_of(conn, pl1)))
    lord_learns(pl1, "told", belief="believed")  # crime-flow C2.2: a lawful arrest needs the deed BELIEVED (heard only = tyranny)
    check("H.2 the lord's holding of a pledge does not hand him the plot's "
          "beginning or the leader",
          deeds.via_of(conn, pid, sc["begun"]) == "")
    acc = justice_api.accusable_deeds(conn, pid, [sc["ldr"], s1])
    check("H.3 accusable: the supporter only",
          [(r["deed_id"], r["doer_id"]) for r in acc if r["deed_id"] == pl1]
          == [(pl1, s1)], str(acc))
    gate_l = dg.can_arrest(conn, pid, sc["ldr"], deed_id=pl1)
    gate_s = dg.can_arrest(conn, pid, s1, deed_id=pl1)
    check("H.4 the pledge makes the SUPPORTER's arrest lawful, but the leader's "
          "arrest on it is mere tyranny",
          gate_s.get("lawful") and gate_s["cause"] == "treason"
          and gate_l.get("ok") and not gate_l["lawful"], f"{gate_s} {gate_l}")
    det = deeds_api.detail(conn, pid, pl1)
    check("H.5 the deeds sheet offers the lord nothing against the leader",
          {c["cid"] for c in det["counterplay"]} == {s1})
    ar = dg.arrest(conn, pid, s1, deed_id=pl1, minute=now_min)
    p_after = plots.get_plot(conn, sc["plot"])
    mem = [x["cid"] for x in plots.members_of(conn, sc["plot"])]
    check("H.6 seizing the supporter leaves the plot standing, the leader "
          "unseized and unnamed to the lord",
          ar.get("ok") and p_after["state"] == "brewing" and sc["ldr"] in mem
          and s1 not in mem and not held(sc["ldr"])
          and deeds.via_of(conn, pid, sc["begun"]) == "", f"{ar} {p_after['state']}")
    out = plots.on_plot_deed_confronted(conn, sc["pled"][1], pid, s2, "admit",
                                        minute=now_min)
    check("H.7 and the second supporter's admission gives up neither the "
          "leader's beginning nor the ring's head",
          s2 not in [x["cid"] for x in plots.members_of(conn, sc["plot"])]
          and deeds.via_of(conn, pid, sc["begun"]) == ""
          and (plots.get_plot(conn, sc["plot"]) or {}).get("state") == "brewing",
          str(out))
    # an NPC ruler acting on a pledge touches the supporter only
    if cand:
        sc2 = stage("hn", ruler, n_rec=0, n_sup=1, where=rroom, court_id=rfort)
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = "
                     "['Vengeful', 'Deceitful']", {"c": ruler})
        deeds.learn(conn, ruler, sc2["pled"][0], "told", now_min, feel=False,
                    queue=False, belief="certain")
        out = dg.npc_ruler_counterplay(conn, ruler, sc2["pled"][0], day=day0,
                                       minute=now_min)
        check("H.8 an NPC ruler acting on a pledge acts on the supporter alone: "
              "the leader is untouched and the plot still stands",
              [a["cid"] for a in out["acted"]] == [sc2["sup"][0]]
              and not held(sc2["ldr"])
              and (plots.get_plot(conn, sc2["plot"]) or {}).get("state") == "brewing",
              str(out))



def _stage_http_world():
    """J, staging: a second world copy with a plot staged in the lord's hall.
    Runs BEFORE `import main` (which holds the first copy open: Windows will
    not let a locked world be copied). -> state dict for _http_run, or None."""
    print("\nJ. staging the HTTP world copy", flush=True)
    from db import probe_harness as ph, scenario_harness as sh
    backend = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    src = ph.resolve_src_db(backend)
    work = tempfile.mkdtemp(prefix="plot_counterplay_http_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    sh.copy_world(src, work)
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        from db import (deeds, dungeon as dg, name_knowledge as nk, plots)
        from db import war_engine as we
        from db.placeholder_generator import insert_placeholder_char
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        p = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
                       "ORDER BY c.id LIMIT 1")
        player = p[0] if p else ""
        loc = dg._loc_of(conn, player)
        fort = dg._fort_of_here(conn, player)
        own = {f for f in (we._county_fort(conn, t) for t in dg._titles_of(conn, player))
               if f}
        check("J.0 the world copy has a player standing in his own hall",
              bool(player and loc and fort and fort in own), f"{player} {loc} {fort} {own}")
        if not (player and loc and fort and fort in own):
            return None
        d0 = _one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
        year = d0.year
        now_min = d0.toordinal() * 1440 + 500
        ids = {}
        for tag in ("ldr", "rec"):
            cid = f"pcp_http_{tag}"
            insert_placeholder_char(conn, cid, f"Probe Http {tag}",
                                    datetime.date(year - 30, 4, 12), "Male",
                                    is_noble=False, roles=["Servant"])
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
            nk.ensure_knows_name(conn, player, cid, "met", now_min)
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:HAS_MET]->(b)", {"a": player, "b": cid})
            ids[tag] = cid
        pl = plots.create_plot(conn, kind="kill", aim="poison", leader_id=ids["ldr"],
                               target_id=player, court_id=fort,
                               started_min=now_min - 3000, place_id=loc, secrecy=60)
        plots.add_member(conn, pl, ids["rec"], "recruit", since_min=now_min - 2999,
                         place_id=loc)
        begun = f"deed_plot_begun_{pl}"
        deeds.learn(conn, player, begun, "told", now_min, feel=False, queue=False,
                    belief="believed")  # crime-flow C2.2: a lawful arrest needs the deed BELIEVED (heard only = tyranny)
        check("J.0b the plot deed is staged and known to the lord",
              deeds.via_of(conn, player, begun) == "told")
    finally:
        ph.close_world(db, conn)
    return {"work": work, "backend": backend, "ids": ids, "begun": begun}


def _http_run(st):
    """J, the talk: a real uvicorn on the staged copy (SOVEREIGN_NO_LLM=1, no
    model in the loop), the parley chips driven over HTTP."""
    from db import scenario_harness as sh
    ids, begun = st["ids"], st["begun"]
    with sh.ScenarioServer(st["backend"], st["work"], no_llm=True) as server:
        # an NPC created in the copy is not on the live map until it is placed
        # in the lord's room (the dev hook the live smokes use for staging)
        br = server.get(f"/api/dev/bring/{ids['ldr']}")
        check("J.0c the plotter is stood in the lord's room on the live map",
              bool(br.get("ok")), str(br))
        r = server.post("/api/chat", {"message": "A word, if you please.",
                                      "to_npc": ids["ldr"]}, timeout=120.0)
        check("J.1 a 1-on-1 talk with the plotter opens (he is present, the "
              "talk is not ended)", bool(r) and "present=0" not in str(r.get("debug_door"))
              and not r.get("ended"), str(r)[:300])
        tell = server.get("/api/parley/tellable")
        conf = server.get("/api/parley/confrontable")
        rows = [x for x in conf.get("deeds") or [] if x.get("is_plot")]
        check("J.2 /api/parley/tellable does not offer the plot deed 1-on-1 (the "
              "one listener knows his own deed: nothing fresh to tell him)",
              begun not in [x["deed_id"] for x in tell.get("deeds") or []],
              str(tell)[:300])
        check("J.3 /api/parley/confrontable offers 'Put it to' on the known plot "
              "deed", [x["deed_id"] for x in rows] == [begun]
              and rows[0]["doer_id"] == ids["ldr"], str(conf)[:300])
        menu = server.get("/api/parley/chip_menu")
        arrestable = (menu.get("arrestable") or {})
        check("J.4 the chip menu says the plotter is arrestable, lawfully, for "
              "treason", (arrestable.get(ids["ldr"]) or {}).get("lawful") is True
              and (arrestable.get(ids["ldr"]) or {}).get("cause") == "treason"
              and (arrestable.get(ids["ldr"]) or {}).get("deed_id") == begun,
              str(menu)[:400])
        r = server.post("/api/chat", {
            "message": "", "tokens": [{"verb": "arrest", "target_cid": ids["ldr"],
                                       "deed_id": begun}]}, timeout=120.0)
        check("J.5 the arrest chip is taken and the 1-on-1 talk is closed",
              bool(r) and r.get("ended") is True and r.get("settled") is True,
              str(r)[:400])
        who = server.get("/api/dungeon")
        prisoners = {x["cid"]: x for x in who.get("prisoners") or []}
        check("J.6 he is in the cells for treason", ids["ldr"] in prisoners
              and prisoners[ids["ldr"]].get("cause") == "treason", str(who)[:400])
        mode = server.get("/api/parley/confrontable")
        check("J.7 the talk is over: nothing left to confront",
              (mode.get("deeds") or []) == [], str(mode))


if __name__ == "__main__":
    try:
        _http_state = _stage_http_world()
    except Exception:
        import traceback
        traceback.print_exc()
        _http_state = None
        FAILED.append("J staging crashed")
    try:
        main_()
        if _http_state:
            _http_run(_http_state)
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
