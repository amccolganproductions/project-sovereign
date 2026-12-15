"""
kin_abroad_probe.py - Epic C6 W3: KIN ABROAD, BOTH WAYS (db/kin_abroad.py).

  A. DISCOVERY BOTH WAYS: the lord's sister wed into B's court (his kin abroad),
     B's sister wed to the lord's brother (B's kin in HIS court), a ward at B's
     court by a fosterage deed, and the lord's sister who is B's own consort.
  B. THE HEART: the family recipient (the mother in the keep); a devoted wife
     writes no intelligence (silent); a content one writes.
  C. A KIN REPORT rides the carrier pipeline, is NOT known before delivery and
     is committed on delivery (the kin_report letter, kind and source).
  D. ASKS: an envoy task rolls on HER diplomacy, the request rides the road, a
     willing kin does it and the result rides back; a devoted wife refuses
     (a refusal rides back); the watch never takes her while she does it.
  E. SPY WORK: rolled on HER intrigue; the kin_informant deed; CAUGHT by the
     weekly watch: the host, his spymaster and the husband learn it, the
     marriage is strained, she is confined, the notice rides home.
  F. WAR: kin of the enemy house held (dungeon PRISONER_OF, war_hostage); a
     ruling consort born of the enemy house exempt - and not exempt when
     estranged, when caught spying, or when the host is Cruel; freed at peace.
  G. READERS: matches.acceptance / alliances.alliance_p read the sounding.
  H. WIRING + CATCH-UP: the tick and the war declaration call it; N daily
     steps equal one jump.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe kin_abroad_probe
"""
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
    from db import kin_abroad as ka
    from db import realm_knowledge as rk
    from db import war_engine as we
    from db import drama_engine
    from db import placeholder_generator as pg
    dg.ensure_schema(conn)
    rk.ensure_schema(conn)
    deeds.ensure_schema(conn)

    pid = dp.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    day0 = dp._today(conn)
    check("0. substrate: the lord and his seal", bool(pid and top), f"{pid} {top}")
    if not (pid and top):
        return
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1000000", {"t": top})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50000", {"c": pid})
    g = om._graph(conn)
    targets = [t for t in om.eligible_targets(conn, pid, "embassy", top, day0, g=g)
               if t.get("ruler")]
    my_fort = om._fort_of(conn, pid)
    targets.sort(key=lambda t: (-dp.courier_days(conn, my_fort, om._seat_fort(conn, t["ruler"]) or my_fort), t["id"]))
    check("0b. a court to be kin in", bool(targets), str(targets[:2]))
    if not targets:
        return
    R, Rtop = targets[0]["ruler"], targets[0]["id"]
    Rfort = om._seat_fort(conn, R)
    check("0c. that court is a real ruler's (county or better) with a seat",
          R in ka._rulers(g) and bool(Rfort), f"{R} {Rfort}")
    yr = int((drama_engine.game_clock(conn)[0] or datetime.date(1066, 9, 15)).year)
    adult = datetime.date(yr - 30, 3, 3)
    child = datetime.date(yr - 10, 5, 5)

    def chars(spec):
        pg.insert_placeholder_chars(conn, [
            {"char_id": cid, "name": f"probe {cid[-6:]}", "dob": dob, "gender": gender,
             "roles": ["Courtier"]} for cid, gender, dob in spec])

    def edge(table, a, b):
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table}]->(y)", {"a": a, "b": b})

    def wed(a, b):
        edge("MARRIED_TO", a, b)
        edge("MARRIED_TO", b, a)

    # the player's house: mother P, sister sis (wed to R's brother rb), sister
    # sis2 (R's own consort), brother pb (wed to R's sister rs), a ward at R's.
    # R's house: mother P2, brother rb, sister rs.
    P, sis, sis2, pb = "ch_ka_mother", "ch_ka_sis", "ch_ka_sis2", "ch_ka_pb"
    P2, rb, rs, ward = "ch_ka_rmother", "ch_ka_rb", "ch_ka_rs", "ch_ka_ward"
    chars([(P, "Female", datetime.date(yr - 55, 1, 1)), (sis, "Female", adult),
           (sis2, "Female", adult), (pb, "Male", adult), (P2, "Female", datetime.date(yr - 55, 2, 2)),
           (rb, "Male", adult), (rs, "Female", adult), (ward, "Male", child)])
    for c in (P, sis, sis2, pb, P2, rb, rs, ward):
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": c})
    for ch in (pid, sis, sis2, pb):
        edge("IS_PARENT_OF", P, ch)
    for ch in (R, rb, rs):
        edge("IS_PARENT_OF", P2, ch)
    edge("IS_PARENT_OF", pid, ward)
    wed(sis, rb)
    wed(rs, pb)
    wed(sis2, R)
    _place(conn, P, my_fort)
    rdid = deeds.record(conn, "fosterage", ward, roles={R: "foster_parent"},
                        minute=(day0 - 100) * 1440, deed_id="deed_ka_foster", crime_key="")
    check("0d. the fosterage deed was written", bool(rdid), str(rdid))
    # the clock and a clean slate
    d0 = day0 + 60
    dp.edit(conn, lambda s: (s.pop("kin_abroad", None), s.__setitem__("carriers", {})))

    def state():
        return dp.load_state(conn)

    def recs():
        return ka.recs_of(conn)

    # ----------------------------------------------------------- A. discovery
    print("\nA. discovery, both ways")
    ka.daily_step(conn, d0)
    rr = recs()
    check("A.1 his sister wed into B's court is HIS kin abroad (home = lord, host = B)",
          sis in rr and rr[sis]["home_ruler"] == pid and rr[sis]["host_ruler"] == R
          and rr[sis]["kind"] == "spouse" and rr[sis]["spouse"] == rb, str(rr.get(sis)))
    check("A.2 B's sister wed to his brother is B's kin IN HIS COURT (home = B, host = lord)",
          rs in rr and rr[rs]["home_ruler"] == R and rr[rs]["host_ruler"] == pid, str(rr.get(rs)))
    check("A.3 a ward by fosterage deed (home = lord, host = the foster parent)",
          ward in rr and rr[ward]["kind"] == "ward" and rr[ward]["home_ruler"] == pid
          and rr[ward]["host_ruler"] == R, str(rr.get(ward)))
    check("A.4 B's consort born of his house is a record with spouse == host",
          sis2 in rr and rr[sis2]["spouse"] == R and rr[sis2]["host_ruler"] == R, str(rr.get(sis2)))
    check("A.5 a ruler is never 'kin abroad' and nobody is entered twice",
          pid not in rr and R not in rr and len(rr) == len(set(rr)))
    view = ka.kin_abroad_list(conn, pid, d0)
    ab = {e["cid"]: e for e in view["abroad"]}
    inn = {e["cid"]: e for e in view["in_my_court"]}
    check("A.6 the list shows both ways, with relation words and the task menus",
          sis in ab and ward in ab and rs in inn and ab[sis]["relation"] == "sister"
          and ab[ward]["relation"] == "son" and len(view["tasks"]) == 6
          and len(view["spy_tasks"]) == 2, str((ab.get(sis), view["spy_tasks"])))

    # ------------------------------------------------------------- B. the heart
    print("\nB. the heart")
    _set_rel(conn, sis, P, "OPINION_OF", 40)
    _set_rel(conn, sis, rb, "OPINION_OF", 0)
    kg = ka._kg(conn)
    rec_to = ka._family_recipient(conn, kg, sis, pid)
    check("B.1 she writes to her mother in the keep, not to the office",
          rec_to == P, f"{rec_to} home={om._seat_fort(conn, pid)} mother={om._fort_of(conn, P)}")
    _set_rel(conn, P, sis, "OPINION_OF", 0)
    _set_rel(conn, sis, P, "OPINION_OF", -30)
    check("B.2 a mother she loathes is not written to (the ruler is)",
          ka._family_recipient(conn, kg, sis, pid) != P)
    _set_rel(conn, sis, P, "OPINION_OF", 40)
    _set_rel(conn, sis, rb, "OPINION_OF", 90)
    r_ = recs()[sis]
    r_["recipient"] = P
    lb_dev = ka.loyalty_balance(conn, r_)
    _set_rel(conn, sis, rb, "OPINION_OF", -40)
    lb_neg = ka.loyalty_balance(conn, r_)
    check("B.3 devoted to her husband she is cooler to home; neglected, warmer",
          lb_dev < -15 < 0 < lb_neg, f"{lb_dev} {lb_neg}")

    # --------------------------------------------------------- C. the report
    print("\nC. a kin report rides and is learned on delivery")
    _set_rel(conn, sis, rb, "OPINION_OF", 0)
    _set_rel(conn, sis, P, "OPINION_OF", 40)

    def items_of(kind, source=None):
        return [i for i in carriers.items(conn) if i["kind"] == kind
                and (source is None or i["source_cid"] == source)]

    def edit_rec(cid, **kv):
        def fn(s):
            s["kin_abroad"]["recs"][cid].update(kv)
        dp.edit(conn, fn)

    edit_rec(sis, next_letter_day=d0 + 1, mode="letters_home", recipient=P)
    ka.daily_step(conn, d0 + 1)
    its = items_of("kin_report", sis)
    check("C.1 a kin_report rides the carrier pipeline (source kin_abroad, viewer the lord, "
          "addressed to her mother)",
          len(its) == 1 and its[0]["source_kind"] == "kin_abroad" and its[0]["viewer_cid"] == pid
          and its[0]["recipient_cid"] == P and its[0]["payload"].get("known") is True,
          str(its)[:300])
    if its:
        it = its[0]
        check("C.2 not known before it is delivered", it["state"] != "committed")
        nxt = int(recs()[sis]["next_letter_day"])
        check("C.3 the next letter is a natural 35..75 days off",
              d0 + 1 + 35 <= nxt <= d0 + 1 + 75, str(nxt - d0 - 1))
        res = carriers.commit_carrier(conn, it["id"], pid, how="told", day_ord=it["arrive_day"] + 1)
        check("C.4 delivered, it is committed", res.get("committed")
              and carriers.get(conn, it["id"])["state"] == "committed", str(res))
    # silent: a wife devoted to her husband writes no intelligence
    _set_rel(conn, sis, rb, "OPINION_OF", 95)
    _set_rel(conn, sis, P, "OPINION_OF", 0)
    n0 = len(items_of("kin_report", sis))
    edit_rec(sis, next_letter_day=d0 + 2)
    ka.daily_step(conn, d0 + 2)
    check("C.5 devoted to her new house she writes no intelligence (silent)",
          len(items_of("kin_report", sis)) == n0 and recs()[sis]["mode"] == "silent",
          f"{n0} {recs()[sis]['mode']}")
    _set_rel(conn, sis, rb, "OPINION_OF", 0)
    _set_rel(conn, sis, P, "OPINION_OF", 40)
    edit_rec(sis, next_letter_day=d0 + 3)
    ka.daily_step(conn, d0 + 3)
    check("C.6 a cooled heart comes back to its letters",
          recs()[sis]["mode"] == "letters_home" and len(items_of("kin_report", sis)) == n0 + 1,
          str(recs()[sis]["mode"]))

    # ------------------------------------------------------------ D. the asks
    print("\nD. an envoy task, a refusal")
    real_odds = dp._task_odds
    seen_who = []

    def force_success(conn_, e, task, host):
        seen_who.append(e["cid"])
        return 1.0, 0.0
    dp._task_odds = force_success
    watch_calls = []
    real_watch = ka.watch_court
    ka.watch_court = lambda *a, **k: (watch_calls.append(1), real_watch(*a, **k))[1]
    edit_rec(sis, next_letter_day=d0 + 500)
    op0 = _rel(conn, "OPINION_OF", R, pid)
    ask = ka.ask_kin_abroad(conn, pid, sis, "envoy_task", task="improve_relations", day_ord=d0 + 3)
    check("D.1 the ask is accepted and rides the road", ask.get("ok")
          and int(ask["effective_day"]) >= d0 + 3, str(ask))
    bad = ka.ask_kin_abroad(conn, pid, sis, "envoy_task", task="improve_relations", day_ord=d0 + 3)
    check("D.2 a second ask while one rides is refused", not bad.get("ok"), str(bad))
    eff = int(ask["effective_day"])
    for d in range(d0 + 4, eff + 1):
        ka.daily_step(conn, d)
    r_ = recs()[sis]
    check("D.3 willing, she takes it up when the rider reaches her (envoy_task, 45 days)",
          r_["mode"] == "envoy_task" and r_["task"] == "improve_relations"
          and int(r_["task_due_day"]) == eff + dp.TASK_DAYS["improve_relations"], str(r_)[:300])
    due = int(r_["task_due_day"])
    for d in range(eff + 1, due + 1):
        ka.daily_step(conn, d)
    r_ = recs()[sis]
    its = items_of("kin_task", sis)
    check("D.4 the task rolled on HER diplomacy and the host's regard moved +8",
          seen_who and seen_who[-1] == sis and r_["last_outcome"] == "success"
          and _rel(conn, "OPINION_OF", R, pid) == min(100, op0 + 8),
          f"{seen_who} {r_['last_outcome']} {op0} {_rel(conn, 'OPINION_OF', R, pid)}")
    check("D.5 the result rides a carrier to the lord (kin_task, await_continue), not yet learned",
          len(its) == 1 and its[0]["viewer_cid"] == pid and its[0]["state"] != "committed"
          and (its[0]["payload"].get("task_result") or {}).get("await_continue") is True
          and r_["awaiting_continue"] is True, str(its)[:300])
    check("D.6 envoy-task kin are clean: the watch was never run on her", not watch_calls,
          str(len(watch_calls)))
    # speed of word (finding 4): not heard yet -> the view hides it and she cannot be answered
    v_pre = [x for x in ka.kin_abroad_list(conn, pid)["abroad"] if x["cid"] == sis][0]
    check("D.6b before delivery the list shows no outcome and no leave to continue",
          v_pre["awaiting_continue"] is False and v_pre["last_outcome"] == "", str(v_pre)[:300])
    pre = ka.continue_kin_task(conn, pid, sis, True, day_ord=due + 1)
    check("D.6c ...and an unheard report cannot be answered", not pre.get("ok"), str(pre))
    carriers.commit_carrier(conn, its[0]["id"], pid, how="told", day_ord=due + 1)
    v_post = [x for x in ka.kin_abroad_list(conn, pid)["abroad"] if x["cid"] == sis][0]
    check("D.6d once heard the outcome shows and the leave is awaited",
          v_post["awaiting_continue"] is True and v_post["last_outcome"] == "success", str(v_post)[:300])
    cr = ka.continue_kin_task(conn, pid, sis, False, next_task="carry_gifts",
                              arg={"gift_d": 240, "gift_from": "purse"}, day_ord=due + 1)
    check("D.7 'continue?' accepts a new task (a gift from the privy purse)", cr.get("ok"), str(cr))
    pb0 = int(_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": pid})[0])
    tot0 = sum(int(x[0]) for x in _rows(conn, "MATCH (c:Character) RETURN coalesce(c.gold, 0)"))
    for d in range(due + 2, int(cr["effective_day"]) + 1):
        ka.daily_step(conn, d)
    r_ = recs()[sis]
    pb1 = int(_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": pid})[0])
    check("D.8 the gift left the lord's purse through purse.transfer and she holds it",
          r_["task"] == "carry_gifts" and pb0 - pb1 == 240 and int(r_.get("gift_held") or 0) == 240,
          f"{pb0} {pb1} {r_.get('gift_held')} {r_['task']}")
    for d in range(int(cr["effective_day"]) + 1, int(r_["task_due_day"]) + 1):
        ka.daily_step(conn, d)
    tot1 = sum(int(x[0]) for x in _rows(conn, "MATCH (c:Character) RETURN coalesce(c.gold, 0)"))
    check("D.9 the gift was presented and coin is conserved among souls",
          int(recs()[sis].get("gift_held") or 0) == 0 and tot0 == tot1, f"{tot0} {tot1}")
    # a devoted wife refuses a task
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    edit_rec(sis, awaiting_continue=False, mode="letters_home", task="", task_due_day=0,
             next_letter_day=dcur + 900)
    _set_rel(conn, sis, rb, "OPINION_OF", 95)
    _set_rel(conn, sis, P, "OPINION_OF", 0)
    nref = len(items_of("kin_task", sis))
    ask = ka.ask_kin_abroad(conn, pid, sis, "envoy_task", task="improve_relations", day_ord=dcur)
    for d in range(dcur + 1, int(ask["effective_day"]) + 1):
        ka.daily_step(conn, d)
    its = items_of("kin_task", sis)
    check("D.10 a devoted wife refuses; the refusal rides back and she does not change mode",
          len(its) == nref + 1 and (its[-1]["payload"].get("task_result") or {}).get("outcome") == "refused"
          and recs()[sis]["mode"] != "envoy_task", str(its[-1:])[:300])
    dp._task_odds = real_odds
    bad = ka.ask_kin_abroad(conn, pid, rs, "envoy_task", task="improve_relations", day_ord=dcur)
    check("D.11 he cannot set another house's kin a task (not of his house abroad)",
          not bad.get("ok"), str(bad))

    # ----------------------------------------------------------- E. spy work
    print("\nE. spy work, the informant deed, and being caught")
    _set_rel(conn, sis, rb, "OPINION_OF", -50)
    _set_rel(conn, sis, P, "OPINION_OF", 40)
    _set_rel(conn, rb, sis, "OPINION_OF", 50)
    _set_rel(conn, rb, sis, "TRUST_OF", 50)
    _set_rel(conn, R, sis, "OPINION_OF", 10)
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    edit_rec(sis, next_letter_day=dcur + 900, mode="letters_home", task="", task_due_day=0,
             awaiting_continue=False)
    ka.watch_court = real_watch
    # first: the honest hand refuses; the neglected wife accepts
    ask = ka.ask_kin_abroad(conn, pid, sis, "spy_work", task="spy_plots", day_ord=dcur)
    check("E.1 a spy ask is accepted at the door", ask.get("ok"), str(ask))
    for d in range(dcur + 1, int(ask["effective_day"]) + 1):
        ka.daily_step(conn, d)
    r_ = recs()[sis]
    check("E.2 the neglected wife agrees: mode spy_work, due 30 days on",
          r_["mode"] == "spy_work" and int(r_["task_due_day"]) == int(ask["effective_day"]) + ka.SPY_DAYS,
          str(r_)[:300])
    # catch her at the first weekly watch
    real_p = ka._catch_p
    ka._catch_p = lambda *a, **k: 1.0
    start = int(r_["task_started_day"])
    op_sp0, tr_sp0 = _rel(conn, "OPINION_OF", rb, sis), _rel(conn, "TRUST_OF", rb, sis)
    op_h0, op_hh0 = _rel(conn, "OPINION_OF", R, sis), _rel(conn, "OPINION_OF", R, pid)
    for d in range(int(ask["effective_day"]) + 1, start + 8):
        ka.daily_step(conn, d)
    ka._catch_p = real_p
    r_ = recs()[sis]
    check("E.3 caught by the weekly watch: silent, caught_day set",
          r_["mode"] == "silent" and int(r_["caught_day"]) == start + 7, str(r_)[:300])
    drow = _one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(x:Deed) "
                      "WHERE x.kind = 'kin_informant' RETURN x.id, x.victim_id ORDER BY x.id",
                {"c": sis})
    did = drow[0] if drow else ""
    knows = {k: bool(_one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(x:Deed {id: $d}) "
                                "RETURN c.id", {"c": k, "d": did})) for k in (R, rb, sis)}
    check("E.4 the kin_informant deed (victim = host) is known to the host, the husband and her",
          bool(did) and drow[1] == R and all(knows.values()), f"{drow} {knows}")
    check("E.5 the marriage is strained: his opinion -30, trust -35; the host -25 of her, -20 of the lord",
          _rel(conn, "OPINION_OF", rb, sis) <= op_sp0 - 30 and _rel(conn, "TRUST_OF", rb, sis) <= tr_sp0 - 35
          and _rel(conn, "OPINION_OF", R, sis) <= op_h0 - 25
          and _rel(conn, "OPINION_OF", R, pid) <= op_hh0 - 20,
          f"{op_sp0} {_rel(conn, 'OPINION_OF', rb, sis)} {tr_sp0} {_rel(conn, 'TRUST_OF', rb, sis)}")
    edge_ = dg.edge_of(conn, sis)
    rec_ = dg.rec_of(conn, sis, adopt=False) if edge_ else {}
    check("E.6 she is confined at the host's seat (PRISONER_OF the host's title, kin_spying)",
          bool(edge_) and edge_[0] == Rtop and rec_.get("cause") == "kin_spying", f"{edge_} {rec_}")
    its = [i for i in items_of("kin_task", sis)
           if (i["payload"].get("task_result") or {}).get("outcome") == "caught"]
    check("E.7 the notice rides to the lord by carrier (not omniscient)",
          len(its) == 1 and its[0]["viewer_cid"] == pid and its[0]["state"] != "committed", str(its)[:300])
    # released, she comes back to her letters
    dg.release_edge(conn, sis)
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    ka.daily_step(conn, dcur + 1)
    r_ = recs()[sis]
    check("E.8 freed, she is no longer held and writes again",
          r_["mode"] == "letters_home" and r_.get("freed") is True, str(r_)[:200])
    # a clean spy work: success -> figures + the informant deed rides home
    edit_rec(sis, caught_day=0, freed=False)
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    edit_rec(sis, mode="letters_home", next_letter_day=dcur + 900)
    seen_int = []
    real_so = ka._kin_skill_odds
    ka._kin_skill_odds = lambda c, r, d: (seen_int.append(r["cid"]), (1.0, 0.0))[1]
    ka._catch_p = lambda *a, **k: 0.0
    ask = ka.ask_kin_abroad(conn, pid, sis, "spy_work", task="spy_watch", day_ord=dcur)
    for d in range(dcur + 1, int(ask["effective_day"]) + ka.SPY_DAYS + 1):
        ka.daily_step(conn, d)
    ka._catch_p = real_p
    ka._kin_skill_odds = real_so
    r_ = recs()[sis]
    its = [i for i in items_of("kin_task", sis)
           if (i["payload"].get("task_result") or {}).get("task") == "spy_watch"]
    pl = its[-1]["payload"] if its else {}
    check("E.9 spy work rolled on HER intrigue; the success carries figures and the informant deed",
          seen_int and r_["last_outcome"] == "success" and "figures" in pl
          and any(str(x).startswith("deed_kin_informant_") for x in pl.get("deed_ids") or []),
          f"{seen_int} {r_['last_outcome']} {list(pl)}")
    check("E.10 the lord awaits her 'continue?' and the host knows nothing yet",
          r_["awaiting_continue"] is True and not _one(
              conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(x:Deed {id: $d}) RETURN c.id",
              {"c": R, "d": (pl.get("deed_ids") or [""])[0]}), str(r_)[:200])
    edit_rec(sis, awaiting_continue=False, mode="letters_home", task="", task_due_day=0,
             next_letter_day=int(state()["kin_abroad"]["meta"]["cursor"]) + 900, informant_deed="")

    # --------------------------------------------------------------- F. war
    print("\nF. war: hostages, the ruling consort exempt")
    real_at_war = om._at_war
    om._at_war = lambda *a, **k: True
    war_day = int(state()["kin_abroad"]["meta"]["cursor"]) + 1
    held = ka.on_war_declared(conn, top, Rtop, war_day, war_id="ka_war_1")
    om._at_war = real_at_war
    rr = recs()
    check("F.1 the declaration holds the kin of the enemy house abroad (count)", held >= 3, str(held))
    check("F.2 his sister (wed into B's court) is B's hostage: PRISONER_OF B's title, war_hostage",
          (dg.edge_of(conn, sis) or [""])[0] == Rtop
          and dg.rec_of(conn, sis, adopt=False).get("cause") == "war_hostage", str(dg.edge_of(conn, sis)))
    check("F.3 the ward at B's court is held too", (dg.edge_of(conn, ward) or [""])[0] == Rtop)
    check("F.4 B's sister in HIS keep is held by him (house guard before he rules on her)",
          (dg.edge_of(conn, rs) or [""])[0] == top, str(dg.edge_of(conn, rs)))
    check("F.5 the ruling consort born of the enemy house is EXEMPT",
          not dg.edge_of(conn, sis2) and ka.consort_exempt(conn, rr[sis2]), str(dg.edge_of(conn, sis2)))
    check("F.6 the held are marked (held_war) and dormant",
          rr[sis]["held_war"] == "ka_war_1" and rr[sis]["mode"] == "silent")
    # the exemption has limits
    r2 = dict(rr[sis2])
    _set_rel(conn, R, sis2, "OPINION_OF", -50)
    _set_rel(conn, sis2, R, "OPINION_OF", -50)
    check("F.7 NOT exempt when estranged", not ka.consort_exempt(conn, r2))
    _set_rel(conn, R, sis2, "OPINION_OF", 30)
    _set_rel(conn, sis2, R, "OPINION_OF", 30)
    check("F.8 exempt again once reconciled", ka.consort_exempt(conn, r2))
    r3 = dict(r2, caught_day=war_day)
    check("F.9 NOT exempt when caught spying", not ka.consort_exempt(conn, r3))
    real_tr = ka._traits
    ka._traits = lambda c, cid: {"Cruel"} if cid == R else real_tr(c, cid)
    check("F.10 NOT exempt when the host is Cruel", not ka.consort_exempt(conn, r2))
    ka._traits = real_tr
    check("F.11 a mere kinswoman (not the ruler's own wife) never gets the exemption",
          not ka.consort_exempt(conn, rr[sis]))
    # peace: released edges, the daily step puts them back to their letters
    dg.release_war_edges(conn, "ka_war_1")
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    ka.daily_step(conn, dcur + 1)
    rr = recs()
    check("F.12 at peace the hostages are freed and write again",
          not rr[sis]["held_war"] and rr[sis]["mode"] == "letters_home"
          and not dg.edge_of(conn, sis) and not dg.edge_of(conn, ward), str(rr[sis])[:200])
    # the daily step finds a war that began without the hook (an ally joining):
    # first a week of peace (the weighing forgets the old war), then war again
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    for d in range(dcur + 1, dcur + 8):
        ka.daily_step(conn, d)
    om._at_war = lambda *a, **k: True
    real_wb = dp.war_between
    dp.war_between = lambda *a, **k: "ka_w2"
    dcur = int(state()["kin_abroad"]["meta"]["cursor"])
    for d in range(dcur + 1, dcur + 8):
        ka.daily_step(conn, d)
    om._at_war = real_at_war
    dp.war_between = real_wb
    check("F.13 a war found by the weekly weighing holds them as well",
          bool(dg.edge_of(conn, sis)) and bool(dg.edge_of(conn, ward)))
    wid_ = dg.rec_of(conn, sis, adopt=False).get("war_id") if dg.edge_of(conn, sis) else None
    freed_ = dg.release_war_edges(conn, "ka_w2")
    check("F.13b ...tied to that war's id, so its peace frees them (finding 5)",
          sis in freed_ and not dg.edge_of(conn, sis), f"{wid_} {freed_}")
    for c in (sis, ward, rs):
        dg.release_edge(conn, c)
    dg.release_war_edges(conn, "war")

    # ---------------------------------------------------------- G. readers
    print("\nG. the soundings are read")
    from db import matches, alliances
    w = matches._world(conn, d0)
    p0 = matches.acceptance(conn, w, pid, R, pid, R, False, False, "envoy", d0)[1].get("sounded")
    dp.edit(conn, lambda s: s.setdefault("sounded_matches", {}).__setitem__(
        f"{pid}|{R}|{pid}|{R}", {"bonus": 10, "expires_day": d0 + 90}))
    p1 = matches.acceptance(conn, w, pid, R, pid, R, False, False, "envoy", d0)[1].get("sounded")
    check("G.1 matches.acceptance adds the match sounding's bonus", p0 == 0.0 and abs(p1 - 0.10) < 1e-9,
          f"{p0} {p1}")
    a0 = alliances.alliance_p(conn, pid, R, top, Rtop, d0, via="envoy")
    dp.edit(conn, lambda s: s.setdefault("sounded_alliances", {}).__setitem__(
        f"{top}|{Rtop}", {"bonus": 4, "expires_day": d0 + 90}))
    a1 = alliances.alliance_p(conn, pid, R, top, Rtop, d0, via="envoy")
    check("G.2 alliances.alliance_p adds the alliance sounding's bonus", abs((a1 - a0) - 0.04) < 1e-9,
          f"{a0} {a1}")
    dp.edit(conn, lambda s: (s.__setitem__("sounded_matches", {}), s.__setitem__("sounded_alliances", {})))

    # ------------------------------------------------- H. wiring, catch-up
    print("\nH. wiring and catch-up")
    here = os.path.dirname(os.path.abspath(__file__))
    tick = open(os.path.join(here, "..", "tick_engine.py"), encoding="utf-8").read()
    wsrc = open(os.path.join(here, "war_engine.py"), encoding="utf-8").read()
    check("H.1 the tick runs kin_abroad.daily_step and the monthly NPC offers",
          "kin_abroad.daily_step(_conn, day_ord)" in tick and "kin_abroad.offers_monthly(_conn, day_ord)" in tick)
    check("H.2 _declare_war calls the hostage hook", "kin_abroad.on_war_declared(" in wsrc)
    called = []
    import db.offers as offers_mod
    real_off = offers_mod.npc_offer_posts_step
    offers_mod.npc_offer_posts_step = lambda c, d: (called.append(d), 0)[1]
    import datetime as _dt
    dp.edit(conn, lambda s: s["kin_abroad"]["meta"].__setitem__("offers_month", 0))   # a world's first month
    y0 = _dt.date.fromordinal(int(state()["kin_abroad"]["meta"]["cursor"])).year + 2
    m1, m2, m3 = (_dt.date(y0, m, 1).toordinal() for m in (3, 4, 5))
    for d in (m1, m1 + 5, m2, m2 + 9, m3):
        ka.offers_monthly(conn, d)
    offers_mod.npc_offer_posts_step = real_off
    # the first month runs too (bugs-1121b A: the day passes are off the click), then once a month
    check("H.3 the NPC offers run from the first month, once a month (monotonic cursor)",
          called == [m1, m2, m3], str(called))

    # N daily steps == one jump (letters only: the monthly NPC asks off)
    real_np, real_ns = ka.NPC_TASK_P, ka.NPC_SPY_P
    ka.NPC_TASK_P = ka.NPC_SPY_P = 0.0
    _set_rel(conn, sis, rb, "OPINION_OF", 0)
    _set_rel(conn, sis, P, "OPINION_OF", 40)
    base = int(state()["kin_abroad"]["meta"]["cursor"])
    dp.edit(conn, lambda s: s.__setitem__("carriers", {}))

    def fixed(cid):
        def fn(s):
            for c, rec in s["kin_abroad"]["recs"].items():
                rec.update({"mode": "letters_home", "task": "", "task_due_day": 0,
                            "task_pending": None, "awaiting_continue": False,
                            "next_letter_day": base + 5 + (hash_(c) % 20), "held_war": "",
                            "caught_day": 0, "freed": False, "war_weighed": 0})
        return fn

    def hash_(c):
        import zlib
        return zlib.crc32(c.encode())
    dp.edit(conn, fixed(None))
    snap = json.dumps(state())
    last = base + 120
    for d in range(base + 1, last + 1):
        ka.daily_step(conn, d)
    a = state()

    def shape(s):
        rr_ = s["kin_abroad"]["recs"]
        cars = sorted((i["kind"], i["source_cid"], i["sent_day"], i["arrive_day"])
                      for i in s.get("carriers", {}).values())
        return ({c: (r["mode"], r["next_letter_day"], r["held_war"]) for c, r in sorted(rr_.items())},
                cars, s["kin_abroad"]["meta"]["cursor"])
    sa = shape(a)
    dp.save_state(conn, json.loads(snap))
    ka.daily_step(conn, last)
    sb = shape(state())
    check("H.4 N daily steps equal one jump (records, letters on the road, cursor)",
          sa == sb and len(sa[1]) >= 3, f"{sa[1][:4]} | {sb[1][:4]}")
    ka.NPC_TASK_P, ka.NPC_SPY_P = real_np, real_ns


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
