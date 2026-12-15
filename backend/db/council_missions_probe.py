"""
council_missions_probe.py - THE COUNCIL'S MISSIONS BOTH WAYS (Realm Statecraft
2.2, W2-F; Argon F5-F7).

  A. THE CONTEST: one table; the odds as words; the officer's skill moves
     them; a despising officer is a betrayal risk.
  B. THE ROAD: an embassy rides a real mounted road (a journey tagged with the
     mission, not counted against MAX_ACTIVE_TRIPS); due = road + work; the
     officer is away (noble_travel.away_cids, the council excuses him); one
     matter per councillor.
  C. RECALL BY POST: instant while he is still in the lord's county; at their
     court a mission_recall instrument rides; a second recall refused; the
     matter stops rolling; the rider's arrival turns him for home.
  D. AN EMBASSY: their opinion +10..+20, their realm KNOWN two years, his
     skills learned, the proposal bonus, the road home.
  E. A SPY: a dated report, intrigue and martial learned.
  F. A CAUGHT SPY: PRISONER_OF their title, his own bed back, their opinion
     -20, the ransom demand to the LORD (pending, Pay / Refuse), held = away.
  G. THE AI: missions through the same door, at most two a month world-wide,
     one per councillor.
  H. THE WATCH: a foreign spy at the lord's court taken into his dungeon, a
     tiding; the watch weaker with the spymaster abroad.
  I. STANDING DUTIES: the chaplain's piety tick.
  J. THE BOOK: GET /api/council/book's payload; statecraft_api.act starts and
     recalls; military_api's start/cancel still answer.
  K. EDGES: the officer dead abroad ends 'failed'; the realm in the lord's own
     hands ends 'moot'.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_missions_probe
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


def _op(conn, a, b):
    row = _one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                     "(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
    return int(row[0]) if row and row[0] is not None else 0


def _set_op(conn, a, b, table, v):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                 f"(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                 {"a": a, "b": b, "s": int(v)})


def _loc(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else None


def _bed(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else None


def main_():
    import main as m
    conn = m.conn
    import tick_engine
    from db import officer_missions as om
    from db import finance_engine as fe
    from db import noble_travel as nt
    from db import diplomacy as dp
    from db import dungeon as dg
    from db import realm_knowledge as rk
    from db import skills
    from db import council_session as cs
    from db import journey_runtime as jr
    from db import war_engine as we
    dg.ensure_schema(conn)
    rk.ensure_schema(conn)

    pid = dp.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    day = dp._today(conn)
    chan = om.seat_holder(conn, pid, "chancellor")
    spy = om.seat_holder(conn, pid, "spymaster")
    chap = om.seat_holder(conn, pid, "chaplain")
    check("0. substrate: the lord, his seal, a chancellor and a spymaster",
          bool(pid and top and chan and spy), f"{pid} {top} {chan} {spy}")
    if not (pid and top and chan and spy):
        return
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})
    st = fe._load_state(conn)
    st["missions"] = []
    st["tidings"] = []
    fe._save_state(conn, st)

    def fstate():
        return fe._load_state(conn)

    def step(d):
        s = fe._load_state(conn)
        s["mission_month"] = om._month_key(d)   # no AI pass unasked (G asks)
        out = om.daily_step(conn, s, d)
        fe._save_state(conn, s)
        return out

    def mis(mid):
        return next((x for x in fstate()["missions"] if x["id"] == mid), None)

    def land(mid, d):
        js = tick_engine._load_journeys()
        j = next((x for x in js if nt._mission_of(x) == mid), None)
        if j is None:
            return None
        jr.arrive_party(conn, j, None, [])
        tick_engine._save_journeys([x for x in js if x is not j])
        if str(j.get("kind")) == "npc_visit":
            nt.on_arrival(conn, j, [], d)
        else:
            nt.on_return_arrival(conn, j, [])
        return j

    g = om._graph(conn)
    targets = om.eligible_targets(conn, pid, "embassy", top, day, g=g)
    tgt = next((t for t in targets
                if om.seat_holder(conn, t["ruler"], "chancellor")
                and om.seat_holder(conn, t["ruler"], "spymaster")), None)
    check("0b. a court to send to, with its own chancellor and spymaster",
          tgt is not None, str(targets[:3]))
    if not tgt:
        return
    ruler = tgt["ruler"]
    tid = tgt["id"]
    print(f"  lord {pid} seal {top} target {tid} ruler {ruler}")

    # ------------------------------------------------------------ A. contest
    print("\nA. the contest")
    c0 = om.contest(conn, {"kind": "embassy", "officer_cid": chan,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    check("A.1 the contest has odds, a word, and its terms",
          0.05 <= c0["p"] <= 0.95 and c0["word"] in [w for _e, w in om.ODDS_WORDS]
          and "skill" in c0["terms"] and "opinion" in c0["terms"], str(c0))
    check("A.2 the words climb with the odds",
          [om.odds_word(x) for x in (0.1, 0.3, 0.4, 0.5, 0.7, 0.9)] ==
          [w for _e, w in om.ODDS_WORDS])
    old_dip = skills.skill_of(conn, chan, "diplomacy")
    conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = 20", {"c": chan})
    c1 = om.contest(conn, {"kind": "embassy", "officer_cid": chan,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = 0", {"c": chan})
    c2 = om.contest(conn, {"kind": "embassy", "officer_cid": chan,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = $v",
                 {"c": chan, "v": int(old_dip)})
    check("A.3 the officer's skill moves the odds (skill - theirs) / 40",
          c1["p"] > c2["p"] and abs((c1["terms"]["skill"] - c2["terms"]["skill"])
                                    - 0.5) < 1e-6, f"{c1['terms']} {c2['terms']}")
    _set_op(conn, ruler, pid, "OPINION_OF", 80)
    c3 = om.contest(conn, {"kind": "embassy", "officer_cid": chan,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    _set_op(conn, ruler, pid, "OPINION_OF", -80)
    c4 = om.contest(conn, {"kind": "embassy", "officer_cid": chan,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    _set_op(conn, ruler, pid, "OPINION_OF", 0)
    check("A.4 their regard of the lord moves an embassy's odds",
          c3["p"] > c4["p"], f"{c3['p']} {c4['p']}")
    _set_op(conn, spy, pid, "OPINION_OF", -60)
    c5 = om.contest(conn, {"kind": "spy_on_realm", "officer_cid": spy,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    _set_op(conn, spy, pid, "OPINION_OF", 30)
    _set_op(conn, ruler, pid, "TRUST_OF", 80)
    c6 = om.contest(conn, {"kind": "spy_on_realm", "officer_cid": spy,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    _set_op(conn, ruler, pid, "TRUST_OF", -80)
    c7 = om.contest(conn, {"kind": "spy_on_realm", "officer_cid": spy,
                           "owner_pid": pid, "target_tid": tid}, None, g)
    _set_op(conn, ruler, pid, "TRUST_OF", 0)
    check("A.5 a despising spymaster is a betrayal risk; a loyal one is not",
          c5["betray"] and not c6["betray"])
    check("A.6 their trust of the lord lowers the spy's discovery",
          c6["disc"] < c7["disc"], f"{c6['disc']} {c7['disc']}")

    # ------------------------------------------------------------ B. the road
    print("\nB. the road")
    r = om.start_mission(conn, pid, top, "embassy", chan, tid, day)
    check("B.1 an embassy starts", r.get("ok"), str(r))
    mid = r.get("id")
    mm = mis(mid) or {}
    js = [j for j in tick_engine._load_journeys() if nt._mission_of(j) == mid]
    check("B.2 he rides a real mounted road tagged with the mission",
          len(js) == 1 and js[0].get("kind") == "npc_visit"
          and js[0].get("mode") == "horse" and mm.get("road_built"),
          f"{mm} {len(js)}")
    check("B.3 mission time = the road + the work (10-20 days)",
          mm.get("road_days") == max(1, len((js[0] if js else {}).get("itinerary") or []))
          and 10 <= mm.get("work_days", 0) <= 20
          and mm.get("due_day") == day + mm["road_days"] + mm["work_days"], str(mm))
    check("B.4 his road does not count against MAX_ACTIVE_TRIPS",
          js and nt._mission_of(js[0]) == mid)
    check("B.5 he is away (noble_travel.away_cids) and the council excuses him",
          chan in nt.away_cids(conn) and chan in cs._away_cids(conn))
    r2 = om.start_mission(conn, pid, top, "spy_on_realm", chan, tid, day)
    check("B.6 one matter per councillor (the chancellor cannot also spy)",
          not r2.get("ok"))
    r3 = om.start_mission(conn, pid, top, "fabricate_claim", chan,
                          (om.eligible_targets(conn, pid, "fabricate_claim", top,
                                               day) or [{"id": "x"}])[0]["id"], day)
    check("B.7 ... nor fabricate a claim while abroad", not r3.get("ok"), str(r3))

    # ------------------------------------------------------------ C. recall
    print("\nC. recall by post")
    rc = om.cancel_mission(conn, pid, mid, day)
    mm = mis(mid) or {}
    check("C.1 still in the lord's county: the recall is instant",
          rc.get("ok") and rc.get("instant") and mm.get("state") == "recalled", str(rc))
    check("C.2 ... and he is home (no road left)",
          not nt.errand_of(mid)["journey"] and not nt.errand_of(mid)["visit"])
    # a second embassy, landed at their court, then recalled by post
    r = om.start_mission(conn, pid, top, "embassy", chan, tid, day)
    mid = r.get("id")
    mm = mis(mid) or {}
    land(mid, day + mm.get("road_days", 1))
    check("C.3 on arrival he is a guest at their court, the stay tagged",
          (nt.errand_of(mid)["visit"] or {}).get("mission_id") == mid
          and chan in nt.away_cids(conn))
    nt.daily_pass(day + mm["road_days"] + 30, [])
    check("C.4 noble_travel never auto-returns a mission's stay",
          bool(nt.errand_of(mid)["visit"]))
    d_at = day + mm["road_days"] + 1
    rc = om.cancel_mission(conn, pid, mid, d_at)
    mm = mis(mid) or {}
    inst = dp.load_state(conn)["instruments"].get(mm.get("recall_inst") or "")
    check("C.5 at their court the recall rides by courier (state recalling)",
          rc.get("ok") and not rc.get("instant") and mm.get("state") == "recalling"
          and inst and inst.get("kind") == "mission_recall"
          and int(inst["arrive_day"]) > d_at, f"{rc} {mm.get('state')}")
    check("C.6 a second recall is refused",
          not om.cancel_mission(conn, pid, mid, d_at).get("ok"))
    ad = int(inst["arrive_day"])
    step(int(mm["due_day"]) + 1 if ad > int(mm["due_day"]) + 1 else ad - 1)
    check("C.7 the matter stops rolling while the rider is on the road",
          (mis(mid) or {}).get("state") == "recalling")
    ad = int(inst["arrive_day"])
    dp.daily_step(conn, ad)
    step(ad)
    mm = mis(mid) or {}
    e = nt.errand_of(mid)
    check("C.8 the rider arrives: he turns for home (a real road back)",
          mm.get("state") == "recalled" and not e["visit"]
          and (e["journey"] or {}).get("kind") == "npc_return"
          and int(mm.get("home_day") or 0) > ad, f"{mm.get('state')} {e}")
    check("C.9 riding home he is still away", chan in nt.away_cids(conn))
    land(mid, ad + 5)
    check("C.10 home again: back in his own bed and hall",
          not nt.errand_of(mid)["journey"])

    # ------------------------------------------------------------ D. embassy
    print("\nD. an embassy")
    real_contest = om.contest

    def forced(p=0.95, disc=0.0, betray=False):
        def f(conn_, m_, state=None, g_=None):
            c = real_contest(conn_, m_, state, g_)
            c.update({"p": p, "disc": disc, "betray": betray})
            return c
        return f

    st = fe._load_state(conn)
    for x in st["missions"]:
        if x.get("officer_cid") == chan:
            x["home_day"] = 0          # he is home (the probe's clock)
    fe._save_state(conn, st)
    d1 = day + 200
    r = om.start_mission(conn, pid, top, "embassy", chan, tid, d1)
    check("D.0 a fresh embassy starts", r.get("ok"), str(r))
    mid = r.get("id")
    mm = mis(mid) or {}
    land(mid, d1 + mm.get("road_days", 1))
    op0 = _op(conn, ruler, pid)
    om.contest = forced(p=0.99)
    try:
        step(int(mm["due_day"]) - 1)
        check("D.1 nothing before the due day", (mis(mid) or {}).get("state") == "running")
        out = step(int(mm["due_day"]))
    finally:
        om.contest = real_contest
    mm = mis(mid) or {}
    gain = _op(conn, ruler, pid) - op0
    check("D.2 a welcome embassy: their opinion +10..+20",
          mm.get("state") == "done" and 10 <= gain <= 20, f"{mm.get('state')} {gain}")
    kst = rk._load(conn)
    until = ((kst["p"].get(pid) or {}).get("k") or {}).get(tid)
    check("D.3 their realm KNOWN for two years",
          until == int(mm["due_day"]) + 730
          and rk.tier_of(conn, pid, tid, int(mm["due_day"]) + 700) >= rk.KNOWN,
          str(until))
    check("D.4 the ruler's diplomacy is learned (the key, never the value)",
          skills.knows_skill(conn, pid, ruler, "diplomacy"))
    check("D.5 a proposal bonus stands for wave 3",
          dp.embassy_bonus(conn, pid, tid, int(mm["due_day"]) + 10) > 0)
    check("D.6 a tiding, and he turns for home on a real road",
          any("embassy" in t for t in out["tidings"])
          and (nt.errand_of(mid)["journey"] or {}).get("kind") == "npc_return")
    land(mid, int(mm["due_day"]) + 5)

    # ------------------------------------------------------------ E. spy
    print("\nE. a spy")
    d2 = d1 + 120
    r = om.start_mission(conn, pid, top, "spy_on_realm", spy, tid, d2)
    check("E.0 the spymaster rides", r.get("ok"), str(r))
    mid = r.get("id")
    mm = mis(mid) or {}
    check("E.1 the spy's work is 12-20 days", 12 <= mm.get("work_days", 0) <= 20,
          str(mm))
    land(mid, d2 + mm.get("road_days", 1))
    om.contest = forced(p=0.99, disc=0.0)
    try:
        step(int(mm["due_day"]))
    finally:
        om.contest = real_contest
    mm = mis(mid) or {}
    rep = rk.report_of(conn, pid, tid, int(mm["due_day"]))
    check("E.2 a dated report of their figures",
          mm.get("state") == "done" and rep and rep["day"] == int(mm["due_day"])
          and "mil" in rep["figures"] and "gold" in rep["figures"], str(rep))
    check("E.2b the report is the WHOLE snapshot (the same one the live REAL "
          "sheet reads): levy, companies, knights, unrest, works, renders, shares",
          rep and all(k in rep["figures"] for k in ("rmil", "co", "kn", "un", "wb", "wa")),
          str(sorted((rep or {}).get("figures") or {})))
    check("E.3 their intrigue and martial are learned",
          skills.knows_skill(conn, pid, ruler, "intrigue")
          and skills.knows_skill(conn, pid, ruler, "martial"))
    land(mid, int(mm["due_day"]) + 5)

    # ------------------------------------------------------------ F. caught
    print("\nF. a caught spy")
    d3 = d2 + 120
    bed0 = _bed(conn, spy)
    r = om.start_mission(conn, pid, top, "spy_on_realm", spy, tid, d3)
    mid = r.get("id")
    mm = mis(mid) or {}
    land(mid, d3 + mm.get("road_days", 1))
    if _bed(conn, spy) == bed0:
        # no free guest chamber there: lodge him in one of their rooms by hand,
        # as on_arrival would, so the bed's return is really tested
        # (their keep is not materialised in a probe world: any other room
        # stands in for their guest chamber - the bed's return is the test)
        room = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                          "AND r.id <> $b RETURN r.id ORDER BY r.id LIMIT 1",
                    {"b": bed0 or ""})
        if room:
            vs = nt._load_visits()
            for v in vs:
                if v.get("mission_id") == mid:
                    v["beds"] = {spy: bed0}
            nt._save_visits(vs)
            nt._rebed(spy, room[0])
    check("F.0 abroad he sleeps at their court", _bed(conn, spy) != bed0,
          f"{_bed(conn, spy)} {bed0}")
    _set_op(conn, ruler, pid, "OPINION_OF", 0)
    om.contest = forced(p=0.99, disc=1.0)
    try:
        out = step(int(mm["due_day"]))
    finally:
        om.contest = real_contest
    mm = mis(mid) or {}
    edge = dg.edge_of(conn, spy)
    check("F.1 caught: PRISONER_OF their title", mm.get("state") == "caught"
          and edge and edge[0] == tid, f"{mm.get('state')} {edge}")
    check("F.2 his own bed is given back (home is HIS hall, not their guest room)",
          _bed(conn, spy) == bed0 and not nt.errand_of(mid)["visit"])
    rec = dg.load_state(conn)["p"].get(spy) or {}
    check("F.3 he answers to the realm he serves (the lord pays)",
          rec.get("liege") in dg.player_tops(conn)[1], str(rec))
    check("F.4 their opinion of the lord -20", _op(conn, ruler, pid) == -20)
    ransom = dg.ransom_in_flight(conn, rec)
    check("F.5 the captor's ransom demand rides to the lord",
          ransom and ransom.get("kind") == "ransom_demand"
          and ransom.get("to_cid") == pid, str(ransom))
    if ransom:
        dp.daily_step(conn, int(ransom["arrive_day"]))
        pend = [p for p in dp.pending_for(conn, pid) if p["inst_id"] == ransom["id"]]
        check("F.6 it arrives as a pending answer with Pay / Refuse",
              pend and [a["id"] for a in pend[0]["answers"]] == ["pay", "refuse"],
              str(pend))
    check("F.7 a tiding says he is held", any("held" in t for t in out["tidings"]))
    check("F.8 held, he is away (the seat empty)", spy in nt.away_cids(conn))
    check("F.9 the dungeon's own helper: no spymaster at home",
          not dg._spymaster_at_home(conn, pid))
    book = om.council_book(conn, pid, int(mm["due_day"]) + 1)
    seat = next(s for s in book["seats"] if s["seat"] == "spymaster")
    check("F.10 the book shows him held, his matters closed",
          seat["duty"] == "held at a foreign court"
          and not any(x["available"] for x in seat["missions"]), str(seat)[:300])
    dg.release(conn, spy, "probe", int(mm["due_day"]) + 2)

    # ------------------------------------------------------------ G. the AI
    print("\nG. the AI's missions")
    st = fe._load_state(conn)
    before = {x["id"] for x in st["missions"]}
    d4 = d3 + 200
    old_p = om.AI_RULER_P
    om.AI_RULER_P = 1.0
    try:
        n1 = om.ai_month(conn, st, d4, pid)
        n2 = om.ai_month(conn, st, d4 + 31, pid)
    finally:
        om.AI_RULER_P = old_p
    new = [x for x in st["missions"] if x["id"] not in before]
    check("G.1 the AI sends missions, at most two a month world-wide",
          1 <= n1 <= om.AI_MONTH_CAP and n2 <= om.AI_MONTH_CAP
          and len(new) == n1 + n2, f"{n1} {n2} {len(new)}")
    offs = [x["officer_cid"] for x in new if x["state"] in om.ACTIVE]
    check("G.2 one matter per AI councillor", len(offs) == len(set(offs)))
    check("G.3 AI matters cost the lord nothing and are marked",
          all(x.get("ai") and x.get("cost_month") == 0 for x in new))
    check("G.4 an AI spy or embassy keeps its time by days (no journey)",
          all(not x.get("road_built") for x in new
              if x.get("travel") and x.get("target_cid") != pid))
    fe._save_state(conn, st)

    # ------------------------------------------------------------ H. the watch
    print("\nH. the watch at the lord's court")
    st = fe._load_state(conn)
    # a neighbour's spymaster comes to spy on the lord
    sender = next((s for s in om._neighbours(om._graph(conn), pid)
                   if om.seat_holder(conn, s, "spymaster")
                   and not om.active_of(st, om.seat_holder(conn, s, "spymaster"))),
                  None) or ruler
    their_spy = om.seat_holder(conn, sender, "spymaster")
    if om.active_of(st, their_spy):
        om.active_of(st, their_spy)["state"] = "cancelled"
    d5 = d4 + 100
    my_title = om._top_title_of(om._graph(conn), pid)
    r = om.start_mission(conn, sender, om._top_title_of(om._graph(conn), sender),
                         "spy_on_realm", their_spy, my_title, d5, state=st, ai=True)
    check("H.0 a foreign spy sets out for the lord's court", r.get("ok"), str(r))
    fm = next((x for x in st["missions"] if x["id"] == r.get("id")), {})
    for c_ in (spy, their_spy):
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 10", {"c": c_})
    home_p = om.watch_p(conn, st, fm, pid, d5)
    away = {"id": "mis_probe_away", "kind": "spy_on_realm", "officer_cid": spy,
            "owner_pid": pid, "title_id": top, "target_tid": tid, "state": "running",
            "travel": True, "due_day": d5 + 50, "home_day": d5 + 60}
    st["missions"].append(away)
    away_p = om.watch_p(conn, st, fm, pid, d5)
    st["missions"].remove(away)
    check("H.1 the watch is weaker with the spymaster abroad", away_p < home_p,
          f"{home_p} {away_p}")
    real_watch = om.watch_p
    om.watch_p = lambda *a_, **k_: 1.0
    try:
        wd = int(fm["arrive_day"])
        while wd % 7 != 3:
            wd += 1
        if wd >= int(fm["due_day"]):
            fm["due_day"] = wd + 1
        out = {"tidings": [], "events": []}
        om._watch(conn, st, wd, pid, out)
    finally:
        om.watch_p = real_watch
    edge = dg.edge_of(conn, their_spy)
    check("H.2 the foreign spy is taken into the lord's dungeon",
          fm.get("state") == "caught" and edge and edge[0] in dg.player_tops(conn)[1],
          f"{fm.get('state')} {edge}")
    check("H.3 a tiding says so", any("spy" in t for t in out["tidings"]))
    fe._save_state(conn, st)

    # ------------------------------------------------------------ I. duties
    print("\nI. standing duties")
    if chap:
        conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 40", {"c": pid})
        st = fe._load_state(conn)
        om._duties(conn, st, d5 + 40, pid)
        pi = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.piety", {"c": pid})
        check("I.1 the chaplain at home: a small piety tick",
              pi and int(pi[0]) == 41, str(pi))
    else:
        print("  I.1 not reached: no chaplain seated")

    # ------------------------------------------------------------ J. the book
    print("\nJ. the book and the acts")
    import statecraft_api as sa
    import military_api as ma
    try:
        from fastapi.testclient import TestClient
        import war_api
        if war_api._conn is None:
            war_api._conn = conn
        resp = TestClient(m.app).get("/api/council/book")
        check("J.0 GET /api/council/book answers over HTTP with six seats",
              resp.status_code == 200 and len(resp.json().get("seats") or []) == len(om.SEATS),
              f"{resp.status_code} {str(resp.text)[:200]}")
    except ImportError as exc:
        print(f"  J.0 not reached: no test client ({exc})")
    book = sa.build_council_book(conn)
    seats = {s["seat"]: s for s in book.get("seats") or []}
    check("J.1 six seats, each with its duty",
          set(seats) == set(om.SEATS) and all(s["duty"] for s in seats.values()))
    cs_ = seats.get("chancellor") or {}
    check("J.2 a seat shows holder, skill (word + number) and regard",
          cs_.get("holder") and cs_.get("skill", {}).get("word")
          and isinstance(cs_.get("skill", {}).get("value"), int)
          and cs_.get("regard", {}).get("word"), str(cs_)[:300])
    emb = next((x for x in cs_.get("missions") or [] if x["kind"] == "embassy"), {})
    check("J.3 the matters he could go on, with targets and odds words, or why not",
          emb and (emb["available"] and emb["targets"] and emb["targets"][0]["odds"]
                   or (not emb["available"] and emb["why_not"])), str(emb)[:300])
    st = fe._load_state(conn)
    for x in st["missions"]:
        if x.get("officer_cid") == chan:
            x["home_day"] = 0
    fe._save_state(conn, st)
    a = sa.do_act(conn, sa.ActBody(action="start_mission", kind="embassy",
                                   target_tid=tid))
    check("J.4 statecraft_api.act starts a mission", a.get("ok") and a.get("lines"),
          str(a))
    book = sa.build_council_book(conn)
    task = next(s for s in book["seats"] if s["seat"] == "chancellor")["task"] or {}
    check("J.5 the book shows his task: days left and the odds as a word",
          task.get("mission_id") == a.get("mission_id")
          and task.get("days_left") is not None and task.get("odds"), str(task))
    a2 = sa.do_act(conn, sa.ActBody(action="recall_mission",
                                    mission_id=a.get("mission_id")))
    check("J.6 statecraft_api.act recalls it", a2.get("ok") and a2.get("lines"),
          str(a2))
    fab = om.eligible_targets(conn, pid, "fabricate_claim", top, dp._today(conn))
    if fab:
        st = fe._load_state(conn)
        for x in st["missions"]:
            if x.get("officer_cid") == chan:
                x["home_day"] = 0
        fe._save_state(conn, st)
        b = ma.do_act(conn, ma.MilitaryActBody(action="start_mission",
                                               kind="fabricate_claim",
                                               officer_cid=chan,
                                               target_tid=fab[0]["id"]))
        mid = next((x["id"] for x in fe._load_state(conn)["missions"]
                    if x["officer_cid"] == chan and x["state"] == "running"), "")
        c = ma.do_act(conn, ma.MilitaryActBody(action="cancel_mission",
                                               mission_id=mid))
        check("J.7 the Military book's start and cancel still answer",
              b.get("ok") and c.get("ok") and c.get("lines"), f"{b} {c}")

    # ------------------------------------------------------------ K. edges
    print("\nK. edges")
    st = fe._load_state(conn)
    for x in st["missions"]:
        if x.get("officer_cid") == chan:
            x["home_day"] = 0
            if x.get("state") in om.ACTIVE:
                x["state"] = "cancelled"
    fe._save_state(conn, st)
    d6 = dp._today(conn) + 400
    r = om.start_mission(conn, pid, top, "embassy", chan, tid, d6)
    mid = r.get("id")
    mm = mis(mid) or {}
    land(mid, d6 + mm.get("road_days", 1))
    # the realm falls into the lord's own hands mid-mission
    holders = [h[0] for h in _rows(conn, "MATCH (c:Character)-[h:HOLDS_TITLE]->"
                                         "(t:TitleNode {id: $t}) RETURN c.id",
                                   {"t": tid})]
    conn.execute("MATCH (c:Character)-[h:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                 "DELETE h", {"t": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": tid})
    step(int(mm["due_day"]))
    check("K.1 the realm in the lord's own hands: the embassy is moot",
          (mis(mid) or {}).get("state") == "moot", str(mis(mid)))
    conn.execute("MATCH (c:Character {id: $c})-[h:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                 "DELETE h", {"c": pid, "t": tid})
    for h in holders:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": h, "t": tid})
    st = fe._load_state(conn)
    om.daily_step(conn, st, int(mm["due_day"]) + 1)
    fe._save_state(conn, st)
    # the officer dies abroad
    for x in st["missions"]:
        if x.get("officer_cid") == chan:
            x["home_day"] = 0
    fe._save_state(conn, st)
    d7 = int(mm["due_day"]) + 60
    r = om.start_mission(conn, pid, top, "embassy", chan, tid, d7)
    mid = r.get("id")
    mm = mis(mid) or {}
    land(mid, d7 + mm.get("road_days", 1))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": chan})
    step(int(mm["due_day"]))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": chan})
    check("K.2 the officer dead abroad: the matter fails, his stay is gone",
          (mis(mid) or {}).get("state") == "failed"
          and not nt.errand_of(mid)["visit"], str(mis(mid)))

    # ------------------------------------------------------------ L. envoys
    print("\nL. resident envoys")
    cands = dp.envoy_candidates(conn, pid)
    if not cands:
        from db.roster import fort_roster
        fort = om._fort_of(conn, pid)
        for r_ in sorted(fort_roster(conn, fort, deep=True), key=lambda r: r["id"]):
            cid = r_["id"]
            if cid == pid or r_.get("is_placeholder"):
                continue
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN "
                             "coalesce(c.council_of, '')", {"c": cid})
            if row and row[0]:
                continue
            if dg._minor(conn, cid):
                continue
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true",
                         {"c": cid})
            cands = dp.envoy_candidates(conn, pid)
            if cands:
                break
    check("L.0 a soul of the household free to go", bool(cands))
    if cands:
        env = cands[0]["cid"]
        dl = dp._today(conn) + 900
        _set_op(conn, ruler, pid, "OPINION_OF", 10)
        r = dp.post_envoy(conn, pid, env, tid, dl)
        check("L.1 an envoy is posted (a real road to their seat)",
              r.get("ok") and r.get("envoy_id")
              and (nt.errand_of(r["envoy_id"])["journey"] or {}).get("kind")
              == "npc_visit", str(r))
        eid = r.get("envoy_id")
        r2 = dp.post_envoy(conn, pid, (cands[1:] or cands)[0]["cid"], tid, dl)
        check("L.2 one envoy to a court", not r2.get("ok"), str(r2))
        land(eid, dl + 3)
        check("L.3 resident at their court, a guest who is never sent home",
              (nt.errand_of(eid)["visit"] or {}).get("mission_id") == eid
              and env in nt.away_cids(conn))
        ms_ = om.month_step(conn, fe._load_state(conn),
                            {"id": top, "holder_cid": pid}, {})
        check("L.4 a monthly stipend line in the waterfall",
              any(l["label"].startswith("Envoys") and l["amount"] == -dp.ENVOY_STIPEND
                  and l["step"] == "missions" for l in ms_["lines"]), str(ms_))
        e0 = dp.load_state(conn)["envoys"][eid]
        d_m1 = max(dl + 3, int(e0["arrive_day"]))
        dp.daily_step(conn, d_m1)                       # the envoy month is set
        nxt = d_m1 + 32
        dp.daily_step(conn, nxt)
        until = ((rk._load(conn)["p"].get(pid) or {}).get("k") or {}).get(tid)
        check("L.5 his presence keeps the realm KNOWN (refreshed monthly)",
              until and int(until) >= nxt + dp.ENVOY_KNOWN_DAYS - 1, str(until))
        rr = dp.recall_envoy(conn, pid, eid, nxt)
        check("L.6 recalled by post (a rider goes)", rr.get("ok") and rr.get("arrive_day"),
              str(rr))
        check("L.7 a second recall is refused",
              not dp.recall_envoy(conn, pid, eid, nxt).get("ok"))
        dp.daily_step(conn, int(rr["arrive_day"]))
        e1 = dp.load_state(conn)["envoys"][eid]
        check("L.8 the letter reaches him: he rides home",
              e1["state"] == "recalled"
              and (nt.errand_of(eid)["journey"] or {}).get("kind") == "npc_return",
              str(e1))
        land(eid, int(rr["arrive_day"]) + 5)
        dl2 = int(rr["arrive_day"]) + 10
        r = dp.post_envoy(conn, pid, env, tid, dl2)
        eid2 = r.get("envoy_id")
        check("L.9 posted again", r.get("ok"), str(r))
        _set_op(conn, ruler, pid, "OPINION_OF", -60)
        dp.daily_step(conn, dl2 + 1)
        e2 = dp.load_state(conn)["envoys"].get(eid2 or "") or {}
        check("L.10 expelled when their opinion of the lord falls below -40",
              e2.get("state") == "expelled", str(e2))
        _set_op(conn, ruler, pid, "OPINION_OF", 0)
        dst = dp.load_state(conn)
        old = dp.AI_ENVOY_P
        dp.AI_ENVOY_P = 1.0
        try:
            before = len(dst.get("envoys") or {})
            dp._ai_envoys(conn, dst, dl2 + 40, om._month_key(dl2 + 40),
                          om._graph(conn))
        finally:
            dp.AI_ENVOY_P = old
        posted = len(dst.get("envoys") or {}) - before
        check("L.11 the AI posts envoys too, capped", 0 <= posted <= dp.AI_ENVOY_CAP,
              str(posted))
        check("L.12 the news by courier is a seam that keeps silence",
              dp.envoy_news(conn, e1) is None)
        book = om.council_book(conn, pid, dl2 + 2)
        ev = book.get("envoys") or {}
        check("L.13 the book lists envoys, candidates and courts",
              "abroad" in ev and "candidates" in ev and "courts" in ev
              and ev.get("max") == dp.envoy_max_of(conn, pid), str(ev)[:300])

    # -- L2. the envoy's road is read from the errand, and he is KNOWN on the day
    if cands:
        st_ = dp.load_state(conn)
        check("L.14 a built road is recorded as built (read before the days "
              "fallback overwrites it)", st_["envoys"][eid]["road_built"] is True
              and st_["envoys"][eid]["physical"] is True, str(st_["envoys"][eid]))
        _set_op(conn, ruler, pid, "OPINION_OF", 10)
        dl3 = dl2 + 120
        real_start = nt.start_errand
        nt.start_errand = lambda *a, **k: None          # no road can be built
        try:
            r = dp.post_envoy(conn, pid, env, tid, dl3)
        finally:
            nt.start_errand = real_start
        eid3 = r.get("envoy_id")
        e3 = dp.load_state(conn)["envoys"].get(eid3 or "") or {}
        check("L.15 a physical envoy whose road could not be built says so",
              r.get("ok") and e3.get("physical") is True and e3.get("road_built") is False,
              str(r) + str(e3))
        if e3:
            arr = int(e3["arrive_day"])
            dp.daily_step(conn, arr - 1)
            k_before = ((rk._load(conn)["p"].get(pid) or {}).get("k") or {}).get(tid) or 0
            dp.daily_step(conn, arr)
            until3 = ((rk._load(conn)["p"].get(pid) or {}).get("k") or {}).get(tid)
            check("L.16 KNOWN is written on the ARRIVAL DAY, not the next month's turn",
                  until3 and int(until3) == arr + dp.ENVOY_KNOWN_DAYS
                  and int(until3) > int(k_before), f"{until3} vs {arr} (before {k_before})")
            check("L.17 he opens his guest stay at their court on arrival",
                  (nt.errand_of(eid3)["visit"] or {}).get("mission_id") == eid3,
                  str(nt.errand_of(eid3)))
            check("L.18 an envoy abroad is away from the lord's hall (road or no road)",
                  env in nt.away_cids(conn), "")
            check("L.19 ...but present in the hall he resides at",
                  env not in nt.away_cids(conn, at_fort=e3.get("dest_fort")), "")

    # ------------------------------------------------------------ M. battle
    print("\nM. skills learned by seeing")
    from db import war_field as wf
    foe = om.seat_holder(conn, ruler, "marshal") or ruler
    real_hosts = we._hosts_of
    we._hosts_of = lambda c_, w_: {"defender": {"commander_cid": foe},
                                   "attacker": {"commander_cid": pid}}
    try:
        wf._witness_commander(conn, {"id": "war_probe"},
                              {"summons": {"side": "attacker"}})
    finally:
        we._hosts_of = real_hosts
    check("M.1 a battle the lord saw: the enemy commander's martial is learned",
          skills.knows_skill(conn, pid, foe, "martial"))


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
