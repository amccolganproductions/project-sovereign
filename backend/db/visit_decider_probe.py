"""
visit_decider_probe.py - ruler-to-ruler trips are letter-first Visits
(VISITS & LETTERS epic, phase 7b, user decision D1). Offline, on a COPY of the
world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe visit_decider_probe

  A  the opening roads: the seed runs ONCE, makes 2-4 AGREED visits with near
     days, is deterministic, and touches neither the player nor a post letter
  B  the random decider (noble_travel.daily_pass): a ruler's pick of another
     ruler's SEAT is a proposal (a visits.py record + an instrument), NOT a
     journey; an errand, and a non-ruler kin, still depart at once; a pick
     that would end under the PLAYER's roof does neither; the departure cap
     never silences a proposal and still bounds the immediate trips
  C  the host's answer on arrival (visits.npc_answer, the one rule): yes ->
     agreed -> rides on its day as a real public train (start_visit) -> staying
  D  no -> declined; a refused guest may come anyway by the server rule
     (NPC<->NPC), unbidden and agreed; "another time" is countered by a reply
     instrument and settled within MAX_ROUNDS
  E  budgets: the weekly visit budget holds in both lanes; visit_reason and
     decide() propose only to rulers' seats, never to or from the player
  F  no post_engine ltr_* letter, and no visit involving the player, was made
     by any NPC<->NPC path
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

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


def ltr_count(conn):
    return rows(conn, "MATCH (i:ItemNode) WHERE i.id STARTS WITH 'ltr_' "
                      "RETURN count(i)")[0][0]


def set_day(conn, d, minute=480):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(d)), "t": int(minute)})


def run(conn):
    import tick_engine
    from db import (correspondence as co, diplomacy as dp, guests, lieges,
                    noble_travel as nt, visits)
    locations = {}
    tick_engine.configure(conn, None, lambda: locations)
    guests._ensure_noble_travel(conn)
    co.configure(conn)
    dp.ensure_schema(conn)
    visits.ensure_schema(conn)
    pid = co._player(conn)
    today = guests._today_ord(conn)
    check("fixture: a player and a date", bool(pid) and today > 0)
    # visits.daily_step also runs the OLD weekly lane to the LORD (a real letter,
    # not ours to judge here): keep it out so every ltr_ / player-visit check
    # below speaks only of the NPC<->NPC lanes.
    visits.npc_propose_to_lord = lambda *a, **k: None
    ltr0 = ltr_count(conn)
    pfort = visits.host_fort_of(conn, pid)

    def journeys_of(cid):
        return [j for j in tick_engine._load_journeys() if j.get("char_id") == cid]

    old_ids = set()              # visits of the world and of section A: not this probe's concern

    def visit_nodes(cid=None):
        out = []
        for vid, in rows(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                               "RETURN e.id ORDER BY e.id"):
            if vid in old_ids:
                continue
            v = visits.get(conn, vid)
            if v and (cid is None or cid in (v["guest"], v["host"])):
                out.append(v)
        return out

    def our_inst(kind_reason=None, vid=None):
        st = dp.load_state(conn)
        out = [i for i in st["instruments"].values()
               if i.get("kind") == co.KIND and i.get("state") == "riding"]
        if kind_reason:
            out = [i for i in out if (i.get("payload") or {}).get("reason") == kind_reason]
        if vid:
            out = [i for i in out if (i.get("payload") or {}).get("visit_id") == vid]
        return out

    clk = [today + 1]            # the probe's own monotonic clock (game date follows it)

    def fresh():
        clk[0] += 1
        set_day(conn, clk[0])
        return clk[0]

    def deliver(inst):
        """The day the instrument lands: the clock only runs forward (diplomacy's
        cursor is monotonic) and the game date follows it."""
        clk[0] = max(int(inst["arrive_day"]), clk[0] + 1)
        set_day(conn, clk[0])
        dp.daily_step(conn, clk[0])
        return clk[0]

    # ---------------------------------------------------------------- cast
    alive = {r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                      "RETURN c.id")}
    rulers = sorted(c for c in lieges.top_tiers_of(conn, None)
                    if c != pid and c in alive and nt._fort_of(c))
    check("fixture: plenty of rulers", len(rulers) >= 12, str(len(rulers)))
    nonrulers = sorted(r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
              "AND NOT 'Player' IN c.roles AND coalesce(c.is_placeholder, false) = false "
              "AND NOT EXISTS { MATCH (c)-[:HOLDS_TITLE]->(:TitleNode) } "
              "RETURN c.id"))[:3]
    held = {r[0] for r in rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN c.id")}

    # ------------------------------------------------------------- A: seed
    print("A. the opening roads")
    st = co.load_state(conn)
    st["seeded"] = 0
    st["cursor"] = today + 5            # the seed only: no letters decided today
    co.save_state(conn, st)
    before = {v["id"] for v in visit_nodes()}
    n1 = co.daily_pass(conn, today)
    seeded = [v for v in visit_nodes() if v["id"] not in before]
    check("the seed stamped itself (once, ever)", bool(co.load_state(conn).get("seeded")))
    check("2-4 visits were seeded", 2 <= len(seeded) <= 4, str(len(seeded)))
    check("every one is AGREED, proposed by the guest, between non-players",
          all(v["state"] == "agreed" and v["proposer"] == "guest"
              and pid not in (v["guest"], v["host"]) for v in seeded))
    check("near days: each arrives within its road + 5 days",
          all(today < v["arrive_day"] <= today + int(v["road"]) + 5 for v in seeded),
          str([(v["arrive_day"] - today, v["road"]) for v in seeded]))
    pairs1 = sorted((v["guest"], v["host"]) for v in seeded)
    check("hosts are rulers (a seat) and guests are rulers",
          all(v["host"] in rulers and v["guest"] in rulers for v in seeded))
    ids = {v["id"] for v in seeded}
    co.daily_pass(conn, today + 1)
    again = [v for v in visit_nodes() if v["id"] not in before and v["id"] not in ids]
    check("a second day pass seeds nothing more", not [v for v in again if v["state"] == "agreed"],
          str(len(again)))
    # determinism: the same world seeds the same pairs
    for v in seeded:
        visits.cancel(conn, v["id"], "probe")
    st = co.load_state(conn)
    st["seeded"] = 0
    st["cursor"] = today + 5
    co.save_state(conn, st)
    ids2 = {v["id"] for v in visit_nodes()}
    co.daily_pass(conn, today)
    seeded2 = [v for v in visit_nodes() if v["id"] not in ids2]
    check("the seed is deterministic (same pairs again)",
          sorted((v["guest"], v["host"]) for v in seeded2) == pairs1,
          f"{pairs1} vs {sorted((v['guest'], v['host']) for v in seeded2)}")
    for v in seeded2:
        visits.cancel(conn, v["id"], "probe")
    check("the seed made no post letter", ltr_count(conn) == ltr0)
    old_ids.update(vid for vid, in rows(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                                              "RETURN e.id"))

    # --------------------------------------------------- the cast of pairs
    # distinct people throughout: a guest is never another pair's host
    used, pairs = set(), []
    for g in rulers:
        if len(pairs) >= 4:
            break
        if g in used or g in held:
            continue
        cand = []
        lg = lieges.liege_of(conn, g)
        if lg:
            cand.append(lg)
        cand += visits._vassals_of(conn, g)
        cand += [r for r in rulers if r != g]
        for h in cand:
            if h in used or h == g or h not in rulers or h in held:
                continue
            rel = co._relation(conn, g, h)
            purpose = rel[0] if rel else "friendship"
            if co.plan_visit(conn, g, h, purpose, today):
                pairs.append((g, h, purpose))
                used |= {g, h}
                break
    check("fixture: four disjoint ruler pairs that may visit", len(pairs) == 4, str(len(pairs)))
    if len(pairs) < 4:
        return
    spare = [r for r in rulers if r not in used and r not in held]
    for c in [p[0] for p in pairs] + spare[:6]:
        try:
            from db import household_generator as hg
            hg.ensure_castle_household(conn, nt._fort_of(c))
        except Exception:
            pass

    # ------------------------------------------------- B: the random decider
    print("B. the random decider")
    saved = (nt._rulers, nt._pick_destination, nt.BASE_CHANCE, nt.SEASONAL_CHANCE,
             nt.MAX_DEPARTURES_PER_DAY, nt.MAX_ACTIVE_TRIPS)
    nt.BASE_CHANCE = nt.SEASONAL_CHANCE = 10001       # every listed ruler rolls a trip today
    nt.MAX_ACTIVE_TRIPS = 99
    saved_share = nt.UNANNOUNCED_SHARE
    nt.UNANNOUNCED_SHARE = 0.0     # this section is the LETTER-first lane; section G rides unannounced
    def decide_day(listed, pick, cap=2):
        nt._rulers = lambda: [(c, c, 2) for c in listed]
        nt._pick_destination = lambda cid, d, home, forced=None: pick(cid)
        nt.MAX_DEPARTURES_PER_DAY = cap
        nt.daily_pass(fresh(), [])

    places = {}

    def errand_place(c):
        """A place this ruler can really ride to (a route builds), never the
        player's own roof."""
        if c in places:
            return places[c]
        home = nt._fort_of(c)
        places[c] = None
        for s in nt.destination_candidates(c, home):
            if (guests._normalize_fort(conn, s["id"]) or s["id"]) == pfort:
                continue
            row = nt._build_trip(c, c, 2, home, s["id"], "npc_visit", "probe_try",
                                 {"leader": c, "companions": [], "guards": []}, {})
            if row:
                places[c] = s
                break
        return places[c]

    try:
        gA, hA, pA = pairs[0]
        gB, hB, pB = pairs[1]
        # B1. a ruler's pick of another ruler's seat is a letter, not a journey
        nv0 = len(nt._load_visits())
        decide_day([gA], lambda c: (hA, hA, nt._fort_of(hA), "visit_liege"))
        va = [v for v in visit_nodes(gA) if v["host"] == hA]
        check("ruler -> ruler seat: NO journey today", not journeys_of(gA))
        check("... and no lodging row", len(nt._load_visits()) == nv0)
        check("... a visit stands 'proposed', the guest proposing",
              len(va) == 1 and va[0]["state"] == "proposed" and va[0]["proposer"] == "guest",
              str(va))
        ins = our_inst(co.VISIT_PROPOSAL, va[0]["id"] if va else None)
        check("... and ONE proposal instrument is riding to the host",
              len(ins) == 1 and ins[0]["to_cid"] == hA and ins[0]["from_cid"] == gA)
        if va and ins:
            c = int(ins[0]["arrive_day"]) - int(ins[0]["sent_day"])
            check("arrive_day = today + 2 * courier + road + 1",
                  va[0]["arrive_day"] == int(ins[0]["sent_day"]) + 2 * c + int(va[0]["road"]) + 1,
                  f"{va[0]['arrive_day']} vs sent {ins[0]['sent_day']} c={c} road={va[0]['road']}")
            check("the gist holds no prose (ids, purpose, facts)",
                  len(str(ins[0]["payload"])) < 400)
        vsent = co.load_state(conn)["vsent"]
        check("the visit lane's budget was spent once", sum(vsent.values()) == 1, str(vsent))

        # B2. an errand to a place still departs at once
        e = [c for c in spare if errand_place(c)]
        check("fixture: rulers who can ride an errand", len(e) >= 4, str(len(e)))
        gE, gK, gP, gQ = e[0], e[1], e[2], e[3]
        spot = errand_place(gE)
        decide_day([gE], lambda c: (None, "somewhere", spot["id"], "errand"))
        check("errand: the ruler departs at once (a journey)", len(journeys_of(gE)) == 1)
        check("errand: no visit record, no proposal", not visit_nodes(gE))

        # B3. kin who is NOT a ruler: unchanged
        if nonrulers:
            spotK = errand_place(gK)
            decide_day([gK], lambda c: (nonrulers[0], "kin", spotK["id"], "visit_kin"))
            check("non-ruler kin: departs at once, as before", len(journeys_of(gK)) == 1)
            check("non-ruler kin: no visit record", not visit_nodes(gK))

        # B4. the PLAYER as host: neither a journey nor a second lane
        ntot = len(visit_nodes())
        decide_day([gP], lambda c: (pid, "the lord", pfort, "visit_liege"))
        check("player as host: no journey", not journeys_of(gP))
        check("player as host: no visit record, no instrument to him",
              not visit_nodes(gP) and not [i for i in our_inst() if i["to_cid"] == pid])
        # B5. a non-ruler's fort that is the player's roof
        if nonrulers:
            decide_day([gQ], lambda c: (nonrulers[1 % len(nonrulers)], "kin", pfort, "visit_kin"))
            check("a pick ending under the player's roof: no journey", not journeys_of(gQ))
            check("... and no visit record", not visit_nodes(gQ))
        check("the player gained no visit from the decider",
              len(visit_nodes(pid)) == 0, str(len(visit_nodes(pid))))
        del ntot

        # B6. the caps bound immediate trips only: a letter still goes out
        e2 = [c for c in spare if errand_place(c) and c not in (gE, gK, gP, gQ)]
        gC1, gC2 = e2[0], e2[1]
        s1, s2 = errand_place(gC1), errand_place(gC2)
        decide_day([gC1, gC2], lambda c: (None, "somewhere",
                                          (s1 if c == gC1 else s2)["id"], "errand"), cap=1)
        n = len(journeys_of(gC1)) + len(journeys_of(gC2))
        check("MAX_DEPARTURES_PER_DAY still bounds immediate trips (1 of 2 left)", n == 1, str(n))
        decide_day([gB], lambda c: (hB, hB, nt._fort_of(hB), "visit_vassal"), cap=0)
        check("with the departure cap at ZERO the proposal still goes",
              any(v["host"] == hB and v["state"] == "proposed" for v in visit_nodes(gB)))
    finally:
        (nt._rulers, nt._pick_destination, nt.BASE_CHANCE, nt.SEASONAL_CHANCE,
         nt.MAX_DEPARTURES_PER_DAY, nt.MAX_ACTIVE_TRIPS) = saved
        nt.UNANNOUNCED_SHARE = saved_share

    # ------------------------------------------ C: the host answers; he rides
    print("C. the host answers; the guest rides")
    real_will = visits._willingness
    visits._willingness = lambda conn_, v, answerer: (0.97, ["probe"])
    try:
        ins = our_inst(co.VISIT_PROPOSAL, va[0]["id"])
        d = deliver(ins[0])
        v = visits.get(conn, va[0]["id"])
        check("the proposal landed: the host said yes -> AGREED", v["state"] == "agreed",
              v["state"])
        check("the instrument is spent (void), not riding",
              not our_inst(co.VISIT_PROPOSAL, va[0]["id"]))
        ring = [g for g in co.load_state(conn)["ring"] if g.get("visit_id") == v["id"]]
        check("the gist is in the ring with its outcome",
              len(ring) == 1 and ring[0].get("outcome") == "yes", str(ring))
        rd = int(v["road"])
        rday = max(int(v["arrive_day"]) - rd, clk[0] + 1)
        clk[0] = rday
        set_day(conn, rday)
        visits.daily_step(conn, rday)
        v = visits.get(conn, v["id"])
        check("on its day the guest rides (start_visit)", v["state"] == "riding", v["state"])
        j = next((j for j in tick_engine._load_journeys() if j.get("visit_id") == v["id"]), None)
        check("a public train with its own visit_id, never a mission_id",
              j is not None and j.get("public") is True and j.get("kind") == "npc_visit"
              and not j.get("mission_id") and not (j.get("visit") or {}).get("mission_id"))
        party = (j or {}).get("party") or {}
        check("... with a retinue",
              bool((party.get("guards") or []) or (party.get("companions") or [])),
              str(party))
        legs = max(1, len((j or {}).get("itinerary") or []))
        d2 = rday + legs + visits.ARRIVE_GRACE_DAYS
        clk[0] = d2
        set_day(conn, d2)
        visits.daily_step(conn, d2)
        v = visits.get(conn, v["id"])
        check("he arrives and stays at the host's seat", v["state"] == "staying", v["state"])
    finally:
        visits._willingness = real_will

    # ---------------------------------------------- D: refusal, counter-offer
    print("D. no, come anyway, another time")
    real_h01, real_traits, real_will = visits._h01, visits._traits_of, visits._willingness
    gD, hD, pD = pairs[2]
    gE_, hE, pE = pairs[3]
    try:
        # D1. a refusal is a declined visit
        got = co.propose_visit(conn, gD, hD, pD, fresh(), why="probe")
        check("a proposal for the refusal case", bool(got))
        vD = got["visit_id"] if got else ""
        visits._willingness = lambda conn_, v, answerer: (0.02, [])
        visits._h01 = lambda key: 0.99
        ins = our_inst(co.VISIT_PROPOSAL, vD)
        deliver(ins[0])
        check("the host's no -> declined (no model, no luck of the road)",
              visits.get(conn, vD)["state"] == "declined", visits.get(conn, vD)["state"])
        # D2. the NPC<->NPC come-anyway rule: proud, wrathful, ill-disposed -> unbidden
        vC = visits.create(conn, gD, hD, pD, today + 30, 3, "guest")
        visits._traits_of = lambda conn_, cid: (["proud", "wrathful"], [])
        conn.execute("MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) "
                     "SET o.score = -50", {"a": gD, "b": hD})
        visits._h01 = lambda key: 0.0 if str(key).startswith("come_anyway") else 0.99
        visits._willingness = lambda conn_, v, answerer: (0.02, [])
        visits.record_last(conn, vC, hD, "no")
        visits.decline(conn, vC)
        v = visits.get(conn, vC)
        check("a refused proud guest comes ANYWAY (server rule, NPC<->NPC): agreed + unbidden",
              v["state"] == "agreed" and bool(v.get("unbidden")), str(v))
        visits._h01 = lambda key: 0.99
        vC2 = visits.create(conn, gD, hD, pD, today + 60, 3, "guest")
        visits.decline(conn, vC2)
        check("... and with the dice against him he stays home (declined)",
              visits.get(conn, vC2)["state"] == "declined")
        visits._traits_of = lambda conn_, cid: ([], [])
        visits._h01 = lambda key: 0.0
        vC3 = visits.create(conn, gD, hD, pD, today + 70, 3, "guest")
        visits.decline(conn, vC3)
        check("... and a mild guest never comes unbidden, whatever the dice",
              visits.get(conn, vC3)["state"] == "declined")
        # D3. "another time": a host with a clash counters; the guest answers
        visits._h01, visits._traits_of = real_h01, real_traits
        visits._willingness = lambda conn_, v, answerer: (0.97, ["probe"])
        got = co.propose_visit(conn, gE_, hE, pE, fresh(), why="probe")
        check("a proposal for the counter case", bool(got))
        vE = got["visit_id"] if got else ""
        v0 = visits.get(conn, vE)
        third = next(r for r in rulers if r not in used and r not in (gC1, gC2))
        vX = visits.create(conn, hE, third, "friendship", v0["arrive_day"], 3, "guest")
        visits.agree(conn, vX)               # the host is himself away on those days
        ins = our_inst(co.VISIT_PROPOSAL, vE)
        deliver(ins[0])
        v = visits.get(conn, vE)
        check("the host with a clash answers 'another time': still proposed, he now proposes",
              v["state"] == "proposed" and v["proposer"] == "host" and int(v["round"]) == 1,
              str(v))
        rep = our_inst(co.VISIT_REPLY, vE)
        check("the counter rides back as a visit_reply instrument to the guest",
              len(rep) == 1 and rep[0]["to_cid"] == gE_ and rep[0]["from_cid"] == hE)
        check("the new day is past the clash and past the reply's road",
              v["arrive_day"] > v0["arrive_day"])
        hops = 0
        while visits.get(conn, vE)["state"] == "proposed" and hops < 6:
            r = our_inst(co.VISIT_REPLY, vE) or our_inst(co.VISIT_PROPOSAL, vE)
            if not r:
                break
            deliver(r[0])
            hops += 1
        v = visits.get(conn, vE)
        check("the volley settles (agreed) within MAX_ROUNDS", v["state"] == "agreed"
              and int(v.get("round") or 0) <= visits.MAX_ROUNDS, str(v))
        # the cap on rounds: the answerer's 'no' once the volley is spent
        vF = visits.create(conn, gE_, hE, pE, today + 90, 3, "guest")
        vv = visits.get(conn, vF)
        vv["round"] = visits.MAX_ROUNDS
        visits._write(conn, vv)
        visits._willingness = lambda conn_, v, answerer: (0.02, [])
        visits._h01 = lambda key: 0.99
        r = visits.npc_answer(conn, vF)
        check("round cap: a spent volley ends in no, never another counter",
              r is not None and r["answer"] != "another_time", str(r))
    finally:
        visits._h01, visits._traits_of, visits._willingness = real_h01, real_traits, real_will

    # ------------------------------------------------------------ E: budgets
    print("E. budgets and reasons")
    now = fresh()
    taken = set(used) | {gC1, gC2, gE, gK, gP, gQ}
    free = []
    for g in rulers:
        if len(free) >= 2:
            break
        if g in taken or g in held:
            continue
        for h in rulers:
            if h != g and h not in taken and h not in held and \
                    co.plan_visit(conn, g, h, "friendship", now):
                free.append((g, h))
                taken |= {g, h}
                break
    check("fixture: two free pairs for the budget cases", len(free) == 2, str(len(free)))
    if len(free) < 2:
        return
    (gF, hF), (gG, hG) = free
    st = co.load_state(conn)
    st["vsent"] = {str(now): co.VISIT_WEEK_BUDGET}
    co.save_state(conn, st)
    n0 = len(visit_nodes())
    check("the weekly visit budget spent: propose_visit makes nothing",
          co.propose_visit(conn, gF, hF, "friendship", now) is None
          and len(visit_nodes()) == n0)
    st = co.load_state(conn)
    st["vsent"] = {str(now - 8): co.VISIT_WEEK_BUDGET, str(now - 20): 1}
    co.save_state(conn, st)
    got = co.propose_visit(conn, gF, hF, "friendship", now)
    check("a budget from last fortnight no longer blocks", bool(got))
    vs = co.load_state(conn)["vsent"]
    check("old days are forgotten (the state stays small)", str(now - 20) not in vs, str(vs))

    real_p = co.VISIT_P
    co.VISIT_P = 2.0
    try:
        from db import drama_engine
        drama_engine._bump_edge(conn, gG, hG, "OPINION_OF", 80)
        drama_engine._bump_edge(conn, hG, gG, "OPINION_OF", 80)
        okr = co.visit_reason(conn, gG, hG, now)
        check("visit_reason names a purpose and why for a ruler's seat",
              bool(okr) and bool(okr["purpose"]) and bool(okr["why"])
              and okr["facts"][0] == okr["purpose"], str(okr))
        check("visit_reason is None for a non-ruler recipient",
              not nonrulers or co.visit_reason(conn, gG, nonrulers[0], now) is None)
        check("visit_reason is None for the player as recipient or writer",
              co.visit_reason(conn, gG, pid, now) is None
              and co.visit_reason(conn, pid, gG, now) is None)
        # decide(): a week of days with the die forced open
        co.VISIT_P = 0.3
        st = co.load_state(conn)
        st["vsent"] = {}
        co.save_state(conn, st)
        before = {v["id"] for v in visit_nodes()}
        sent = []
        for dd in range(now + 100, now + 107):
            sent.extend(s for s in co.decide(conn, dd) if s.get("reason") == "visit_proposal")
        new = [v for v in visit_nodes() if v["id"] not in before]
        check("decide() sends visit proposals through the lane", len(sent) >= 1, str(len(sent)))
        check("... at most the weekly budget", len(sent) <= co.VISIT_WEEK_BUDGET, str(len(sent)))
        check("... each one a 'proposed' visit, the writer the guest, a ruler the host",
              all(v["state"] == "proposed" and v["proposer"] == "guest"
                  and v["host"] in rulers for v in new if v["state"] == "proposed"))
        check("... none to or from the player",
              all(pid not in (v["guest"], v["host"]) for v in new))
    finally:
        co.VISIT_P = real_p

    # ----------------------------------------------------------------- F
    print("F. the player's door and the post")
    check("no visit of the player's exists (NPC lanes never create one)",
          not visit_nodes(pid), str(len(visit_nodes(pid))))
    check("no instrument of the visit lane is addressed to the player",
          not [i for i in dp.load_state(conn)["instruments"].values()
               if i.get("kind") == co.KIND and pid in (i.get("to_cid"), i.get("from_cid"))])
    check("NO post_engine ltr_* letter was made by any NPC<->NPC path",
          ltr_count(conn) == ltr0, f"{ltr0} -> {ltr_count(conn)}")

    # ----------------------------------------------------------------- G
    # follow-up A: a share of the letter-first picks rides AT ONCE, unannounced
    print("G. the unannounced share")
    saved_g = (nt._rulers, nt._pick_destination, nt.BASE_CHANCE, nt.SEASONAL_CHANCE,
               nt.MAX_DEPARTURES_PER_DAY, nt.MAX_ACTIVE_TRIPS, nt.UNANNOUNCED_SHARE)
    nt.BASE_CHANCE = nt.SEASONAL_CHANCE = 10001
    nt.MAX_ACTIVE_TRIPS = 99
    nt.UNANNOUNCED_SHARE = 1.0                        # every letter-first pick rolls unannounced
    try:
        t_next = guests._today_ord(conn) + 1          # the day decide_day() will run on

        def free_guest(c):
            """Nobody's guest, host or traveller yet: a pick of his is not 'pledged'."""
            return (c not in held and not visits.live_for(conn, c) and not journeys_of(c)
                    and c not in (gE, gK, gP, gQ, gC1, gC2))

        def can_ride_to(g_, h_, days=0):
            hf_ = visits.host_fort_of(conn, h_)
            arr = t_next + days + max(1, visits._road(conn, g_, hf_))
            return (visits.verdict(conn, g_, h_, arr, "counsel", 3)[0]
                    and not visits._recent_between(conn, g_, h_, t_next)
                    and not guests._in_field(conn, h_))

        free2 = [r for r in rulers if free_guest(r)]
        placed = None
        for gU in free2:
            for hU in rulers:
                if hU != gU and hU not in held and can_ride_to(gU, hU):
                    placed = (gU, hU)
                    break
            if placed:
                break
        check("fixture: a ruler pair for the unannounced ride", placed is not None)
        if placed:
            gU, hU = placed
            vs0 = co.load_state(conn)["vsent"]
            decide_day([gU], lambda c: (hU, hU, nt._fort_of(hU), "visit_liege"))
            vu = [v for v in visit_nodes(gU) if v["host"] == hU]
            check("ruler -> ruler seat with the share at 1: he rides AT ONCE (a journey)",
                  len(journeys_of(gU)) == 1)
            check("... a visit record, unannounced, riding, short stay, no proposal sent",
                  len(vu) == 1 and vu[0].get("unannounced") is True
                  and vu[0]["state"] in ("riding", "staying")
                  and 1 <= int(vu[0]["stay_days"]) <= 3
                  and not our_inst(co.VISIT_PROPOSAL, vu[0]["id"]), str(vu))
            check("... and the letter lane's weekly budget was not spent",
                  co.load_state(conn)["vsent"] == vs0)
            # the player's seat: one in thirty days, and not on his calendar
            freeP = [r for r in rulers if free_guest(r) and r not in (gU, hU)
                     and can_ride_to(r, pid, 1)]
            check("fixture: three rulers who may ride to the player's seat", len(freeP) >= 3,
                  str(len(freeP)))
            if len(freeP) >= 3:
                decide_day([freeP[0]], lambda c: (pid, "the lord", pfort, "visit_vassal"))
                vp = [v for v in visit_nodes(pid) if v["guest"] == freeP[0]]
                check("a pick of the player's seat rides unannounced too (share 1)",
                      len(vp) == 1 and vp[0].get("unannounced") is True
                      and len(journeys_of(freeP[0])) == 1, str(vp))
                check("... and the lord's calendar does not know him yet",
                      not [m for m in visits.mine(conn, pid) if m["cid"] == freeP[0]])
                decide_day([freeP[1]], lambda c: (pid, "the lord", pfort, "visit_vassal"))
                check("a second one inside thirty days does not ride",
                      not [v for v in visit_nodes(pid) if v["guest"] == freeP[1]]
                      and not journeys_of(freeP[1]))
                # the share at zero: the old letter-first behaviour, a proposal
                nt.UNANNOUNCED_SHARE = 0.0
                third = next((r for r in rulers if free_guest(r) and r not in (gU, hU, freeP[0], freeP[1])
                              and can_ride_to(r, hU, 2)), None)
                if third:
                    decide_day([third], lambda c: (hU, hU, nt._fort_of(hU), "visit_liege"))
                    check("with the share at 0 the pick is a proposal again, no journey",
                          not journeys_of(third)
                          and [v for v in visit_nodes(third) if v["host"] == hU and v["state"] == "proposed"])
    finally:
        (nt._rulers, nt._pick_destination, nt.BASE_CHANCE, nt.SEASONAL_CHANCE,
         nt.MAX_DEPARTURES_PER_DAY, nt.MAX_ACTIVE_TRIPS, nt.UNANNOUNCED_SHARE) = saved_g


def main():
    print("=== visit decider probe ===")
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
