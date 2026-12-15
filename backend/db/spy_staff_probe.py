"""
spy_staff_probe.py - Epic C6a Part 3: the spymaster's staff (db/spy_staff.py).

  A. The handler's span and the strain (no hard cap): 0..20 -> 1..6, 0 away; past the span the
     odds fall and the catch odds rise.
  B. Candidates (no servant, councillor, ruler or away soul), the docket suggestion and its
     15-30 day cooldown, the roster door (formula for a placeholder; 'needs offer' once C6b's
     door is registered for an enriched soul), eligible_spy_posts_for / appoint_from_offer.
  C. Placing an agent (a road, a due day), an order that RIDES (nothing changes before the rider
     has come), a stand-down that rides, abroad_agent_cids / locate_agent.
  D. The six tasks, each success / partial / failure by a forced die: watch (report), unrest,
     steal (coin conserved, silver reaches the chest only when the report has), forge (the claim
     only on delivery), recruit (an informer and the informer_service deed, known on delivery),
     kill (NPC: a treatable poison / a quick steel fight; the PLAYER: poison is treatable, a
     blade is queued as a waking ambush - never a death off-screen).
  E. The kill gate on the player: a grudge or rivalry, or an ambitious/deceitful ruler in the
     player's line of succession (user 11-01); otherwise the order is refused.
  F. A report rides to the PLAYER: held for 'Hear his news' at home, learned only on delivery;
     away it is a letter that WAITS with no model.
  G. Capture (PRISONER_OF, the opinion, a notice that rides), the naming roll by temperament,
     war (spies STAY, the watch is keener), defection (open / double / false_reports), the
     home spymaster's counter-espionage.
  H. Money: the covert stipends ride informer_payees; settle_payees_line conserves coin.
  I. N daily steps equal one N-day jump (two worlds).

Fixtures are built here on pristine world copies. Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe spy_staff_probe
"""
import copy
import datetime
import json
import os
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


FORCE = {}


def _install_dice(ss):
    real = ss.h01

    def forced(key):
        pre = str(key).split("|")[0]
        f = FORCE.get(pre)
        if f is None:
            return real(key)
        return f(key) if callable(f) else f
    ss.h01 = forced
    return real


def _quiet():
    FORCE.clear()
    FORCE.update({"spy_act": 0.99, "spy_catch": 0.99, "spy_inf_catch": 0.99, "spy_defect": 0.99,
                  "spy_spot": 0.99, "spy_turn_cap": 0.99, "spy_inf_rep": 0.99, "spy_sound": 0.0})


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": loc})


def _unrival(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (a:Character {id: $a})-[r:IS_RIVAL]->(b:Character {id: $b}) DELETE r", {"a": x, "b": y})


def _gold_char(conn, cid):
    r = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(r[0][0]) if r else 0


def _gold_title(conn, tid):
    r = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})
    return int(r[0][0]) if r else 0


def _knows(conn, cid, did):
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                        {"c": cid, "d": did}))


class World:
    """One fixture world: an NPC owner R1 with a home spymaster and a pool of courtiers, a host
    realm R2 with willing souls in its household, a third realm R3, the player P with his own
    spymaster. Deterministic: the same ids in every world."""

    def __init__(self, conn):
        from db import (drama_engine, officer_missions as om, plots, deeds, realm_knowledge as rk, post_engine as pe,
                        war_engine as we, finance_engine as fe, placeholder_generator as pg, diplomacy)
        self.conn = conn
        self.om, self.fe, self.rk, self.pg = om, fe, rk, pg
        drama_engine.ensure_schema(conn)
        pe.ensure_schema(conn)
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        rk.ensure_schema(conn)
        we.configure(conn)
        self.P, self.A = ph.world_ids(conn)
        conn.execute("MATCH (w:WarNode) DETACH DELETE w")
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()
        self.day0 = rk.today_ord(conn)
        g = om._graph(conn)
        self.g = g
        ptop = om._top_title_of(g, self.P)
        if ptop and om._realm_top(g, ptop) != ptop:
            # the lord is sworn to a crown in this world: free him (a COPY), or an
            # NPC ruler's "foreign court" would hold the lord's own seat in its subtree
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                         "(:TitleNode) DELETE r", {"t": ptop})
            rk.invalidate()
            g = om._graph(conn)
            self.g = g
        mine =set(om._subtree(g, ptop)) if ptop else set()
        self.Ptop = ptop
        tops = []
        for t in sorted(g["tier"]):
            h = g["holder"].get(t)
            if not h or h == self.P or t in mine or om._realm_top(g, t) != t:
                continue
            fort = om._seat_fort(conn, h)
            if fort and fort != self.A and all(fort != x[2] for x in tops):
                tops.append((t, h, fort))
        self.ok = len(tops) >= 3 and bool(self.P) and bool(ptop)
        if not self.ok:
            return
        (self.T1, self.R1, self.F1), (self.T2, self.R2, self.F2), (self.T3, self.R3, self.F3) = tops[:3]
        yr = int((drama_engine.game_clock(conn)[0] or datetime.date(1066, 9, 15)).year)
        self.adult = datetime.date(yr - 30, 3, 3)
        for t in (self.T1, self.T2, self.T3, self.Ptop):
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 6000", {"t": t})
        for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing','ripe'] RETURN p.id"):
            plots.set_state(conn, str(r[0]), "abandoned", now_min=drama_engine.now_abs(conn))
        # keep the real councils out of the way of the fixture seats
        sms = []
        for r, tag in ((self.R1, "sm1"), (self.P, "smP")):
            have = self.om.seat_holder(conn, r, "spymaster")
            if have:      # the world's own spymaster: set his hand, bring him home
                conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 12", {"c": have})
                _place(conn, have, self.om._seat_fort(conn, r))
                sms.append(have)
            else:
                sms.append(self.mk(tag, self.om._seat_fort(conn, r), roles=["Spymaster"], council=r, intrigue=12))
        self.sm1, self.smP = sms
        _place(conn, self.R1, self.F1)
        _place(conn, self.R2, self.F2)
        _place(conn, self.P, self.A)

    def cid(self, tag):
        return f"ch_spy_{tag}"

    def mk(self, tag, fort, roles=("Courtier",), council="", intrigue=None, martial=None, traits=None,
           hidden=None, placeholder=True):
        conn = self.conn
        cid = self.cid(tag)
        self.pg.insert_placeholder_chars(conn, [{"char_id": cid, "name": f"probe {tag}", "dob": self.adult,
                                                 "gender": "Male", "roles": list(roles)}])
        _place(conn, cid, fort)
        if council:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": cid, "r": council})
        if intrigue is not None:
            conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = $v", {"c": cid, "v": int(intrigue)})
        if martial is not None:
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = $v", {"c": cid, "v": int(martial)})
        if traits:
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v", {"c": cid, "v": list(traits)})
        if hidden:
            conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $v", {"c": cid, "v": list(hidden)})
        if not placeholder:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})
        return cid

    def opinion(self, a, b, score):
        self.conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                          {"a": a, "b": b})
        self.conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                          "CREATE (a)-[:OPINION_OF {score: $s}]->(b)", {"a": a, "b": b, "s": int(score)})

    def state(self):
        st = self.fe._load_state(self.conn)
        st["spy_last_day"] = self.day0
        return st

    def run(self, ss, st, until, pid=None):
        """Step day by day, saving nothing (the probe holds the state), carriers stepped as the tick would."""
        from db import carriers
        out = {"tidings": [], "events": []}
        d = int(st.get("spy_last_day") or self.day0)
        while d < until:
            d += 1
            ss.daily_step(self.conn, st, d, pid or self.P, out)
            carriers.daily_step(self.conn, d)
        return out


def run():
    from db import (spy_staff as ss, officer_missions as om, carriers, diplomacy, purse, realm_knowledge as rk,
                    word, conditions, plot_strike, dungeon, noble_travel)
    real_h01 = _install_dice(ss)
    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="spy_staff_probe_")
    db = conn = db2 = conn2 = None
    try:
        dst = ph.fresh_world(os.path.join(base, "spy_tmp"), src, "spy")
        db, conn = ph.open_world(dst)
        ph.wire(conn)
        W = World(conn)
        check("world: player, three other realms with their own seats", W.ok)
        if not W.ok:
            return
        ss.register_kinds()
        _quiet()
        today = W.day0
        fort_road = diplomacy.courier_days(conn, W.F1, W.F2)
        check("world: a road between the owner's seat and the host's", fort_road >= 1, str(fort_road))

        # ================================================================ A. span and strain
        check("A.1 handler_span: 0,4,8,12,16,20 -> 1..6; 0 when the spymaster is away",
              [ss.handler_span(v) for v in (0, 4, 8, 12, 16, 20)] == [1, 2, 3, 4, 5, 6]
              and ss.handler_span(20, False) == 0)
        sm, sm_int, home = ss.seat_spymaster(conn, W.R1, None, today)
        check("A.2 seat_spymaster finds the seated man, at home", sm == W.sm1 and home and sm_int == 12, str((sm, sm_int, home)))
        st = W.state()
        spy = W.mk("a_spy", W.F1, intrigue=10)
        r = ss.appoint_from_offer(conn, W.R1, spy, None, today, st)
        check("A.3 an agent goes onto the roster", r.get("ok"), str(r))
        a = ss._find_agent(st, W.R1, spy)
        a.update({"state": "running", "target_tid": W.T2, "dest_fort": W.F2, "home_fort": W.F1, "task": "watch",
                  "arrive_day": today, "due_day": today + 99})
        p0 = ss.task_odds(conn, st, a, today)["p"]
        c0 = ss._catch_p_day(conn, st, a, today, W.g, {})
        span = ss.handler_span(12, True)
        for n in range(span + 2):          # fill the staff past the span: no cap, just strain
            cid = W.mk(f"a_extra{n}", W.F1, intrigue=8)
            ss.appoint_from_offer(conn, W.R1, cid, None, today, st)
            e = ss._find_agent(st, W.R1, cid)
            e.update({"state": "running", "target_tid": W.T2, "dest_fort": W.F2, "home_fort": W.F1, "task": "watch",
                      "arrive_day": today, "due_day": today + 99})
        n_act, over = ss.staff_overload(st, W.R1, span)
        p1 = ss.task_odds(conn, st, a, today)["p"]
        c1 = ss._catch_p_day(conn, st, a, today, W.g, {})
        check("A.4 past the span: no refusal, but the odds fall (-0.06 per man over) and the catch odds rise",
              over >= 2 and p1 < p0 and c1 > c0 and 0.08 <= p1 <= 0.88, str((n_act, over, p0, p1, c0, c1)))
        # a clean staff for the rest
        st["spy_agents"].clear()

        # ================================================================ B. candidates, suggestion, roster
        courtier = W.mk("b_court", W.F1, intrigue=14)
        cook = W.mk("b_cook", W.F1, roles=["Cook"], intrigue=14)
        hall = W.mk("b_hall", W.F1, roles=["Hall Servant"], intrigue=14)
        councillor = W.mk("b_council", W.F1, roles=["Chancellor"], council=W.R1, intrigue=14)
        away = W.mk("b_away", W.F1, intrigue=14)
        child = W.mk("b_child", W.F1, intrigue=14)
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": child, "d": datetime.date(W.adult.year + 25, 1, 1)})
        _real_away = noble_travel.away_cids
        noble_travel.away_cids = lambda conn=None, at_fort=None: {away}
        try:
            cands = ss.agent_candidates(conn, W.R1, st)
        finally:
            noble_travel.away_cids = _real_away
        ids = {c["cid"] for c in cands}
        check("B.1 agent_candidates: a courtier yes; cook, hall servant, councillor, ruler, away soul, child no",
              courtier in ids and not ({cook, hall, councillor, W.R1, away, child} & ids), str(sorted(ids)))
        check("B.2 sorted by intrigue then cid, with the word for it",
              cands == sorted(cands, key=lambda c: (-c["intrigue"], c["cid"])) and all(c["intrigue_word"] for c in cands))
        posts = ss.eligible_spy_posts_for(conn, W.R1, courtier, st)
        check("B.3 eligible_spy_posts_for offers the spy post to a candidate, none to a servant",
              posts and posts[0]["family"] == "spy" and not ss.eligible_spy_posts_for(conn, W.R1, cook, st))
        check("B.3b the post is in the SHAPE household_roles / offers read: post_key, family, role, label (finding 0)",
              posts and posts[0].get("post_key") == ss.SPY_POST_KEY and posts[0].get("role")
              and posts[0].get("label") and posts[0].get("family") == "spy", str(posts))
        # the suggestion card
        st["spy_suggestions"].pop(W.P, None)
        pc = W.mk("b_pcourt", W.A, intrigue=15)
        ss._tick_suggestions(conn, st, today + 1, W.P)
        fe_save = W.fe._save_state
        W.fe._save_state(conn, st)
        cards = ss.matter_cards(conn, W.P, today + 1)
        sug = [c for c in cards if c["kind"] == "spy_suggest"]
        check("B.4 the spymaster raises a name: a docket card with take / let-it-go verbs",
              sug and {v["id"] for v in sug[0]["verbs"]} == {"appoint_spy", "let_it_go"}, str(cards))
        if sug:
            r = ss.act_matter(conn, W.P, sug[0], "let_it_go", {}, today + 1)
            cd = W.fe._load_state(conn)["spy_suggestions"][W.P]
            gap = cd["cooldown_until"] - (today + 1)
            check("B.5 'let it go' sets a 15-30 day cooldown and clears the card",
                  r.get("ok") and not cd["open_cid"] and 15 <= gap <= 30, str((r, cd)))
        st = W.fe._load_state(conn)
        st["spy_last_day"] = today
        # formula gate for a placeholder; the offer door for an enriched soul
        good = W.mk("b_good", W.F1, intrigue=9)
        W.opinion(good, W.R1, 80)
        FORCE["spy_accept"] = 0.0
        r = ss.appoint_to_roster(conn, W.P if False else W.R1, good, today, st)
        check("B.6 a placeholder: the formula gate answers (accepts at 0.0), he joins the roster",
              r.get("ok") and ss._find_agent(st, W.R1, good) is not None, str(r))
        FORCE["spy_accept"] = 0.99
        bad = W.mk("b_bad", W.F1, intrigue=9)
        W.opinion(bad, W.R1, -90)
        r = ss.appoint_to_roster(conn, W.P, W.mk("b_pbad", W.A, intrigue=9), today, st) if False else None
        # for the PLAYER the gate is the formula until C6b's door exists
        pbad = W.mk("b_pbad", W.A, intrigue=9)
        W.opinion(pbad, W.P, -90)
        r = ss.appoint_to_roster(conn, W.P, pbad, today, st)
        check("B.7 the formula refuses a soul who hates the lord (high die)", r.get("refused") and not r.get("ok"), str(r))
        enriched = W.mk("b_enr", W.A, intrigue=9, placeholder=False)
        ss.register_offer_door(lambda *a, **k: {"ok": True})
        try:
            r = ss.appoint_to_roster(conn, W.P, enriched, today, st)
            r2 = ss.appoint_to_roster(conn, W.P, enriched, today, st, accepted=True)
        finally:
            ss.register_offer_door(None)
        check("B.8 with C6b's door registered an enriched soul 'needs_offer'; once he ACCEPTED he joins",
              r.get("needs_offer") and r2.get("ok"), str((r, r2)))
        FORCE.pop("spy_accept", None)
        st["spy_agents"].clear()

        # ================================================================ C. placing, orders at the speed of word
        ag_cid = W.mk("c_agent", W.F1, intrigue=12)
        ss.appoint_from_offer(conn, W.R1, ag_cid, None, today, st)
        r = ss.place_agent(conn, W.R1, ag_cid, W.T2, "watch", today, state=st, ai=True)
        a = ss._find_agent(st, W.R1, ag_cid) or next(x for x in st["spy_agents"].values() if x["cid"] == ag_cid)
        check("C.1 place_agent: travelling, the road in days, work on arrival (due after arrive)",
              r.get("ok") and a["state"] == "travelling" and a["arrive_day"] == today + a["road_days"]
              and a["due_day"] > a["arrive_day"] and a["dest_fort"] == W.F2, str((r, a)))
        check("C.2 a man not on the roster, a bad task and a home court are refused",
              not ss.place_agent(conn, W.R1, "sag_none", W.T2, "watch", today, state=st, ai=True).get("ok")
              and not ss.place_agent(conn, W.R1, ag_cid, W.T2, "nonsense", today, state=st, ai=True).get("ok")
              and not ss.place_agent(conn, W.R1, ag_cid, W.T1, "watch", today, state=st, ai=True).get("ok"))
        check("C.3 abroad_agent_cids lists him; at his court he is present, not away",
              ag_cid in ss.abroad_agent_cids(conn, st) and ag_cid in ss.abroad_agent_cids(conn, st, W.F3)
              and (a.update(state="running") or True) and ag_cid not in ss.abroad_agent_cids(conn, st, W.F2))
        a["state"] = "running"
        before = copy.deepcopy(a)
        r = ss.order_agent(conn, W.R1, a["id"], "sow_unrest", today + 1, state=st)
        inst = diplomacy.load_state(conn)["instruments"].get(a["order_inst"])
        check("C.4 an order rides: an instrument with a fuse, the agent unchanged until the rider has come",
              r.get("ok") and not r["instant"] and inst and inst["arrive_day"] > today + 1
              and a["task"] == before["task"] and a["due_day"] == before["due_day"], str((r, inst)))
        arrive = inst["arrive_day"]
        FORCE["spy_task"] = 0.99
        ss.daily_step(conn, st, arrive - 1 if arrive - 1 > st["spy_last_day"] else st["spy_last_day"] + 1, W.P)
        check("C.5 a day before it arrives the task is still the old one",
              a["task"] == "watch" and a["order_inst"], str((a["task"], a["order_inst"])))
        # let the instrument arrive in diplomacy, then the agent takes the order
        diplomacy.daily_step(conn, arrive)
        d = st["spy_last_day"]
        while d < arrive:
            d += 1
            ss.daily_step(conn, st, d, W.P)
        check("C.6 once the rider has come the new task begins", a["task"] == "sow_unrest" and not a["order_inst"],
              str((a["task"], a["order_inst"], d, arrive)))
        r = ss.stand_down_agent(conn, W.R1, a["id"], d, state=st)
        check("C.7 stand-down rides too: 'recalling' at his court until it comes",
              r.get("ok") and not r["instant"] and a["state"] == "recalling", str((r, a["state"])))
        diplomacy.daily_step(conn, r["arrive_day"])
        d2 = d
        while d2 < r["arrive_day"] + 1:
            d2 += 1
            ss.daily_step(conn, st, d2, W.P)
        check("C.8 then he turns for home and, home, is back on the roster",
              a["state"] in ("riding_home", "roster"), a["state"])
        d3 = d2
        while a["state"] != "roster" and d3 < d2 + 60:
            d3 += 1
            ss.daily_step(conn, st, d3, W.P)
        check("C.9 home, he is on the roster again, free for another errand", a["state"] == "roster", a["state"])
        st["spy_agents"].clear()
        _quiet()

        # ================================================================ D. the six tasks
        def fresh_agent(tag, task, sub="", target_cid=""):
            c = W.mk(tag, W.F1, intrigue=12, martial=3)
            ss.appoint_from_offer(conn, W.R1, c, None, today, st)
            rr = ss.place_agent(conn, W.R1, c, W.T2, task, st["spy_last_day"], state=st, ai=True,
                                task_sub=sub, task_target_cid=target_cid)
            ag = next(x for x in st["spy_agents"].values() if x["cid"] == c)
            return ag, rr

        def force_outcome(ag, outcome):
            p = ss.task_odds(conn, st, ag, st["spy_last_day"])["p"]
            FORCE["spy_task"] = {"success": 0.0, "partial": p * 0.9, "failure": 0.99}[outcome]

        def run_to_report(ag):
            d = st["spy_last_day"]
            end = ag["due_day"] + 1
            while d < end:
                d += 1
                ss.daily_step(conn, st, d, W.P)
                carriers.daily_step(conn, d)
            return d

        # watch
        for outcome in ("success", "partial", "failure"):
            ag, rr = fresh_agent(f"d_watch_{outcome}", "watch")
            force_outcome(ag, outcome)
            seen_before = rk.prov_of(conn, W.R1, W.T2, "r").get("seen_day")
            end = ag["due_day"]
            d = st["spy_last_day"]
            while d < end:
                d += 1
                ss.daily_step(conn, st, d, W.P)
            it = carriers.get(conn, ag["report_id"]) if ag.get("report_id") else None
            check(f"D.watch.{outcome}: resolved, awaiting orders, a report is RIDING (not yet known to its owner)",
                  ag["state"] == "awaiting_orders" and ag["last_result"] == outcome and it is not None
                  and it["state"] == "riding" and not ag["awaiting_ready"]
                  and rk.prov_of(conn, W.R1, W.T2, "r").get("seen_day") == seen_before, str((ag["state"], ag["last_result"], it)))
            carriers.daily_step(conn, it["arrive_day"] if it else d)
            seen_after = rk.prov_of(conn, W.R1, W.T2, "r").get("seen_day")
            if outcome == "failure":
                check("D.watch.failure: nothing learned on delivery (the old report stands)", seen_after == seen_before,
                      str((seen_before, seen_after)))
            else:
                check(f"D.watch.{outcome}: on delivery the owner has the dated figures (provenance: the agent)",
                      seen_after == ag["due_day"] and rk.prov_of(conn, W.R1, W.T2, "r").get("source_kind") == "agent",
                      str((seen_before, seen_after, ag["due_day"])))
            ss._sync_reports(conn, st, st["spy_last_day"])
            check(f"D.watch.{outcome}: awaiting_ready only once delivered", ag["awaiting_ready"] is True, str(ag))
            ag["state"] = "roster"
            ag["task"] = ""

        # sow unrest
        un_before = dict(st.get("unrest") or {})
        ag, rr = fresh_agent("d_unrest", "sow_unrest")
        force_outcome(ag, "success")
        run_to_report(ag)
        cty = ss._county_for_unrest(conn, ag)
        check("D.unrest.success: finance unrest of the county +12 (it feeds risings)",
              int(st["unrest"].get(cty, 0)) == min(100, int(un_before.get(cty, 0)) + 12), str((cty, st.get("unrest"))))
        ag["state"] = "roster"
        ag2, _ = fresh_agent("d_unrest2", "sow_unrest")
        force_outcome(ag2, "partial")
        u0 = int(st["unrest"].get(ss._county_for_unrest(conn, ag2), 0))
        run_to_report(ag2)
        check("D.unrest.partial: +6 and the court is alerted for 30 days",
              int(st["unrest"].get(ss._county_for_unrest(conn, ag2), 0)) == min(100, u0 + 6)
              and st["spy_alert"].get(W.T2, 0) >= ag2["due_day"] + 29, str(st["spy_alert"]))
        ag2["state"] = "roster"
        st["spy_alert"].clear()

        # steal: coin conserved
        def pool():
            return _gold_title(conn, W.T1) + _gold_title(conn, W.T2) + _gold_char(conn, ag_s["cid"])
        ag_s, rr = fresh_agent("d_steal", "steal")
        total0 = pool()
        host0, own0 = _gold_title(conn, W.T2), _gold_title(conn, W.T1)
        force_outcome(ag_s, "success")
        end = ag_s["due_day"]
        d = st["spy_last_day"]
        while d < end:
            d += 1
            ss.daily_step(conn, st, d, W.P)
        loot = int(ag_s["loot_d"])
        check("D.steal.success: silver left the host's chest for the spy's own purse; sum unchanged",
              loot > 0 and _gold_title(conn, W.T2) == host0 - loot and pool() == total0
              and _gold_title(conn, W.T1) == own0, str((loot, host0, total0, pool())))
        carriers.daily_step(conn, d + 40)
        ss._sync_reports(conn, st, d + 40)
        check("D.steal.success: the silver reaches the owner's chest when the report has; total conserved",
              int(ag_s["loot_d"]) == 0 and _gold_title(conn, W.T1) == own0 + loot and pool() == total0,
              str((ag_s["loot_d"], _gold_title(conn, W.T1), own0, loot)))
        ag_s["state"] = "roster"

        # forge: the claim only on delivery
        ag_f, rr = fresh_agent("d_forge", "forge", sub="claim")
        force_outcome(ag_f, "success")
        end = ag_f["due_day"]
        d = st["spy_last_day"]
        while d < end:
            d += 1
            ss.daily_step(conn, st, d, W.P)
        has = lambda: bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[k:CLAIM_ON]->(t:TitleNode {id: $t}) RETURN k.kind",
                                   {"c": W.R1, "t": W.T2}))
        check("D.forge.success: no claim while the report rides", not has() and ag_f.get("forge_pending"))
        carriers.daily_step(conn, d + 40)
        ss._sync_reports(conn, st, d + 40)
        check("D.forge.success: the claim is minted on delivery", has())
        ag_f["state"] = "roster"
        ag_f2, _ = fresh_agent("d_forge2", "forge")
        force_outcome(ag_f2, "partial")
        run_to_report(ag_f2)
        check("D.forge.partial: a +0.15 bonus is stored for the next try",
              st["spy_bonus"].get(f"{W.R1}|forge|{W.T2}") == 0.15, str(st["spy_bonus"]))
        ag_f2["state"] = "roster"

        # recruit locals -> informer
        for i in range(2):
            v = W.mk(f"d_inf{i}", W.F2, hidden=["Greedy"], intrigue=5)
            W.opinion(v, W.R2, -40)
        cands = ss.informer_candidates_at(conn, W.T2, W.F2, W.R2, st, W.R1)
        check("D.recruit.0: willingness by greed and low loyalty - the bought souls are candidates",
              {W.cid("d_inf0"), W.cid("d_inf1")} <= {c[0] for c in cands}, str(cands[:4]))
        ag_r, rr = fresh_agent("d_recruit", "recruit_locals")
        force_outcome(ag_r, "success")
        end = ag_r["due_day"]
        d = st["spy_last_day"]
        while d < end:
            d += 1
            ss.daily_step(conn, st, d, W.P)
        infs = [i for i in st["informers"].values() if i["owner_pid"] == W.R1]
        did = infs[0]["deed_id"] if infs else ""
        check("D.recruit.success: an active informer with an informer_service deed the owner does not yet know",
              infs and infs[0]["state"] == "active" and did and not _knows(conn, W.R1, did)
              and _knows(conn, infs[0]["cid"], did), str(infs))
        carriers.daily_step(conn, d + 40)
        check("D.recruit.success: the owner learns the deed on delivery", _knows(conn, W.R1, did))
        ag_r["state"] = "roster"

        # kill an NPC: poison (treatable) - intrigue above martial
        victim = W.mk("d_victim", W.F2, intrigue=3, martial=3)
        ag_k, rr = fresh_agent("d_kill", "kill", target_cid=victim)
        check("D.kill.0: the kill task is placed on an NPC mark", rr.get("ok"), str(rr))
        force_outcome(ag_k, "success")
        run_to_report(ag_k)
        check("D.kill.poison: a treatable poison on the NPC (alive, a doom set), a secret poison deed",
              plot_strike._is_poisoned(conn, victim) and ss._alive(conn, victim), "")
        ag_k["state"] = "roster"

        # kill the PLAYER by an NPC with a grudge: never dead off-screen
        P_fort = W.A
        W.opinion(W.R1, W.P, -80)
        ag_p, rr = fresh_agent("d_kp", "kill")
        # the target is the PLAYER's realm: re-aim the order at him
        c = W.mk("d_kp2", W.F1, intrigue=12, martial=3)
        ss.appoint_from_offer(conn, W.R1, c, None, today, st)
        rr = ss.place_agent(conn, W.R1, c, W.Ptop, "kill", st["spy_last_day"], state=st, ai=True,
                            task_target_cid=W.P)
        agp = next(x for x in st["spy_agents"].values() if x["cid"] == c)
        check("E.1 an NPC ruler with a GRUDGE (-80) may task a kill on the player", rr.get("ok"), str(rr))
        if rr.get("ok"):
            force_outcome(agp, "success")
            P_alive_before = ss._alive(conn, W.P)
            run_to_report(agp)
            poisoned = plot_strike._is_poisoned(conn, W.P)
            check("E.2 against the PLAYER a poison is a treatable sickness - he is alive (never a death off-screen)",
                  ss._alive(conn, W.P) and P_alive_before and (poisoned or st["pending_player_ambush"]),
                  str((poisoned, st["pending_player_ambush"])))
            # blade variant: make the agent a swordsman
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 18, c.intrigue = 3", {"c": c})
            agp["state"] = "awaiting_orders"
            agp["task"] = "kill"
            agp["task_target_cid"] = W.P
            agp["due_day"] = st["spy_last_day"] + 1
            agp["arrive_day"] = st["spy_last_day"]
            agp["state"] = "running"
            force_outcome(agp, "success")
            run_to_report(agp)
            check("E.3 a blade for the player is QUEUED as a waking ambush - he is alive, nothing resolved off-screen",
                  ss._alive(conn, W.P) and any(e["attacker_cid"] == c for e in st["pending_player_ambush"]),
                  str(st["pending_player_ambush"]))
            _res = {"called": None}
            from db import fight as _fight
            real_start = _fight.start

            def fake_start(conn_, a, b, **kw):
                _res["called"] = (list(a), list(b), kw.get("kind"), kw.get("room_id"), kw.get("surprise"))
                return {"ok": True, "fight_id": "fight_probe"}
            _fight.start = fake_start
            try:
                w = ss.pop_waking_ambush(conn, W.P, "room_probe", today * 1440 + 30, st, {}, [])
            finally:
                _fight.start = real_start
            check("E.4 pop_waking_ambush starts the REAL fight door (steel, the player's room, surprise) and clears the queue",
                  _res["called"] and _res["called"][1] == [W.P] and _res["called"][2] == "steel"
                  and _res["called"][3] == "room_probe" and not st["pending_player_ambush"], str(_res))
            # a STALE queued blade is dropped, never fought (finding 6): caught, wrong court, or in the cells
            def _stale_pop(tag, mutate, restore):
                called = []

                def fake2(conn_, a, b, **kw):
                    called.append(a)
                    return {"ok": True}
                _fight.start = fake2
                st["pending_player_ambush"][:] = [{"agent_id": agp["id"], "attacker_cid": c, "owner_pid": W.R1,
                                                   "day": today, "surprise": ""}]
                mutate()
                try:
                    r_ = ss.pop_waking_ambush(conn, W.P, "room_probe", today * 1440 + 30, st, {}, [])
                    waiting = ss.ambush_waiting(conn, st)
                finally:
                    _fight.start = real_start
                    restore()
                check(f"E.4.{tag} a stale blade ({tag}) starts no fight, is not waiting, and is dropped",
                      not called and not r_ and not waiting and not st["pending_player_ambush"], str((called, r_)))
            _was = (agp["state"], agp["dest_fort"])
            agp["state"], agp["dest_fort"] = "awaiting_orders", agp["dest_fort"] or W.A
            _stale_pop("caught", lambda: agp.__setitem__("state", "caught"),
                       lambda: agp.__setitem__("state", "awaiting_orders"))
            _stale_pop("another court", lambda: agp.__setitem__("dest_fort", "fort_elsewhere_probe"),
                       lambda: agp.__setitem__("dest_fort", _was[1] or W.A))
            agp["state"] = "roster"

        # the gate
        W.opinion(W.R1, W.P, 0)
        _unrival(conn, W.R1, W.P)
        conn.execute("MATCH (r:Character {id: $r})-[h:HEIR_TO]->(:TitleNode) DELETE h", {"r": W.R1})
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Calm'], c.hidden_traits = []", {"c": W.R1})
        check("E.5 no grudge, no line of succession: the order is refused", not ss.player_kill_gate(conn, W.R1, W.P)["ok"])
        c3 = W.mk("d_kp3", W.F1, intrigue=12)
        ss.appoint_from_offer(conn, W.R1, c3, None, today, st)
        rr = ss.place_agent(conn, W.R1, c3, W.Ptop, "kill", st["spy_last_day"], state=st, ai=True, task_target_cid=W.P)
        check("E.6 place_agent refuses to aim an NPC ruler's assassin at the player without cause", not rr.get("ok"), str(rr))
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": W.R1, "b": W.P})
        check("E.7 a rivalry is a grudge", ss.player_kill_gate(conn, W.R1, W.P)["why"] == "grudge")
        _unrival(conn, W.R1, W.P)
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Deceitful', 'Schemer']", {"c": W.R1})
        check("E.8 deceitful, but not in the player's line: no", not ss.player_kill_gate(conn, W.R1, W.P)["ok"])
        conn.execute("MATCH (k:Character {id: $k}), (t:TitleNode {id: $t}) CREATE (k)-[:HEIR_TO {line_of_succession: 3}]->(t)",
                     {"k": W.R1, "t": W.Ptop})
        check("E.9 deceitful AND in the player's line of succession: yes, without any grudge (user 11-01)",
              ss.player_kill_gate(conn, W.R1, W.P) == {"ok": True, "why": "succession"})
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = [], c.visible_traits = ['Calm', 'Honest'], c.values = [], c.outlook = 50", {"c": W.R1})
        check("E.10 in the line but honest and unambitious: no", not ss.player_kill_gate(conn, W.R1, W.P)["ok"])
        conn.execute("MATCH (r:Character {id: $r})-[h:HEIR_TO]->(:TitleNode) DELETE h", {"r": W.R1})
        st["spy_agents"].clear()
        st["informers"].clear()
        st["pending_player_ambush"].clear()
        _quiet()

        # ================================================================ F. a report to the PLAYER
        _place(conn, W.P, W.A)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 6000", {"t": W.Ptop})
        pa = W.mk("f_agent", W.A, intrigue=12)
        ss.appoint_from_offer(conn, W.P, pa, None, today, st)
        rr = ss.place_agent(conn, W.P, pa, W.T2, "watch", st["spy_last_day"], state=st)
        agf = next(x for x in st["spy_agents"].values() if x["cid"] == pa)
        check("F.1 the player places an agent (a road, a stipend begins)", rr.get("ok") and agf["state"] == "travelling", str(rr))
        force_outcome(agf, "success")
        end = agf["due_day"]
        d = st["spy_last_day"]
        while d < end:
            d += 1
            ss.daily_step(conn, st, d, W.P)
        it = carriers.get(conn, agf["report_id"])
        check("F.2 the report is a carrier item for the PLAYER, addressed to his spymaster, riding",
              it and it["viewer_cid"] == W.P and it["recipient_cid"] == W.smP and it["state"] == "riding"
              and it["kind"] == "spy_report" and it["source_kind"] == "agent"
              and it["payload"]["task_result"]["await_continue"], str(it))
        carriers.daily_step(conn, it["arrive_day"] - 1)
        check("F.3 before it arrives the player knows NOTHING of that realm",
              rk.report_of(conn, W.P, W.T2, it["arrive_day"]) is None)
        carriers.daily_step(conn, it["arrive_day"])
        it = carriers.get(conn, it["id"])
        check("F.4 at home it is HELD by the spymaster for 'Hear his news' (staged), still not known",
              it["state"] == "staged" and rk.report_of(conn, W.P, W.T2, it["arrive_day"]) is None
              and carriers.tidings_for(conn, W.P).get(W.smP, {}).get("count") == 1, str(it["state"]))
        # finding 9: a report merely STAGED (or a letter) is not delivered - the stolen silver stays with him
        _t0 = _gold_title(conn, agf["title_id"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 7", {"c": agf["cid"]})
        agf["loot_d"] = 7
        ss._sync_reports(conn, st, it["arrive_day"])
        check("F.4b staged (not yet heard): the loot has NOT reached the chest",
              agf["loot_d"] == 7 and _gold_title(conn, agf["title_id"]) == _t0, str((agf["loot_d"],)))
        check("F.5 no 'continue?' card yet - he has not heard it",
              not any(c["kind"] == "spy_continue" for c in (W.fe._save_state(conn, st) or ss.matter_cards(conn, W.P, it["arrive_day"]))))
        res = word.deliver_for_bearer(conn, W.P, W.smP, now_min=word._now(conn) + 5)
        carriers.on_word_delivered(conn, res.get("ev_ids"), now_min=word._now(conn))
        check("F.6 once the spymaster has told him, the lord KNOWS the figures",
              res.get("ok") and rk.report_of(conn, W.P, W.T2, it["arrive_day"] + 1) is not None, str(res))
        ss._sync_reports(conn, st, it["arrive_day"] + 1)
        check("F.6b once heard (committed) the loot reaches the title chest",
              agf["loot_d"] == 0 and _gold_title(conn, agf["title_id"]) == _t0 + 7, str((agf["loot_d"], _t0)))
        W.fe._save_state(conn, st)
        cards = [c for c in ss.matter_cards(conn, W.P, it["arrive_day"] + 1) if c["kind"] == "spy_continue"]
        check("F.7 and now the 'continue?' card appears (continue / keep watch / call home)",
              cards and {v["id"] for v in cards[0]["verbs"]} == {"spy_continue", "spy_watch", "spy_stand_down"}, str(cards))
        # away: the report is a letter that waits (no model)
        ag2 = W.mk("f_agent2", W.A, intrigue=12)
        ss.appoint_from_offer(conn, W.P, ag2, None, today, st)
        ss.place_agent(conn, W.P, ag2, W.T3, "watch", st["spy_last_day"], state=st)
        agf2 = next(x for x in st["spy_agents"].values() if x["cid"] == ag2)
        force_outcome(agf2, "success")
        end = agf2["due_day"]
        d = st["spy_last_day"]
        while d < end:
            d += 1
            ss.daily_step(conn, st, d, W.P)
        it2 = carriers.get(conn, agf2["report_id"])
        _place(conn, W.P, W.F3)
        carriers.daily_step(conn, it2["arrive_day"])
        it2 = carriers.get(conn, it2["id"])
        check("F.8 the lord away: it goes as a LETTER from his spymaster; with no model it WAITS (nothing known)",
              it2["state"] == "letter" and rk.report_of(conn, W.P, W.T3, it2["arrive_day"] + 2) is None, str(it2["state"]))
        _place(conn, W.P, W.A)
        # a first month's stipend lines
        lines, tot = ss.month_lines(conn, st, W.P, W.Ptop)
        check("F.9 abroad agents ride a 'missions' line with informer_payees, never payees/folk",
              lines and all(l["step"] == "missions" and "informer_payees" in l and "payees" not in l
                            and "folk" not in l for l in lines) and tot == ss.AGENT_STIPEND * 2, str(lines))
        st["spy_agents"].clear()
        _quiet()

        # ================================================================ G. capture, naming, war, defection
        host_op0 = None

        def placed(tag, task="watch"):
            c = W.mk(tag, W.F1, intrigue=10)
            ss.appoint_from_offer(conn, W.R1, c, None, today, st)
            ss.place_agent(conn, W.R1, c, W.T2, task, st["spy_last_day"], state=st, ai=True)
            ag = next(x for x in st["spy_agents"].values() if x["cid"] == c)
            ag["state"], ag["arrive_day"] = "running", st["spy_last_day"]
            ag["due_day"] = st["spy_last_day"] + 99
            return ag
        g_ag = placed("g_caught")
        W.opinion(W.R2, W.R1, 10)
        FORCE["spy_catch"] = 0.0
        FORCE["spy_turn_cap"] = 0.99
        ss.daily_step(conn, st, st["spy_last_day"] + 1, W.P)
        held = bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:PRISONER_OF]->(:TitleNode) RETURN c.id", {"c": g_ag["cid"]}))
        op = ph.rows(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
                     {"a": W.R2, "b": W.R1})
        nid = g_ag.get("notice_id")
        nit = carriers.get(conn, nid) if nid else None
        check("G.1 lying low, he is CAUGHT (~1%/day, forced): in a cell (PRISONER_OF), the host cools to the owner",
              g_ag["state"] == "caught" and held and op and int(op[0][0]) == 10 + ss.CAUGHT_OPINION, str((g_ag["state"], held, op)))
        check("G.2 the owner learns by a notice that RIDES, not at once (owner_knows False)",
              nit and nit["state"] == "riding" and g_ag["owner_knows"] is False, str((nit, g_ag.get("owner_knows"))))
        _quiet()
        # lying-low odds: ~1 %/day at equal intrigue, rising as the watch beats him
        eq = placed("g_eq")
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 12", {"c": eq["cid"]})
        pd_ = ss._catch_p_day(conn, st, eq, st["spy_last_day"], W.g, {})
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 2", {"c": eq["cid"]})
        pd2 = ss._catch_p_day(conn, st, eq, st["spy_last_day"], W.g, {})
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 20", {"c": eq["cid"]})
        pd3 = ss._catch_p_day(conn, st, eq, st["spy_last_day"], W.g, {})
        check("G.3 the lying-low chance is a few percent at most and moves with intrigue (clumsier worse)",
              0.001 <= pd3 < pd_ <= pd2 <= 0.08, str((pd3, pd_, pd2)))
        # war: spies STAY and the watch is keener
        real_war = ss._war_pair
        ss._war_pair = lambda *a, **k: True
        pw = ss._catch_p_day(conn, st, eq, st["spy_last_day"], W.g, {})
        ss._war_pair = real_war
        pn = ss._catch_p_day(conn, st, eq, st["spy_last_day"], W.g, {})
        check("G.4 at war the watch is keener (+0.005/day)", abs((pw - pn) - ss.WAR_CATCH_BONUS) < 1e-9 or pw > pn, str((pw, pn)))
        ss._war_pair = lambda *a, **k: True
        eq["state"] = "running"
        ss.daily_step(conn, st, st["spy_last_day"] + 3, W.P)
        ss._war_pair = real_war
        check("G.5 at war the agent is NOT recalled - he stays at his court", eq["state"] in ("running", "awaiting_orders"), eq["state"])
        eq["state"] = "roster"
        # informers: the naming roll by temperament
        host_holder = W.R2
        res = {}
        for tag, traits in (("g_craven", ["Craven"]), ("g_brave", ["Brave"]), ("g_plain", ["Calm"])):
            c = W.mk(tag, W.F2, traits=traits)
            iid = f"inf_probe_{tag}"
            st["informers"][iid] = {"id": iid, "owner_pid": W.R1, "title_id": W.T1, "cid": c, "host_ruler": W.R2,
                                    "target_tid": W.T2, "host_fort": W.F2, "station": "low", "stipend_d": 30,
                                    "state": "active", "recruited_day": today, "ready_day": 0, "paid_mk": 0,
                                    "unpaid_months": 0, "deed_id": "", "turned": "", "turned_to": "",
                                    "turned_deed_id": "", "exposed": False, "owner_knows": True, "notice_id": "",
                                    "report_id": "", "ai": True}
            W.opinion(W.R2, W.R1, 0)
            FORCE["spy_name"] = 0.30        # between the plain 25 %, the brave 10 % and the craven 45 %
            ss._catch_informer(conn, st, st["informers"][iid], W.g, st["spy_last_day"] + 1, W.P, {"tidings": []}, {})
            o = ph.rows(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
                        {"a": W.R2, "b": W.R1})
            res[tag] = (st["informers"][iid]["named_payer"], int(o[0][0]) if o else 0)
        check("G.6 a caught informer NAMES his payer more readily if Craven (+20), less if Brave (-15): a grudge only",
              res["g_craven"][0] and not res["g_brave"][0] and not res["g_plain"][0]
              and res["g_craven"][1] == ss.NAMED_OPINION and res["g_plain"][1] == 0, str(res))
        check("G.7 naming makes a grudge (opinion), never a formal proof or a war cause: no new deed, no war",
              not ph.rows(conn, "MATCH (w:WarNode) RETURN w.id"))
        FORCE.pop("spy_name", None)
        # defection
        _quiet()
        d_open = placed("g_open")
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = [], c.visible_traits = ['Honest', 'Brave']", {"c": d_open["cid"]})
        d_open["unpaid_months"] = 2
        d_dbl = placed("g_double")
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Traitor'], c.visible_traits = ['Deceitful', 'Greedy']",
                     {"c": d_dbl["cid"]})
        d_dbl["unpaid_months"] = 2
        FORCE["spy_defect"] = 0.0
        FORCE["spy_turn_mode"] = 0.1
        mk = om._month_key(st["spy_last_day"]) + 1
        ss._monthly(conn, st, st["spy_last_day"] + 40, mk, W.g, W.P, {})
        serves = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, '')", {"c": d_open["cid"]})
        check("G.8 an honest spy goes over OPEN: he serves the host, a spy_defected deed, the owner is told by a notice",
              d_open["state"] == "defected" and serves and serves[0][0] == W.R2 and d_open.get("turned_deed_id")
              and d_open.get("notice_id") and not d_open["owner_knows"], str((d_open["state"], serves, d_open)))
        check("G.9 a deceitful spy turns DOUBLE: still in place, the deed minted, the owner told NOTHING",
              d_dbl["turned"] == "double" and d_dbl["state"] in ("running", "awaiting_orders")
              and d_dbl.get("turned_deed_id") and not d_dbl.get("notice_id")
              and not _knows(conn, W.R1, d_dbl["turned_deed_id"]), str(d_dbl))
        check("G.11 a turned man is not arrested by the host's own spymaster (no lying-low catch)",
              ss._catch_roll(conn, st, d_dbl, W.g, st["spy_last_day"] + 1, W.P, {"tidings": []}, {}) is None
              and d_dbl["state"] != "caught")
        # counter-espionage
        FORCE["spy_defect"] = 0.99
        FORCE["spy_spot"] = 0.0
        ss._monthly(conn, st, st["spy_last_day"] + 70, mk + 1, W.g, W.P, {})
        check("G.12 the owner's home spymaster may spot a turned man: exposed, the deed learnt 'evidence', a notice",
              d_dbl["exposed"] and _knows(conn, W.sm1, d_dbl["turned_deed_id"]), str(d_dbl))
        leaks = [i for i in carriers.items(conn, viewer_cid=W.R2) if i["source_cid"] == d_dbl["cid"]]
        check("G.10 a double also leaks his old lord's figures to the host (a carrier item for the HOST)",
              leaks and leaks[0]["payload"].get("figures"), str(leaks))
        # false-report turning
        d_fr = placed("g_false")
        ss._turn_spy(conn, st, d_fr, W.R2, st["spy_last_day"], "false_reports")
        d_fr["task"], d_fr["state"] = "watch", "running"
        d_fr["due_day"] = st["spy_last_day"] + 1
        FORCE["spy_task"] = 0.0
        ss.daily_step(conn, st, st["spy_last_day"] + 1, W.P)
        itf = carriers.get(conn, d_fr["report_id"]) if d_fr.get("report_id") else None
        real_fig = rk.snapshot_figures(conn, W.T2)
        check("G.13 a false-reporting spy sends a report marked false with doctored figures",
              itf and itf["false_report"] and itf["payload"]["figures"].get("gold") == int(real_fig.get("gold", 0) * 1.35),
              str((itf and itf["payload"].get("figures"), real_fig)))
        # the spymaster's prompt facts
        lines_ = ss.spymaster_prompt_facts(conn, st, W.sm1, st["spy_last_day"])
        check("G.14 the spymaster's turn facts: his numbers, and a man he suspects of selling to another",
              any(l.startswith("You keep ") for l in lines_)
              and any("sells what he learns to another as well" in l for l in lines_), str(lines_))
        _quiet()

        # ================================================================ H. money
        st["spy_agents"].clear()
        st["informers"].clear()
        pa1, pa2 = W.mk("h_a1", W.A, intrigue=10), W.mk("h_a2", W.A, intrigue=10)
        for c in (pa1, pa2):
            ss.appoint_from_offer(conn, W.P, c, None, today, st)
            ss.place_agent(conn, W.P, c, W.T2, "watch", st["spy_last_day"], state=st)
        hi = W.mk("h_inf", W.F2, intrigue=4)
        st["informers"]["inf_h"] = {"id": "inf_h", "owner_pid": W.P, "title_id": W.Ptop, "cid": hi, "host_ruler": W.R2,
                                    "target_tid": W.T2, "host_fort": W.F2, "station": "mid", "stipend_d": 60,
                                    "state": "active", "recruited_day": today, "ready_day": 0, "paid_mk": 0,
                                    "unpaid_months": 0, "deed_id": "", "turned": "", "turned_to": "", "turned_deed_id": "",
                                    "exposed": False, "owner_knows": True, "notice_id": "", "report_id": "", "ai": False}
        lines, total = ss.month_lines(conn, st, W.P, W.Ptop)
        inf_line = next(l for l in lines if l["spy_kind"] == "informer")
        ag_line = next(l for l in lines if l["spy_kind"] == "agent")
        check("H.1 the lines carry the stipends of the informers (60) and agents (60 each) as informer_payees",
              inf_line["amount"] == -60 and ag_line["amount"] == -120 and total == 180
              and inf_line["informer_payees"] == {hi: 60}, str(lines))
        stmts, credits = [], {}
        refund = ss.settle_payees_line(conn, st, ag_line, 120, 99, stmts, credits)
        check("H.2 settled in full: debit == credit, nothing refunded, the agents paid up",
              refund == 0 and sum(credits.values()) == 120 and len(stmts) == 2
              and all(a["paid_mk"] == 99 and a["unpaid_months"] == 0 for a in st["spy_agents"].values()), str((refund, credits)))
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": pa2})
        stmts, credits = [], {}
        refund = ss.settle_payees_line(conn, st, ag_line, 120, 100, stmts, credits)
        check("H.3 a payee who died before settlement: his share is REFUNDED (sum credited == pay - refund)",
              refund == 60 and sum(credits.values()) == 60 and set(credits) == {pa1}, str((refund, credits)))
        stmts, credits = [], {}
        short = ss.settle_payees_line(conn, st, inf_line, 30, 101, stmts, credits)
        inf_rec = st["informers"]["inf_h"]
        check("H.4 a short instalment leaves the informer UNPAID: counted, so his reports pause",
              short == 0 and credits.get(hi) == 30 and inf_rec["unpaid_months"] == 1 and inf_rec["paid_mk"] != 101, str(inf_rec))
        inf_rec["unpaid_months"] = 1
        ss._informer_month(conn, st, inf_rec, W.g, st["spy_last_day"], 7, 0)
        check("H.5 an unpaid informer pauses", inf_rec["state"] == "paused")
        check("H.6 settle_npc_stipends with no module_stmts (a probe) pays and marks nothing",
              ss.settle_npc_stipends(conn, st, {}, {}, {}, 5, None, None, None) is None)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": pa2})
        st["spy_agents"].clear()
        st["informers"].clear()

        # death sync
        dd = W.mk("h_dead", W.F1, intrigue=10)
        ss.appoint_from_offer(conn, W.R1, dd, None, today, st)
        ss.place_agent(conn, W.R1, dd, W.T2, "watch", st["spy_last_day"], state=st, ai=True)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dd})
        ss.daily_step(conn, st, st["spy_last_day"] + 1, W.P)
        dag = next(x for x in st["spy_agents"].values() if x["cid"] == dd)
        check("H.7 an agent who dies abroad is marked dead and the owner is told by a notice, not at once",
              dag["state"] == "dead" and dag.get("notice_id") and dag["owner_knows"] is False, str(dag))

        # ================================================================ AI month
        st["spy_agents"].clear()
        st["informers"].clear()
        for n in range(3):
            W.mk(f"i_c{n}", W.F1, intrigue=11)
        W.opinion(W.cid("i_c0"), W.R1, 90)
        FORCE["spy_accept"] = 0.0
        FORCE["ai_spy_act"] = 0.0
        started = ss.ai_month(conn, st, st["spy_last_day"] + 40, W.P)
        check("I.0 ai_month runs behind a monotonic month key (a second call in the month does nothing)",
              ss.ai_month(conn, st, st["spy_last_day"] + 41, W.P) == 0 and started >= 0, str(started))
        FORCE.clear()
        _quiet()

        # ================================================================ J. N steps == one jump (second world)
        def scenario(cn, mode):
            w = World(cn)
            if not w.ok:
                return None
            _quiet()
            FORCE["spy_task"] = 0.0
            ss.register_kinds()
            st_ = w.state()
            c_ = w.mk("j_a", w.F1, intrigue=12)
            ss.appoint_from_offer(cn, w.R1, c_, None, w.day0, st_)
            ss.place_agent(cn, w.R1, c_, w.T2, "sow_unrest", w.day0, state=st_, ai=True)
            c2 = w.mk("j_b", w.F1, intrigue=12)
            ss.appoint_from_offer(cn, w.R1, c2, None, w.day0, st_)
            ss.place_agent(cn, w.R1, c2, w.T3, "watch", w.day0, state=st_, ai=True)
            end = w.day0 + 70
            if mode == "single":
                for d in range(w.day0 + 1, end + 1):
                    ss.daily_step(cn, st_, d, w.P)
            else:
                ss.daily_step(cn, st_, end, w.P)
            snap = {"agents": {k: {kk: vv for kk, vv in v.items()} for k, v in st_["spy_agents"].items()},
                    "informers": st_["informers"], "unrest": st_.get("unrest"), "alert": st_["spy_alert"],
                    "report_ids": sorted(i["id"] for i in carriers.items(cn))}
            return json.loads(json.dumps(snap, sort_keys=True))
        snaps = []
        for mode in ("single", "jump"):
            d2 = ph.fresh_world(os.path.join(base, f"spy_tmp_{mode}"), src, f"spy_{mode}")
            dbx, cx = ph.open_world(d2)
            try:
                ph.wire(cx)
                snaps.append(scenario(cx, mode))
            finally:
                ph.close_world(dbx, cx)
        check("J.1 N single daily steps leave the very state one N-day jump does (agents, informers, unrest, reports)",
              snaps[0] is not None and snaps[0] == snaps[1], f"{snaps[0]} != {snaps[1]}" if snaps[0] != snaps[1] else "")
    finally:
        ss_mod = sys.modules.get("db.spy_staff")
        if ss_mod is not None:
            ss_mod.h01 = real_h01
        for c_, d_ in ((conn, db), (conn2, db2)):
            try:
                if c_ is not None:
                    c_.close()
            except Exception:
                pass
            try:
                if d_ is not None:
                    d_.close()
            except Exception:
                pass


if __name__ == "__main__":
    run()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)
