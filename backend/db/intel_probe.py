"""
intel_probe.py - the councillors carry the economy (scarcity P6: plan v2.8, v2.11).

  A. THE PURE PARTS: band keys, trends, the keyed skill tiers (stable inside a month),
     the render loss split that sums to what was lost.
  B. THE STEWARD'S BOOKS (v2.11): corruption as a band word - vague when he is poor at it
     (sometimes a band off), band + trend when middling, which county is worst when good; a
     DISHONEST steward reports a band LOWER; no steward = null (and only the folk's rumour).
  C. THE MARSHAL'S ROADS: band + trend, the exact number only at high martial; no marshal =
     the band of a month ago, no trend. The Economy book's road rows lose every figure the
     marshal has not earned. The travel planner's leg reads the same gate.
  D. UNREST stays a band key, with its trend.
  E. THE MONTH (council_intel.daily_step): readings shift once a month (a replayed day is a
     no-op); the spymaster names a skimming steward (never an honest one), finds a claimant of
     the lord's title and learns his name; a spymaster abroad finds nothing; a named man who
     leaves the seat is dropped.
  F. THE AUDIT: a named culprit raises the next audit's odds through ONE named parameter.
  G. THE LEDGER'S LOSS LINES: roads, grumbling, and "the reeves keep back" only as the steward
     would report it.
  H. THE EMBASSY'S PICTURE (v2.8): the realm's trade in WORDS, stale as a report is, gone with
     the embassy's KNOWN.
  I. THE SPY'S NUMBERS AND SECRET (v2.8): stores in months, prices, debt status frozen in the
     report; ONE fresh secret per mission - never one the lord knows, a different one the
     next time, nothing when none is left; the real missions are wired.
  J. THE RULERS SHEET carries all of it: unrest as a band key (no number), the trade picture,
     the spy's figures and secrets.
  K. THE REAL MONTH: the finance pass strikes the account with the new loss lines (never the
     old combined one), the daily step shifts the readings, the Economy book's payload carries
     the council's `intel` block, unrest bands, gated road rows and the steward's offers, and
     the travel planner's leg gate closes on a failure.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe intel_probe
"""
import copy
import json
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


def main_():
    import main as m
    conn = m.conn
    import tick_engine
    from db import officer_missions as om, diplomacy as dp, council_intel as ci
    from db import finance_engine as fe, finance_audit as fa, finance_model as fm
    from db import realm_knowledge as rk, deeds, secret_store, name_knowledge
    from db import noble_travel as nt, journey_runtime as jr, war_engine as we
    from db import econ_catalog as ec
    rk.ensure_schema(conn)

    pid = dp.player_id(conn)
    day = dp._today(conn)
    stw = om.seat_holder(conn, pid, "steward")
    mar = om.seat_holder(conn, pid, "marshal")
    spy = om.seat_holder(conn, pid, "spymaster")
    chan = om.seat_holder(conn, pid, "chancellor")
    held = ci._held(conn, pid)
    check("0. substrate: a lord with a county and a full council",
          bool(pid and stw and mar and spy and chan and held), f"{pid} {stw} {mar} {spy} {held[:1]}")
    if not (pid and stw and mar and spy and chan and held):
        return
    tid, cty, _blob = held[0]

    def setv(cid, col, v):
        conn.execute(f"MATCH (c:Character {{id: $c}}) SET c.{col} = $v", {"c": cid, "v": int(v)})

    def seat_off(cid):
        """Take a man off the council (he stays alive); -> the value to put back."""
        old = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.council_of", {"c": cid})[0]
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": cid})
        return old

    def seat_on(cid, old):
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $o", {"c": cid, "o": old})

    def view_of(state, held_=None, d=None):
        return ci.realm_view(conn, state, pid, held_ or [(tid, cty, {"corruption": 45, "banditry": 40})],
                             day if d is None else d)

    mk = ci.month_key(day)

    # ------------------------------------------------------------ A. the pure parts
    print("\nA. the pure parts")
    check("A.1 corruption bands: 10 clean / 25 some / 45 heavy / 70 rotten",
          [ci.band_key(v, ci.CORR_FLOORS) for v in (10, 25, 45, 70)] == ["clean", "some", "heavy", "rotten"])
    check("A.2 unrest bands: 49 quiet / 50 grumbling / 70 thieving / 85 riot (the book's thresholds)",
          [ci.unrest_band(v) for v in (49, 50, 70, 85)] == ["quiet", "grumbling", "thieving", "riot"])
    check("A.3 road bands: 14 quiet / 15 uneasy / 30 lawless / 50 overrun",
          [ci.band_key(v, ci.ROAD_FLOORS) for v in (14, 15, 30, 50)] == ["quiet", "uneasy", "lawless", "overrun"])
    check("A.4 trend: rising / falling / steady inside the dead band / unknown",
          [ci.trend_of(30, 20), ci.trend_of(20, 30), ci.trend_of(21, 20), ci.trend_of(5, None)] == [1, -1, 0, 0])
    check("A.5 the keyed tier is stable in a month and sorts the skills",
          ci.tier_of(0, "k|1", 6, 14) == "low" and ci.tier_of(20, "k|1", 6, 14) == "high"
          and ci.tier_of(10, "k|1", 6, 14) == "mid"
          and ci.tier_of(10, "k|1", 6, 14) == ci.tier_of(10, "k|1", 6, 14))
    edge = {ci.tier_of(6, f"edge|{i}", 6, 14) for i in range(40)}
    check("A.6 at a threshold the keyed nudge puts different months on different sides",
          edge == {"low", "mid"}, str(edge))
    sp = ci.drain_split({"lost": 301, "unrest_mult": 0.9, "banditry_mult": 0.85, "graft_mult": 0.8})
    check("A.7 the loss split sums to what was lost, each in proportion to its cut",
          sum(sp.values()) == 301 and sp["graft"] > sp["roads"] > sp["grumbling"], str(sp))
    check("A.8 nothing lost, nothing split",
          sum(ci.drain_split({"lost": 0, "graft_mult": 0.8}).values()) == 0)

    # ------------------------------------------------------------ B. the steward's books
    print("\nB. the steward's books")
    state = fe._load_state(conn)
    state["steward"] = {tid: {"cid": stw, "stw": 10, "honest": True, "honest_cid": stw}}
    state["intel"] = {}
    setv(stw, "stewardship", 20)
    v = view_of(state)
    c = v["corruption"][0]
    check("B.1 a good steward: the band (45 = heavy), not vague, a trend, sworn man named",
          c["band"] == "heavy" and not c["vague"] and c["trend"] == 0
          and v["steward"] == {"cid": stw, "tier": "high"}, str(c))
    state["intel"] = {"corr": {cty: [30, 45]}}
    check("B.2 ... and which way it is going (30 -> 45 rising)", view_of(state)["corruption"][0]["trend"] == 1)
    state["intel"] = {}
    setv(stw, "stewardship", 10)
    c = view_of(state)["corruption"][0]
    check("B.3 a middling steward: band + trend, but never 'worst'",
          c["band"] == "heavy" and c["trend"] == 0 and not c["worst"], str(c))
    setv(stw, "stewardship", 0)
    seen = set()
    for d in range(0, 24 * 30, 30):          # two years of months
        cc = view_of(state, d=day + d)["corruption"][0]
        seen.add((cc["band"], cc["vague"], cc["trend"]))
    check("B.4 a poor steward: vague, no trend, never more than a band off, sometimes off",
          all(vg and tr is None for _b, vg, tr in seen)
          and {b for b, _v, _t in seen} <= {"some", "heavy", "rotten"} and len(seen) > 1, str(seen))
    a1 = view_of(state)["corruption"][0]
    a2 = view_of(state)["corruption"][0]
    check("B.5 ... and the same word twice in a month (keyed, no flicker)", a1 == a2)
    setv(stw, "stewardship", 20)
    state["steward"][tid] = {"cid": stw, "stw": 20, "honest": False, "honest_cid": stw}
    check("B.6 a dishonest steward reports the graft a band LOWER (heavy -> some)",
          view_of(state)["corruption"][0]["band"] == "some")
    state["steward"][tid] = {"cid": stw, "stw": 20, "honest": False, "honest_cid": "someone_else"}
    check("B.7 ... but a dishonesty rolled for another man is not his",
          view_of(state)["corruption"][0]["band"] == "heavy")
    state["steward"][tid] = {"cid": stw, "stw": 20, "honest": False, "honest_cid": stw}
    two = [(tid, cty, {"corruption": 45}), ("title_other", "loc_other", {"corruption": 70})]
    state["steward"]["title_other"] = {"cid": stw, "honest": True, "honest_cid": stw}
    cs = view_of(state, two)["corruption"]
    check("B.8 a good steward names the worst of several counties (and only that one)",
          [x["worst"] for x in cs] == [False, True], str(cs))
    setv(stw, "stewardship", 10)
    cs = view_of(state, two)["corruption"]
    check("B.9 a middling one does not", not any(x["worst"] for x in cs))
    setv(stw, "stewardship", 20)
    old = seat_off(stw)
    v = view_of(state)
    c = v["corruption"][0]
    check("B.10 no steward seated: no band, no trend, no steward - only the folk's rumour (45 = suspect)",
          c["band"] is None and c["trend"] is None and v["steward"] is None and c["rumour"] == "suspect", str(c))
    check("B.11 ... the rumour grows with the graft (60 = rife) and is silent below 45",
          ci.rumour_of(60) == "rife" and ci.rumour_of(44) is None)
    seat_on(stw, old)

    # ------------------------------------------------------------ C. the marshal's roads
    print("\nC. the marshal's roads")
    state["roads_trend"] = {cty: 1}
    setv(mar, "martial", 20)
    r = view_of(state)["banditry"][0]
    check("C.1 a great marshal: the number, the band, the trend",
          r["exact"] == 40 and r["band"] == "lawless" and r["trend"] == 1 and not r["stale"], str(r))
    setv(mar, "martial", 3)
    r = view_of(state)["banditry"][0]
    check("C.2 a poor one: the band and the trend, never the number",
          r["exact"] is None and r["band"] == "lawless" and r["trend"] == 1, str(r))
    old = seat_off(mar)
    state["intel"] = {"road": {cty: [5, 40]}}
    r = view_of(state)["banditry"][0]
    check("C.3 no marshal: the band of a month ago (5 = quiet), stale, no trend, no number",
          r["band"] == "quiet" and r["stale"] and r["trend"] is None and r["exact"] is None, str(r))
    rows = [{"county_id": cty, "banditry": 40, "baseline": 30, "render_mult": 0.8, "trend": 1,
             "patrol": 1, "walls": 0}]
    ci.gate_roads(rows, {cty: r})
    check("C.4 the book's road row loses every figure he has not earned (and keeps the rest)",
          rows[0]["banditry"] is None and rows[0]["baseline"] is None and rows[0]["render_mult"] is None
          and rows[0]["band"] == "quiet" and rows[0]["patrol"] == 1, str(rows))
    lf = ci.leg_fields(conn, pid, 40, "road|1")
    check("C.5 the travel planner's leg: no marshal = a band only (what is heard), never the number",
          lf["banditry"] is None and lf["banditry_band"] in ("uneasy", "lawless", "overrun"), str(lf))
    check("C.6 ... the same band twice (keyed)", lf == ci.leg_fields(conn, pid, 40, "road|1"))
    check("C.7 a leg with no banditry on record stays null",
          ci.leg_fields(conn, pid, None, "x") == {"banditry": None, "banditry_band": None})
    seat_on(mar, old)
    setv(mar, "martial", 20)
    lf = ci.leg_fields(conn, pid, 40, "road|1")
    check("C.8 a great marshal tells the leg's number and band",
          lf == {"banditry": 40, "banditry_band": "lawless"}, str(lf))
    setv(mar, "martial", 3)
    lf = ci.leg_fields(conn, pid, 40, "road|1")
    check("C.9 a poor one tells the band only", lf == {"banditry": None, "banditry_band": "lawless"}, str(lf))

    # ------------------------------------------------------------ D. unrest
    print("\nD. unrest")
    state["unrest"] = {tid: 72}
    state["intel"] = {"unrest": {tid: [40, 72]}}
    u = view_of(state)["unrest"][0]
    check("D.1 unrest is a band key (72 = thieving) with its trend, no number",
          u == {"title_id": tid, "band": "thieving", "trend": 1}, str(u))

    # ------------------------------------------------------------ E. the month
    print("\nE. the month")
    st = {"unrest": {tid: 20}}
    setv(stw, "stewardship", 10)
    cblob = json.loads(_one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": cty})[0] or "{}")
    cblob["corruption"] = 30
    cblob["banditry"] = 10
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cty, "b": json.dumps(cblob)})
    ci.daily_step(conn, st, day)
    check("E.1 the first month records this month as last month's too",
          st["intel"]["corr"][cty] == [30, 30] and st["intel"]["road"][cty] == [10, 10]
          and st["intel"]["mk"] == mk, str(st["intel"]))
    snap = copy.deepcopy(st)
    ci.daily_step(conn, st, day + 5)
    check("E.2 a replayed (or same-month) day is a no-op", st == snap)
    cblob["corruption"], cblob["banditry"] = 50, 35
    conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": cty, "b": json.dumps(cblob)})
    ci.daily_step(conn, st, day + 35)
    check("E.3 next month: last month's reading is kept, this month's is new",
          st["intel"]["corr"][cty] == [30, 50] and st["intel"]["road"][cty] == [10, 35]
          and st["intel"]["unrest"][tid] == [20, 20], str(st["intel"]))
    # the spymaster names a skimming steward
    setv(spy, "intrigue", 20)
    st = {"unrest": {}, "steward": {tid: {"cid": stw, "stw": 10, "honest": False, "honest_cid": stw}}}
    d = day + 100
    for i in range(36):
        ci.daily_step(conn, st, d + 31 * i)
        if ci.culprit_of(st, tid):
            break
    check("E.4 a great spymaster names the steward who skims (within a few months)",
          ci.culprit_of(st, tid) == stw, str(st.get("intel", {}).get("culprit")))
    named = ci.culprit_of(st, tid)
    check("E.5 ... and sees him in the book (culprit: title + man)",
          {k: v for k, v in (ci.realm_view(conn, st, pid, held, d + 31 * 40)["spymaster"]["culprit"] or {}).items()
           if k != "name"} == {"title_id": tid, "cid": stw})
    st2 = {"unrest": {}, "steward": {tid: {"cid": stw, "stw": 10, "honest": True, "honest_cid": stw}}}
    for i in range(36):
        ci.daily_step(conn, st2, d + 31 * i)
    check("E.6 an honest steward is never named", ci.culprit_of(st2, tid) == "")
    old = seat_off(stw)
    ci.daily_step(conn, st, d + 31 * 50)
    check("E.7 a named man who leaves the seat is dropped", ci.culprit_of(st, tid) == "")
    seat_on(stw, old)
    st3 = {"unrest": {}, "steward": {tid: {"cid": stw, "stw": 10, "honest": False, "honest_cid": stw}},
           "missions": [{"id": "away1", "kind": "spy_on_realm", "officer_cid": spy, "state": "running",
                         "owner_pid": pid, "travel": True}]}
    for i in range(36):
        ci.daily_step(conn, st3, d + 31 * i)
    check("E.8 a spymaster abroad finds nothing at home", ci.culprit_of(st3, tid) == ""
          and not st3["intel"].get("claims"))
    sp_v = ci.realm_view(conn, st3, pid, held, d)["spymaster"]
    check("E.9 ... and the book says he is away", sp_v["at_home"] is False and sp_v["worst"] is None
          and sp_v["culprit"] is None, str(sp_v))
    # a claimant of the lord's title
    # (correlated EXISTS is unreliable, AGENTS.md: the set difference in Python)
    sid = None
    known = {r[0] for r in _rows(conn, "MATCH (:Character {id: $p})-[:KNOWS_NAME]->(c:Character) "
                                       "RETURN c.id", {"p": pid})}
    for (cid_,) in _rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                               "RETURN c.id ORDER BY c.id", {"p": pid}):
        if cid_ not in known:
            sid = cid_
            break
    check("E.10 substrate: a stranger whose name the lord does not know", bool(sid))
    if sid:
        met0 = bool(_one(conn, "MATCH (:Character {id: $p})-[:HAS_MET]-(c:Character {id: $c}) RETURN c.id",
                         {"p": pid, "c": sid}))
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: $d, expires_day: $e}]->(t)",
                     {"c": sid, "t": tid, "d": day, "e": day + 3650})
        check("E.11 the claim stands against the lord's title",
              (sid, tid, "fabricated") in ci.claims_against(conn, pid, day))
        st4 = {"unrest": {}}
        for i in range(30):
            ci.daily_step(conn, st4, d + 31 * i)
            if st4["intel"].get("claims"):
                break
        got = st4["intel"].get("claims") or {}
        check("E.12 a great spymaster finds the claimant, remembered", f"{sid}|{tid}" in got, str(got))
        check("E.13 ... and learns his NAME through the one door (no HAS_MET minted)",
              name_knowledge.knows_name(conn, pid, sid)
              and bool(_one(conn, "MATCH (:Character {id: $p})-[:HAS_MET]-(c:Character {id: $c}) RETURN c.id",
                            {"p": pid, "c": sid})) == met0)
        v = ci.realm_view(conn, st4, pid, held, d + 31 * 40)
        check("E.14 the book lists him (cid, title, kind)",
              [{k: x for k, x in c.items() if k != "name"} for c in v["spymaster"]["claims"]]
              == [{"cid": sid, "title_id": tid, "kind": "fabricated"}]
              and v["spymaster"]["claims"][0].get("name") is not None)
        conn.execute("MATCH (c:Character {id: $c})-[e:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE e",
                     {"c": sid, "t": tid})
        ci.daily_step(conn, st4, d + 31 * 45)
        check("E.15 a claim that is gone is dropped", not st4["intel"]["claims"])
    setv(spy, "intrigue", 2)
    st5 = {"unrest": {}, "steward": {tid: {"cid": stw, "stw": 10, "honest": False, "honest_cid": stw}}}
    for i in range(36):
        ci.daily_step(conn, st5, d + 31 * i)
    check("E.16 a clumsy spymaster (intrigue under 6) finds nothing", ci.culprit_of(st5, tid) == "")
    setv(spy, "intrigue", 20)
    sv = ci.realm_view(conn, st, pid, held, d)["spymaster"]
    check("E.17 the spymaster at home names the worst chain and a band of pence",
          sv["at_home"] and sv["worst"] and sv["worst"]["county_id"] == cty
          and sv["worst"]["take_band"] in ("trifle", "modest", "heavy", "ruinous"), str(sv))

    # ------------------------------------------------------------ F. the audit
    print("\nF. the audit")
    m0, p0 = fa.audit_odds(10, 10, False)
    m1, p1 = fa.audit_odds(10, 10, False, suspect=True)
    check("F.1 a named culprit raises the audit's odds (one named parameter, nothing else moves)",
          m1 - m0 == fa.AUDIT_SUSPECT_EDGE and p1 > p0
          and fa.audit_odds(10, 10, True, 3)[0] == m0 - fa.AUDIT_FOND_MOD - 3)
    sa = {"steward": {tid: {"cid": stw, "stw": 10, "honest": False, "honest_cid": stw}},
          "intel": {"culprit": {tid: {"cid": stw, "mk": mk}}},
          "audit": {tid: {"by": chan, "due_day": day, "support_mod": 0, "lord": pid}}}
    res = fa.resolve_audits(conn, sa, day, fe.h01)[0]
    sb = copy.deepcopy(sa)
    sb["intel"] = {}
    sb["audit"] = {tid: {"by": chan, "due_day": day, "support_mod": 0, "lord": pid}}
    res_b = fa.resolve_audits(conn, sb, day, fe.h01)[0]
    check("F.2 the audit reads the culprit the spymaster named",
          res["suspect"] is True and res_b["suspect"] is False and res["margin"] - res_b["margin"]
          == fa.AUDIT_SUSPECT_EDGE, f"{res.get('margin')} {res_b.get('margin')}")

    # ------------------------------------------------------------ G. the ledger's loss lines
    print("\nG. the ledger's loss lines")
    title = {"id": tid, "holder": pid}
    r = {"drain": {"lost": 400, "unrest_mult": 0.95, "banditry_mult": 0.9, "graft_mult": 0.8}}
    gblob = {"corruption": 50}
    sg = {"steward": {tid: {"cid": stw, "stw": 20, "honest": True, "honest_cid": stw}}}
    setv(stw, "stewardship", 20)
    lines = ci.drain_lines(conn, sg, title, r, gblob, day, fm)
    sp = ci.drain_split(r["drain"])
    check("G.1 a good honest steward: roads, grumbling and what the reeves keep back (the true sum)",
          [x["label"].split(" (")[0].split(" keep")[0] for x in lines]
          == ["Lost to the roads", "Lost to the grumbling", "The reeves"]
          and fm.fmt_lsd(sp["graft"]) in lines[2]["label"] and "about" not in lines[2]["label"], str(lines))
    sg["steward"][tid]["honest"] = False
    lines_d = ci.drain_lines(conn, sg, title, r, gblob, day, fm)
    check("G.2 a dishonest one puts less than the truth in the book",
          fm.fmt_lsd(sp["graft"]) not in lines_d[2]["label"], str(lines_d))
    setv(stw, "stewardship", 10)
    sg["steward"][tid]["honest"] = True
    lines_m = ci.drain_lines(conn, sg, title, r, gblob, day, fm)
    check("G.3 a middling one says 'about'", "about" in lines_m[2]["label"], str(lines_m))
    setv(stw, "stewardship", 0)
    lines_l = ci.drain_lines(conn, sg, title, r, gblob, day, fm)
    check("G.4 a poor one gives a word and no sum",
          lines_l[2]["label"] == "The reeves' accounts seem thin" and lines_l[2]["amount"] == 0, str(lines_l))
    old = seat_off(stw)
    lines_n = ci.drain_lines(conn, sg, title, r, gblob, day, fm)
    check("G.5 no steward: the roads and the grumbling only - the graft is the folk's talk, not the book's",
          len(lines_n) == 2 and not any("reeves" in x["label"] for x in lines_n), str(lines_n))
    seat_on(stw, old)
    check("G.6 nothing lost, no lines", ci.drain_lines(conn, sg, title, {"drain": {"lost": 0}}, gblob, day, fm) == [])

    # ------------------------------------------------------------ H-J. embassy, spy, sheet
    import rulers_api
    g = om._graph(conn)
    top = we._player_war_title(conn)[1]
    targets = om.eligible_targets(conn, pid, "embassy", top, day, g=g)
    tgt = next((t for t in targets if len(_court_with_secrets_or_council(conn, om, t["ruler"])) > 1), None) \
        or (targets[0] if targets else None)
    check("H.0 substrate: a court to send to", tgt is not None)
    if not tgt:
        return
    ruler, ttid = tgt["ruler"], tgt["id"]

    # -- H. the embassy's picture, direct
    print("\nH. the embassy's picture")
    pic = rk.trade_picture(conn, ttid)
    flat = [x for k in ("gluts", "lacks", "craves") for x in pic[k]]
    check("H.1 the picture is WORDS: good ids and a food band, a county count, nothing priced",
          set(pic) == {"gluts", "lacks", "craves", "barns", "n"} and all(x in ec.GOODS for x in flat)
          and all(len(pic[k]) <= rk.TRADE_TOP for k in ("gluts", "lacks", "craves"))
          and pic["barns"] in ec.FOOD_BANDS and pic["n"] >= 1, str(pic))
    check("H.2 deterministic", pic == rk.trade_picture(conn, ttid))
    rk.record_trade(conn, pid, ttid, day, day + 730, pic)
    t0 = rk.trade_of(conn, pid, ttid, day + 10)
    check("H.3 it is a report of a date: fresh now ...", t0 and t0["fresh"] and t0["age"] == 10
          and t0["picture"]["gluts"] == pic["gluts"], str(t0))
    t1 = rk.trade_of(conn, pid, ttid, day + 400)
    check("H.4 ... an old picture after a year (REPORT_DAYS) ...", t1 and not t1["fresh"], str(t1))
    check("H.5 ... and gone when the embassy's KNOWN lapses", rk.trade_of(conn, pid, ttid, day + 731) is None)
    rk.record_trade(conn, pid, ttid, day - 50, day + 900, {"gluts": ["x"]})
    check("H.6 an older picture never replaces a newer one", rk.trade_of(conn, pid, ttid, day)["day"] == day)
    check("H.7 nothing is kept for a realm no embassy has seen", rk.trade_of(conn, pid, "title_nowhere", day) is None)

    # -- the real missions
    real_contest = om.contest

    def forced(p=0.95, disc=0.0, betray=False):
        def f(conn_, m_, state=None, g_=None):
            c = real_contest(conn_, m_, state, g_)
            c.update({"p": p, "disc": disc, "betray": betray})
            return c
        return f

    def fstate():
        return fe._load_state(conn)

    def step(d_):
        s = fe._load_state(conn)
        s["mission_month"] = om._month_key(d_)
        out = om.daily_step(conn, s, d_)
        fe._save_state(conn, s)
        return out

    def land(mid, d_):
        js = tick_engine._load_journeys()
        j = next((x for x in js if nt._mission_of(x) == mid), None)
        if j is None:
            return None
        jr.arrive_party(conn, j, None, [])
        tick_engine._save_journeys([x for x in js if x is not j])
        if str(j.get("kind")) == "npc_visit":
            nt.on_arrival(conn, j, [], d_)
        else:
            nt.on_return_arrival(conn, j, [])
        return j

    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})
    s0 = fe._load_state(conn)
    s0["missions"] = []
    s0["tidings"] = []
    fe._save_state(conn, s0)
    # give the ruler and a councillor of his two secrets of their own to be found
    court = om._court_of(conn, ruler)
    # (a secret's Deed id is hashed from its KIND and its holder: one kind per secret per soul)
    secret_store.add_and_write(conn, ruler, "He keeps a second set of books for the tax-farmers.", kind="probe_a")
    secret_store.add_and_write(conn, ruler, "He took a bribe from the salt merchants.", kind="probe_b")
    if len(court) > 1:
        secret_store.add_and_write(conn, court[1], "He sold the garrison's grain in a hungry year.", kind="probe_a")

    d1 = day + 200
    r_ = om.start_mission(conn, pid, top, "embassy", chan, ttid, d1)
    check("H.8 an embassy starts", r_.get("ok"), str(r_))
    mid = r_.get("id")
    mm = next((x for x in fstate()["missions"] if x["id"] == mid), {})
    land(mid, d1 + mm.get("road_days", 1))
    om.contest = forced(p=0.99)
    try:
        step(int(mm["due_day"]))
    finally:
        om.contest = real_contest
    mm = next((x for x in fstate()["missions"] if x["id"] == mid), {})
    tr = rk.trade_of(conn, pid, ttid, int(mm["due_day"]))
    check("H.9 a successful embassy brings the picture home (same KNOWN clock, 730 days)",
          mm.get("state") == "done" and tr and tr["day"] == int(mm["due_day"])
          and rk.trade_of(conn, pid, ttid, int(mm["due_day"]) + 729) is not None
          and rk.trade_of(conn, pid, ttid, int(mm["due_day"]) + 731) is None, f"{mm.get('state')} {tr}")
    land(mid, int(mm["due_day"]) + 5)

    # -- I. the spy
    print("\nI. the spy's numbers and secret")
    d2 = d1 + 120
    r_ = om.start_mission(conn, pid, top, "spy_on_realm", spy, ttid, d2)
    check("I.0 the spymaster rides", r_.get("ok"), str(r_))
    mid = r_.get("id")
    mm = next((x for x in fstate()["missions"] if x["id"] == mid), {})
    land(mid, d2 + mm.get("road_days", 1))
    om.contest = forced(p=0.99, disc=0.0)
    try:
        out = step(int(mm["due_day"]))
    finally:
        om.contest = real_contest
    mm = next((x for x in fstate()["missions"] if x["id"] == mid), {})
    rep = rk.report_of(conn, pid, ttid, int(mm["due_day"]))
    fig = (rep or {}).get("figures") or {}
    check("I.1 the report carries the hidden picture in numbers: stores in months, prices, debt status",
          mm.get("state") == "done" and "dt" in fig
          and fig["dt"][0] in ("solvent", "indebted", "bankrupt") and fig["dt"][1] in (0, 1)
          and isinstance(fig.get("sm"), (int, float)) and fig["sm"] >= 0
          and all(len(p) == 2 and p[0] in ec.GOODS and p[1] >= 1 for p in fig.get("pr", [])),
          str(fig))
    sec = mm.get("secret")
    check("I.2 the mission returns ONE secret as ids: about_cid, kind, summary_key (the Deed)",
          sec and set(sec) == {"about_cid", "kind", "summary_key"} and sec["about_cid"] in court
          and deeds.get(conn, sec["summary_key"]) is not None, str(sec))
    ev = next((e for e in out["events"] if e["mission"] == mid), {})
    check("I.3 the event carries it too (for the tidings window)", ev.get("secret") == sec)
    check("I.4 the lord now KNOWS that deed (via evidence), and the soul's name, and has not 'met' them",
          deeds.via_of(conn, pid, sec["summary_key"]) == "evidence"
          and name_knowledge.knows_name(conn, pid, sec["about_cid"]))
    check("I.5 ... the secret is the SOUL'S OWN (the dossier's list holds it)",
          any(e.get("deed_id") == sec["summary_key"] for e in secret_store.read(conn, sec["about_cid"])))
    land(mid, int(mm["due_day"]) + 5)
    # a second, third ... never a known one, never the same
    got = [sec["summary_key"]]
    known_before = set(got)
    for i in range(80):
        s_ = om._spy_secret(conn, {"id": f"probe_m{i}"}, pid, ruler, ttid, d2 + 200 + i)
        if s_ is None:
            break
        got.append(s_["summary_key"])
    check("I.6 each mission brings a DIFFERENT secret, until none is left - then nothing",
          len(got) == len(set(got)) and len(got) >= 2 and s_ is None, f"{len(got)} {s_}")
    check("I.7 and the court's secrets are all the lord's now (a third visit has nothing new)",
          all(deeds.via_of(conn, pid, d_) == "evidence" for d_ in got))
    again = om._spy_secret(conn, {"id": "probe_again"}, pid, ruler, ttid, d2 + 300)
    check("I.8 a known secret is never brought twice", again is None)
    kept = rk.secrets_from(conn, pid, ttid)
    check("I.9 the store remembers the finds as ids (the last few, newest last)",
          len(kept) == min(len(got), rk.SECRETS_KEEP) and kept[-1]["summary_key"] == got[-1], str(kept))
    # a secret the lord already holds is skipped
    other_court = [c for c in om._court_of(conn, tgt["ruler"])]
    fresh_text = "He pays a dead man's wages to a living cousin."
    secret_store.add_and_write(conn, ruler, fresh_text, kind="probe_c")
    ents = secret_store.read(conn, ruler)
    new_e = next(e for e in ents if e.get("deed_id") not in got and e.get("deed_id"))
    deeds.learn(conn, pid, new_e["deed_id"], "told", feel=False, queue=False)
    nothing = om._spy_secret(conn, {"id": "probe_known"}, pid, ruler, ttid, d2 + 301)
    check("I.10 a secret the lord learned another way is not 'fresh'",
          nothing is None or nothing["summary_key"] != new_e["deed_id"])
    # an AI (non-player) spy report still works and brings no secret into the lord's store
    # -- J. the Rulers sheet
    print("\nJ. the Rulers sheet")
    sheet = rulers_api.build_sheet(conn, ttid)
    figs = sheet.get("figures") or {}
    check("J.1 the sheet's figures speak unrest as a BAND KEY and carry no number",
          "unrest" not in figs and (figs.get("unrest_band") in (None, "quiet", "grumbling", "thieving", "riot")),
          str(sorted(figs)))
    check("J.2 ... and the hidden picture: stores in months, prices (named), debt",
          figs.get("stores_months") is not None and isinstance(figs.get("prices"), list)
          and all({"good", "name", "price_d"} <= set(p) for p in figs["prices"])
          and figs.get("debt") and figs["debt"]["status"] in ("solvent", "indebted", "bankrupt"),
          str({k: figs.get(k) for k in ("stores_months", "prices", "debt")}))
    tb = sheet.get("trade")
    check("J.3 the embassy's picture is there in words (good names, a barns band, its date, fresh)",
          tb and all("name" in x for x in tb["gluts"] + tb["lacks"] + tb["craves"])
          and tb["barns"] in ec.FOOD_BANDS and tb["date"] and tb["fresh"] is True, str(tb))
    sx = sheet.get("secrets") or []
    check("J.4 the spy's secrets are there as ids (about, kind, the Deed), the name only once learned",
          sx and all({"about_cid", "kind", "summary_key", "date", "about_name"} <= set(x) for x in sx)
          and all(x["about_name"] for x in sx), str(sx[:2]))
    live = rulers_api.build_sheet(conn, str(top))
    check("J.5 the lord's own realm reads live with the same keys (unrest a band key there too)",
          "unrest" not in (live.get("figures") or {}) and "unrest_band" in (live.get("figures") or {}),
          str(sorted(live.get("figures") or {})))


    # ------------------------------------------------------------ K. a real month
    print("\nK. the real month")
    import io
    from contextlib import redirect_stdout
    from db import finance_sweep as fsw
    cur = _one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
    start = (cur.date() if hasattr(cur, "date") else cur).toordinal()
    setv(stw, "stewardship", 20)
    setv(mar, "martial", 3)
    buf = io.StringIO()
    with redirect_stdout(buf):
        fe.daily_pass(conn, start, [])
        fe.daily_pass(conn, start + 40, [])
    bad = [ln for ln in buf.getvalue().splitlines() if "skipped" in ln and ("loss" in ln or "intel" in ln)]
    labels = []
    for (lines_,) in _rows(conn, "MATCH (l:LedgerNode {title_id: $t, kind: 'month'}) RETURN l.lines "
                                 "ORDER BY l.day", {"t": tid}):
        labels += [x.get("label", "") for x in json.loads(lines_ or "[]")]
    print("    the account's lines:", [x[:60] for x in labels[:10]])
    check("K.1 the month ran without skipping the loss lines or the intel step", not bad, str(bad[:3]))
    check("K.2 the account never carries the old combined 'roads and the grumbling' line",
          labels and not any(x.startswith("Lost to the roads and the grumbling") for x in labels), str(labels[:6]))
    check("K.3 ... the new ones stand apart (roads / grumbling / the reeves) wherever anything was lost",
          any(x.startswith(("Lost to the roads", "Lost to the grumbling", "The reeves")) for x in labels)
          or not any("not rendered" in x for x in labels), str(labels[:8]))
    s_after = fe._load_state(conn)
    check("K.4 the daily pass ran the council's step: the month is on the book",
          int((s_after.get("intel") or {}).get("mk") or 0) >= ci.month_key(start), str(s_after.get("intel")))
    ev = fsw.economy_view(conn, fe, pid)
    t_ = next((x for x in ev["titles"] if x["id"] == tid), {})
    iv = ev.get("intel") or {}
    check("K.5 the Economy book carries the council's block (steward, marshal, corruption, banditry, unrest)",
          iv and iv["steward"] and iv["marshal"] and iv["corruption"] and iv["banditry"] and iv["unrest"]
          and iv["corruption"][0]["band"] in ("clean", "some", "heavy", "rotten"), str(iv)[:300])
    rows_ = ((t_.get("roads") or {}).get("counties")) or []
    check("K.6 a poor marshal: the road rows lose the number, the baseline and the 'render kept' - and gain a band",
          rows_ and all(r["banditry"] is None and r["baseline"] is None and r["render_mult"] is None
                        and r["band"] in ("quiet", "uneasy", "lawless", "overrun") for r in rows_), str(rows_[:1]))
    check("K.7 each held title carries its unrest as a band key and trend; and the steward's offers (a list)",
          t_.get("unrest_band") in ("quiet", "grumbling", "thieving", "riot") and t_.get("unrest_trend") in (-1, 0, 1)
          and t_.get("lifeline_offers") == [], str({k: t_.get(k) for k in ("unrest_band", "unrest_trend", "lifeline_offers")}))
    tal = list(((t_.get("policy") or {}).get("tallage") or {}).values())
    check("K.7b the tallage card speaks the county's temper as a band key, not the number",
          tal and all("unrest" not in x and x.get("unrest_band") in ("quiet", "grumbling", "thieving", "riot")
                      for x in tal), str(tal[:1]))
    import travel_api
    travel_api._conn = conn
    lf = travel_api._leg_banditry(pid, {"banditry": 44, "road": "r", "leg": 1})
    check("K.8 the planner's leg: a poor marshal tells the band, not the number",
          lf["banditry"] is None and lf["banditry_band"] in ("uneasy", "lawless", "overrun"), str(lf))
    lf0 = travel_api._leg_banditry(None, {"banditry": 44, "road": "r", "leg": 1})
    check("K.9 ... and a failure closes the gate rather than open it",
          lf0.get("banditry") is None, str(lf0))


def _court_with_secrets_or_council(conn, om, ruler):
    return om._court_of(conn, ruler)


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    sys.exit(1 if FAILED else 0)
