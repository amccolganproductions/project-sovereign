"""
peace_terms_probe.py - priced peace (db/peace_terms.py, the war engine's
terms override, the AI's offers, statecraft_api's peace acts). Offline, on a
COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe peace_terms_probe

  A  demand conversion (60 -> 100), the sentences carry no digits
  B  prices (main 75, vassalage 45, gold 5 per 10 % max 25, release 10, claim 30)
  C  allowed_terms per cause and side
  D  a basket priced over his demand is refused at send; compose's shape
  E  acceptance math: a proud bold enemy refuses what a craven one accepts
  F  an accepted offer applies EXACTLY its basket (vassalage moves DE_FACTO
     only; gold is computed the day it is applied); the reply rides back as
     narration; capitulation is always accepted; a war that ended is void
  G  the AI offers the PLAYER once per 30 days at demand <= -60 (or its goal
     fort fallen), accept/refuse answers, never offers another AI anything
  H  the fatigue white peace now fires at |score| < 36
  I  _upkeep_quote never adds gold to a negative treasury
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def set_today(conn, day_ord):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(day_ord)})


def gold(conn, tid):
    return int(one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                   {"t": tid})[0])


def set_gold(conn, tid, g):
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tid, "g": g})


def run(conn):
    from db import diplomacy as dp, peace_terms as pt, temperament, war_catalog
    from db import war_engine as we
    import statecraft_api as sa
    import war_api
    dp.ensure_schema(conn)
    we.configure(conn)
    war_api.configure(conn)
    sa.configure(conn)

    d0 = dp._today(conn)
    pid = dp.player_id(conn)
    check("fixture: a player and a date", bool(pid) and d0 > 0)

    # ------------------------------------------------------------------ A
    print("A. the demand scale")
    check("demand(60) == 100 and demand(36) == 60",
          abs(pt.demand(60) - 100) < 1e-9 and abs(pt.demand(36) - 60) < 1e-9)
    check("demand(-30) == -50", abs(pt.demand(-30) + 50) < 1e-9)
    w = {"score": 30}
    check("attacker +score, defender -score",
          abs(pt.demand_for(w, "attacker") - 50) < 1e-9
          and abs(pt.demand_for(w, "defender") + 50) < 1e-9)
    check("the demand sentences carry no digit",
          all(not any(ch.isdigit() for ch in pt.demand_sentence(d))
              for d in (-90, -45, -20, 0, 20, 45, 90)))

    # ------------------------------------------------------------------ B
    print("B. prices")
    check("main 75, vassalage 45, release 10, renounce 30",
          (pt.price_of("main"), pt.price_of("vassalage"),
           pt.price_of("release_prisoners"), pt.price_of("renounce_claim"))
          == (75, 45, 10, 30))
    check("gold is 5 per 10 %, capped at 25",
          [pt.price_of(f"gold:{p}") for p in (10, 30, 50, 90)] == [5, 15, 25, 25])
    check("price() sums a basket; white is free",
          pt.price(["main", "gold:20", "release_prisoners"]) == 95
          and pt.price([]) == 0)

    # ----------------------------------------------------------- fixtures
    ctx = we.WarContext(conn, d0)
    evs = [e for e in we._evaluators(conn)
           if not e.startswith("probe_") and ctx.strength(e) > 0
           and ctx.ruler_of(e)]
    tops = sorted({ctx.realm_top(e) for e in evs})
    if len(tops) < 3:
        check("fixtures (skipped: fewer than three ruled realms)", True)
        return
    a_top, b_top, c_top = tops[0], tops[1], tops[2]
    # the player's own title stands alone, with a war chest
    pr = rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id ORDER BY t.id", {"c": pid})
    if not pr:
        check("fixtures (skipped: the player holds nothing)", True)
        return
    # the crown he rules (a county under his own realm title sorts first by id)
    mine = we._player_war_title(conn)[1] or pr[0][0]
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                 "(:TitleNode) DELETE r", {"t": mine})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, "
                 "t.military_strength = 20000", {"t": mine})
    we._EVAL_CACHE.clear()
    ctx = we.WarContext(conn, d0)
    foe = b_top if ctx.realm_top(b_top) != mine else c_top
    foe_ruler = ctx.ruler_of(foe)
    goal = next((t for t in sorted(ctx.members(foe))
                 if ctx._title.get(t, ("",))[0] == "Count"), foe)
    claimant = foe_ruler
    check("fixture: player stands alone, a foe with a ruler and a goal",
          bool(foe_ruler) and ctx.realm_top(mine) == mine, f"{mine} {foe} {goal}")

    def craft(cb, atk, dfd, goal_t, score, day=None, claimant_cid=None):
        # war ids are keyed by (cause, sides, day): every fixture war needs
        # its own day or they would all be one war.
        if day is None:
            ticket["n"] += 1
            day = d0 - 100 - ticket["n"]
        c = we.WarContext(conn, day)
        wid = we._declare_war(conn, c, cb, atk, dfd,
                              {"goal_title": goal_t,
                               "claimant_cid": (claimant if claimant_cid is None
                                                else claimant_cid)}, day, [])
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging', "
                     "w.score = $s", {"id": wid, "s": score})
        return next(x for x in we.active_wars(conn) if x["id"] == wid)

    def war_row(wid):
        r = one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.status, w.outcome, "
                      "w.detail", {"id": wid})
        return r[0], r[1], (json.loads(r[2]) if r[2] else {})

    def fake(cb, atk, dfd, goal_t, cl="", score=0, wid="w_fake"):
        return {"id": wid, "cb": cb, "attacker_title": atk, "defender_title": dfd,
                "goal_title": goal_t, "claimant_cid": cl, "score": score,
                "started_day": d0, "status": "raging", "detail": "{}",
                "holy": False, "tier": "A"}

    # ------------------------------------------------------------------ C
    print("C. allowed_terms per cause")
    set_gold(conn, foe, 50000)
    set_gold(conn, mine, 50000)

    def ids(terms):
        out = set()
        for t in terms:
            out.add(t["id"])
        return out

    raid = fake("cb_border_raid", mine, foe, goal)
    check("a raid has no main term: gold only",
          ids(pt.allowed_terms(conn, raid, "attacker")) <= {"gold", "release_prisoners"}
          and "gold" in ids(pt.allowed_terms(conn, raid, "attacker")))
    for cb, want_vass in (("cb_succession", True), ("cb_claim", True),
                          ("cb_de_jure", False), ("cb_independence", False),
                          ("cb_excommunicated", False), ("cb_holy_war", False)):
        got = ids(pt.allowed_terms(conn, fake(cb, mine, foe, goal), "attacker"))
        check(f"{cb}: main term present, vassalage {'yes' if want_vass else 'no'}",
              "main" in got and (("vassalage" in got) == want_vass), str(got))
    sw = fake("cb_succession", mine, foe, goal)
    check("the defender never demands the cause's main term",
          "main" not in ids(pt.allowed_terms(conn, sw, "defender")))
    check("no claim on the goal: no renunciation either side",
          "renounce_claim" not in ids(pt.allowed_terms(conn, sw, "defender")))
    cw = fake("cb_succession", mine, foe, goal, cl=claimant)
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:CLAIM_ON {kind: 'fabricated', since_day: 1, "
                 "expires_day: 99999999}]->(t)", {"c": claimant, "t": goal})
    check("a claim stands: the defender may ask it renounced, the attacker not",
          "renounce_claim" in ids(pt.allowed_terms(conn, cw, "defender"))
          and "renounce_claim" not in ids(pt.allowed_terms(conn, cw, "attacker")))
    set_gold(conn, foe, 0)
    # Realm knowledge (wave 2, Argon F1): an empty treasury the lord may not
    # READ must not show as a missing term - gold is always offered below REAL.
    from db import realm_knowledge as rk
    rk.invalidate()
    check("a pauper loser's gold is STILL offered while his treasury is unread",
          rk.tier_of(conn, pid, foe) < rk.REAL
          and "gold" in ids(pt.allowed_terms(conn, cw, "attacker")))
    rk.record_report(conn, pid, foe, d0, {"gold": 0})
    check("a pauper loser offers no gold once the treasury is READ (a report)",
          "gold" not in ids(pt.allowed_terms(conn, cw, "attacker")))
    set_gold(conn, foe, 100000)

    # ------------------------------------------------------------------ D
    print("D. offers at send")
    ticket = {"n": 0}

    def eta_of():
        return dp.courier_days(conn, dp.where_is(conn, pid),
                               dp.where_is(conn, foe_ruler))

    eta = eta_of()
    check("the courier takes at least a day", eta >= 1, str(eta))

    def warm_day(wid, start, warm=True):
        for s in range(start, start + 400):
            hot = we.h01(f"peace|{wid}|{s + eta}") >= pt.REFUSAL_P
            if hot == warm:
                return s
        raise RuntimeError("no keyed day")

    # an even-ish war: demand 20
    w1 = craft("cb_border_raid", mine, foe, goal, 12)
    set_today(conn, d0 + 3)
    n_inst = len(dp.load_state(conn)["instruments"])
    r = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w1["id"],
                                   basket=["gold:50"]))
    check("a basket priced over his demand (25 > 20) is refused at send",
          r["ok"] is False and r["reason"]
          and len(dp.load_state(conn)["instruments"]) == n_inst, str(r))
    r = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w1["id"],
                                   basket=["main"]))
    check("a term the cause does not carry is refused", r["ok"] is False, str(r))
    cmp_ = sa.do_act(conn, sa.ActBody(action="peace_terms", war_id=w1["id"]))
    check("peace_terms act: demand number + sentence, priced terms, ETA",
          cmp_["ok"] and cmp_["mode"] == "demand" and cmp_["demand"] == 20
          and isinstance(cmp_["sentence"], str) and cmp_["eta_days"] >= 1
          and all("price" in t for t in cmp_["terms"]), str(cmp_)[:300])
    r = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w1["id"],
                                   basket=["gold:20"]))
    check("a basket within his demand rides the courier",
          r["ok"] and r["sent"] and r["arrive_day"] == d0 + 3 + eta
          and r["inst_id"] in dp.load_state(conn)["instruments"], str(r))
    r2 = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w1["id"],
                                    basket=[]))
    check("a second offer while one rides is refused", r2["ok"] is False, str(r2))
    behind = craft("cb_border_raid", mine, foe, goal, -30)
    cb_ = sa.do_act(conn, sa.ActBody(action="peace_terms", war_id=behind["id"]))
    check("behind in the war the composer lists concessions (his enemy's terms)",
          cb_["ok"] and cb_["mode"] == "concession" and cb_["demand"] == -50,
          str(cb_)[:200])
    check("a war that is not his is refused",
          pt.offer(conn, craft("cb_border_raid", a_top, foe, goal, 0)["id"], [])["ok"]
          is False)

    # ------------------------------------------------------------------ E
    print("E. acceptance math")
    orig_vals = temperament.values_of
    unit = fake("cb_border_raid", mine, foe, goal, score=24, wid="w_unit")
    unit["started_day"] = 5000
    day_hot = next(d for d in range(5000, 5400)
                   if we.h01(f"peace|w_unit|{d}") >= pt.REFUSAL_P)
    day_cold = next(d for d in range(5000, 5400)
                    if we.h01(f"peace|w_unit|{d}") < pt.REFUSAL_P)
    unit["started_day"] = day_hot            # age 0: no patience
    try:
        temperament.values_of = lambda c, cid, cache=None: {
            "boldness": 80, "honour": 80}
        proud, _ = pt.acceptance(conn, unit, "defender", foe_ruler, 40, day_hot)
        temperament.values_of = lambda c, cid, cache=None: {
            "boldness": -80, "honour": -80}
        craven, _ = pt.acceptance(conn, unit, "defender", foe_ruler, 40, day_hot)
        craven_cold, _ = pt.acceptance(conn, unit, "defender", foe_ruler, 40, day_cold)
        temperament.values_of = lambda c, cid, cache=None: {
            "boldness": 80, "honour": 80}
        unit["started_day"] = day_hot - 540       # full patience (20)
        patient, _ = pt.acceptance(conn, unit, "defender", foe_ruler, 40, day_hot)
    finally:
        temperament.values_of = orig_vals
    check("at the same demand the proud bold enemy refuses, the craven accepts",
          proud is False and craven is True)
    check("the keyed dice can refuse even a craven enemy on a cold day",
          craven_cold is False)
    check("a war of 540 days wears patience in: the proud one accepts",
          patient is True)

    # ------------------------------------------------------------------ F
    print("F. an accepted offer applies exactly its basket")

    def neutral():
        temperament.values_of = lambda c, cid, cache=None: {
            "boldness": 0, "honour": 0}

    def next_day(floor):
        return max(int(floor), int(dp.load_state(conn).get("cursor") or 0) + 1)

    try:
        neutral()
        dp.daily_step(conn, d0)             # births the cursor
        # (1) vassalage instead of the title
        w2 = craft("cb_succession", mine, foe, goal, 30)
        holder_before = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                  "(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id",
                            {"t": goal})
        s = warm_day(w2["id"], d0 + 5)
        set_today(conn, s)
        r = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w2["id"],
                                       basket=["vassalage"]))
        check("vassalage (45) fits a demand of 50", r["ok"], str(r))
        n_letters = len(rows(conn, "MATCH (n:LetterNode) RETURN n.id")) \
            if False else 0
        dp.daily_step(conn, r["arrive_day"] - 1)
        check("not accepted before it arrives",
              war_row(w2["id"])[0] == "raging")
        dp.daily_step(conn, r["arrive_day"])
        st, outc, det = war_row(w2["id"])
        ops = [o.get("op") for o in det.get("applied") or []]
        check("the war ends on the arrival day, the sender's side the winner",
              st == "ended" and outc == "attacker", f"{st} {outc}")
        check("exactly the basket applied: transfer_de_facto, no title, no gold",
              ops == ["transfer_de_facto"], str(ops))
        lieg = one(conn, "MATCH (t:TitleNode {id: $g})-[:DE_FACTO_VASSAL_OF]->"
                         "(l:TitleNode) RETURN l.id", {"g": goal})
        holder_after = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                 "(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id",
                           {"t": goal})
        check("DE_FACTO moved to the winner; the title did not change hands",
              lieg and lieg[0] == mine and holder_before == holder_after)
        inst = dp.load_state(conn)["instruments"][r["inst_id"]]
        reply = next((i for i in dp.load_state(conn)["instruments"].values()
                      if i.get("reply_of") == r["inst_id"]), None)
        check("the answer rides back as a reply instrument",
              reply and reply["kind"] == "peace_reply" and reply["to_cid"] == pid
              and reply["from_cid"] == foe_ruler
              and reply["payload"]["outcome"] == "accepted", str(reply)[:200])
        txt = dp.narrate(conn, reply)
        check("its text is fixed narration, third person, no quoted voice",
              "accepted" in txt and '"' not in txt and " I " not in txt
              and "“" not in txt, txt)
        check("the sender's offer reads as narration of the terms",
              "peace" in dp.narrate(conn, inst).lower())
        dp.daily_step(conn, reply["arrive_day"])
        check("the reply arrives and is out of nobody's pending (no answers)",
              dp.load_state(conn)["instruments"][reply["id"]]["state"] == "arrived"
              and reply["id"] not in dp.load_state(conn)["pending"])

        # (2) gold: the amount is computed the day it is APPLIED
        w3 = craft("cb_border_raid", mine, foe, goal, 30)
        set_gold(conn, foe, 100000)
        s = warm_day(w3["id"], next_day(d0 + 40))
        set_today(conn, s)
        r = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w3["id"],
                                       basket=["gold:30"]))
        check("gold:30 (15) fits", r["ok"], str(r))
        set_gold(conn, foe, 50000)           # the treasury changes on the road
        mine0 = gold(conn, mine)
        dp.daily_step(conn, r["arrive_day"])
        st, outc, det = war_row(w3["id"])
        ops = [o.get("op") for o in det.get("applied") or []]
        check("gold moved 30 % of the loser's treasury ON THE DAY APPLIED",
              st == "ended" and ops == ["gold_pct"]
              and gold(conn, foe) == 50000 - 15000
              and gold(conn, mine) == mine0 + 15000,
              f"{st} {ops} {gold(conn, foe)} {gold(conn, mine)-mine0}")

        # (3) a refusal: the proud enemy, a basket past his stomach
        w4 = craft("cb_border_raid", mine, foe, goal, 12)     # demand 20
        s = warm_day(w4["id"], next_day(d0 + 90))
        set_today(conn, s)
        r = sa.do_act(conn, sa.ActBody(action="offer_peace", war_id=w4["id"],
                                       basket=["gold:40"]))      # 20 <= 20
        temperament.values_of = lambda c, cid, cache=None: {
            "boldness": 90, "honour": 90}                    # pride 18
        dp.daily_step(conn, r["arrive_day"])
        neutral()
        reply = next((i for i in dp.load_state(conn)["instruments"].values()
                      if i.get("reply_of") == r.get("inst_id")), None)
        check("a proud enemy refuses what the neutral one would take",
              r["ok"] and war_row(w4["id"])[0] == "raging"
              and reply and reply["payload"]["outcome"] == "refused", str(r))
        again = pt.offer(conn, w4["id"], [])
        check("a refused lord waits before asking again", again["ok"] is False)

        # (4) a white peace via sue_for_peace, void when the war ended first
        w5 = craft("cb_border_raid", mine, foe, goal, 0)
        t5 = next_day(d0 + 200)
        set_today(conn, t5)
        r = we.sue_for_peace(conn, w5["id"])
        check("sue_for_peace sends a white-peace offer",
              r["ok"] and r["sent"] and r["arrive_day"] >= t5 + 1, str(r))
        check("its cooldown stands", we.sue_for_peace(conn, w5["id"])["ok"] is False)
        we._make_peace(conn, w5, "white", t5, [])
        dp.daily_step(conn, r["arrive_day"])
        inst_ids = [i for i in dp.load_state(conn)["instruments"].values()
                    if i["kind"] == "peace_offer"
                    and i["payload"].get("war_id") == w5["id"]]
        reply = next((i for i in dp.load_state(conn)["instruments"].values()
                      if inst_ids and i.get("reply_of") == inst_ids[0]["id"]), None)
        check("an offer arriving after the war ended is void",
              inst_ids and inst_ids[0]["state"] == "void"
              and war_row(w5["id"])[1] == "white"
              and reply and reply["payload"]["outcome"] == "void",
              f"{[i['state'] for i in inst_ids]} {war_row(w5['id'])[:2]} {reply}")

        # (5) capitulation: the enemy always accepts, whatever the dice
        w6 = craft("cb_border_raid", mine, foe, goal, -50)
        s = warm_day(w6["id"], next_day(d0 + 260), warm=False)
        set_today(conn, s)
        mine1 = gold(conn, mine)
        r = we.offer_capitulation(conn, w6["id"])
        check("capitulation rides the courier too",
              r["ok"] and r["sent"] and war_row(w6["id"])[0] == "raging", str(r))
        dp.daily_step(conn, r["arrive_day"])
        st, outc, det = war_row(w6["id"])
        check("on arrival the enemy takes it, on a cold-dice day as well",
              st == "ended" and outc == "defender" and gold(conn, mine) < mine1,
              f"{st} {outc}")
    finally:
        temperament.values_of = orig_vals

    # ------------------------------------------------------------------ G
    print("G. the AI offers the player")
    try:
        neutral()
        # the AI is the attacker and losing badly (demand -66)
        t_g1 = next_day(d0 + 400)
        g1 = craft("cb_border_raid", foe, mine, mine, -40, day=t_g1)
        set_gold(conn, foe, 80000)
        iid = pt.maybe_ai_offer(conn, g1, t_g1)
        st = dp.load_state(conn)
        inst = st["instruments"].get(iid or "")
        check("at demand <= -60 the AI sends the player an offer",
              inst and inst["kind"] == "peace_offer" and inst["to_cid"] == pid
              and inst["from_cid"] == foe_ruler and inst["payload"]["ask"] is True,
              str(inst)[:200])
        basket = (inst or {"payload": {"basket": []}})["payload"]["basket"]
        check("the basket is the largest it can afford (within 66, nonempty)",
              basket and pt.price(basket) <= 66 and pt.price(basket) >= 25,
              str(basket))
        check("it concedes to the player's side", inst["payload"]["winner_side"]
              == "defender")
        check("not twice the same day, nor ten days on",
              pt.maybe_ai_offer(conn, g1, t_g1) is None
              and pt.maybe_ai_offer(conn, g1, t_g1 + 10) is None)
        dp.daily_step(conn, inst["arrive_day"])
        pend = [p for p in dp.pending_for(conn, pid) if p["inst_id"] == iid]
        check("it arrives on the pending list with accept / refuse",
              len(pend) == 1
              and [a["id"] for a in pend[0]["answers"]] == ["accept", "refuse"]
              and pend[0]["kind"] == "peace_offer", str(pend)[:200])
        # Papers known on arrival (2026-10-19): the war card shows terms only
        # once their letter has been opened.
        ov = war_api.war_overview()
        mw = [m for m in ov.get("my_wars", []) if m["war_id"] == g1["id"]]
        check("the war card holds back terms whose letter is unopened",
              mw and not mw[0].get("peace_offers"), str(mw)[:300])
        dp.open_paper(conn, iid)
        ov = war_api.war_overview()
        mw = [m for m in ov.get("my_wars", []) if m["war_id"] == g1["id"]]
        check("the war card carries it (offers + a demand sentence)",
              mw and mw[0].get("peace_offers") and mw[0].get("demand_line")
              and not any(ch.isdigit() for ch in mw[0]["demand_line"]), str(mw)[:300])
        r = sa.do_act(conn, sa.ActBody(action="answer", inst_id=iid, choice="refuse"))
        check("refused: the war goes on", r["ok"] and war_row(g1["id"])[0] == "raging")
        sent_day = inst["sent_day"]
        check("thirty days must pass; then it may offer again",
              pt.maybe_ai_offer(conn, g1, sent_day + 29) is None)
        iid2 = pt.maybe_ai_offer(conn, g1, sent_day + 31)
        check("a second offer after thirty days", bool(iid2) and iid2 != iid)
        inst2 = dp.load_state(conn)["instruments"][iid2]
        dp.daily_step(conn, inst2["arrive_day"])
        mine2 = gold(conn, mine)
        foe_gold = gold(conn, foe)
        want_gold = [t for t in inst2["payload"]["basket"] if t.startswith("gold:")]
        r = sa.do_act(conn, sa.ActBody(action="answer", inst_id=iid2, choice="accept"))
        st, outc, det = war_row(g1["id"])
        ops = sorted(o.get("op") for o in det.get("applied") or [])
        expect = sorted({"gold:": "gold_pct", "release_prisoners": "release_prisoners",
                         "renounce_claim": "renounce_claim"}[
                             "gold:" if t.startswith("gold:") else t]
                        for t in inst2["payload"]["basket"])
        check("accepted: the war ends for the player, exactly the basket applied",
              r["ok"] and st == "ended" and outc == "defender"
              and sorted(set(ops)) == sorted(set(expect))
              and (not want_gold or (gold(conn, mine) > mine2
                                     and gold(conn, foe) < foe_gold)),
              f"{r} {st} {outc} {ops} vs {expect}")
        # its goal fort has fallen (the AI defends) though the demand is mild
        t_g2 = next_day(d0 + 500)
        g2 = craft("cb_border_raid", mine, foe, goal, 10, day=t_g2)
        check("no fort fallen and a mild war: the AI does not offer",
              pt.maybe_ai_offer(conn, g2, t_g2) is None)
        det2 = json.loads(one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                              {"id": g2["id"]})[0])
        det2["siege"] = {"invest_day": t_g2 - 20, "fallen_day": t_g2 - 5}
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": g2["id"], "d": json.dumps(det2)})
        g2 = next(x for x in we.active_wars(conn) if x["id"] == g2["id"])
        set_gold(conn, foe, 80000)
        check("its goal fort fallen: the defending AI sends terms",
              bool(pt.maybe_ai_offer(conn, g2, t_g2)))
        # an offer riding while the war ends is void on arrival
        v_inst = next(i for i in dp.load_state(conn)["instruments"].values()
                      if i["payload"].get("war_id") == g2["id"])
        we._make_peace(conn, g2, "white", t_g2, [])
        dp.daily_step(conn, v_inst["arrive_day"])
        check("an AI offer arriving after the war ended is void and not pending",
              dp.load_state(conn)["instruments"][v_inst["id"]]["state"] == "void"
              and not any(p["inst_id"] == v_inst["id"]
                          for p in dp.pending_for(conn, pid)))
        # AI against AI: nothing offered, ever
        n_before = len(dp.load_state(conn)["instruments"])
        t_ai = next_day(d0 + 600)
        ai_war = craft("cb_border_raid", a_top, foe, goal, -50, day=t_ai)
        ai_war2 = craft("cb_border_raid", foe, a_top, goal, -50, day=t_ai)
        check("AI-vs-AI wars: no offer from either side, at any score",
              pt.maybe_ai_offer(conn, ai_war, t_ai) is None
              and pt.maybe_ai_offer(conn, ai_war2, t_ai) is None
              and len(dp.load_state(conn)["instruments"]) == n_before)
        import inspect
        check("the weekly campaign step calls the AI-offer hook",
              "maybe_ai_offer" in inspect.getsource(we._campaign_week))
    finally:
        temperament.values_of = orig_vals

    # ------------------------------------------------------------------ H
    print("H. the fatigue white peace at |score| < 36")
    check("the constant is 36", we.FATIGUE_WHITE_MAX_SCORE == 36
          and abs(pt.demand(we.FATIGUE_WHITE_MAX_SCORE) - 60) < 1e-9)
    host = {"id": "h_probe", "banners": 500, "owner_title": mine}
    host2 = {"id": "h_probe2", "banners": 500, "owner_title": foe}
    old = d0 - 700
    h1 = craft("cb_border_raid", mine, foe, goal, 30, day=old)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.started_day = $d",
                 {"id": h1["id"], "d": old})
    h1 = next(x for x in we.active_wars(conn) if x["id"] == h1["id"])
    we._commit_battle(conn, h1, host, host2, {"step": 0, "phases": []},
                      (0, 0), d0, [])
    check("score 30 (demand 50) in a worn-out war now goes white (was 20)",
          war_row(h1["id"])[:2] == ("ended", "white"), str(war_row(h1["id"])[:2]))
    h2 = craft("cb_border_raid", mine, foe, goal, 40, day=old - 1)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.started_day = $d",
                 {"id": h2["id"], "d": old})
    h2 = next(x for x in we.active_wars(conn) if x["id"] == h2["id"])
    we._commit_battle(conn, h2, host, host2, {"step": 0, "phases": []},
                      (0, 0), d0, [])
    check("score 40 (>= 36) is not drawn enough", war_row(h2["id"])[0] == "raging")

    # ------------------------------------------------------------------ I
    print("I. _upkeep_quote never refunds a negative treasury")
    set_gold(conn, mine, -5000)
    amt, broke = we._upkeep_quote(conn, mine, 1000)
    check("a negative treasury pays nothing and is broke", amt == 0 and broke,
          f"{amt} {broke}")
    set_gold(conn, mine, 10)
    amt, broke = we._upkeep_quote(conn, mine, 100000)
    check("a poor treasury pays what it has", amt == 10 and broke)
    set_gold(conn, mine, 10 ** 9)
    amt, broke = we._upkeep_quote(conn, mine, 1000)
    check("a rich one pays the week's bread", amt > 0 and not broke)


def main():
    print("=== peace terms probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
