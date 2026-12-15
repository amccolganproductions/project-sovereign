"""
word_spread_probe.py - THE WORD: deed knowledge spreads by rules (deed reactions P4).

  A. a PUBLIC deed spreads inside its place over days, never past the daily cap,
     and to no soul of any other place.
  B. nothing crosses to another place without a carrier; a carrier (a courier /
     travelling noble: word_spread.carry) passes public deeds only - at most
     CARRIER_DEEDS deeds to CARRIER_HEARERS souls, all at the destination.
  C. a PRIVATE deed reaches only the doer's INTIMATES (and theirs, in turn).
  D. a SECRET deed (a secret kind, or a public kind carrying the fact 'secret')
     reaches only intimates with TRUST_OF >= 50 (never outsiders or untrusted
     intimates).
  E. caps hold: MAX_PER_DEED_PLACE per deed per place per day, MAX_PER_PASS.
  F. the wronged hear last: a shameful public deed's victim hears later on
     average than the souls around.
  G. the player is never taught directly; the lord's household gets at most ONE
     word.send_word a day, from the facts, never a line.
  H. deterministic: the plan of a day is the same twice, and rolls are keyed.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe word_spread_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

from db import deeds  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import word  # noqa: E402
from db import word_spread as ws  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731


def knowers_of(did):
    return {c for c, _v, _p in deeds.knowers(conn, did)}


def learn_day(did, cid):
    r = rows("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
             "RETURN r.minute", {"c": cid, "d": did})
    return int(r[0][0]) // 1440 if r else None


def run():
    day0 = mp._today_ord(conn) + 1
    snap = ws._Snapshot(conn, day0)
    big = sorted(snap.places, key=lambda p: (-len(snap.places[p]), p))
    if len(big) < 2 or len(snap.places[big[0]]) < 10 \
            or len(snap.places[big[1]]) < 2:
        print("SKIP: no place with 10 talking souls and a second place; "
              f"sizes {[(p, len(snap.places[p])) for p in big[:6]]}, "
              f"souls placed {len(snap.place_of_soul)}, "
              f"parents {len(snap.parent)}, places {len(snap.is_place)}")
        return
    P, Q = big[0], big[1]
    souls = list(snap.places[P])
    q_souls = list(snap.places[Q])
    pid = snap.pid
    t0 = day0 * 1440 - 600

    # The player's seat, for the lord's-household test: a stub on the word door.
    sent = []
    real_send = word.send_word

    def stub_send(conn_, **kw):
        sent.append((current_day[0], kw))
        return "ev_stub"
    word.send_word = stub_send
    # The real send_word writes an EventNode, which is how the pass knows a deed
    # has already been reported ("one word per deed"). The stub writes none, so
    # it must answer that question from what it was sent.
    real_reported = ws._already_reported
    ws._already_reported = lambda c_, did_: (
        any(kw.get("deed_id") == did_ for _d, kw in sent) or real_reported(c_, did_))
    current_day = [0]

    def rec(kind, actor, **kw):
        return deeds.record(conn, kind, actor, minute=t0, **kw)

    try:
        seat = word.seat_of(conn, pid) if pid else None
        seat_souls = list(snap.places.get(seat) or [])
        # W2a rule 1: a teller tells only a soul it KNOWS (HAS_MET or
        # KNOWS_NAME). Ensure neighbours within the same settled place in the
        # probe have met each other (never across P and Q).
        have_met = {(a, b) for a, b in rows(
            "MATCH (a:Character)-[:HAS_MET]->(b:Character) RETURN a.id, b.id")}
        met_todo = []
        for grp in (souls, q_souls, seat_souls):
            for i, a in enumerate(grp):
                for b in grp[i + 1:]:
                    if a != b and (a, b) not in have_met:
                        met_todo.append({"a": a, "b": b})
                        have_met.add((a, b))
        for i in range(0, len(met_todo), 1000):
            conn.execute(
                "UNWIND $rows AS r "
                "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                "CREATE (a)-[:HAS_MET]->(b)",
                {"rows": met_todo[i:i + 1000]})

        # ---- the staging: every deed minted before the first pass ----------
        a_actor = souls[0]
        A = rec("wedding", a_actor, deed_id="wsp_A")                 # public
        pre_ties = ws._Ties(conn)
        c_actor = souls[1]
        c_pool = sorted(
            (s for s in souls
             if s not in (souls[0], c_actor, souls[4], souls[5])),
            key=lambda s: (len(pre_ties.intimates(s)), s))
        c_wit = c_pool[0]
        c_friends = c_pool[1:5]
        have_friend = {(a, b) for a, b in rows(
            "MATCH (a:Character)-[:IS_FRIEND]->(b:Character) RETURN a.id, b.id")}
        for a_f, tgt_list in ((c_actor, [souls[2], souls[3], c_wit, *c_friends]),
                              (c_wit, c_friends)):
            for b_f in dict.fromkeys(tgt_list):
                if a_f != b_f and (a_f, b_f) not in have_friend:
                    conn.execute(
                        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                        "CREATE (a)-[:IS_FRIEND]->(b)",
                        {"a": a_f, "b": b_f})
                    have_friend.add((a_f, b_f))
        ties = ws._Ties(conn)       # after the friendships are made
        C = rec("theft", c_actor, crime_key="theft", deed_id="wsp_C")  # private
        # DOER_HUSH (0.2) gives a lone thief ~3%/day/friend (over 50% chance no
        # friend hears in 9 days, or a pre-existing kin hears instead). Stage a
        # witnessing friend who dislikes the thief so the private deed reliably
        # spreads among intimates on any world while staying inside closure.
        deeds.learn(conn, c_wit, C, "saw", t0, feel=False, queue=False)
        # Ensure souls[4] and souls[5] have no trusted intimates (TRUST_OF >= 50)
        # so D1 and D2 test the un-trusted secret boundary during the 9-day run.
        for s_sec in (souls[4], souls[5]):
            conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(:Character) "
                         "SET r.score = 20", {"a": s_sec})
        D1 = rec("tenderness", souls[4], deed_id="wsp_D1")           # secret kind
        D2 = rec("wedding", souls[5], facts=("secret",), deed_id="wsp_D2")
        k_actor = q_souls[0]
        E = rec("wedding", k_actor, deed_id="wsp_E")                  # public
        E_priv = rec("theft", k_actor, crime_key="theft", deed_id="wsp_Ep")
        # wronged: 24 shameful public deeds, a victim in each
        victims, others_ref = [], []
        G_ids = []
        for n in range(24):
            actor = souls[(n * 3) % len(souls)]
            victim = souls[(n * 3 + 1) % len(souls)]
            # A wedding has two parties: with none the lord's servant has no
            # sentence for it (word_spread._lord_fact is '') and 24 of them
            # would crowd his one-word-a-day ranking with deeds he cannot be told.
            did = rec("wedding", actor, victim_id=victim, facts=("kin",),
                      partner_ids=(souls[(n * 3 + 2) % len(souls)],),
                      deed_id=f"wsp_G{n}")
            G_ids.append((did, actor, victim))
        # the lord's household
        H = []
        if seat and len(seat_souls) >= 3:
            for n in range(3):
                H.append(rec("wedding", seat_souls[n], partner_ids=(seat_souls[(n + 1) % len(seat_souls)],),
                             deed_id=f"wsp_H{n}"))
        check("0 staged: the deeds are recorded",
              all([A, C, D1, D2, E, E_priv]) and all(g[0] for g in G_ids),
              str([A, C, D1, D2, E, E_priv]))
        check("0b the fresh deeds are read as news (public / private / secret)",
              ws._publicity(deeds.get(conn, A)) == "public"
              and ws._publicity(deeds.get(conn, C)) == "private"
              and ws._publicity(deeds.get(conn, D1)) == "secret"
              and ws._publicity(deeds.get(conn, D2)) == "secret")

        # ---- the days ------------------------------------------------------
        ws._last_day.update(conn=None, day=0)
        counts_A, capped, pass_learned, c_plan = [], True, [], []
        n_days = 9
        cw_tr = rows("MATCH (c:Character {id: $c}) "
                     "RETURN c.visible_traits, c.hidden_traits",
                     {"c": c_wit})
        cw_vis = list((cw_tr[0][0] if cw_tr else None) or [])
        cw_hid = list((cw_tr[0][1] if cw_tr else None) or [])
        cw_fear = [int(r[0]) for r in rows(
            "MATCH (:Character {id: $a})-[r:FEAR_OF]->(:Character {id: $b}) "
            "RETURN r.score", {"a": c_wit, "b": c_actor}) if r[0] is not None]
        cw_op = [int(r[0]) for r in rows(
            "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) "
            "RETURN r.score", {"a": c_wit, "b": c_actor}) if r[0] is not None]
        conn.execute(
            "MATCH (c:Character {id: $c}) "
            "SET c.visible_traits = ['Gregarious'], c.hidden_traits = []",
            {"c": c_wit})
        conn.execute(
            "MATCH (:Character {id: $a})-[r:FEAR_OF]->(:Character {id: $b}) "
            "DELETE r", {"a": c_wit, "b": c_actor})
        conn.execute(
            "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) "
            "DELETE r", {"a": c_wit, "b": c_actor})
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:OPINION_OF {score: -90}]->(b)",
            {"a": c_wit, "b": c_actor})
        try:
            for i in range(n_days):
                current_day[0] = day0 + i
                before = len(knowers_of(A))
                for place_, did_, teller_, hearer_ in ws.plan(conn, day0 + i):
                    if did_ == C:
                        c_plan.append((teller_, hearer_))
                st = ws.daily_pass(conn, day0 + i)
                after = len(knowers_of(A))
                counts_A.append(after)
                pass_learned.append(st["learned"])
                if after - before > ws.MAX_PER_DEED_PLACE:
                    capped = False
        finally:
            if cw_vis:
                conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v",
                             {"c": c_wit, "v": cw_vis})
            else:
                conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = []",
                             {"c": c_wit})
            if cw_hid:
                conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $h",
                             {"c": c_wit, "h": cw_hid})
            else:
                conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = []",
                             {"c": c_wit})
            conn.execute(
                "MATCH (:Character {id: $a})-[r:FEAR_OF]->(:Character {id: $b}) "
                "DELETE r", {"a": c_wit, "b": c_actor})
            conn.execute(
                "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) "
                "DELETE r", {"a": c_wit, "b": c_actor})
            if cw_fear:
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:FEAR_OF {score: $s}]->(b)",
                    {"a": c_wit, "b": c_actor, "s": cw_fear[0]})
            if cw_op:
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                    {"a": c_wit, "b": c_actor, "s": cw_op[0]})
        print("  A knowers by day:", counts_A, " learned/day:", pass_learned)

        # A
        in_P = set(souls)
        kA = knowers_of(A)
        check("A1 a public deed spreads within its place over days",
              counts_A[-1] >= 0.5 * len(souls) and max(counts_A[:3]) > 1,
              f"{counts_A} of {len(souls)}")
        check("A2 never more than the daily cap of new hearers a day",
              capped, str(counts_A))
        check("A3 it spreads over several days, not all at once",
              counts_A[0] < counts_A[-1] and counts_A[0] <= 1 + ws.MAX_PER_DEED_PLACE,
              str(counts_A))
        check("A4 only souls of its own place know it",
              kA <= in_P | {pid}, str(kA - in_P))
        # B
        kE = knowers_of(E)
        check("B1 nothing crosses to another place without a carrier "
              "(E stays in its own place)",
              not (kE & in_P), str(kE & in_P))
        check("B2 ...but spreads inside its own", len(kE & set(q_souls)) >= 2,
              str(len(kE)))
        before_p = knowers_of(E) & in_P
        n = ws.carry(conn, k_actor, P, minute=(day0 + n_days) * 1440)
        got = (knowers_of(E) & in_P) - before_p
        check("B3 a carrier carries a public deed to souls at the destination",
              1 <= len(got) <= ws.CARRIER_HEARERS and n >= 1, f"{len(got)} n={n}")
        check("B4 ...never the private deed he also knows",
              not (knowers_of(E_priv) & in_P), str(knowers_of(E_priv) & in_P))
        check("B5 ...and never more than CARRIER_HEARERS souls",
              len(got) <= ws.CARRIER_HEARERS)
        # C
        in_county = (snap.county_souls.get(snap.county_of.get(P, ""), set())
                     | in_P)
        closure, front = {c_actor}, [c_actor]
        while front:
            nxt = []
            for x in front:
                for y in ties.intimates(x) & in_county:
                    if y not in closure:
                        closure.add(y)
                        nxt.append(y)
            front = nxt
        kC = knowers_of(C)
        outsiders = [(c, v) for c, v, _p in deeds.knowers(conn, C)
                     if c not in closure]
        print("  C outsiders (not from this pass):", outsiders,
              [snap.place_of_soul.get(c) == P for c, _v in outsiders])
        check("C0 every planned telling of it is to an intimate of the teller",
              bool(c_plan) and all(h in ties.intimates(t) for t, h in c_plan),
              str(c_plan))
        check("C1 a private deed is told, but only among intimates",
              not [c for c, _v in outsiders if c in {h for _t, h in c_plan}],
              str(outsiders))
        check("C2 ...and it is told (a friend heard it)",
              bool(kC & set(c_friends)), str(kC))
        # D (updated for W2a: a secret deed with no trusted intimate is never told)
        check("D1 a secret kind with no trusted intimate is never told",
              knowers_of(D1) <= {souls[4]}, str(knowers_of(D1)))
        check("D2 a public kind kept secret (fact 'secret') with no trusted intimate is never told",
              knowers_of(D2) <= {souls[5]}, str(knowers_of(D2)))
        # F: the wronged hear last
        vday, oday = [], []
        for did, actor, victim in G_ids:
            ks = knowers_of(did)
            vday.append(learn_day(did, victim) - day0 if victim in ks
                        and victim != actor else 99)
            for s in souls:
                if s in (actor, victim):
                    continue
                oday.append(learn_day(did, s) - day0 if s in ks else 99)
        mv, mo = sum(vday) / len(vday), sum(oday) / len(oday)
        print(f"  mean day heard: victims {mv:.1f}  others {mo:.1f}")
        check("F1 the wronged hear last (victims hear later on average)",
              mv > mo, f"{mv:.1f} vs {mo:.1f}")
        # G: the player
        mine = [A, C, E, E_priv] + [g[0] for g in G_ids] + H
        check("G1 the player is never taught directly",
              all(not deeds.via_of(conn, pid, d) for d in mine if d))
        per_day = {}
        for d, kw in sent:
            per_day[d] = per_day.get(d, 0) + 1
        check("G2 at most one word to the lord a day",
              all(v <= 1 for v in per_day.values()), str(per_day))
        if H:
            # Which staged deed the one-a-day word is spent on is a ranking
            # (severity, salience) over everything the household learned that
            # day - not H in particular - so the rule is read over every word
            # sent about a staged deed.
            staged = set([A, C, E, E_priv] + [g[0] for g in G_ids] + H)
            ours = [kw for _d, kw in sent if kw.get("deed_id") in staged]
            check("G3 his household's news goes by send_word, as facts",
                  bool(ours) and all(
                      kw.get("scope") == word.HOUSEHOLD
                      and kw.get("kind") == "deed_report"
                      and kw.get("facts") and pid not in kw.get("subjects", [])
                      for kw in ours), str(sent[:2]))
        else:
            print("  (G3 skipped: the player's seat has too few souls)")

        # ---- E: the caps ----------------------------------------------------
        Fa = rec("wedding", souls[6], deed_id="wsp_F")
        fday = day0 + n_days + 2
        saved = (dict(ws.BASE_ODDS), ws.ODDS_CAP, ws.PARTNERS_PER_DAY,
                 ws.MAX_PER_PASS)
        try:
            ws.BASE_ODDS.update(public=50.0, private=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            plan = ws.plan(conn, fday)
            mine_f = [p for p in plan if p[1] == Fa]
            per_dp = {}
            for place, did, _t, _h in plan:
                per_dp[(place, did)] = per_dp.get((place, did), 0) + 1
            check("E1 at most MAX_PER_DEED_PLACE hearers per deed per place",
                  mine_f and all(v <= ws.MAX_PER_DEED_PLACE
                                 for v in per_dp.values()), str(max(per_dp.values())))
            ws.MAX_PER_PASS = 3
            plan3 = ws.plan(conn, fday)
            check("E2 at most MAX_PER_PASS learnings in a pass",
                  0 < len(plan3) <= 3, str(len(plan3)))
        finally:
            ws.BASE_ODDS.update(saved[0])
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY, ws.MAX_PER_PASS = saved[1:]

        # ---- H: deterministic ----------------------------------------------
        Ha = rec("wedding", souls[7], deed_id="wsp_Hd")
        p1, p2 = ws.plan(conn, fday), ws.plan(conn, fday)
        check("H1 the day's plan is the same twice", p1 == p2 and bool(p1),
              f"{len(p1)} vs {len(p2)}")
        check("H2 the plan teaches nobody (a dry run)",
              not (knowers_of(Ha) - {souls[7]}))
        check("H3 the keyed hash is pure",
              ws._h01("x|1") == ws._h01("x|1") and 0 <= ws._h01("y") < 1)
        check("H4 a same-day replay is a no-op",
              ws.daily_pass(conn, day0 + n_days - 1)["learned"] == 0)

        # ---- I: the lord's fact is the record line, not "a wrong" ----------
        if H:
            inv_h = deeds.involved_bulk(conn, [H[0]]).get(H[0], [])
            fact = ws._lord_fact(conn, H[0], inv_h)
            check("I1 a wedding reaches the lord as a wedding, never 'a wrong'",
                  bool(fact) and "did a wrong" not in fact, repr(fact))
            allfacts = [f for _d, kw in sent for f in kw.get("facts", [])]
            check("I3 no fact sent in the run says 'did a wrong'",
                  not any("did a wrong" in f for f in allfacts), str(allfacts[:2]))
            # parties: any role keeps a deed from the lord; none lets it go
            dd, kn, _tl = ws._fresh(conn, fday * 1440, fday * 1440 + 1439)
            sh = {H[0]: False}
            # the run may already have reported H[0] (one word per deed): forget
            # that word so I4/I5 test the party rule, not the reported rule
            sent[:] = [x for x in sent if x[1].get("deed_id") != H[0]]
            n0 = len(sent)
            ws._tell_the_lord(conn, snap, {seat: [(H[0], souls[0], seat_souls[1])]},
                              dd, kn, {H[0]: {pid}}, {H[0]: inv_h}, sh, fday * 1440)
            check("I4 a deed the lord is party to (any role) is not told him",
                  len(sent) == n0)
            ws._tell_the_lord(conn, snap, {seat: [(H[0], souls[0], seat_souls[1])]},
                              dd, kn, {H[0]: set()}, {H[0]: inv_h}, sh, fday * 1440)
            check("I5 ...and one he is no party to is", len(sent) == n0 + 1)

        # ---- J: tellers --------------------------------------------------
        Jd = rec("wedding", souls[8], deed_id="wsp_J")
        deeds.learn(conn, souls[9], Jd, "saw_unknown", t0, feel=False, queue=False)
        deeds.learn(conn, souls[10], Jd, "told", (fday + 1) * 1440, feel=False,
                    queue=False)
        _dd, _kn, tl = ws._fresh(conn, (fday + 1) * 1440, (fday + 1) * 1440 + 1439)
        check("J1 a soul who saw but could not tell who is no teller (still a knower)",
              souls[9] not in tl.get(Jd, set()) and souls[9] in _kn.get(Jd, set()))
        check("J2 a soul told TODAY is no teller today",
              souls[10] not in tl.get(Jd, set()) and souls[8] in tl.get(Jd, set()))
        conn.execute("MATCH (d:Deed {id: $d}) SET d.minute = $m",
                     {"d": Jd, "m": (fday + 1) * 1440 + 700})
        _dd, _kn, _tl = ws._fresh(conn, (fday + 1) * 1440, (fday + 1) * 1440 + 1439)
        check("J3 a deed minted earlier the SAME day is in the day's window",
              Jd in _dd)

        # ---- K: the Span, the catch-up --------------------------------------
        from db import needs
        sent_before = len(sent)
        kday = fday + 20
        ws._last_day.update(conn=None, day=0)
        Ks = rec("wedding", souls[12], deed_id="wsp_K")
        conn.execute("MATCH (d:Deed {id: $d}) SET d.minute = $m",
                     {"d": Ks, "m": kday * 1440 - 300})
        needs.SPAN_SUSPEND = True
        try:
            st = ws.daily_pass(conn, kday)
        finally:
            needs.SPAN_SUSPEND = False
        check("K1 the Span spreads the news too", st["learned"] > 0, str(st))
        check("K2 ...but sends the lord no word", len(sent) == sent_before)
        st2 = ws.daily_pass(conn, kday + 3, from_day=kday)
        done = sorted({learn_day(Ks, c) for c in knowers_of(Ks)
                       if learn_day(Ks, c) is not None})
        check("K3 a jumped clock replays the missed days",
              any(d in done for d in (kday + 1, kday + 2, kday + 3))
              and st2["learned"] > 0, f"{done} {st2}")

        # ---- L: carriers -----------------------------------------------------
        riders = [c for c in q_souls if c != k_actor]
        if riders:
            rider = riders[0]
            got = ws.pick_up(conn, rider, P, minute=(fday + 40) * 1440)
            check("L1 a rider turning round picks up the place's news",
                  0 < got <= ws.CARRIER_DEEDS, str(got))
            n_road = ws.carry(conn, k_actor, P, minute=(fday + 41) * 1440,
                              travelling=set(souls))
            check("L2 a carrier teaches nobody who is on the road", n_road == 0,
                  str(n_road))
        # ---- M: town kin (private deeds reach kin in the county) -----------
        cp, cq = snap.county_of.get(P), snap.county_of.get(Q)
        if cp and cp == cq:
            tk_actor, tk_kin = souls[13], q_souls[1]
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_FRIEND]->(b), (a)-[:HAS_MET]->(b)",
                         {"a": tk_actor, "b": tk_kin})
            Tk = rec("theft", tk_actor, crime_key="theft", deed_id="wsp_Tk")
            saved_b = dict(ws.BASE_ODDS)
            try:
                ws.BASE_ODDS.update(private=50.0)
                ws.ODDS_CAP = 1.0
                pl = ws.plan(conn, fday + 50)
            finally:
                ws.BASE_ODDS.update(saved_b)
                ws.ODDS_CAP = 0.9
            check("M1 a private deed is told to a friend in town (same county)",
                  any(d == Tk and h == tk_kin for _p, d, _t, h in pl), str(pl[:3]))
        else:
            print("  (M skipped: the two largest places are in different counties)")

        # ---- N: W2a core rules (a through h) -------------------------------
        # (a) a stranger (no HAS_MET / KNOWS_NAME) is never told
        t_a, stranger_a = souls[0], souls[-1]
        # Kuzu refuses an undirected DELETE: one per direction.
        for _rel in ("HAS_MET", "KNOWS_NAME"):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{_rel}]->(b:Character {{id: $b}}) DELETE r",
                         {"a": t_a, "b": stranger_a})
        conn.execute("MATCH (a:Character {id: $a})<-[r:HAS_MET]-(b:Character {id: $b}) DELETE r",
                     {"a": t_a, "b": stranger_a})
        conn.execute("MATCH (a:Character {id: $a})<-[r:KNOWS_NAME]-(b:Character {id: $b}) DELETE r",
                     {"a": t_a, "b": stranger_a})
        aday = fday + 60
        W_a = deeds.record(conn, "wedding", t_a, minute=aday * 1440 - 60,
                           deed_id="wsp_W2a_a")
        saved_w2 = (dict(ws.BASE_ODDS), ws.ODDS_CAP, ws.PARTNERS_PER_DAY,
                    ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS)
        try:
            ws.BASE_ODDS.update(public=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS = 999, 999
            pl_a = [h for _p, d, t, h in ws.plan(conn, aday)
                    if d == W_a and t == t_a]
        finally:
            ws.BASE_ODDS.update(saved_w2[0])
            (ws.ODDS_CAP, ws.PARTNERS_PER_DAY,
             ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS) = saved_w2[1:]
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:HAS_MET]->(b)", {"a": t_a, "b": stranger_a})
        check("N(a) a stranger (no HAS_MET / KNOWS_NAME) is never told",
              bool(pl_a) and stranger_a not in pl_a, str(pl_a[:5]))

        # (b) a news deed is told without regard to fear/opinion; a crime-side
        # deed is held back by a teller who fears the doer
        doer_b, teller_b = souls[0], souls[1]
        bday = fday + 70
        W_bn = deeds.record(conn, "wedding", doer_b, minute=bday * 1440 - 60,
                            deed_id="wsp_W2a_bn", teach_doers=False)
        deeds.learn(conn, teller_b, W_bn, "saw", bday * 1440 - 60,
                    feel=False, queue=False)
        W_bc = deeds.record(conn, "wedding", doer_b, victim_id=souls[2],
                            facts=("kin",), minute=bday * 1440 - 60,
                            deed_id="wsp_W2a_bc", teach_doers=False)
        deeds.learn(conn, teller_b, W_bc, "saw", bday * 1440 - 60,
                    feel=False, queue=False)
        conn.execute("MATCH (a:Character {id: $a})-[r:FEAR_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": teller_b, "b": doer_b})
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": teller_b, "b": doer_b})
        news_unafraid = sum(
            1 for d in range(bday, bday + 25)
            for _p, did, t, _h in ws.plan(conn, d)
            if did == W_bn and t == teller_b)
        crime_unafraid = sum(
            1 for d in range(bday, bday + 25)
            for _p, did, t, _h in ws.plan(conn, d)
            if did == W_bc and t == teller_b)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:FEAR_OF {score: 100}]->(b), "
                     "(a)-[:OPINION_OF {score: 90}]->(b)",
                     {"a": teller_b, "b": doer_b})
        news_fearing = sum(
            1 for d in range(bday, bday + 25)
            for _p, did, t, _h in ws.plan(conn, d)
            if did == W_bn and t == teller_b)
        crime_fearing = sum(
            1 for d in range(bday, bday + 25)
            for _p, did, t, _h in ws.plan(conn, d)
            if did == W_bc and t == teller_b)
        conn.execute("MATCH (a:Character {id: $a})-[r:FEAR_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": teller_b, "b": doer_b})
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": teller_b, "b": doer_b})
        check("N(b1) a news deed is told without regard to fear/opinion",
              news_fearing == news_unafraid and news_unafraid > 0,
              f"fearing={news_fearing} unafraid={news_unafraid}")
        check("N(b2) a crime-side deed is held back by a teller who fears the doer",
              crime_fearing < crime_unafraid,
              f"fearing={crime_fearing} unafraid={crime_unafraid}")

        # (c) a hop-3 teller almost never passes it on (run many days, compare counts)
        cday = fday + 100
        teller_c = souls[1]
        W_c0 = deeds.record(conn, "wedding", souls[0], minute=cday * 1440 - 60,
                            deed_id="wsp_W2a_c0", teach_doers=False)
        deeds.learn(conn, teller_c, W_c0, "saw", cday * 1440 - 60,
                    feel=False, queue=False, hops=0)
        W_c3 = deeds.record(conn, "wedding", souls[0], minute=cday * 1440 - 60,
                            deed_id="wsp_W2a_c3", teach_doers=False)
        deeds.learn(conn, teller_c, W_c3, "told", cday * 1440 - 60,
                    feel=False, queue=False, source=souls[0], hops=3)
        cnt_hop0 = sum(
            1 for d in range(cday, cday + 30)
            for _p, did, t, _h in ws.plan(conn, d)
            if did == W_c0 and t == teller_c)
        cnt_hop3 = sum(
            1 for d in range(cday, cday + 30)
            for _p, did, t, _h in ws.plan(conn, d)
            if did == W_c3 and t == teller_c)
        print(f"  hop counts over 30 days: hop0={cnt_hop0} hop3={cnt_hop3}")
        check("N(c) a hop-3 teller almost never passes it on",
              cnt_hop0 >= 10 and cnt_hop3 < cnt_hop0 * 0.35,
              f"hop0={cnt_hop0} hop3={cnt_hop3}")

        # (d) a hearer gains KNOWS_NAME of the deed's actor via 'told' and NO KNOWS_FACT
        dday = fday + 135
        actor_d, teller_d, hearer_d = q_souls[0], souls[0], souls[1]
        conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
                     {"a": hearer_d, "b": actor_d})
        conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) DELETE r",
                     {"a": hearer_d, "b": actor_d})
        W_d = deeds.record(conn, "wedding", actor_d, minute=dday * 1440 - 60,
                           deed_id="wsp_W2a_d", teach_doers=False)
        deeds.learn(conn, teller_d, W_d, "saw", dday * 1440 - 60,
                    feel=False, queue=False)
        ws._last_day.update(conn=None, day=0)
        try:
            ws.BASE_ODDS.update(public=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS = 999, 999
            ws.daily_pass(conn, dday)
        finally:
            ws.BASE_ODDS.update(saved_w2[0])
            (ws.ODDS_CAP, ws.PARTNERS_PER_DAY,
             ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS) = saved_w2[1:]
        kn_rows = rows("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                       "RETURN r.via", {"a": hearer_d, "b": actor_d})
        kf_rows = rows("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
                       "RETURN r.key", {"a": hearer_d, "b": actor_d})
        check("N(d) a hearer gains KNOWS_NAME of the deed's actor via 'told' and NO KNOWS_FACT",
              deeds.via_of(conn, hearer_d, W_d) == "told"
              and kn_rows == [["told"]] and not kf_rows,
              f"via={deeds.via_of(conn, hearer_d, W_d)} kn={kn_rows} kf={kf_rows}")

        # (e) a 'heard' holder told by a NEW teller becomes 'believed', by the SAME teller stays 'heard'
        eday = fday + 140
        actor_e, teller_e1, teller_e2, hearer_e = souls[0], souls[1], souls[2], souls[3]
        W_e = deeds.record(conn, "wedding", actor_e, minute=eday * 1440 - 600,
                           deed_id="wsp_W2a_e", teach_doers=False)
        deeds.learn(conn, teller_e1, W_e, "saw", eday * 1440 - 600,
                    feel=False, queue=False)
        deeds.learn(conn, hearer_e, W_e, "told", eday * 1440 - 300,
                    feel=False, queue=False, source=teller_e1, belief="heard")
        ws._last_day.update(conn=None, day=0)
        try:
            ws.BASE_ODDS.update(public=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS = 999, 999
            ws.daily_pass(conn, eday)
            bel_same = rows("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                            "RETURN r.belief", {"c": hearer_e, "d": W_e})[0][0]
            deeds.learn(conn, teller_e2, W_e, "saw", eday * 1440 - 300,
                        feel=False, queue=False)
            ws.daily_pass(conn, eday + 1)
            bel_new, srcs_new = rows(
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                "RETURN r.belief, r.sources", {"c": hearer_e, "d": W_e})[0]
        finally:
            ws.BASE_ODDS.update(saved_w2[0])
            (ws.ODDS_CAP, ws.PARTNERS_PER_DAY,
             ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS) = saved_w2[1:]
        check("N(e) a 'heard' holder told by a NEW teller becomes 'believed', by the SAME teller stays 'heard'",
              # any NEW teller corroborates (with the odds forced to 1 the
              # first teller's hearers can reach her before teller_e2 does)
              bel_same == "heard" and bel_new == "believed"
              and any(s and s != teller_e1
                      for s in (srcs_new or "").split(",")),
              f"same={bel_same} new={bel_new} srcs={srcs_new}")

        # (f) a hushed teller tells nothing
        fday2 = fday + 145
        teller_f = souls[1]
        W_f = deeds.record(conn, "theft", souls[0], crime_key="theft",
                           minute=fday2 * 1440 - 60, deed_id="wsp_W2a_f",
                           teach_doers=False)
        deeds.learn(conn, teller_f, W_f, "saw", fday2 * 1440 - 60,
                    feel=False, queue=False)
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.hushed_by = $h, r.hush_day = $day, r.hush_how = 'asked'",
                     {"c": teller_f, "d": W_f, "h": souls[0], "day": fday2})
        ws._last_day.update(conn=None, day=0)
        try:
            ws.BASE_ODDS.update(private=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            pl_f = [h for _p, d, t, h in ws.plan(conn, fday2) if d == W_f]
            ws.daily_pass(conn, fday2)
        finally:
            ws.BASE_ODDS.update(saved_w2[0])
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = saved_w2[1], saved_w2[2]
        check("N(f) a hushed teller tells nothing",
              not pl_f and knowers_of(W_f) == {teller_f},
              f"plan={pl_f} knowers={knowers_of(W_f)}")

        # (g) a secret deed reaches only a trusted intimate
        gday = fday + 150
        teller_g, trusted_g, untrusted_g, non_int_g = souls[4], souls[5], souls[6], souls[7]
        for x in (trusted_g, untrusted_g):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_FRIEND]->(b)", {"a": teller_g, "b": x})
        for rel in ("MARRIED_TO", "IS_FRIEND", "IS_LOVER", "CONCUBINE_OF",
                    "IS_PARENT_OF", "IS_CHILD_OF"):
            for _q in (f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) DELETE r",
                       f"MATCH (a:Character {{id: $a}})<-[r:{rel}]-(b:Character {{id: $b}}) DELETE r"):
                conn.execute(_q, {"a": teller_g, "b": non_int_g})
        conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(:Character) DELETE r",
                     {"a": teller_g})
        for tgt, sc in ((trusted_g, 75), (untrusted_g, 20), (non_int_g, 90)):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:TRUST_OF {score: $s}]->(b)",
                         {"a": teller_g, "b": tgt, "s": sc})
        W_g = deeds.record(conn, "tenderness", teller_g,
                           minute=gday * 1440 - 60, deed_id="wsp_W2a_g")
        ties_g = ws._Ties(conn)
        try:
            ws.BASE_ODDS.update(secret=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            pl_g = [h for _p, d, t, h in ws.plan(conn, gday)
                    if d == W_g and t == teller_g]
        finally:
            ws.BASE_ODDS.update(saved_w2[0])
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = saved_w2[1], saved_w2[2]
        check("N(g) a secret deed reaches only a trusted intimate",
              trusted_g in pl_g and untrusted_g not in pl_g
              and non_int_g not in pl_g
              and all(h in ties_g.intimates(teller_g) for h in pl_g),
              str(pl_g))

        # (h) the pass runs within the same order of query count as before
        hday = fday + 155
        deeds.record(conn, "wedding", souls[0], minute=hday * 1440 - 60,
                     deed_id="wsp_W2a_h")
        real_rows = ws._rows
        q_count = [0]

        def counted_rows(conn_, q, params=None):
            q_count[0] += 1
            return real_rows(conn_, q, params)

        ws._rows = counted_rows
        try:
            q_count[0] = 0
            ws.plan(conn, hday)
            read_execs = q_count[0]
            q_count[0] = 0
            ws._last_day.update(conn=None, day=0)
            ws.daily_pass(conn, hday)
            pass_execs = q_count[0]
        finally:
            ws._rows = real_rows
        print(f"  executes/day on probe world: before=14 after(plan)={read_execs} "
              f"after(daily_pass)={pass_execs}")
        check("N(h) the pass runs within the same order of query count as before",
              14 <= read_execs <= 25 and pass_execs <= 35,
              f"plan={read_execs} daily_pass={pass_execs}")

        # ---- O: W2b rules (h2, i, j, k, l) ----------------------------------
        # (h2) tell_odds equals the odds _spread used for three sampled
        # (teller, hearer, deed) triples (one news, one crime-side, one secret)
        # and is 0.0 for a stranger and a hushed teller
        h2day = fday + 160
        h2_min = h2day * 1440
        t_h2, doer_h2, hearer_h2 = souls[0], souls[1], souls[2]
        stranger_h2 = q_souls[-1]
        for _rel in ("HAS_MET", "KNOWS_NAME"):
            conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{_rel}]->(b:Character {{id: $b}}) DELETE r",
                {"a": t_h2, "b": stranger_h2})
            conn.execute(
                f"MATCH (a:Character {{id: $a}})<-[r:{_rel}]-(b:Character {{id: $b}}) DELETE r",
                {"a": t_h2, "b": stranger_h2})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_FRIEND]->(b)",
                     {"a": t_h2, "b": hearer_h2})
        conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": t_h2, "b": hearer_h2})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:TRUST_OF {score: 80}]->(b)",
                     {"a": t_h2, "b": hearer_h2})
        conn.execute("MATCH (a:Character {id: $a})-[r:FEAR_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": t_h2, "b": doer_h2})
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                     {"a": t_h2, "b": doer_h2})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:FEAR_OF {score: 30}]->(b), "
                     "(a)-[:OPINION_OF {score: -30}]->(b)",
                     {"a": t_h2, "b": doer_h2})
        W_h2_news = deeds.record(conn, "wedding", doer_h2, minute=h2_min - 60,
                                 deed_id="wsp_W2b_h2_news", teach_doers=False)
        W_h2_crime = deeds.record(conn, "wedding", doer_h2, victim_id=souls[3],
                                  facts=("kin",), minute=h2_min - 60,
                                  deed_id="wsp_W2b_h2_crime", teach_doers=False)
        W_h2_sec = deeds.record(conn, "tenderness", doer_h2, minute=h2_min - 60,
                                deed_id="wsp_W2b_h2_sec", teach_doers=False)
        for did_h2 in (W_h2_news, W_h2_crime, W_h2_sec):
            deeds.learn(conn, t_h2, did_h2, "saw", h2_min - 60,
                        feel=False, queue=False)
        recorded_odds = {}
        real_odds_terms = ws._odds_terms

        def spy_odds_terms(deed, pub, crime, shame, teller, hearer,
                           now_min=0, **kw):
            val = real_odds_terms(deed, pub, crime, shame, teller, hearer,
                                  now_min, **kw)
            recorded_odds[(teller, hearer, deed.get("id"))] = val
            return val

        ws._odds_terms = spy_odds_terms
        try:
            saved_ppd = ws.PARTNERS_PER_DAY
            ws.PARTNERS_PER_DAY = 999
            try:
                ws.plan(conn, h2day)
            finally:
                ws.PARTNERS_PER_DAY = saved_ppd
        finally:
            ws._odds_terms = real_odds_terms
        odds_news = ws.tell_odds(conn, t_h2, hearer_h2, W_h2_news, h2_min)
        odds_crime = ws.tell_odds(conn, t_h2, hearer_h2, W_h2_crime, h2_min)
        odds_sec = ws.tell_odds(conn, t_h2, hearer_h2, W_h2_sec, h2_min)
        odds_stranger = ws.tell_odds(conn, t_h2, stranger_h2, W_h2_news, h2_min)
        odds_hushed = ws.tell_odds(conn, teller_f, hearer_h2, W_f, fday2 * 1440)
        check("N(h2) tell_odds equals _spread's odds for news, crime-side and secret, "
              "and is 0.0 for a stranger and a hushed teller",
              odds_news > 0 and odds_crime > 0 and odds_sec > 0
              and odds_news == recorded_odds.get((t_h2, hearer_h2, W_h2_news))
              and odds_crime == recorded_odds.get((t_h2, hearer_h2, W_h2_crime))
              and odds_sec == recorded_odds.get((t_h2, hearer_h2, W_h2_sec))
              and odds_stranger == 0.0 and odds_hushed == 0.0,
              f"news={odds_news}/{recorded_odds.get((t_h2, hearer_h2, W_h2_news))} "
              f"crime={odds_crime}/{recorded_odds.get((t_h2, hearer_h2, W_h2_crime))} "
              f"sec={odds_sec}/{recorded_odds.get((t_h2, hearer_h2, W_h2_sec))} "
              f"stranger={odds_stranger} hushed={odds_hushed}")

        # (i) a carrier carries the most severe fresh deeds first and a
        # severity >= 7 public deed reaches twice the hearers
        iday = fday + 165
        i_min = iday * 1440
        carrier_i = q_souls[-1]
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
                     {"c": carrier_i})
        i_deeds = {}
        for sev_i in (1, 3, 5, 8):
            did_i = deeds.record(conn, "wedding", q_souls[0], minute=i_min - 60,
                                 deed_id=f"wsp_W2b_i_s{sev_i}",
                                 teach_doers=False)
            conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s",
                         {"d": did_i, "s": sev_i})
            deeds.learn(conn, carrier_i, did_i, "saw", i_min - 60,
                        feel=False, queue=False)
            i_deeds[sev_i] = did_i
        n_carried = ws.carry(conn, carrier_i, P, minute=i_min)
        got_s1 = knowers_of(i_deeds[1]) & in_P
        got_s3 = knowers_of(i_deeds[3]) & in_P
        got_s5 = knowers_of(i_deeds[5]) & in_P
        got_s8 = knowers_of(i_deeds[8]) & in_P
        src_rows_s8 = rows(
            "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "WHERE c.id IN $ids RETURN r.source",
            {"d": i_deeds[8], "ids": sorted(got_s8)})
        check("N(i) a carrier carries the most severe fresh deeds first and a "
              "severity >= 7 public deed reaches twice the hearers",
              not got_s1
              and len(got_s3) == ws.CARRIER_HEARERS
              and len(got_s5) == ws.CARRIER_HEARERS
              and len(got_s8) == ws.CARRIER_HEARERS * 2
              and n_carried >= ws.CARRIER_HEARERS * 4
              and all(r[0] == carrier_i for r in src_rows_s8),
              f"s1={len(got_s1)} s3={len(got_s3)} s5={len(got_s5)} s8={len(got_s8)}")

        # (j) a hearer fond of the teller (opinion >= 40) takes a stance one
        # band toward the teller's, a hostile one (<= -40) one band away
        jday = fday + 170
        j_min = jday * 1440
        actor_j = q_souls[0]
        teller_j, fond_j, hostile_j = souls[0], souls[1], souls[2]
        for h_j, sc_j in ((fond_j, 60), (hostile_j, -60)):
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) DELETE r",
                         {"a": h_j, "b": teller_j})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                         {"a": h_j, "b": teller_j, "s": sc_j})
        W_j = deeds.record(conn, "wedding", actor_j, minute=j_min - 60,
                           deed_id="wsp_W2b_j", teach_doers=False)
        deeds.learn(conn, teller_j, W_j, "saw", j_min - 60,
                    feel=False, queue=False)
        deeds.restance(conn, teller_j, W_j, "approving", "kin_of_subject",
                       minute=j_min - 60)
        ws._last_day.update(conn=None, day=0)
        try:
            ws.BASE_ODDS.update(public=50.0)
            ws.ODDS_CAP, ws.PARTNERS_PER_DAY = 1.0, 999
            ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS = 999, 999
            ws.daily_pass(conn, jday)
        finally:
            ws.BASE_ODDS.update(saved_w2[0])
            (ws.ODDS_CAP, ws.PARTNERS_PER_DAY,
             ws.MAX_PER_DEED_PLACE, ws.MAX_PER_PASS) = saved_w2[1:]
        st_fond = deeds.stance_of(conn, fond_j, W_j).get("stance")
        st_hostile = deeds.stance_of(conn, hostile_j, W_j).get("stance")
        check("N(j) a hearer fond of the teller (>= 40) takes a stance one band "
              "toward the teller's, a hostile one (<= -40) one band away",
              st_fond == "approving" and st_hostile == "against",
              f"fond={st_fond} hostile={st_hostile}")

        # (k) the lord's daily item is borne by a household soul who holds the deed
        if seat and len(seat_souls) >= 2:
            kday2 = fday + 175
            k2_min = kday2 * 1440
            # The servant must BE a willing servant bearer on any world: not a
            # councillor of the lord, and not hostile to him (holloway-b56ab6
            # put his Spymaster, opinion -57, first at the seat - both rules
            # rightly refuse her in _pick_household_bearer).
            _pid_k = snap.pid
            _ok_k = [c for c in seat_souls
                     if rows("MATCH (c:Character {id: $c}) "
                             "RETURN coalesce(c.council_of, '')",
                             {"c": c})[0][0] != _pid_k
                     and all(int(r[0] if r[0] is not None else 0)
                             >= ws.BEARER_SERVANT_OPINION_MIN for r in rows(
                         "MATCH (a:Character {id: $c})-[r:OPINION_OF]->"
                         "(b:Character {id: $p}) RETURN r.score",
                         {"c": c, "p": _pid_k}))]
            servant_k = _ok_k[0] if _ok_k else seat_souls[0]
            noble_k = next(c for c in seat_souls if c != servant_k)
            orig_noble = {
                cid_k: bool(rows("MATCH (c:Character {id: $c}) "
                                 "RETURN coalesce(c.is_noble, false)",
                                 {"c": cid_k})[0][0])
                for cid_k in (servant_k, noble_k)
            }
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = false",
                         {"c": servant_k})
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true",
                         {"c": noble_k})
            try:
                # A wedding needs its partner or its record line is empty
                # (and an empty line is never reported to the lord).
                W_k2 = deeds.record(conn, "wedding", q_souls[0],
                                    partner_ids=(q_souls[1],),
                                    minute=k2_min - 60, deed_id="wsp_W2b_k",
                                    teach_doers=False)
                deeds.learn(conn, noble_k, W_k2, "saw", k2_min - 60,
                            feel=False, queue=False)
                deeds.learn(conn, servant_k, W_k2, "told", k2_min,
                            feel=False, queue=False, source=q_souls[0])
                # (bug inbox 11-03) only news that concerns the lord is carried
                # up to him: this wedding is between two strangers, so the real
                # filter turns it away; the bearer choice is tested with the
                # filter stood aside (db/bearer.concerns_lord).
                from db import bearer as _bearer_k
                n_sent_k = len(sent)
                ws._tell_the_lord(
                    conn, snap, {seat: [(W_k2, q_souls[0], servant_k)]},
                    {W_k2: deeds.get(conn, W_k2)},
                    {W_k2: {q_souls[0], noble_k, servant_k}},
                    {W_k2: {q_souls[0]}},
                    {W_k2: deeds.cast_of(conn, W_k2)},
                    {W_k2: False}, k2_min)
                check("N(k) a stranger's wedding is not carried up to the lord "
                      "(it does not concern him)", len(sent) == n_sent_k)
                _concerns_k = _bearer_k.concerns_lord
                _bearer_k.concerns_lord = lambda *a, **kw: True
                try:
                    ws._tell_the_lord(
                        conn, snap, {seat: [(W_k2, q_souls[0], servant_k)]},
                        {W_k2: deeds.get(conn, W_k2)},
                        {W_k2: {q_souls[0], noble_k, servant_k}},
                        {W_k2: {q_souls[0]}},
                        {W_k2: deeds.cast_of(conn, W_k2)},
                        {W_k2: False}, k2_min)
                finally:
                    _bearer_k.concerns_lord = _concerns_k
                kw_k = sent[-1][1] if len(sent) > n_sent_k else {}
                check("N(k) the lord's daily item is borne by a household soul "
                      "who holds the deed",
                      kw_k.get("bearer") == servant_k
                      and kw_k.get("bearer") in set(seat_souls)
                      and bool(deeds.via_of(conn, kw_k.get("bearer") or "", W_k2))
                      and kw_k.get("deed_id") == W_k2,
                      str(kw_k))
            finally:
                for cid_k, was_n in orig_noble.items():
                    conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = $n",
                                 {"c": cid_k, "n": bool(was_n)})

        # (l) after a succession the new ruler's subjects know his name via 'station'
        from db import lieges, life_deeds
        subj_l, old_ruler_l, tid_l, ttier_l, tname_l = "", "", "", "", ""
        for cid_l in souls + q_souls:
            if cid_l == pid:
                continue
            r_l = lieges.ruler_of_subject(conn, cid_l)
            if r_l and r_l != pid and r_l != cid_l:
                t_rows = rows(
                    "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id, coalesce(t.tier, 'Count'), coalesce(t.name, '') "
                    "ORDER BY t.id LIMIT 1",
                    {"c": r_l})
                if t_rows:
                    subj_l, old_ruler_l = cid_l, r_l
                    tid_l, ttier_l, tname_l = t_rows[0]
                    break
        new_ruler_l = next(
            (c for c in q_souls + souls
             if c not in (pid, subj_l, old_ruler_l)
             and not rows("MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode) "
                          "RETURN c.id ORDER BY c.id LIMIT 1", {"c": c})),
            "")
        if subj_l and old_ruler_l and new_ruler_l and tid_l:
            held_titles = [
                r[0] for r in rows(
                    "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id ORDER BY t.id", {"c": old_ruler_l})
            ]
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                "DELETE r",
                {"a": subj_l, "b": new_ruler_l})
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true",
                         {"c": old_ruler_l})
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(:TitleNode) DELETE r",
                {"c": old_ruler_l})
            for t_id in held_titles:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                    "CREATE (c)-[:HOLDS_TITLE]->(t)",
                    {"c": new_ruler_l, "t": t_id})
            try:
                life_deeds._mint_successions(
                    conn, old_ruler_l, (fday + 180) * 1440,
                    [{"title_id": tid_l, "title_name": tname_l or "Seat",
                      "successor_id": new_ruler_l, "tier": ttier_l or "Count",
                      "via": "blood"}],
                    P, P, [], [])
                via_l = rows(
                    "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->"
                    "(b:Character {id: $b}) RETURN r.via ORDER BY r.via",
                    {"a": subj_l, "b": new_ruler_l})
                check("N(l) after a succession the new ruler's subjects know "
                      "his name via 'station'",
                      via_l == [["station"]], f"via={via_l}")
            finally:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(:TitleNode) DELETE r",
                    {"c": new_ruler_l})
                for t_id in held_titles:
                    conn.execute(
                        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                        "CREATE (c)-[:HOLDS_TITLE]->(t)",
                        {"c": old_ruler_l, "t": t_id})
                conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false",
                             {"c": old_ruler_l})
    finally:
        word.send_word = real_send
        ws._already_reported = real_reported


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("the probe ran without an exception", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
