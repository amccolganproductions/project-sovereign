"""
contract_probe.py - deed reactions P3: an arrangement starts as a CONTRACT,
not a deed (db/contracts.py); appeals; the one-night matter. Offline, on a
COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe contract_probe

  A  ruler_of_subject: the lord's child -> the lord; a ruler's child -> him;
     a councillor -> the ruler he sits for
  B  TELL ORDER, daughter first: she appeals BEFORE it binds; no promise while
     the appeal is open; hold firm -> she submits (stance stays unwilling),
     a grudge, an `appeal` deed; then it binds (the reply having reached him)
  C  counterparty first: it binds without her; she hears the deed by the word
     (last to know), appeals AFTER binding; relent -> the match is BROKEN, a
     betrothal_broken deed whose jilter is the ruler, a letter to the other
     house carrying it
  D  binding needs every answer AND the reply's arrival (not on the day the
     other house said yes, only when its reply reaches the proposer)
  E  under twelve: the child takes a view but no act; the guardian (her
     mother, the lord's wife) answers and appeals; bargain moves her a band
  F  relent BEFORE binding withdraws the contract (instrument void, souls free)
  G  the NPC side runs by rules and time: the other ruler tells his son under
     his roof on arrival; the son's appeal is answered by rules at once
  H  a due day passing lapses it (a tiding; the souls are free again)
  I  no double contract: a soul in an open contract (or promised) cannot be
     offered again
  J  the envoy (the chancellor) and the letter tell a party, each its channel
  K  the docket: a contract card with the telling for the untold, the appeal
     card with hold firm / relent / bargain
  L  the one-night table: both yes -> lovers; NPC yes / lord no -> jaded;
     lord yes / NPC no -> nothing but the night; two NPCs settle at once; a
     bed between two with no tie makes NO lover on the act any more
  The Argon review of P3 (review_fixes):
  M  sealing tells nobody: an untold daughter under his roof stays untold
     (no 'word'), the lord tells her after and she appeals; an untold
     guardian is not among the deed's first knowers
  N  a letter in flight holds the match; a second telling is refused; the
     lord as counterparty: his side's answer still rides to the proposer
  O  a death voids an open contract (a soul of the match; a ruler)
  T  a bargain that leaves her unwilling keeps the appeal open; each answer
     its own appeal deed
  U  chips scoped: the answer with the proposer, the telling with the
     untold; 'decree' answers a contract
  V  no lapse tiding of a proposal that never reached him; the reply's
     alliance sentence for a contract
  R  relent after binding ends the pact sealed with the match;
     break_betrothal never drops its deed
  Q  one night: an affair DEED is no tie; a married soul weighed before the
     adultery law; a night onto lovers settles onto nothing; an affair
     thread's tryst opens none; a mechanical proposition opens one
  S  a married soul answers to her husband's house; an appeal goes to the
     arranging ruler of its side
  P  an AI house's match for the lord's child: a contract, told by letter,
     never answered for; his consent binds it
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


def set_today(conn, d_ord):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(int(d_ord))})


def mint(conn, cid, name, age, gender, today, faith, parents=(), noble=True):
    from db.placeholder_generator import insert_placeholder_char
    dob = datetime.date(today.year - age, 1, 1)
    insert_placeholder_char(conn, cid, name, dob, gender, is_noble=noble,
                            roles=["Resident"])
    if faith:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": faith})
    for p in parents:
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": p, "k": cid})
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": p, "k": cid})
    return cid


def place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) "
                 "DELETE r", {"id": cid})
    if loc:
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": loc})


def loc_of(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN l.id ORDER BY l.id", {"id": cid})
    return r[0] if r else None


def set_edge(conn, a, b, table, score):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) "
                 "DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{table} {{score: $s}}]->(y)", {"a": a, "b": b, "s": score})


def score(conn, a, b, table):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) "
                  "RETURN r.score", {"a": a, "b": b})
    return int(r[0]) if r and r[0] is not None else 0


def free_faith(conn):
    used = {r[0] for r in rows(
        conn, "MATCH (:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN DISTINCT r.id")}
    for (rid,) in rows(conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id"):
        if rid not in used:
            return rid
    return None


def betrothed(conn, a, b):
    return bool(one(conn, "MATCH (x:Character {id: $a})-[r:BETROTHED_TO]->"
                          "(y:Character {id: $b}) RETURN r", {"a": a, "b": b}))


def lovers_(conn, a, b):
    return bool(one(conn, "MATCH (x:Character {id: $a})-[r:IS_LOVER]-"
                          "(y:Character {id: $b}) RETURN r", {"a": a, "b": b}))


def deed_of(conn, kind, cid):
    r = rows(conn, "MATCH (c:Character {id: $c})-[i:INVOLVED_IN]->(d:Deed) "
                   "WHERE d.kind = $k RETURN d.id, i.role, d.facts ORDER BY d.minute DESC, d.id",
             {"c": cid, "k": kind})
    return r


def run(conn):
    from db import diplomacy as dp, matches, contracts, petitions, matters
    from db import religion_mechanics as rm, lieges, deeds, life_deeds
    from db import death_engine, war_engine as we
    import statecraft_api as sa
    import war_api
    rm.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    dp.ensure_schema(conn)
    deeds.ensure_schema(conn)
    we.configure(conn)
    war_api.configure(conn)
    sa.configure(conn)

    pid = dp.player_id(conn)
    d0 = dp._today(conn)
    today = datetime.date.fromordinal(d0)
    faith = free_faith(conn)
    check("fixture: a player, a date and an unused faith", bool(pid and d0 and faith))
    if not (pid and faith):
        return
    seated = []
    for cid, tid in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
                               "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                               "WHERE coalesce(c.is_dead, false) = false "
                               "AND NOT 'Player' IN c.roles "
                               "RETURN c.id, t.id ORDER BY c.id, t.id"):
        if cid not in [s[0] for s in seated]:
            seated.append((cid, tid))
    liege = lieges.player_liege(conn)
    others = [s[0] for s in seated if s[0] != liege]
    check("fixture: another ruling house", bool(others))
    if not others:
        return
    # the other house: one whose seat is a fort (the NPC side tells those
    # under his roof), else the first
    r2 = next((r for r in others if contracts._fort(conn, r)), others[0])
    r2_loc = loc_of(conn, r2)
    p_loc = loc_of(conn, pid)

    # every verdict an AI house strikes is YES in this probe unless a section
    # sets otherwise (the formula is marriage_arrange_probe's to prove)
    real_verdict = matches.verdict
    matches.verdict = lambda conn_, w_, inst_, day_: ("accepted", "", None)

    state = {"d": d0}

    def advance(n=1):
        for _ in range(n):
            state["d"] += 1
            set_today(conn, state["d"])
            dp.daily_step(conn, state["d"])
            contracts.daily(conn, state["d"])

    def inst_of(iid):
        return dp.load_state(conn)["instruments"].get(iid) or {}

    def con(iid):
        return contracts.contract_of(inst_of(iid)) or {}

    def row(iid, cid):
        return contracts.party(con(iid), cid) or {}

    def appeal_pet(cid):
        return next((p for p in petitions.open_petitions(conn)
                     if p.get("kind") == "appeal" and p.get("cid") == cid), None)

    # ---- A: ruler_of_subject
    kid = mint(conn, "ch_cp_a1", "Aelfa of Ours", 15, "Female", today, faith, parents=[pid])
    rkid = mint(conn, "ch_cp_a2", "Brand of Theirs", 15, "Male", today, faith, parents=[r2])
    check("A the lord's child answers to the lord",
          lieges.ruler_of_subject(conn, kid) == pid, str(lieges.ruler_of_subject(conn, kid)))
    check("A a ruler's child answers to him",
          lieges.ruler_of_subject(conn, rkid) == r2, str(lieges.ruler_of_subject(conn, rkid)))
    courtier = mint(conn, "ch_cp_a3", "Cuthred the Clerk", 30, "Male", today, faith)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": courtier, "r": r2})
    check("A a councillor answers to the ruler he sits for",
          lieges.ruler_of_subject(conn, courtier) == r2)
    check("A a titled soul answers to his liege (None for one with none)",
          lieges.ruler_of_subject(conn, r2) == lieges.liege_of(conn, r2))

    # ---- B: daughter first -> appeal before binding -> hold firm
    dau = mint(conn, "ch_cp_b1", "Bebbe of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_b2", "Beorn of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau, p_loc)
    set_edge(conn, dau, son, "ATTRACTION_TO", -100)
    set_edge(conn, dau, son, "OPINION_OF", -100)
    set_edge(conn, dau, pid, "OPINION_OF", 30)
    set_edge(conn, dau, pid, "TRUST_OF", 30)
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son}, state["d"], "letter")
    check("B the proposal is sealed and rides", r.get("ok"), str(r))
    iid_b = r.get("inst_id")
    c = con(iid_b)
    check("B it carries a contract: open, a row per party, a due day",
          c.get("state") == "open" and {x["role"] for x in c["parties"]}
          >= {"proposer", "counterparty", "subject"} and c.get("due_day", 0) > state["d"],
          str(c)[:300])
    check("B nothing is written yet", not betrothed(conn, dau, son))
    t = contracts.tell(conn, iid_b, dau, "talk")
    check("B told face to face she is unwilling and APPEALS",
          t.get("ok") and t.get("stance") == "unwilling" and t.get("answer") == "appeal",
          str(t))
    pet = appeal_pet(dau)
    check("B her appeal is a petition (kind appeal) before the lord", bool(pet), str(pet))
    check("B the row shows it: knows, channel talk, appeal open",
          row(iid_b, dau).get("knows") and row(iid_b, dau).get("channel") == "talk"
          and row(iid_b, dau).get("appeal") == "open")
    arrive = int(r.get("arrive_day") or state["d"])
    advance(max(1, arrive - state["d"]))
    reply_day = row(iid_b, r2).get("reply_day") or 0
    check("B the other house said yes on arrival; its reply rides",
          row(iid_b, r2).get("answer") == "yes" and reply_day >= state["d"], str(row(iid_b, r2)))
    advance(max(1, reply_day - state["d"]) + 1)
    check("B the reply has reached him, but the open appeal holds it: no promise",
          row(iid_b, r2).get("reached") and not betrothed(conn, dau, son)
          and con(iid_b).get("state") == "open", str(con(iid_b).get("state")))
    op0, tr0 = score(conn, dau, pid, "OPINION_OF"), score(conn, dau, pid, "TRUST_OF")
    ans = petitions.answer(conn, pid, pet["id"], "hold_firm")
    check("B he holds firm (the petition door)", ans.get("ok"), str(ans))
    check("B she SUBMITS: answered, the stance stays unwilling",
          row(iid_b, dau).get("answer") == "submitted"
          and row(iid_b, dau).get("stance") == "unwilling", str(row(iid_b, dau)))
    # (the grudge; the sealing that follows at once moves her opinion of the
    # arrangers again by her stance - deeds' PARTY_MOVE, P1's own rule)
    check("B a grudge: her opinion and trust of him fell",
          score(conn, dau, pid, "OPINION_OF") <= op0 + contracts.GRUDGE_OPINION
          and score(conn, dau, pid, "TRUST_OF") == tr0 + contracts.GRUDGE_TRUST,
          f"{op0}->{score(conn, dau, pid, 'OPINION_OF')} {tr0}->{score(conn, dau, pid, 'TRUST_OF')}")
    ad = deed_of(conn, "appeal", dau)
    check("B an `appeal` deed: she the appellant, the answer held_firm",
          bool(ad) and "answer:held_firm" in (ad[0][2] or ""), str(ad))
    check("B the lord is the appeal's ruler",
          any(r_ == "ruler" for _d, r_, _f in deed_of(conn, "appeal", pid)))
    check("B and now it BINDS", betrothed(conn, dau, son) and con(iid_b).get("state") == "sealed",
          str(con(iid_b).get("state")))
    bd = con(iid_b).get("deed_id")
    roles_b = rows(conn, "MATCH (c:Character)-[i:INVOLVED_IN]->(d:Deed {id: $d}) "
                         "RETURN c.id, i.role", {"d": bd}) if bd else []
    roles_b = [tuple(x) for x in roles_b]
    check("B the betrothal deed names both rulers as arrangers",
          {(pid, "arranger"), (r2, "arranger")} <= set(roles_b), str(roles_b))
    st_b = deeds.stance_of(conn, dau, bd) if bd else {}
    check("B her view of the deed is the one she took of the contract (unwilling)",
          st_b.get("stance") == "unwilling", str(st_b))
    check("B the appeal petition is gone", appeal_pet(dau) is None)

    # ---- C: counterparty first -> binds without her -> appeal after -> relent
    dau2 = mint(conn, "ch_cp_c1", "Cyneburh of Ours", 18, "Female", today, faith, parents=[pid])
    son2 = mint(conn, "ch_cp_c2", "Ceolwulf of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau2, None)                 # away: she hears nothing at the sealing
    set_edge(conn, dau2, son2, "ATTRACTION_TO", -100)
    set_edge(conn, dau2, son2, "OPINION_OF", -100)
    r = matches.offer(conn, pid, r2, {"ours": dau2, "theirs": son2}, state["d"], "present")
    iid_c = r.get("inst_id")
    check("C face to face, nobody else told: it binds at once without her",
          r.get("ok") and betrothed(conn, dau2, son2) and con(iid_c).get("state") == "sealed"
          and r.get("sealed") is True, str(r))
    cd = con(iid_c).get("deed_id")
    check("C she does not know the deed (she was away)",
          cd and not one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                               "RETURN d.id", {"c": dau2, "d": cd}))
    deeds.learn(conn, dau2, cd, "told", None)       # the word reaches her
    advance(1)
    rc = row(iid_c, dau2)
    check("C she heard it by the word - the last to know - and APPEALS after binding",
          rc.get("knows") and rc.get("channel") == "word" and rc.get("appeal") == "open",
          str(rc))
    check("C her view of the deed is moved to the contract's",
          deeds.stance_of(conn, dau2, cd).get("stance") == rc.get("stance"))
    pet = appeal_pet(dau2)
    check("C her appeal is before the lord", bool(pet))
    ans = petitions.answer(conn, pid, pet["id"], "relent") if pet else {}
    check("C he relents", ans.get("ok"), str(ans))
    check("C the match is BROKEN: no promise, the contract broken",
          not betrothed(conn, dau2, son2) and not betrothed(conn, son2, dau2)
          and con(iid_c).get("state") == "broken", str(con(iid_c).get("state")))
    bb = deed_of(conn, "betrothal_broken", pid)
    check("C a live betrothal_broken deed: the lord the jilter (actor), the son jilted",
          bb and bb[0][1] == "actor" and any(
              r_ == "jilted" for _d, r_, _f in deed_of(conn, "betrothal_broken", son2)), str(bb))
    from db import post_engine as pe
    lt = [l for l in pe.all_letters(conn)
          if l.get("recipient_cid") == r2 and (con(iid_c).get("broken_deed") or "x")
          in (l.get("deed_ids") or [])]
    check("C the other house is told by a letter that carries the deed", bool(lt))
    check("C the souls are free again", not ({dau2, son2} & matches.souls_in_flight(conn)))

    # ---- D: binding needs the reply's arrival
    dau3 = mint(conn, "ch_cp_d1", "Dunne of Ours", 18, "Female", today, faith, parents=[pid])
    son3 = mint(conn, "ch_cp_d2", "Dudda of Theirs", 19, "Male", today, faith, parents=[r2])
    place(conn, dau3, p_loc)
    set_edge(conn, dau3, son3, "ATTRACTION_TO", 100)
    set_edge(conn, dau3, son3, "OPINION_OF", 100)
    r = matches.offer(conn, pid, r2, {"ours": dau3, "theirs": son3}, state["d"], "letter")
    iid_d = r.get("inst_id")
    t = contracts.tell(conn, iid_d, dau3, "talk")
    check("D told first, she is glad and says yes", t.get("answer") == "yes"
          and t.get("stance") in ("glad", "dutiful", "neutral"), str(t))
    arrive = int(r.get("arrive_day") or state["d"])
    advance(max(1, arrive - state["d"]))
    rd = row(iid_d, r2).get("reply_day") or 0
    check("D every answer is in on the day the house says yes - yet no promise",
          row(iid_d, r2).get("answer") == "yes" and (rd <= state["d"] or not betrothed(conn, dau3, son3)),
          f"reply {rd} today {state['d']}")
    if rd > state["d"]:
        advance(rd - state["d"])
    check("D the reply has reached him: it binds", betrothed(conn, dau3, son3)
          and con(iid_d).get("state") == "sealed", str(con(iid_d).get("state")))

    # ---- E: under twelve - the guardian answers
    wife = mint(conn, "ch_cp_e0", "Eadgyth the Wife", 30, "Female", today, faith)
    for a_, b_ in ((pid, wife), (wife, pid)):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)", {"a": a_, "b": b_})
    child = mint(conn, "ch_cp_e1", "Eda of Ours", 9, "Female", today, faith, parents=[pid, wife])
    son5 = mint(conn, "ch_cp_e2", "Esne of Theirs", 10, "Male", today, faith, parents=[r2])
    place(conn, child, p_loc)
    place(conn, wife, p_loc)
    set_edge(conn, wife, son5, "OPINION_OF", -100)
    set_edge(conn, wife, r2, "OPINION_OF", -100)
    set_edge(conn, child, son5, "OPINION_OF", -100)
    r = matches.offer(conn, pid, r2, {"ours": child, "theirs": son5}, state["d"], "letter")
    iid_e = r.get("inst_id")
    ce = con(iid_e)
    g = contracts.party(ce, wife) or {}
    check("E a child of nine: a minor subject row and her mother as GUARDIAN",
          (contracts.party(ce, child) or {}).get("minor") and g.get("role") == "guardian"
          and g.get("for") == child, str(ce.get("parties"))[:300])
    t = contracts.tell(conn, iid_e, child, "talk")
    check("E told, the child takes a view but makes no act (no appeal)",
          t.get("ok") and t.get("stance") and t.get("answer") == "minor"
          and appeal_pet(child) is None, str(t))
    t = contracts.tell(conn, iid_e, wife, "talk")
    check("E her mother is set against it and appeals for her",
          t.get("stance") == "unwilling" and t.get("answer") == "appeal", str(t))
    pet = appeal_pet(wife)
    check("E the lord's own wife may appeal (its own gate), for the child",
          bool(pet) and pet.get("child") == child, str(pet))
    ans = petitions.answer(conn, pid, pet["id"], "bargain") if pet else {}
    ge = row(iid_e, wife)
    check("E bargain: she moves one band (unwilling -> reluctant) and it proceeds",
          ans.get("ok") and ge.get("stance") == "reluctant" and ge.get("answer") == "bargained",
          str(ge))
    check("E the bargain is an appeal deed too",
          any("answer:bargained" in (f or "") for _d, _r, f in deed_of(conn, "appeal", wife)))

    # ---- E2: under EIGHTEEN - on a marriage offer the guardian answers too
    # (user, 2026-11-21: the romance floor; the betrothal holds, the wedding
    # waits for her 18th birthday)
    dau17 = mint(conn, "ch_cp_e3", "Edeva of Ours", 17, "Female", today, faith,
                 parents=[pid, wife])
    son17 = mint(conn, "ch_cp_e4", "Eofor of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau17, p_loc)
    set_edge(conn, wife, son17, "OPINION_OF", -100)
    set_edge(conn, dau17, son17, "OPINION_OF", -100)
    r = matches.offer(conn, pid, r2, {"ours": dau17, "theirs": son17}, state["d"], "letter")
    iid_e2 = r.get("inst_id")
    ce2 = con(iid_e2)
    g2 = contracts.party(ce2, wife) or {}
    check("E2 a daughter of 17: a minor subject row and her mother as GUARDIAN",
          r.get("ok") and (contracts.party(ce2, dau17) or {}).get("minor")
          and g2.get("role") == "guardian" and g2.get("for") == dau17,
          str(ce2.get("parties"))[:300])
    t = contracts.tell(conn, iid_e2, dau17, "talk")
    check("E2 told, she takes a view but makes no act: her GUARDIAN answers (no appeal of her own)",
          t.get("ok") and t.get("answer") == "minor" and appeal_pet(dau17) is None, str(t))
    t = contracts.tell(conn, iid_e2, wife, "talk")
    check("E2 her mother answers for her, set against it, and appeals",
          t.get("stance") == "unwilling" and t.get("answer") == "appeal", str(t))

    # ---- F: relent before binding withdraws
    dau6 = mint(conn, "ch_cp_f1", "Frith of Ours", 18, "Female", today, faith, parents=[pid])
    son6 = mint(conn, "ch_cp_f2", "Freawine of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau6, p_loc)
    set_edge(conn, dau6, son6, "ATTRACTION_TO", -100)
    set_edge(conn, dau6, son6, "OPINION_OF", -100)
    r = matches.offer(conn, pid, r2, {"ours": dau6, "theirs": son6}, state["d"], "letter")
    iid_f = r.get("inst_id")
    contracts.tell(conn, iid_f, dau6, "talk")
    pet = appeal_pet(dau6)
    ans = petitions.answer(conn, pid, pet["id"], "relent") if pet else {}
    check("F he relents before it binds: the contract is WITHDRAWN",
          ans.get("ok") and con(iid_f).get("state") == "withdrawn", str(con(iid_f).get("state")))
    check("F the proposal is void and the souls are free",
          inst_of(iid_f).get("state") == "void"
          and not ({dau6, son6} & matches.souls_in_flight(conn)))
    advance(3)
    check("F nothing is written after", not betrothed(conn, dau6, son6))

    # ---- G: the NPC side tells his son on arrival, and answers his appeal
    if r2_loc:
        son7 = mint(conn, "ch_cp_g1", "Godric of Theirs", 18, "Male", today, faith, parents=[r2])
        dau7 = mint(conn, "ch_cp_g2", "Gode of Ours", 18, "Female", today, faith, parents=[pid])
        place(conn, son7, r2_loc)
        set_edge(conn, son7, dau7, "ATTRACTION_TO", -100)
        set_edge(conn, son7, dau7, "OPINION_OF", -100)
        r = matches.offer(conn, pid, r2, {"ours": dau7, "theirs": son7}, state["d"], "present")
        iid_g = r.get("inst_id")
        rg = row(iid_g, son7)
        check("G on arrival the other ruler told his son face to face (under his roof)",
              rg.get("knows") and rg.get("channel") == "talk", str(rg))
        check("G the son's appeal was answered at once, by rules",
              rg.get("appeal") == "" and rg.get("appeal_answer") in contracts.APPEAL_CHOICES
              and any(r_ == "ruler" for _d, r_, _f in deed_of(conn, "appeal", r2)), str(rg))
        ga = rg.get("appeal_answer")
        if ga == "relent":
            check("G relented: the house refused", r.get("verdict") == "refused"
                  and con(iid_g).get("state") == "refused" and not betrothed(conn, dau7, son7))
        else:
            check("G held / bargained: face to face it binds now",
                  betrothed(conn, dau7, son7) and con(iid_g).get("state") == "sealed",
                  str(con(iid_g).get("state")))
    else:
        print("        (G skipped: the other ruler stands nowhere)")

    # ---- H: lapse
    dau8 = mint(conn, "ch_cp_h1", "Hild of Ours", 18, "Female", today, faith, parents=[pid])
    son8 = mint(conn, "ch_cp_h2", "Hunta of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau8, p_loc)
    set_edge(conn, dau8, son8, "ATTRACTION_TO", -100)
    set_edge(conn, dau8, son8, "OPINION_OF", -100)
    r = matches.offer(conn, pid, r2, {"ours": dau8, "theirs": son8}, state["d"], "letter")
    iid_h = r.get("inst_id")
    contracts.tell(conn, iid_h, dau8, "talk")      # appeals; the lord never answers
    due = con(iid_h).get("due_day")
    set_today(conn, due + 1)
    lines = contracts.daily(conn, due + 1)
    check("H the due day passed: it LAPSED, the lord is told (a tiding)",
          con(iid_h).get("state") == "lapsed" and any("lapsed" in l for l in lines), str(lines))
    check("H the souls are free again", not ({dau8, son8} & matches.souls_in_flight(conn)))
    petitions.daily(conn, due + 1)
    check("H the waiting appeal leaves with it", appeal_pet(dau8) is None)
    set_today(conn, state["d"])

    # ---- I: no double contract
    dau9 = mint(conn, "ch_cp_i1", "Ithamar of Ours", 18, "Female", today, faith, parents=[pid])
    son9 = mint(conn, "ch_cp_i2", "Ine of Theirs", 18, "Male", today, faith, parents=[r2])
    r = matches.offer(conn, pid, r2, {"ours": dau9, "theirs": son9}, state["d"], "letter")
    iid_i = r.get("inst_id")
    advance(max(1, int(r.get("arrive_day") or state["d"]) - state["d"]))
    check("I the instrument is answered but the contract still open: the souls are held",
          inst_of(iid_i).get("state") == "answered" and con(iid_i).get("state") == "open"
          and {dau9, son9} <= matches.souls_in_flight(conn),
          f"{inst_of(iid_i).get('state')} {con(iid_i).get('state')}")
    son9b = mint(conn, "ch_cp_i3", "Ingeld of Theirs", 18, "Male", today, faith, parents=[r2])
    dup = matches.offer(conn, pid, r2, {"ours": dau9, "theirs": son9b}, state["d"], "letter")
    check("I a second contract for her is refused", dup.get("ok") is False, str(dup))
    dup2 = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son9b}, state["d"], "present")
    check("I one already promised cannot be offered again", dup2.get("ok") is False, str(dup2))

    # ---- J: the envoy and the letter
    from db import council_engine, officer_missions as om
    chan = om.seat_holder(conn, pid, "chancellor")
    if not chan:
        chan = mint(conn, "ch_cp_j0", "Jaenberht the Chancellor", 40, "Male", today, faith)
        council_engine._appoint_officer(conn, pid, chan,
                                        council_engine.seat_role(conn, pid, "chancellor"))
    place(conn, chan, p_loc)
    dau10 = mint(conn, "ch_cp_j1", "Jutta of Ours", 18, "Female", today, faith, parents=[pid])
    son10 = mint(conn, "ch_cp_j2", "Joce of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau10, p_loc)
    dau11 = mint(conn, "ch_cp_j3", "Judith of Ours", 18, "Female", today, faith, parents=[pid])
    son11 = mint(conn, "ch_cp_j4", "Jorund of Theirs", 18, "Male", today, faith, parents=[r2])
    r = matches.offer(conn, pid, r2, {"ours": dau10, "theirs": son10}, state["d"], "letter")
    iid_j = r.get("inst_id")
    if om.seat_holder(conn, pid, "chancellor") == chan:
        e = contracts.send_envoy(conn, iid_j, dau10, chan)
        rj = row(iid_j, dau10)
        check("J the chancellor under one roof tells her today, by envoy",
              e.get("ok") and rj.get("knows") and rj.get("channel") == "envoy", str(e) + str(rj))
        far = r2_loc if (r2_loc and contracts._fort(conn, r2) != contracts._fort(conn, pid)) else None
        if far:
            dau13 = mint(conn, "ch_cp_j5", "Jorunn of Ours", 18, "Female", today, faith,
                         parents=[pid])
            son13 = mint(conn, "ch_cp_j6", "Jocel of Theirs", 18, "Male", today, faith,
                         parents=[r2])
            place(conn, dau13, far)          # fostered at the other court
            r = matches.offer(conn, pid, r2, {"ours": dau13, "theirs": son13},
                              state["d"], "letter")
            iid_jf = r.get("inst_id")
            e = contracts.send_envoy(conn, iid_jf, dau13, chan)
            check("J far away, the chancellor rides (days on the road)",
                  e.get("ok") and int(e.get("days") or 0) >= 1, str(e))
            busy = contracts.send_envoy(conn, iid_jf, dau13, chan)
            check("J he cannot be sent twice while he rides", busy.get("ok") is False, str(busy))
            check("J not yet told while he rides", not row(iid_jf, dau13).get("knows"))
            advance(int(e.get("days") or 1))
            rjf = row(iid_jf, dau13)
            check("J on his arrival she is told (envoy); her answer comes back with him",
                  rjf.get("knows") and rjf.get("channel") == "envoy" and (
                      rjf.get("answer") == "appeal"
                      or rjf.get("reply_day", 0) >= state["d"] + int(e.get("days") or 1) - 1),
                  str(rjf))
    else:
        check("J fixture: the chancellor is seated", False)
    r = matches.offer(conn, pid, r2, {"ours": dau11, "theirs": son11}, state["d"], "letter")
    iid_k = r.get("inst_id")
    ok_l, why_l = contracts.letter_ok(conn, pid, dau11, iid_k)
    check("J a letter may carry the match to her", ok_l, why_l)
    pe._made_known_to(conn, {"contract_ids": [iid_k], "sender_cid": pid,
                             "recipient_cid": dau11, "deed_ids": []}, dau11,
                      state["d"] * 1440 + 600)
    rk = row(iid_k, dau11)
    check("J read, the letter tells her (channel letter); her answer rides back",
          rk.get("knows") and rk.get("channel") == "letter" and (
              rk.get("answer") == "appeal" or rk.get("reply_day", 0) >= state["d"]), str(rk))
    ok_l2, _w = contracts.letter_ok(conn, pid, dau11, iid_k)
    check("J one told already cannot be told again", not ok_l2)

    # ---- K: the docket
    m_all = matters.docket(conn, pid)
    card = next((m for m in m_all if m["id"] == f"contract:{iid_i}"), None)
    check("K an open match is a card (source contract)",
          card is not None and card["source"] == "contract", str([m["id"] for m in m_all])[:300])
    dau12 = mint(conn, "ch_cp_k1", "Kendra of Ours", 18, "Female", today, faith, parents=[pid])
    son12 = mint(conn, "ch_cp_k2", "Kenelm of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau12, p_loc)
    set_edge(conn, dau12, son12, "ATTRACTION_TO", -100)
    set_edge(conn, dau12, son12, "OPINION_OF", -100)
    r = matches.offer(conn, pid, r2, {"ours": dau12, "theirs": son12}, state["d"], "letter")
    iid_m = r.get("inst_id")
    m_all = matters.docket(conn, pid)
    card = next((m for m in m_all if m["id"] == f"contract:{iid_m}"), None)
    tellv = next((v for v in (card or {}).get("verbs") or [] if v["id"] == "tell"), None)
    check("K the card is about the untold daughter and offers the telling",
          card and dau12 in card["about"] and tellv and tellv["enabled"]
          and any(c_["id"] == dau12 for c_ in tellv.get("choices") or []), str(card)[:400])
    res = matters.act(conn, pid, f"contract:{iid_m}", "tell", {"cid": dau12})
    check("K telling from the docket in her presence works", res.get("ok"), str(res))
    pcard = next((m for m in matters.docket(conn, pid)
                  if m.get("kind") == "appeal" and m["ref"].get("cid") == dau12), None)
    check("K her appeal is a card with hold firm / relent / bargain",
          pcard and {"hold_firm", "relent", "bargain"} <= {v["id"] for v in pcard["verbs"]},
          str(pcard)[:300])
    fm = matters.for_members(conn, pid, [dau12], fresh=True)
    check("K in a talk with her the appeal is a chip", any(x["id"] == (pcard or {}).get("id")
                                                          for x in fm), str(fm)[:300])
    if pcard:
        res = matters.act(conn, pid, pcard["id"], "hold_firm", {})
        check("K answered from the docket", res.get("ok"), str(res))

    # ---- L: the one-night table
    from db import lovers
    n_yes = mint(conn, "ch_cp_l1", "Leofrun", 24, "Female", today, faith)
    n_no = mint(conn, "ch_cp_l2", "Lufa", 24, "Female", today, faith)
    n_jade = mint(conn, "ch_cp_l3", "Lioba", 24, "Female", today, faith)
    for n_, a_ in ((n_yes, 100), (n_no, -100), (n_jade, 100)):
        set_edge(conn, n_, pid, "ATTRACTION_TO", a_)
        set_edge(conn, n_, pid, "OPINION_OF", a_)
    now = state["d"] * 1440 + 1320
    got = lovers.on_intimacy(conn, pid, n_yes, now, bed=True)
    check("L a bed with one who is no lover makes NO lover on the act",
          got is False and not lovers_(conn, pid, n_yes))
    card = next((x for x in contracts.night_cards(conn, pid)
                 if x["other"] == n_yes), None)
    check("L the night is a matter for the lord", bool(card), str(contracts.night_cards(conn, pid)))
    res = contracts.answer_night(conn, card["id"], pid, "again") if card else {}
    check("L both yes -> lovers", res.get("outcome") == "lovers" and lovers_(conn, pid, n_yes),
          str(res))
    contracts.on_bed(conn, pid, n_no, minute=now)
    card = next((x for x in contracts.night_cards(conn, pid) if x["other"] == n_no), None)
    op_no = score(conn, n_no, pid, "OPINION_OF")
    res = contracts.answer_night(conn, card["id"], pid, "again") if card else {}
    check("L lord yes / NPC no -> nothing: no lover, no change in her",
          res.get("outcome") == "one_night" and not lovers_(conn, pid, n_no)
          and score(conn, n_no, pid, "OPINION_OF") == op_no, str(res))
    check("L ...and the night is a one_night deed", bool(deed_of(conn, "one_night", n_no)))
    contracts.on_bed(conn, pid, n_jade, minute=now)
    card = next((x for x in contracts.night_cards(conn, pid) if x["other"] == n_jade), None)
    op_j = score(conn, n_jade, pid, "OPINION_OF")
    res = contracts.answer_night(conn, card["id"], pid, "once_was_enough") if card else {}
    check("L NPC yes / lord no -> she is JADED",
          res.get("outcome") == "one_night"
          and score(conn, n_jade, pid, "OPINION_OF") == op_j + contracts.JADED_OPINION,
          f"{op_j} -> {score(conn, n_jade, pid, 'OPINION_OF')}")
    a1 = mint(conn, "ch_cp_l4", "Wulfstan", 26, "Male", today, faith)
    a2 = mint(conn, "ch_cp_l5", "Wynflaed", 25, "Female", today, faith)
    for x_, y_ in ((a1, a2), (a2, a1)):
        set_edge(conn, x_, y_, "ATTRACTION_TO", 100)
        set_edge(conn, x_, y_, "OPINION_OF", 100)
    lovers.on_intimacy(conn, a1, a2, now, bed=True)
    check("L two NPCs: nothing while the night goes on", not lovers_(conn, a1, a2))
    contracts.nights_daily(conn, now // 1440 + 2)
    check("L two NPCs both yes: lovers when the night is over", lovers_(conn, a1, a2))
    b1 = mint(conn, "ch_cp_l6", "Beornwulf", 26, "Male", today, faith)
    b2 = mint(conn, "ch_cp_l7", "Beorhtgifu", 25, "Female", today, faith)
    for x_, y_ in ((b1, b2), (b2, b1)):
        set_edge(conn, x_, y_, "ATTRACTION_TO", -100)
        set_edge(conn, x_, y_, "OPINION_OF", -100)
    did = deeds.record_intimacy(conn, b1, b2, place_id="", minute=now)
    did2 = deeds.record_intimacy(conn, b1, b2, place_id="", minute=now + 120)
    par_b = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.part_of", {"d": did})
    check("L two beds in one night are one night, one affair",
          did and did2 and par_b and par_b[0] == (one(
              conn, "MATCH (d:Deed {id: $d}) RETURN d.part_of", {"d": did2}) or [None])[0]
          and len([n for n in contracts.nights(conn)
                   if sorted((n["a"], n["b"])) == sorted((b1, b2))]) == 1)
    contracts.nights_daily(conn, now // 1440 + 2)
    pd_b = deeds.get(conn, par_b[0]) if par_b and par_b[0] else {}
    check("L the record of a bed between two NPCs with no tie, the night over: "
          "one_night, and the affair it opened is closed",
          not lovers_(conn, b1, b2) and bool(deed_of(conn, "one_night", b1))
          and pd_b and not pd_b.get("ongoing"), str(pd_b)[:200])
    c1 = mint(conn, "ch_cp_l8", "Cwenburh", 24, "Female", today, faith)
    contracts.on_bed(conn, pid, c1, minute=now)
    contracts.nights_daily(conn, state["d"] + contracts.NIGHT_ANSWER_DAYS + 1)
    check("L a night the lord lets lie: his silence is a no",
          not any(x["other"] == c1 for x in contracts.night_cards(conn, pid))
          and bool(deed_of(conn, "one_night", c1)))

    review_fixes(conn, pid, r2, others, today, faith, p_loc, r2_loc, state,
                 advance, inst_of, con, row, appeal_pet, wife)

    mind_lane(conn, pid, r2, r2_loc, p_loc, today, faith, state, advance,
              inst_of, con, row)

    ruler_age16(conn, pid, r2, today, faith, state)

    matches.verdict = real_verdict


def ruler_age16(conn, pid, r2, today, faith, state):
    """AGE16 (user 2026-11-29, "answer for a character over 16"): a RULER
    answers his own marriage offers from 16; at 12-15 his guardian does - his
    regent where one rules, else the parent / liege fallback. Non-rulers keep
    the romance floor (18). NPC ruler and the player, ages 15 and 16."""
    from db import contracts
    day = state["d"]
    # the probe's clock has moved on since the fixture: ages count from today's day
    today = datetime.date.fromordinal(day)
    kid = mint(conn, "ch_cp_ag1", "Agna of Theirs", 15, "Female", today, faith)
    kid16 = mint(conn, "ch_cp_ag2", "Agil of Theirs", 16, "Male", today, faith)

    def dob_of(cid):
        return one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": cid})[0]

    def set_age(cid, age):
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                     {"c": cid, "d": datetime.date(today.year - age, 1, 1)})

    saved = {pid: dob_of(pid), r2: dob_of(r2)}
    real_rg = contracts._regent_guardian
    try:
        # non-rulers unchanged: 15 and 16 are both under the romance floor
        check("AGE16 a non-ruler of 15 is answered for on a proposal",
              contracts._answers_by_guardian(conn, kid, day, "proposal"))
        check("AGE16 a non-ruler of 16 is still answered for (romance floor 18)",
              contracts._answers_by_guardian(conn, kid16, day, "proposal"))
        for who, label in ((r2, "NPC ruler"), (pid, "the player")):
            set_age(who, 15)
            check(f"AGE16 {label} of 15: his guardian answers a proposal",
                  contracts._answers_by_guardian(conn, who, day, "proposal"))
            check(f"AGE16 {label} of 15 answers a non-marriage ask himself",
                  not contracts._answers_by_guardian(conn, who, day, "service"))
            set_age(who, 16)
            check(f"AGE16 {label} of 16 answers his own proposal",
                  not contracts._answers_by_guardian(conn, who, day, "proposal"))
            set_age(who, 15)
        set_age(r2, 30)

        # the player of 15, WITHOUT a regent (none to be found at his seat):
        # the parent / liege fallback answers; his own row never waits on chips
        set_age(pid, 15)
        contracts._regent_guardian = lambda c_, x: None if x == pid else real_rg(c_, x)
        c = contracts.new_contract(conn, r2, pid, kid16, pid, day, kind="proposal")
        me = contracts.party(c, pid) or {}
        gs = [r for r in c["parties"] if r["side"] == "theirs" and r["role"] == "guardian"]
        check("AGE16 player of 15, no regent: his row is minor and a guardian answers for him",
              me.get("minor") and bool(gs) and contracts._answered_for(conn, c, pid),
              str(c["parties"])[:300])
        inst = {"id": "probe_age16_a", "from_cid": r2, "to_cid": pid, "state": "arrived",
                "arrived_day": day, "kind": "proposal",
                "payload": {"via": "letter", "ours": kid16, "theirs": pid, "contract": c}}
        out, _why = contracts._regent_answer_arrival(conn, inst, c, day)
        me = contracts.party(c, pid) or {}
        check("AGE16 player of 15, no regent: the offer is answered for him (nothing left to his chips)",
              out in ("accepted", "refused") and inst.get("state") == "answered"
              and me.get("answered"), f"{out} {inst.get('state')} {me}")

        # batch-1129b review: a BETROTHAL keeps the ruler's counterparty row
        # (never a subject one) - reconcile must not strip its minor stamp
        c = contracts.new_contract(conn, r2, pid, kid16, pid, day, kind="betrothal")
        inst = {"id": "probe_age16_b", "from_cid": r2, "to_cid": pid, "state": "arrived",
                "arrived_day": day, "kind": "betrothal",
                "payload": {"via": "letter", "ours": kid16, "theirs": pid, "contract": c}}
        contracts._reconcile_regency(conn, inst, c, day)
        me = contracts.party(c, pid) or {}
        check("AGE16 player of 15, no regent, a BETROTHAL: still minor after reconcile, answered for",
              me.get("minor") and contracts._answered_for(conn, c, pid),
              str(c["parties"])[:300])
        # ...and a proposal ARRIVING to him is answered on arrival day, his
        # chips refused (the guardian answers, never the boy)
        c = contracts.new_contract(conn, r2, pid, kid16, pid, day, kind="proposal")
        inst = {"id": "probe_age16_c", "from_cid": r2, "to_cid": pid, "state": "arrived",
                "arrived_day": day, "kind": "proposal",
                "payload": {"via": "letter", "ours": kid16, "theirs": pid, "contract": c}}
        lines = contracts.on_player_answer(conn, inst, c, "accept", day)
        check("AGE16 player of 15, no regent: his own Accept is refused",
              not (contracts.party(c, pid) or {}).get("answered")
              and c.get("state") == contracts.OPEN, f"{lines} {c.get('state')}")
        contracts._arrive_contract_inst(conn, inst, day)
        check("AGE16 player of 15, no regent: a proposal is answered for him on arrival",
              inst.get("state") == "answered", f"{inst.get('state')} {str(c['parties'])[:300]}")

        # the player of 15 WITH a regent: the regent's row answers
        contracts._regent_guardian = lambda c_, x: kid16 if x == pid else real_rg(c_, x)
        c = contracts.new_contract(conn, r2, pid, kid, pid, day, kind="proposal")
        me = contracts.party(c, pid) or {}
        reg = contracts.party(c, kid16) or {}
        check("AGE16 player of 15 under a regent: his row is minor, the regent is his guardian",
              me.get("minor") and reg.get("role") == "guardian", str(c["parties"])[:300])

        # the player of 16 (no regency at 16): his own word, no guardian row
        contracts._regent_guardian = real_rg
        set_age(pid, 16)
        c = contracts.new_contract(conn, r2, pid, kid, pid, day, kind="proposal")
        me = contracts.party(c, pid) or {}
        # (a proposal may still list a house guardian who is told; he does not answer for him)
        check("AGE16 player of 16: he answers himself (row not minor, his own the answer)",
              not me.get("minor") and me.get("is_cp")
              and not contracts._answered_for(conn, c, pid),
              str(c["parties"])[:300])
    finally:
        contracts._regent_guardian = real_rg
        for cid, dob in saved.items():
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": cid, "d": dob})


def review_fixes(conn, pid, r2, others, today, faith, p_loc, r2_loc, state,
                 advance, inst_of, con, row, appeal_pet, wife):
    """The Argon review of P3 (2026-10-21), one section per finding."""
    from db import diplomacy as dp, matches, contracts, petitions, matters
    from db import religion_mechanics as rm, lieges, deeds, lovers, alliances
    from db import post_engine as pe
    from db import lifecycle_engine as lc

    def knows_deed(cid, did):
        return bool(did and one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                                      "(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))

    def sour(a, b):
        set_edge(conn, a, b, "ATTRACTION_TO", -100)
        set_edge(conn, a, b, "OPINION_OF", -100)

    # ---- M (finding 1): sealing tells nobody; the lord may tell her after
    dau = mint(conn, "ch_cp_m1", "Merewyn of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_m2", "Moll of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau, p_loc)              # under the lord's own roof
    sour(dau, son)
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son}, state["d"], "present")
    iid = r.get("inst_id")
    did = con(iid).get("deed_id")
    check("M face to face it seals; the untold daughter under his roof stays UNTOLD",
          con(iid).get("state") == "sealed" and not row(iid, dau).get("knows")
          and not knows_deed(dau, did), str(row(iid, dau)))
    advance(1)
    check("M ...and a day on she is still untold (no 'word' at the sealing)",
          not row(iid, dau).get("knows"), str(row(iid, dau)))
    t = contracts.tell(conn, iid, dau, "talk")
    check("M the lord tells her himself AFTER binding: channel talk, she appeals",
          t.get("ok") and row(iid, dau).get("channel") == "talk"
          and row(iid, dau).get("appeal") == "open"
          and row(iid, dau).get("why") != "last_to_know", str(row(iid, dau)))
    pet = appeal_pet(dau)
    if pet:
        petitions.answer(conn, pid, pet["id"], "hold_firm")
    kid = mint(conn, "ch_cp_m3", "Mildgyth of Ours", 9, "Female", today, faith,
               parents=[pid, wife])
    kson = mint(conn, "ch_cp_m4", "Mucca of Theirs", 10, "Male", today, faith, parents=[r2])
    place(conn, kid, p_loc)
    place(conn, wife, p_loc)
    r = matches.offer(conn, pid, r2, {"ours": kid, "theirs": kson}, state["d"], "present")
    iid_k = r.get("inst_id")
    did_k = con(iid_k).get("deed_id")
    check("M an untold GUARDIAN (the child's mother) is kept out of the deed's first knowers",
          con(iid_k).get("state") == "sealed" and not row(iid_k, wife).get("knows")
          and not knows_deed(wife, did_k), str(row(iid_k, wife)))

    # ---- N (finding 2): word in flight holds the match; no second telling
    dau = mint(conn, "ch_cp_n1", "Nothgyth of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_n2", "Nodda of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau, p_loc)
    set_edge(conn, dau, son, "ATTRACTION_TO", 100)
    set_edge(conn, dau, son, "OPINION_OF", 100)
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son}, state["d"], "letter")
    iid = r.get("inst_id")
    check("N a letter carrying it marks her row IN FLIGHT",
          contracts.mark_in_flight(conn, iid, dau, "letter:probe_n")
          and row(iid, dau).get("in_flight") == "letter:probe_n")
    t2 = contracts.tell(conn, iid, dau, "talk")
    check("N a second telling while it rides is refused", t2.get("ok") is False, str(t2))
    arrive = int(r.get("arrive_day") or state["d"])
    advance(max(1, arrive - state["d"]))
    rd = int(row(iid, r2).get("reply_day") or state["d"])
    advance(max(1, rd - state["d"]) + 1)
    check("N the other house's yes has reached him, yet the rider holds it: no promise",
          row(iid, r2).get("reached") and con(iid).get("state") == "open"
          and not betrothed(conn, dau, son), str(con(iid).get("state")))
    contracts.on_letter(conn, {"id": "probe_n", "contract_ids": [iid], "sender_cid": pid,
                               "recipient_cid": dau}, dau, state["d"] * 1440 + 600)
    check("N the letter lands: she is told (letter), says yes, and it binds",
          row(iid, dau).get("channel") == "letter" and row(iid, dau).get("answer") == "yes"
          and con(iid).get("state") == "sealed", str(row(iid, dau)))
    far = r2_loc if (r2_loc and contracts._fort(conn, r2) != contracts._fort(conn, pid)) else None
    if far:
        c_t = contracts.new_contract(conn, r2, pid, son, dau, state["d"])
        rr = contracts.party(c_t, dau)
        got = contracts._reply_day(conn, c_t, rr, "talk", state["d"])
        check("N the lord as COUNTERPARTY: his daughter's yes still rides to the proposer",
              got > state["d"], f"{got} vs {state['d']}")
    else:
        print("        (N reply-road check skipped: the two rulers share a roof)")

    # ---- O (finding 3): a death voids an open contract
    dau = mint(conn, "ch_cp_o1", "Osgyth of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_o2", "Osric of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau, p_loc)
    sour(dau, son)
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son}, state["d"], "letter")
    iid = r.get("inst_id")
    contracts.tell(conn, iid, dau, "talk")
    check("O fixture: her appeal waits", bool(appeal_pet(dau)))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": son})
    advance(1)
    petitions.daily(conn, state["d"])
    check("O the betrothed-to-be dies: the contract is VOID, the souls free, the appeal gone",
          con(iid).get("state") == "void" and appeal_pet(dau) is None
          and dau not in matches.souls_in_flight(conn), str(con(iid).get("state")))
    dau = mint(conn, "ch_cp_o3", "Odela of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_o4", "Offa of Theirs", 18, "Male", today, faith, parents=[r2])
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son}, state["d"], "letter")
    iid = r.get("inst_id")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": r2})
    contracts.daily(conn, state["d"])
    check("O the other ruler dies before it binds: the contract and its proposal are void",
          con(iid).get("state") == "void" and inst_of(iid).get("state") == "void",
          f"{con(iid).get('state')} {inst_of(iid).get('state')}")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": r2})

    # ---- T (finding 8): a bargain that leaves her unwilling keeps the appeal open
    dau = mint(conn, "ch_cp_t1", "Tette of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_t2", "Tola of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau, p_loc)
    sour(dau, son)
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son}, state["d"], "letter")
    iid = r.get("inst_id")
    contracts.tell(conn, iid, dau, "talk")
    pet = appeal_pet(dau)
    st0 = row(iid, dau).get("stance")
    ans = petitions.answer(conn, pid, pet["id"], "bargain") if pet else {}
    rt = row(iid, dau)
    if st0 == "unwilling":
        check("T bargained unwilling -> reluctant: still set against it, the appeal STAYS open",
              ans.get("ok") and rt.get("stance") == "reluctant" and rt.get("appeal") == "open"
              and appeal_pet(dau) is not None, str(rt))
        ans2 = petitions.answer(conn, pid, pet["id"], "hold_firm")
        ads = deed_of(conn, "appeal", dau)
        check("T then held firm: she submits, and each answer is its OWN appeal deed",
              ans2.get("ok") and row(iid, dau).get("answer") == "submitted"
              and len({d for d, _r, _f in ads}) == 2, str(ads))
    else:
        print(f"        (T skipped: her stance is {st0}, not unwilling)")

    # ---- U (finding 9): the chips are scoped - answer with the proposer, tell the untold
    dau = mint(conn, "ch_cp_u1", "Udela of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_u2", "Uhtred of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, dau, p_loc)
    r = matches.offer(conn, r2, pid, {"ours": son, "theirs": dau}, state["d"], "present")
    iid = r.get("inst_id")
    mid = f"contract:{iid}"
    fm_r = matters.for_members(conn, pid, [r2], fresh=True)
    fm_d = matters.for_members(conn, pid, [dau], fresh=True)
    ch_r = next((x for x in fm_r if x["id"] == mid), None)
    ch_d = next((x for x in fm_d if x["id"] == mid), None)
    vr = {v["id"] for v in (ch_r or {}).get("verbs") or []}
    vd = {v["id"] for v in (ch_d or {}).get("verbs") or []}
    check("U in a talk with the PROPOSER the match offers its answer, not the telling",
          ch_r is not None and "answer" in vr and "tell" not in vr, str(ch_r)[:300])
    check("U in a talk with the untold daughter it offers the telling, not the answer",
          ch_d is not None and "tell" in vd and "answer" not in vd, str(ch_d)[:300])
    # P6: in a talk the telling tells the soul of the talk - no list of names
    # to pick (a "Tell › Uhtred" chip in a talk with Udela would tell Udela)
    tv = next((v for v in (ch_d or {}).get("verbs") or [] if v["id"] == "tell"), {})
    check("U6 the talk's telling carries no list of names", not tv.get("choices"), str(tv))
    # P6: the docket card names the two to be promised, and the lord as 'you'
    cd6 = next((x for x in contracts.cards(conn, pid) if x["iid"] == iid), None)
    pair = [p.get("cid") for p in (cd6 or {}).get("pair") or []]
    check("U6 the card names the pair", cd6 is not None and set(pair) == {son, dau}, str(cd6)[:300])
    me6 = next((p for p in (cd6 or {}).get("parties") or [] if p.get("cid") == pid), {})
    check("U6 the lord's own row is marked as his", me6.get("is_you") is True, str(me6))
    m6 = next((x for x in matters.docket(conn, pid) if x["id"] == mid), None)
    check("U6 the docket's leaf carries the pair and the parties",
          m6 is not None and len((m6.get("ref") or {}).get("pair") or []) == 2
          and (m6.get("ref") or {}).get("parties"), str(m6)[:300])
    bad = matters.resolve_chip(conn, pid, dau, mid, "answer", "accept")
    check("U the answer cannot be raised with her", bad.get("ok") is False, str(bad))
    rc = matters.resolve_chip(conn, pid, r2, mid, "decree", "accept")
    check("U 'decree' answers a contract too (the alias)", rc.get("ok"), str(rc))
    res = matters.act(conn, pid, mid, "decree", {"choice": "accept"})
    check("U ...and acts", res.get("ok") and row(iid, pid).get("answer") == "yes", str(res))

    # ---- V (finding 10): no lapse tiding of a proposal that never reached him;
    # the reply's alliance sentence
    son = mint(conn, "ch_cp_v1", "Wada of Theirs", 18, "Male", today, faith, parents=[r2])
    dau = mint(conn, "ch_cp_v2", "Wenna of Ours", 18, "Female", today, faith, parents=[pid])
    from db import name_knowledge
    for x_ in (son, dau):        # names he knows, so the tiding would name them
        name_knowledge.ensure_knows_name(conn, pid, x_, "letter", state["d"] * 1440)
    r = matches.offer(conn, r2, pid, {"ours": son, "theirs": dau}, state["d"], "letter")
    iid = r.get("inst_id")
    due = con(iid).get("due_day")
    nm = dp.label_of(conn, pid, dau)
    check("V fixture: the lord knows her name", "unknown" not in nm, nm)
    lines = contracts.daily(conn, due + 1) if due else []
    check("V a proposal to the lord that never reached him lapses UNTOLD (no tiding)",
          con(iid).get("state") == "lapsed" and not any(nm in ln for ln in lines),
          str(lines))
    txt = matches._narrate_reply(conn, {"from_cid": r2, "payload": {
        "outcome": "accepted", "contract": True, "alliance": True, "allied": False,
        "ours": son, "theirs": dau}})
    check("V the reply to a contract asking an alliance says it is sealed WITH the binding",
          "when the match binds" in txt and "are to stand as allies" not in txt, txt)

    # ---- R (finding 6): relent after binding ends the pact; the deed never dropped
    dau = mint(conn, "ch_cp_r1", "Rowena of Ours", 18, "Female", today, faith, parents=[pid])
    son = mint(conn, "ch_cp_r2", "Rothgar of Theirs", 18, "Male", today, faith, parents=[r2])
    sour(dau, son)
    place(conn, dau, None)
    r = matches.offer(conn, pid, r2, {"ours": dau, "theirs": son, "alliance": True},
                      state["d"], "present")
    iid = r.get("inst_id")
    allied = bool((inst_of(iid).get("payload") or {}).get("allied"))
    if r.get("ok") and allied:
        key = [k for k, v in alliances.load_state(conn)["consents"].items()
               if set(v.get("marriage") or []) == {dau, son}]
        place(conn, dau, p_loc)
        contracts.tell(conn, iid, dau, "talk")
        pet = appeal_pet(dau)
        if pet:
            petitions.answer(conn, pid, pet["id"], "relent")
        cons = alliances.load_state(conn)["consents"]
        check("R relent after binding: the match broken AND the pact sealed with it ended",
              con(iid).get("state") == "broken" and key and not any(k in cons for k in key),
              f"{con(iid).get('state')} {key}")
    else:
        print(f"        (R alliance skipped: the pact was not sealed - {r.get('reason') or 'a brake'})")
    a_ = mint(conn, "ch_cp_r3", "Raedwulf", 20, "Male", today, faith)
    b_ = mint(conn, "ch_cp_r4", "Rimhild", 19, "Female", today, faith)
    rm.betroth(conn, a_, b_, datetime.date.fromordinal(state["d"] + 300))
    did = rm.break_betrothal(conn, a_, b_, b_, state["d"], freed="")
    check("R break_betrothal with no `freed` (jilter one of the pair) still mints the deed",
          bool(did) and any(r_ == "jilted" for _d, r_, _f in deed_of(conn, "betrothal_broken", a_)),
          str(did))

    # ---- Q (finding 5): the one-night lanes
    x1 = mint(conn, "ch_cp_q1", "Quenild", 24, "Female", today, faith)
    x2 = mint(conn, "ch_cp_q2", "Quentin", 25, "Male", today, faith)
    now = state["d"] * 1440 + 1200
    deeds.record_intimacy(conn, x1, x2, minute=now - 3000, consummated=False)
    check("Q fixture: a seen embrace opened an affair parent (no bed)",
          bool(deeds.affair_of(conn, x1, x2, mint=False)))
    check("Q a LATER bed still opens the one-night matter (an affair deed is no tie)",
          contracts.on_bed(conn, x1, x2, minute=now) is not None)
    m1 = mint(conn, "ch_cp_q3", "Quendrida", 30, "Female", today, faith)
    m2 = mint(conn, "ch_cp_q4", "Quichelm", 32, "Male", today, faith)
    for a_, b_ in ((m1, m2), (m2, m1)):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)", {"a": a_, "b": b_})
    set_edge(conn, m1, pid, "ATTRACTION_TO", 40)
    set_edge(conn, m1, pid, "OPINION_OF", 0)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $e, "
                 "c.hidden_traits = $e", {"c": m1, "e": ["Patient"]})
    deeds.record_intimacy(conn, pid, m1, minute=now)
    nrec = next((n for n in contracts.nights(conn)
                 if sorted((n["a"], n["b"])) == sorted((pid, m1))), {})
    adul = one(conn, "MATCH (c:Character {id: $c}) RETURN c.hidden_traits", {"c": m1})
    check("Q a married soul's answer is weighed BEFORE the bed makes her an Adulterer",
          nrec.get("answers", {}).get(m1) == "no" and "Adulterer" in list((adul or [[]])[0] or []),
          str(nrec.get("answers")))
    y1 = mint(conn, "ch_cp_q5", "Quena", 24, "Female", today, faith)
    y2 = mint(conn, "ch_cp_q6", "Quinton", 25, "Male", today, faith)
    contracts.on_bed(conn, y1, y2, minute=now)
    lovers.bind(conn, y1, y2)             # a courting date's verdict comes after its bed
    contracts.nights_daily(conn, now // 1440 + 2)
    yrec = next((n for n in contracts.nights(conn)
                 if sorted((n["a"], n["b"])) == sorted((y1, y2))), {})
    check("Q a night whose pair became lovers since settles onto NOTHING (no one_night)",
          yrec.get("state") == "tied" and not deed_of(conn, "one_night", y1), str(yrec)[:200])
    z1 = mint(conn, "ch_cp_q7", "Quendred", 24, "Female", today, faith)
    contracts.on_bed(conn, pid, z1, minute=now)
    lovers.bind(conn, pid, z1)
    check("Q ...and the lord's own night card goes when they are lovers",
          not any(x["other"] == z1 for x in contracts.night_cards(conn, pid)))
    w1 = mint(conn, "ch_cp_q8", "Quenburga", 24, "Female", today, faith)
    w2 = mint(conn, "ch_cp_q9", "Quidric", 25, "Male", today, faith)
    lc.consummate(conn, w1, w2, "tryst|probe", night=False)
    check("Q an affair thread's tryst (night=False) opens no night",
          not any(sorted((n["a"], n["b"])) == sorted((w1, w2)) for n in contracts.nights(conn)))
    v1 = mint(conn, "ch_cp_qa", "Quenhild", 24, "Female", today, faith)
    v2 = mint(conn, "ch_cp_qb", "Quiric", 25, "Male", today, faith)
    lc.consummate(conn, v1, v2, f"proposition|{v1}|{v2}|{now}")
    check("Q a mechanical proposition's bed opens the night and makes NO lover",
          any(sorted((n["a"], n["b"])) == sorted((v1, v2)) for n in contracts.nights(conn))
          and not lovers_(conn, v1, v2))

    # ---- S (finding 7): a married soul answers to the house she married into
    if lieges.is_ruler(conn, r2):
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": r2, "k": wife})
        check("S the lord's wife, a ruler's daughter, answers to her HUSBAND",
              lieges.ruler_of_subject(conn, wife) == pid,
              str(lieges.ruler_of_subject(conn, wife)))
    c_s = contracts.new_contract(conn, pid, r2, "x", "y", state["d"])
    g_row = contracts._row(wife, "guardian", "theirs")
    check("S a contract appeal goes to the arranging ruler of that side",
          contracts._appeal_to(c_s, g_row) == r2)

    # ---- P (finding 4): an AI house's match for the lord's child is a contract;
    # the lord is told by letter and answers himself
    r3 = next((x for x in others if x != r2 and contracts._fort(conn, x)), None)
    if r3 and lieges.is_ruler(conn, r2):
        kid = mint(conn, "ch_cp_p1", "Pega of Ours", 9, "Female", today, faith,
                   parents=[pid, wife])
        kson = mint(conn, "ch_cp_p2", "Penda of a Third House", 10, "Male", today, faith,
                    parents=[r3])
        place(conn, kid, p_loc)
        r = matches.offer(conn, r2, r3, {"ours": kid, "theirs": kson}, state["d"], "letter")
        iid = r.get("inst_id")
        c_p = con(iid)
        mine = contracts.party(c_p, pid) or {}
        check("P an AI-to-AI match for the lord's grandchild-of-a-ruler is a CONTRACT, "
              "the lord a guardian row",
              r.get("ok") and c_p.get("state") == "open" and mine.get("role") == "guardian",
              str(r)[:200] + str(c_p.get("parties"))[:300])
        same = contracts._fort(conn, r2) and contracts._fort(conn, r2) == contracts._fort(conn, pid)
        if not same:
            check("P he is told by a LETTER from that ruler (word sent, in flight), "
                  "never answered for",
                  str(mine.get("in_flight") or "").startswith("word:")
                  and not mine.get("knows") and not mine.get("answered"), str(mine))
        advance(max(1, int(r.get("arrive_day") or state["d"]) - state["d"]))
        cpr = row(iid, r3)
        advance(max(1, int(cpr.get("reply_day") or state["d"]) - state["d"]) + 1)
        check("P the other house said yes and its reply is home - yet NO promise without him",
              con(iid).get("state") == "open" and not betrothed(conn, kid, kson),
              f"{con(iid).get('state')} {row(iid, r3)}")
        if not same:
            # the ruler's letter is the MODEL's (word.send_word): the facts
            # went to the word door, no fixed body anywhere; the drafter's
            # landing is stood in for with a body of the probe's own
            from db import word as word_
            ev = str(row(iid, pid).get("in_flight") or "").split(":", 1)[-1]
            wrec = ((word_._load(conn, ev) or {}).get("word")) or {}
            check("P the word names the match, its sender the ruler, no body",
                  iid in (wrec.get("contract_ids") or []) and wrec.get("sender") == r2
                  and wrec.get("scope") == "far" and bool(wrec.get("facts"))
                  and not any(k in wrec for k in ("body", "text")), str(wrec)[:300])
            lid = word_._post_letter(conn, r2, pid, {"body": "A letter of the model's."},
                                     [ev], state["d"] * 1440 + 500)
            letter = pe.load_letter(conn, lid) if lid else None
            check("P the letter carries the match", bool(letter)
                  and iid in (letter.get("contract_ids") or []), str(letter)[:200])
            if letter:
                contracts.on_letter(conn, letter, pid, state["d"] * 1440 + 600)
        mine = row(iid, pid)
        check("P read, he KNOWS of it - and his answer is still his own to give",
              mine.get("knows") and not mine.get("answered") and mine.get("stance") == "",
              str(mine))
        card = next((m for m in matters.docket(conn, pid) if m["id"] == f"contract:{iid}"), None)
        vids = {v["id"] for v in (card or {}).get("verbs") or []}
        check("P his docket offers consent / appeal, about the ruler who made it",
              card and {"consent", "appeal"} <= vids and r2 in card["about"], str(card)[:300])
        res = matters.act(conn, pid, f"contract:{iid}", "consent", {})
        check("P he consents (his own word)", res.get("ok")
              and row(iid, pid).get("answer") == "yes", str(res))
        advance(max(1, int(row(iid, pid).get("reply_day") or state["d"]) - state["d"]) + 1)
        check("P his consent reached the proposer: it binds",
              con(iid).get("state") == "sealed" and betrothed(conn, kid, kson),
              str(con(iid).get("state")))
    else:
        print("        (P skipped: no third seated ruling house)")


class LaneStub:
    """A stub completion for the mind lane: the answer is scripted PER KIND
    (sniffed from the offered acts), a list is consumed in order."""

    def __init__(self):
        import json
        import types
        self.json = json
        self.script = {}
        self.calls = []
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))
        self._types = types

    @staticmethod
    def kind_of(user):
        if "give your house's yes" in user:
            return "proposal"
        if "accept the match and bear it" in user:
            return "contract_answer"
        if "hold them to the match; they must bear it" in user:
            return "appeal_answer"
        if "want another night with them" in user:
            return "night"
        return "?"

    def _create(self, **kw):
        user = kw["messages"][1]["content"]
        kind = self.kind_of(user)
        self.calls.append((kind, user))
        ans = self.script.get(kind) or {}
        if isinstance(ans, list):
            ans = ans.pop(0) if ans else {}
        full = {"reasoning": "weighed it", "stance": "", "act": "", "line": ""}
        full.update(ans)
        msg = self._types.SimpleNamespace(content=self.json.dumps(full))
        return self._types.SimpleNamespace(
            choices=[self._types.SimpleNamespace(message=msg)])


def mind_lane(conn, pid, r2, r2_loc, p_loc, today, faith, state, advance,
              inst_of, con, row):
    """DEED REACTIONS P2 -> P3: the hooks that were `# P2:` markers. An
    ENRICHED counterparty / told soul / appeal ruler / night partner is queued
    on reaction_lane and the contract WAITS on it; the applier drives the same
    contract functions the rules path calls; a stale entry, a lost queue and
    a model that is not reachable fall back to the rules; a thin soul answers
    at once; the player is never queued."""
    from db import diplomacy as dp, matches, contracts, lovers, word
    from db import reaction_lane as rl
    from db import deeds

    stub = LaneStub()
    rl.reset()
    rl.CLIENT_OVERRIDE = stub

    def pump(extra_min=0):
        now = contracts._now(conn) + extra_min
        got = rl.take(conn, now, ())
        if got is None:
            return None
        entry, packet = got
        rl.claim(entry, now)
        rl.run_job(stub, entry, packet)
        return rl.apply_pending(conn, None)

    def drain(limit=8, extra_min=0):
        n = 0
        while n < limit and pump(extra_min) is not None:
            n += 1
        return n

    def enrich(cid, flag=True):
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $f",
                     {"c": cid, "f": not flag})

    def reply_of(iid):
        return [i for i in dp.load_state(conn)["instruments"].values()
                if i.get("kind") == matches.MATCH_REPLY and i.get("reply_of") == iid]

    def arrive(r):
        advance(max(1, int(r.get("arrive_day") or state["d"]) - state["d"]))

    def pump_kind(kind, tries=5):
        """Pump (a day at a time) until the model has been asked once more
        for `kind` - one decision a soul a day, one entry a pump."""
        n0 = sum(1 for k, _u in stub.calls if k == kind)
        for _ in range(tries):
            pump()
            if sum(1 for k, _u in stub.calls if k == kind) > n0:
                return True
            advance(1)
        return False

    def until_closed(iid, tries=150):
        for _ in range(tries):
            if con(iid).get("state") != "open":
                return
            advance(1)

    enrich(r2)
    check("ML fixture: the counterparty ruler is enriched",
          rl.enriched(conn, r2))

    # ---- the registry and the gates
    check("ML the four P3 kinds are on the lane",
          {"proposal", "contract_answer", "appeal_answer", "night"} <= set(rl.KINDS))
    check("ML the player is never queued (any of the kinds)",
          not contracts._ask_mind(conn, pid, "proposal", {"iid": "x"})
          and not rl.request(conn, pid, "night",
                             {"night": "n", "soul": pid, "other": r2}, 0))

    # ---- A: the counterparty's verdict is the model's (accept)
    dauA = mint(conn, "ch_ml_a1", "Maeve of Ours", 18, "Female", today, faith, parents=[pid])
    sonA = mint(conn, "ch_ml_a2", "Maldwyn of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonA, None)
    r = matches.offer(conn, pid, r2, {"ours": dauA, "theirs": sonA}, state["d"], "letter")
    iidA = r.get("inst_id")
    arrive(r)
    cp = row(iidA, r2)
    check("ML A it reached him: the verdict WAITS on the lane (marker, unanswered, "
          "instrument still arrived, no reply sent)",
          (cp.get("mind") or {}).get("kind") == "proposal" and not cp.get("answered")
          and inst_of(iidA).get("state") == "arrived" and not reply_of(iidA),
          str(cp) + inst_of(iidA).get("state", ""))
    check("ML A queued once for the ruler", len([e for e in rl.pending(r2)
                                                  if e["kind"] == "proposal"]) == 1)
    advance(1)
    check("ML A the contract waits on it (open, unbound, not lapsed)",
          con(iidA).get("state") == "open" and not betrothed(conn, dauA, sonA))
    stub.script["proposal"] = {"act": "accept", "reasoning": "a fair match"}
    out = pump()
    user = next((u for k, u in stub.calls if k == "proposal"), "")
    heads = [h for h in ("WHO YOU ARE", "WHAT HAS COME TO YOU", "THE PEOPLE IN IT",
                         "YOUR FIRST FEELING", "ACTS") if h in user]
    check("ML A the prompt: headings in order, no STANCES, the lane's system text verbatim",
          heads == ["WHO YOU ARE", "WHAT HAS COME TO YOU", "THE PEOPLE IN IT",
                    "YOUR FIRST FEELING", "ACTS"] and "STANCES" not in user
          and rl.REQUESTS and rl.REQUESTS[-1]["system"] == rl.SYSTEM
          and "refuse - refuse the match" in user, user[:400])
    cp = row(iidA, r2)
    check("ML A the model said accept: answered yes, the instrument answered, the "
          "reply letter is sent to the lord",
          out and cp.get("answered") and cp.get("answer") == "yes" and not cp.get("mind")
          and inst_of(iidA).get("state") == "answered"
          and inst_of(iidA).get("answer") == "accepted" and len(reply_of(iidA)) == 1,
          str(out) + str(cp))
    advance(max(1, int(cp.get("reply_day") or state["d"]) - state["d"]) + 1)
    check("ML A its reply reached him: it binds", con(iidA).get("state") == "sealed"
          and betrothed(conn, dauA, sonA), str(con(iidA).get("state")))

    # ---- B: the model REFUSES where the formula would accept
    dauB = mint(conn, "ch_ml_b1", "Mildryth of Ours", 18, "Female", today, faith, parents=[pid])
    sonB = mint(conn, "ch_ml_b2", "Merewald of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonB, None)
    r = matches.offer(conn, pid, r2, {"ours": dauB, "theirs": sonB}, state["d"], "letter")
    iidB = r.get("inst_id")
    arrive(r)
    stub.script["proposal"] = {"act": "refuse"}
    pump(1440)
    cp = row(iidB, r2)
    check("ML B the model refused (the formula said yes): answered no",
          cp.get("answered") and cp.get("answer") == "no", str(cp))
    advance(max(1, int(cp.get("reply_day") or state["d"]) - state["d"]) + 1)
    check("ML B refused when it reached him; the souls are free",
          con(iidB).get("state") == "refused" and not betrothed(conn, dauB, sonB)
          and not ({dauB, sonB} & matches.souls_in_flight(conn)),
          str(con(iidB).get("state")))

    # ---- C: a stale entry -> the formula; a lost queue -> the backstop
    dauC = mint(conn, "ch_ml_c1", "Modwen of Ours", 18, "Female", today, faith, parents=[pid])
    sonC = mint(conn, "ch_ml_c2", "Mundric of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonC, None)
    r = matches.offer(conn, pid, r2, {"ours": dauC, "theirs": sonC}, state["d"], "letter")
    iidC = r.get("inst_id")
    arrive(r)
    calls0 = len(stub.calls)
    check("ML C queued", (row(iidC, r2).get("mind") or {}).get("kind") == "proposal")
    pump(4 * 1440)             # older than its three days: the rules answer stands
    cp = row(iidC, r2)
    check("ML C stale: the formula's yes is struck, the model never asked",
          cp.get("answered") and cp.get("answer") == "yes" and not cp.get("mind")
          and len(stub.calls) == calls0, str(cp))
    dauD = mint(conn, "ch_ml_d1", "Nest of Ours", 18, "Female", today, faith, parents=[pid])
    sonD = mint(conn, "ch_ml_d2", "Nothhelm of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonD, None)
    r = matches.offer(conn, pid, r2, {"ours": dauD, "theirs": sonD}, state["d"], "letter")
    iidD = r.get("inst_id")
    arrive(r)
    rl.reset()                  # a reload: the queue is lost
    advance(contracts.LANE_BACKSTOP_DAYS + 1)
    cp = row(iidD, r2)
    check("ML D a lost queue: the day's backstop strikes the formula's answer",
          cp.get("answered") and not cp.get("mind") and cp.get("answer") == "yes",
          str(cp))

    # ---- E: a thin ruler answers at once; so does an unreachable model
    enrich(r2, False)
    dauE = mint(conn, "ch_ml_e1", "Orma of Ours", 18, "Female", today, faith, parents=[pid])
    sonE = mint(conn, "ch_ml_e2", "Osgar of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonE, None)
    r = matches.offer(conn, pid, r2, {"ours": dauE, "theirs": sonE}, state["d"], "letter")
    arrive(r)
    check("ML E a THIN counterparty answers at once (nothing queued, no marker)",
          row(r["inst_id"], r2).get("answered") and not rl.pending(r2)
          and not row(r["inst_id"], r2).get("mind"))
    enrich(r2)
    rl.CLIENT_OVERRIDE = None
    dauF = mint(conn, "ch_ml_f1", "Pega of Ours", 18, "Female", today, faith, parents=[pid])
    sonF = mint(conn, "ch_ml_f2", "Pippin of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonF, None)
    r = matches.offer(conn, pid, r2, {"ours": dauF, "theirs": sonF}, state["d"], "letter")
    arrive(r)
    check("ML E no model reachable: the formula answers at once",
          row(r["inst_id"], r2).get("answered") and not row(r["inst_id"], r2).get("mind"))
    rl.CLIENT_OVERRIDE = stub

    # ---- F: a told subject (enriched) answers by the model; an appeal rides to
    # the enriched ruler, who answers by the model
    if r2_loc:
        def staged(tag, att):
            d = mint(conn, f"ch_ml_{tag}1", f"Ealdgyth{tag} of Ours", 18, "Female",
                     today, faith, parents=[pid])
            s = mint(conn, f"ch_ml_{tag}2", f"Eadric{tag} of Theirs", 18, "Male",
                     today, faith, parents=[r2])
            enrich(s)
            place(conn, s, r2_loc)
            set_edge(conn, s, d, "ATTRACTION_TO", att)
            set_edge(conn, s, d, "OPINION_OF", att)
            return d, s

        # F1: the formula would APPEAL (unwilling); the model accepts
        d1, s1 = staged("x", -100)
        r = matches.offer(conn, pid, r2, {"ours": d1, "theirs": s1}, state["d"], "letter")
        i1 = r.get("inst_id")
        arrive(r)
        stub.script["proposal"] = {"act": "accept"}
        pump_kind("proposal")
        rs = row(i1, s1)
        check("ML F1 the ruler said yes and told his son under his roof: the son's "
              "answer WAITS on the lane (told, unanswered, no appeal by rules)",
              rs.get("knows") and not rs.get("answered") and rs.get("appeal") == ""
              and (rs.get("mind") or {}).get("kind") == "contract_answer"
              and any(e["kind"] == "contract_answer" for e in rl.pending(s1)), str(rs))
        check("ML F1 ...and the contract is not bound meanwhile",
              not betrothed(conn, d1, s1) and con(i1).get("state") == "open")
        stub.script["contract_answer"] = {"act": "accept", "stance": "dutiful",
                                          "line": ""}
        pump_kind("contract_answer")
        rs = row(i1, s1)
        check("ML F1 the son accepts (the model over the formula): yes, the model's "
              "stance kept (why 'mind')",
              rs.get("answered") and rs.get("answer") == "yes"
              and rs.get("stance") == "dutiful" and rs.get("why") == "mind"
              and rs.get("appeal") == "", str(rs))
        cuser = next((u for k, u in stub.calls if k == "contract_answer"), "")
        check("ML F1 his prompt: STANCES then ACTS, the five party stances, appeal "
              "offered (he has a ruler to beg)",
              "STANCES" + chr(10) + chr(10).join(["glad", "dutiful", "neutral", "reluctant", "unwilling"]) in cuser
              and "appeal - go before the one who made the match" in cuser, cuser[-500:])
        until_closed(i1)
        check("ML F1 every answer in and home: it binds",
              con(i1).get("state") == "sealed" and betrothed(conn, d1, s1),
              str(con(i1).get("state")) + " " + str(con(i1)))

        # F2: the formula would ACCEPT; the model APPEALS; the ruler (enriched)
        # is asked, and RELENTS - before binding, on his own side: his refusal
        d2, s2 = staged("y", 100)
        r = matches.offer(conn, pid, r2, {"ours": d2, "theirs": s2}, state["d"], "letter")
        i2 = r.get("inst_id")
        arrive(r)
        stub.script["proposal"] = {"act": "accept"}
        pump_kind("proposal")
        stub.script["contract_answer"] = {"act": "appeal", "stance": "unwilling"}
        pump_kind("contract_answer")
        rs = row(i2, s2)
        check("ML F2 the son appealed (model over formula): the appeal is OPEN, to the "
              "ruler, who is queued; the match waits",
              rs.get("appeal") == "open" and rs.get("appeal_to") == r2
              and (rs.get("mind") or {}).get("kind") == "appeal_answer"
              and any(e["kind"] == "appeal_answer" for e in rl.pending(r2))
              and not betrothed(conn, d2, s2), str(rs))
        stub.script["appeal_answer"] = {"act": "relent", "line": ""}
        pump_kind("appeal_answer")
        auser = next((u for k, u in reversed(stub.calls) if k == "appeal_answer"), "")
        rs = row(i2, s2)
        check("ML F2 he relented: the appeal answered 'relent', his side's refusal "
              "(before binding), an `appeal` deed minted",
              rs.get("appeal") == "" and rs.get("appeal_answer") == "relent"
              and row(i2, r2).get("answer") == "no"
              and bool(deed_of(conn, "appeal", s2)), str(rs) + str(row(i2, r2)))
        until_closed(i2)
        check("ML F2 the house's refusal reached the proposer: refused, nothing written",
              con(i2).get("state") == "refused" and not betrothed(conn, d2, s2),
              str(con(i2).get("state")))
        check("ML F2 his prompt: no STANCES, the three acts, the sentence of his "
              "first feeling",
              "STANCES" not in auser and "bargain - ease their objection" in auser
              and "YOUR FIRST FEELING" + chr(10) + "Your first inclination" in auser, auser[-500:])

        # F3: bargain leaves her still set against it -> the ruler is asked AGAIN
        # (a new round); then he holds firm and she submits
        d3, s3 = staged("z", 100)
        r = matches.offer(conn, pid, r2, {"ours": d3, "theirs": s3}, state["d"], "letter")
        i3 = r.get("inst_id")
        arrive(r)
        stub.script["proposal"] = {"act": "accept"}
        pump_kind("proposal")
        stub.script["contract_answer"] = {"act": "appeal", "stance": "unwilling"}
        pump_kind("contract_answer")
        stub.script["appeal_answer"] = [{"act": "bargain"}, {"act": "hold_firm"}]
        pump_kind("appeal_answer")
        rs = row(i3, s3)
        check("ML F3 a bargain left him unwilling->reluctant: still set against it, the "
              "appeal STAYS open and the ruler is asked again (a new round)",
              rs.get("appeal") == "open" and rs.get("stance") == "reluctant"
              and rs.get("appeal_seq") == 1
              and (rs.get("mind") or {}).get("kind") == "appeal_answer"
              and any(e["kind"] == "appeal_answer" for e in rl.pending(r2)), str(rs))
        pump_kind("appeal_answer")
        rs = row(i3, s3)
        check("ML F3 he held firm: she submits (answered, the view stays)",
              rs.get("appeal") == "" and rs.get("answer") == "submitted"
              and rs.get("appeal_answer") == "hold_firm", str(rs))
        until_closed(i3)
        check("ML F3 and the match binds", con(i3).get("state") == "sealed"
              and betrothed(conn, d3, s3), str(con(i3).get("state")))
    else:
        print("        (ML F skipped: the other ruler stands nowhere)")

    # ---- G: an off-list act or no answer is the rules answer (never an invented one)
    # (the parser blanks the act; the applier strikes the rules)
    dauG = mint(conn, "ch_ml_g1", "Ricswith of Ours", 18, "Female", today, faith, parents=[pid])
    sonG = mint(conn, "ch_ml_g2", "Rimbert of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonG, None)
    r = matches.offer(conn, pid, r2, {"ours": dauG, "theirs": sonG}, state["d"], "letter")
    arrive(r)
    stub.script["proposal"] = {"act": "burn_it_down"}
    advance(1)
    pump()
    check("ML G an act that was not offered: the formula answers",
          row(r["inst_id"], r2).get("answered") and row(r["inst_id"], r2).get("answer") == "yes")

    # ---- G2: face to face with an enriched ruler: no verdict on the spot
    import statecraft_api as sa_
    dauP = mint(conn, "ch_ml_g3", "Tilla of Ours", 18, "Female", today, faith, parents=[pid])
    sonP = mint(conn, "ch_ml_g4", "Tidwald of Theirs", 18, "Male", today, faith, parents=[r2])
    place(conn, sonP, None)
    r = matches.offer(conn, pid, r2, {"ours": dauP, "theirs": sonP}, state["d"], "present")
    iidP = r.get("inst_id")
    lines = sa_._match_verdict_lines(conn, pid, r, dauP, sonP, False)
    check("ML G2 face to face with an enriched ruler the verdict is not struck on the "
          "spot: the lord is told the house is deciding (fixed narration), the reply "
          "comes by post",
          r.get("verdict") == "" and r.get("sealed") is False and len(lines) == 1
          and "awaited" in lines[0] and (row(iidP, r2).get("mind") or {}).get("kind")
          == "proposal", str((r, lines)))
    stub.script["proposal"] = {"act": "accept"}
    pump_kind("proposal")
    check("ML G2 ...and when it comes the reply is a letter that rides (even face to face)",
          len(reply_of(iidP)) == 1 and row(iidP, r2).get("answer") == "yes")

    # ---- H: the one-night matter
    nowN = state["d"] * 1440 + 1320
    n_e = mint(conn, "ch_ml_n1", "Wilburh", 24, "Female", today, faith)
    enrich(n_e)
    for a_, b_ in ((n_e, pid), (pid, n_e)):
        set_edge(conn, a_, b_, "ATTRACTION_TO", 100)
        set_edge(conn, a_, b_, "OPINION_OF", 100)
    contracts.on_bed(conn, pid, n_e, minute=nowN)
    nrec = next((n for n in contracts.nights(conn)
                 if sorted((n["a"], n["b"])) == sorted((pid, n_e))), {})
    check("ML H the enriched partner's answer is QUEUED (no answer on the record, a marker)",
          n_e not in (nrec.get("answers") or {}) and n_e in (nrec.get("mind") or {})
          and any(e["kind"] == "night" for e in rl.pending(n_e)), str(nrec))
    res = contracts.answer_night(conn, nrec["id"], pid, "again")
    check("ML H the lord answers first: it waits for hers (open, no false 'no further')",
          res.get("ok") and res.get("outcome") == "" and not lovers_(conn, pid, n_e)
          and "no further" not in " ".join(res.get("lines") or []), str(res))
    stub.script["night"] = {"act": "again"}
    advance(1)
    pump()
    check("ML H she says again: the lord's pair settles - lovers",
          lovers_(conn, pid, n_e), str(contracts.nights(conn)[-1:]))
    nuser = next((u for k, u in stub.calls if k == "night"), "")
    check("ML H her prompt: no STANCES, the two acts, a first-feeling sentence",
          "STANCES" not in nuser and "once_was_enough - let it end" in nuser
          and "YOUR FIRST FEELING\nYour first inclination" in nuser, nuser[-400:])

    n_e2 = mint(conn, "ch_ml_n2", "Wulfrun", 24, "Female", today, faith)
    enrich(n_e2)
    set_edge(conn, n_e2, pid, "ATTRACTION_TO", 100)
    set_edge(conn, n_e2, pid, "OPINION_OF", 100)
    contracts.on_bed(conn, pid, n_e2, minute=nowN)
    nrec2 = next((n for n in contracts.nights(conn)
                  if sorted((n["a"], n["b"])) == sorted((pid, n_e2))), {})
    contracts.answer_night(conn, nrec2["id"], pid, "again")
    stub.script["night"] = {"act": "once_was_enough"}
    advance(1)
    pump()
    check("ML H she says once was enough (the formula would say yes): no lovers, a "
          "one_night deed",
          not lovers_(conn, pid, n_e2) and bool(deed_of(conn, "one_night", n_e2)))

    n_e3 = mint(conn, "ch_ml_n3", "Wynnstan", 24, "Male", today, faith)
    enrich(n_e3)
    set_edge(conn, n_e3, pid, "ATTRACTION_TO", 100)
    set_edge(conn, n_e3, pid, "OPINION_OF", 100)
    contracts.on_bed(conn, pid, n_e3, minute=nowN)
    nrec3 = next((n for n in contracts.nights(conn)
                  if sorted((n["a"], n["b"])) == sorted((pid, n_e3))), {})
    contracts.answer_night(conn, nrec3["id"], pid, "again")
    calls0 = len(stub.calls)
    rl.reset() if False else None
    advance(1)
    pump(5 * 1440)
    check("ML H a stale night entry: the formula's answer stands (the model never asked)",
          len(stub.calls) == calls0
          and (not (next((n for n in contracts.nights(conn) if n["id"] == nrec3["id"]), {})
                    .get("mind")))
          and next((n for n in contracts.nights(conn) if n["id"] == nrec3["id"]), {})
          .get("state") != "open")
    n_thin = mint(conn, "ch_ml_n4", "Aedre", 24, "Female", today, faith)
    set_edge(conn, n_thin, pid, "ATTRACTION_TO", 100)
    contracts.on_bed(conn, pid, n_thin, minute=nowN)
    nrec4 = next((n for n in contracts.nights(conn)
                  if sorted((n["a"], n["b"])) == sorted((pid, n_thin))), {})
    check("ML H a THIN partner answers at once by the formula (never queued)",
          n_thin in (nrec4.get("answers") or {}) and not rl.pending(n_thin)
          and not nrec4.get("mind"), str(nrec4))

    # two enriched NPCs: both queued; each answer lands; nights_daily settles them
    p1 = mint(conn, "ch_ml_n5", "Hereward", 26, "Male", today, faith)
    p2 = mint(conn, "ch_ml_n6", "Hereswith", 25, "Female", today, faith)
    enrich(p1)
    enrich(p2)
    for x_, y_ in ((p1, p2), (p2, p1)):
        set_edge(conn, x_, y_, "ATTRACTION_TO", 100)
        set_edge(conn, x_, y_, "OPINION_OF", 100)
    contracts.on_bed(conn, p1, p2, minute=nowN)
    stub.script["night"] = {"act": "again"}
    advance(1)
    k = drain(4)
    nrec5 = next((n for n in contracts.nights(conn)
                  if sorted((n["a"], n["b"])) == sorted((p1, p2))), {})
    check("ML H two enriched NPCs: both answered by the model, nothing settled while "
          "the night goes on",
          k == 2 and len(nrec5.get("answers") or {}) == 2 and not lovers_(conn, p1, p2),
          f"{k} {nrec5}")
    contracts.nights_daily(conn, state["d"] + 2)
    check("ML H ...and the night over, both yes -> lovers", lovers_(conn, p1, p2))

    # a night's lost queue: the backstop in nights_daily
    p3 = mint(conn, "ch_ml_n7", "Hunfrith", 26, "Female", today, faith)
    enrich(p3)
    set_edge(conn, p3, pid, "ATTRACTION_TO", 100)
    set_edge(conn, p3, pid, "OPINION_OF", 100)
    contracts.on_bed(conn, pid, p3, minute=nowN)
    rl.reset()
    contracts.nights_daily(conn, state["d"] + contracts.LANE_BACKSTOP_DAYS + 1)
    nrec6 = next((n for n in contracts.nights(conn)
                  if sorted((n["a"], n["b"])) == sorted((pid, p3))), {})
    check("ML H a night's lost queue: nights_daily strikes the formula's answer",
          p3 in (nrec6.get("answers") or {}) and not nrec6.get("mind"), str(nrec6))

    # ---- the lord's letters are the model's: send_word, never a fixed body
    from db import post_engine as pe
    from db import religion_mechanics as rm_
    before = {l["id"] for l in pe.all_letters(conn)}
    dauL = mint(conn, "ch_ml_l1", "Lufu of Ours", 18, "Female", today, faith, parents=[r2])
    sonL = mint(conn, "ch_ml_l2", "Leofa of Theirs", 18, "Male", today, faith, parents=[pid])
    sent = []
    real_send, real_brk = word.send_word, rm_.break_betrothal
    word.send_word = lambda conn_, **kw: sent.append(kw) or "ev_probe"
    rm_.break_betrothal = lambda *a, **k: "deed_probe"
    try:
        # a death voids a match the lord knew of: the OTHER ruler writes to him
        c_void = contracts.new_contract(conn, r2, pid, dauL, sonL, state["d"])
        contracts.party(c_void, pid).update(knows=True)
        inst_void = {"id": "probe_void", "state": "arrived", "kind": "match_offer",
                     "payload": {"ours": dauL, "theirs": sonL}}
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dauL})
        voided = contracts._void_on_death(conn, inst_void, c_void, state["d"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": dauL})
        check("ML L a death that voids a match the lord knew of is told through "
              "word.send_word: facts as sentences, no body, the writer the bearer",
              voided and sent and sent[-1].get("kind") == "match_void"
              and all(isinstance(f, str) and f for f in sent[-1].get("facts") or [])
              and sent[-1].get("sender") == r2 and "body" not in sent[-1],
              str(sent)[:300])
        n0 = len(sent)
        # a ruler breaks off a sealed match the lord made: told by word, the
        # deed carried (he learns it on reading)
        c_brk = contracts.new_contract(conn, pid, r2, sonL, dauL, state["d"])
        row_s = contracts.party(c_brk, dauL) or contracts._row(dauL, "subject", "theirs")
        inst_brk = {"id": "probe_brk", "payload": {"ours": sonL, "theirs": dauL}}
        contracts._break(conn, inst_brk, c_brk, row_s, r2, state["d"])
        check("ML L a broken match is told to the lord through word.send_word: the "
              "deed carried, the ruler the sender, no body",
              len(sent) == n0 + 1 and sent[-1].get("kind") == contracts.BROKEN_KIND
              and sent[-1].get("deed_id") == "deed_probe"
              and sent[-1].get("sender") == r2 and "body" not in sent[-1],
              str(sent[n0:])[:300])
        # house to house (NO lord): the NPC letter path still carries the deed
        sent_n = len(sent)
        c_npc = contracts.new_contract(conn, r2, pid, dauL, sonL, state["d"])
        row_n = contracts._row(dauL, "subject", "ours")
        contracts._break(conn, {"id": "probe_npc", "payload": {"ours": dauL, "theirs": sonL}},
                         c_npc, row_n, pid, state["d"])
        check("ML L ...but a letter to an NPC house is not a line shown to the lord "
              "(no word sent for it)", len(sent) == sent_n)
    finally:
        word.send_word, rm_.break_betrothal = real_send, real_brk
    check("ML L the P3 letters made no fixed-text narration letter for the lord",
          not [l for l in pe.all_letters(conn)
               if l["id"] not in before and l.get("recipient_cid") == pid
               and l.get("narration") and not l.get("instrument_id")])
    rl.CLIENT_OVERRIDE = None
    rl.reset()

    # ====================================================================
    # P5b: contracts for every arrangement (concubinage, fosterage, service,
    #      proposal, Guard 5 at seal time, souls_bound(kinds=...), appeals)
    # ====================================================================
    from db import religion, household_roles as hr_, religion_mechanics as rm, petitions

    def appeal_pet(cid):
        return next((p for p in petitions.open_petitions(conn)
                     if p.get("kind") == "appeal" and p.get("cid") == cid), None)

    # 1. Party construction per kind
    # 1a. concubinage: woman as subject + her guardian ALWAYS added even when adult (>= 16)
    w_adult = mint(conn, "ch_p5b_w1", "Estrid of Theirs", 20, "Female", today, faith, parents=[r2])
    place(conn, w_adult, r2_loc)
    c_conc = contracts.new_contract(conn, pid, r2, pid, w_adult, state["d"], kind="concubinage")
    p_conc_w = contracts.party(c_conc, w_adult)
    p_conc_g = contracts.party(c_conc, r2)
    check("P5b 1a concubinage contract: adult woman is subject AND her guardian is added",
          c_conc.get("kind") == "concubinage"
          and p_conc_w and p_conc_w.get("role") == "subject" and not p_conc_w.get("minor")
          and p_conc_g and p_conc_g.get("role") in ("guardian", "counterparty")
          and not p_conc_g.get("minor"),
          str(c_conc.get("parties")))

    # 1b. fosterage: only the two guardians are parties; the ward is in detail, not a party row
    ward1 = mint(conn, "ch_p5b_ward1", "Wulfric the Boy", 9, "Male", today, faith, parents=[r2])
    place(conn, ward1, r2_loc)
    c_fost = contracts.new_contract(
        conn, pid, r2, pid, r2, state["d"],
        kind="fosterage", detail={"child_cid": ward1, "direction": "take_ward"})
    check("P5b 1b fosterage contract: only the two guardians are party rows (ward is not a party)",
          c_fost.get("kind") == "fosterage"
          and contracts.party(c_fost, ward1) is None
          and contracts.party(c_fost, pid) is not None
          and contracts.party(c_fost, r2) is not None
          and all(r.get("role") in ("guardian", "proposer", "counterparty")
                  for r in c_fost.get("parties") or []),
          str(c_fost.get("parties")))

    # 1c. service: adult soul -> single subject party (no guardian); minor (< 16) -> guardian only
    srv_adult = mint(conn, "ch_p5b_sa1", "Osbern the Tall", 22, "Male", today, faith, parents=[r2])
    c_srv_a = contracts.new_contract(
        conn, pid, srv_adult, pid, srv_adult, state["d"],
        kind="service", detail={"role": "Household Knight"})
    check("P5b 1c service (adult): single subject party, no guardian row",
          contracts.party(c_srv_a, srv_adult) is not None
          and contracts.party(c_srv_a, r2) is None,
          str(c_srv_a.get("parties")))

    srv_minor = mint(conn, "ch_p5b_sm1", "Cerdic the Page", 13, "Male", today, faith, parents=[r2])
    c_srv_m = contracts.new_contract(
        conn, pid, r2, pid, srv_minor, state["d"],
        kind="service", detail={"role": "Squire", "subject_cid": srv_minor})
    check("P5b 1c service (minor < 16): guardian is party, minor is not a party row",
          contracts.party(c_srv_m, r2) is not None
          and contracts.party(c_srv_m, srv_minor) is None,
          str(c_srv_m.get("parties")))

    # 1d. proposal: target soul + guardian when one exists
    prop_t = mint(conn, "ch_p5b_pt1", "Gunnora of Theirs", 19, "Female", today, faith, parents=[r2])
    c_prop = contracts.new_contract(conn, pid, r2, pid, prop_t, state["d"], kind="proposal")
    check("P5b 1d proposal: target soul is subject AND guardian is added",
          c_prop.get("kind") == "proposal"
          and contracts.party(c_prop, prop_t) is not None
          and contracts.party(c_prop, r2) is not None,
          str(c_prop.get("parties")))

    # 2. souls_bound(st_or_conn, kinds=...) and matches.souls_in_flight(conn)
    st_fake = {
        "instruments": {
            "i_conc": {"id": "i_conc", "state": "arrived", "payload": {"contract": c_conc}},
            "i_fost": {"id": "i_fost", "state": "arrived", "payload": {"contract": c_fost}},
            "i_prop": {"id": "i_prop", "state": "arrived", "payload": {"contract": c_prop}},
        }
    }
    all_bound = contracts.souls_bound(st_fake)
    match_bound = contracts.souls_bound(st_fake, kinds={"betrothal", "proposal"})
    conc_bound = contracts.souls_bound(st_fake, kinds={"concubinage"})
    check("P5b 2 souls_bound(kinds=...) filters by contract kind and includes fosterage ward",
          w_adult in all_bound and ward1 in all_bound and prop_t in all_bound
          and prop_t in match_bound and w_adult not in match_bound and ward1 not in match_bound
          and w_adult in conc_bound and prop_t not in conc_bound,
          f"all={all_bound} match={match_bound} conc={conc_bound}")

    # 3. Stance formulas: _subject_view & _guardian_view per kind
    st_forb, _ = contracts._subject_view(
        conn, c_conc, {"payload": {}}, contracts.party(c_conc, w_adult), "in_person")
    religion.ensure_religions(conn)
    orig_pid_faith = religion.religion_of(conn, pid)[0] or "rel_catholic"
    religion.follow(conn, w_adult, "rel_norse")
    religion.follow(conn, pid, "rel_norse")
    set_edge(conn, w_adult, pid, "OPINION_OF", 80)
    set_edge(conn, w_adult, pid, "ATTRACTION_TO", 80)
    set_edge(conn, w_adult, pid, "ESTEEM_OF", 80)
    st_allow, _ = contracts._subject_view(
        conn, c_conc, {"payload": {}}, contracts.party(c_conc, w_adult), "in_person")
    check("P5b 3 concubinage stance weighs faith doctrine & regard (allowed + high regard > forbidden)",
          contracts.LADDER.index(st_allow) >= contracts.LADDER.index(st_forb),
          f"forb={st_forb} allow={st_allow}")

    set_edge(conn, r2, pid, "OPINION_OF", 80)
    set_edge(conn, r2, pid, "ESTEEM_OF", 80)
    set_edge(conn, r2, pid, "TRUST_OF", 80)
    st_fost_g, why_fost_g = contracts._guardian_view(
        conn, c_fost, {"payload": {}}, contracts.party(c_fost, r2), "in_person")
    check("P5b 3 fosterage guardian view weighs regard/respect/rank without age_gap",
          st_fost_g in ("glad", "dutiful") and "age_gap" not in why_fost_g,
          f"st={st_fost_g} why={why_fost_g}")

    # 4. _ask_mind settles non-betrothal kinds on rules without queueing an LLM reaction entry
    rl.CLIENT_OVERRIDE = stub
    enrich(w_adult)
    rl.reset()
    queued_conc = contracts._ask_mind(
        conn, w_adult, "contract_answer",
        {"iid": "i_conc_m", "cid": w_adult, "contract_kind": "concubinage"})
    check("P5b 4 _ask_mind returns False for non-betrothal contracts (settled on rules)",
          queued_conc is False and not rl.pending(w_adult))
    rl.CLIENT_OVERRIDE = None
    rl.reset()

    # 5. Concubinage seal + _still_sealed + appeal only on betrothal/proposal/concubinage
    w_seal = mint(conn, "ch_p5b_ws1", "Sigrid of Theirs", 21, "Female", today, "rel_norse", parents=[r2])
    place(conn, w_seal, p_loc)
    c_cs = contracts.new_contract(conn, pid, r2, pid, w_seal, state["d"], kind="concubinage")
    inst_cs = {"id": "inst_p5b_cs", "kind": "concubinage", "from_cid": pid, "to_cid": r2,
               "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
               "due_day": state["d"] + 30,
               "payload": {"ours": pid, "theirs": w_seal, "kind": "concubinage", "contract": c_cs}}
    st_db = dp.load_state(conn)
    st_db["instruments"][inst_cs["id"]] = inst_cs
    dp.save_state(conn, st_db)
    # Mark both r2 and w_seal as answered 'yes' and seal
    for prow in c_cs["parties"]:
        prow["knows"] = True
        prow["answered"] = True
        prow["answer"] = "yes"
        prow["reply_day"] = state["d"]
        prow["reached"] = True
    contracts._try_bind(conn, inst_cs, c_cs, state["d"])
    check("P5b 5a concubinage _seal creates CONCUBINE_OF, records concubine_taken deed, and _still_sealed holds",
          c_cs.get("state") == contracts.SEALED
          and rm.patron_of(conn, w_seal) == pid
          and contracts._still_sealed(conn, c_cs, inst_cs) is True
          and bool(deed_of(conn, "concubine_taken", w_seal)),
          f"state={c_cs.get('state')} patron={rm.patron_of(conn, w_seal)}")

    # Unwilling concubine opens a concubinage appeal before her side's arranging ruler
    w_app = mint(conn, "ch_p5b_wa1", "Ragnhild of Ours", 20, "Female", today, faith, parents=[pid])
    place(conn, w_app, p_loc)
    set_edge(conn, w_app, r2, "OPINION_OF", -100)
    set_edge(conn, w_app, r2, "ATTRACTION_TO", -100)
    religion.follow(conn, r2, "rel_norse")
    c_ca = contracts.new_contract(conn, r2, pid, r2, w_app, state["d"], kind="concubinage")
    inst_ca = {"id": "inst_p5b_ca", "kind": "concubinage", "from_cid": r2, "to_cid": pid,
               "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
               "due_day": state["d"] + 30,
               "payload": {"ours": r2, "theirs": w_app, "kind": "concubinage", "contract": c_ca}}
    st_db = dp.load_state(conn)
    st_db["instruments"][inst_ca["id"]] = inst_ca
    dp.save_state(conn, st_db)
    contracts.tell_in_person(conn, pid, inst_ca["id"], w_app)
    pet_ca = appeal_pet(w_app)
    check("P5b 5b unwilling woman in concubinage contract opens a concubinage appeal",
          pet_ca is not None and pet_ca.get("contract_kind") == "concubinage"
          and "concubine" in (pet_ca.get("matter") or ""),
          str(pet_ca))

    # Fosterage & service NEVER open an appeal even when a party is unwilling
    set_edge(conn, srv_adult, pid, "OPINION_OF", -100)
    set_edge(conn, srv_adult, pid, "ESTEEM_OF", -100)
    place(conn, srv_adult, p_loc)
    inst_srv_noapp = {"id": "inst_p5b_sna", "kind": "service", "from_cid": pid, "to_cid": srv_adult,
                      "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
                      "due_day": state["d"] + 30,
                      "payload": {"ours": pid, "theirs": srv_adult, "kind": "service", "contract": c_srv_a}}
    st_db = dp.load_state(conn)
    st_db["instruments"][inst_srv_noapp["id"]] = inst_srv_noapp
    dp.save_state(conn, st_db)
    contracts._tell_row(conn, inst_srv_noapp, c_srv_a,
                        contracts.party(c_srv_a, srv_adult), "talk", state["d"])
    c_fost_na = contracts.new_contract(
        conn, r2, pid, r2, pid, state["d"],
        kind="fosterage", detail={"child_cid": ward1, "direction": "send"})
    inst_fost_na = {"id": "inst_p5b_fna", "kind": "fosterage", "from_cid": r2, "to_cid": pid,
                    "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
                    "due_day": state["d"] + 30,
                    "payload": {"ours": r2, "theirs": pid, "kind": "fosterage", "contract": c_fost_na}}
    contracts._appeal(conn, inst_fost_na, c_fost_na, contracts.party(c_fost_na, pid), state["d"])
    check("P5b 5c service & fosterage contracts never open an appeal",
          contracts.APPEAL_CONTRACT_KINDS == ("betrothal", "proposal", "concubinage")
          and appeal_pet(srv_adult) is None
          and contracts.party(c_srv_a, srv_adult).get("appeal") == ""
          and contracts.party(c_fost_na, pid).get("appeal") == "")

    # 6. Guard 5 at seal time: landed ruler cannot be sealed as a concubine
    w_landed = mint(conn, "ch_p5b_wl1", "Countess Thyra", 23, "Female", today, "rel_norse", parents=[r2])
    place(conn, w_landed, p_loc)
    c_g5 = contracts.new_contract(conn, pid, r2, pid, w_landed, state["d"], kind="concubinage")
    inst_g5 = {"id": "inst_p5b_g5", "kind": "concubinage", "from_cid": pid, "to_cid": r2,
               "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
               "due_day": state["d"] + 30,
               "payload": {"ours": pid, "theirs": w_landed, "kind": "concubinage", "contract": c_g5}}
    # Grant w_landed a landed title before sealing
    any_cap_title = one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(:LocationNode) "
                              "RETURN t.id ORDER BY t.id LIMIT 1")[0]
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": w_landed, "t": any_cap_title})
    try:
        for prow in c_g5["parties"]:
            prow["knows"] = True
            prow["answered"] = True
            prow["answer"] = "yes"
            prow["reply_day"] = state["d"]
            prow["reached"] = True
        contracts._try_bind(conn, inst_g5, c_g5, state["d"])
        check("P5b 6 Guard 5 at seal time: landed woman cannot be sealed as concubine (contract voided)",
              c_g5.get("state") == contracts.VOID
              and rm.patron_of(conn, w_landed) is None,
              f"state={c_g5.get('state')} patron={rm.patron_of(conn, w_landed)}")
    finally:
        conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(:TitleNode) DELETE r",
                     {"c": w_landed})

    # 7. Fosterage seal: moves ward's home_id & LOCATED_IN to foster house and records fosterage deed
    for prow in c_fost["parties"]:
        prow["knows"] = True
        prow["answered"] = True
        prow["answer"] = "yes"
        prow["reply_day"] = state["d"]
        prow["reached"] = True
    inst_fost = {"id": "inst_p5b_fost", "kind": "fosterage", "from_cid": pid, "to_cid": r2,
                 "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
                 "due_day": state["d"] + 30,
                 "payload": {"ours": pid, "theirs": r2, "kind": "fosterage",
                             "detail": c_fost["detail"], "contract": c_fost}}
    contracts._try_bind(conn, inst_fost, c_fost, state["d"])
    ward_home = one(conn, "MATCH (c:Character {id: $c}) RETURN c.home_id", {"c": ward1})
    fost_deeds = deed_of(conn, "fosterage", ward1)
    check("P5b 7 fosterage _seal moves ward to foster house and records fosterage deed with actor=ward",
          c_fost.get("state") == contracts.SEALED
          and contracts._still_sealed(conn, c_fost, inst_fost) is True
          and bool(ward_home and ward_home[0])
          and any(role_ == "actor" for _did, role_, _facts in fost_deeds),
          f"state={c_fost.get('state')} home={ward_home} deeds={fost_deeds}")

    # 8. Service seal: calls take_into_service and records squire_service deed when role == 'Squire'
    for prow in c_srv_m["parties"]:
        prow["knows"] = True
        prow["answered"] = True
        prow["answer"] = "yes"
        prow["reply_day"] = state["d"]
        prow["reached"] = True
    inst_srv_m = {"id": "inst_p5b_srvm", "kind": "service", "from_cid": pid, "to_cid": r2,
                  "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
                  "due_day": state["d"] + 30,
                  "payload": {"ours": pid, "theirs": srv_minor, "kind": "service",
                              "detail": c_srv_m["detail"], "contract": c_srv_m}}
    contracts._try_bind(conn, inst_srv_m, c_srv_m, state["d"])
    sq_row = one(conn, "MATCH (c:Character {id: $c}) RETURN c.serves_cid, c.roles", {"c": srv_minor})
    sq_deeds = deed_of(conn, "squire_service", srv_minor)
    check("P5b 8 service _seal (Squire) places soul into service and records squire_service deed",
          c_srv_m.get("state") == contracts.SEALED
          and contracts._still_sealed(conn, c_srv_m, inst_srv_m) is True
          and sq_row and bool(sq_row[0]) and "Squire" in (sq_row[1] or [])
          and bool(sq_deeds),
          f"state={c_srv_m.get('state')} sq_row={sq_row} deeds={sq_deeds}")

    # 9. Proposal seal: seals betrothal via matches._seal_promise
    # The groom must be free to betroth: a monogamous faith allows one wife, and by now the
    # lord has the world's own wife plus this probe's section-E wife. (Harness: the world's
    # lord is now married; a betrothal to a second wife is rightly refused.)
    for sp in list(rm.spouses_of(conn, pid)):
        for a_, b_ in ((pid, sp), (sp, pid)):
            conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->(b:Character {id: $b}) "
                         "DELETE r", {"a": a_, "b": b_})
    religion.follow(conn, pid, orig_pid_faith)
    religion.follow(conn, prop_t, orig_pid_faith)
    for prow in c_prop["parties"]:
        prow["knows"] = True
        prow["answered"] = True
        prow["answer"] = "yes"
        prow["reply_day"] = state["d"]
        prow["reached"] = True
    inst_prop = {"id": "inst_p5b_prop", "kind": "proposal", "from_cid": pid, "to_cid": r2,
                 "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
                 "due_day": state["d"] + 30,
                 "payload": {"ours": pid, "theirs": prop_t, "kind": "proposal", "contract": c_prop}}
    contracts._try_bind(conn, inst_prop, c_prop, state["d"])
    check("P5b 9 proposal _seal creates BETROTHED_TO edge and _still_sealed holds",
          c_prop.get("state") == contracts.SEALED
          and betrothed(conn, pid, prop_t)
          and contracts._still_sealed(conn, c_prop, inst_prop) is True,
          f"state={c_prop.get('state')} why={c_prop.get('end_why')} spouses={rm.spouses_of(conn, pid)} faith={religion.religion_of(conn, pid)} betrothed={betrothed(conn, pid, prop_t)}")
    rm.break_betrothal(conn, pid, prop_t, pid, deed=False)

    # 10. R3 N3: captive target at seal time voids service/fosterage contract
    srv_cap = mint(conn, "ch_p5b_srvcap", "Cerdic of Outcourt", 19, "Male", today, orig_pid_faith, parents=[r2])
    place(conn, srv_cap, r2_loc)
    c_srv_cap = contracts.new_contract(
        conn, pid, r2, pid, srv_cap, state["d"],
        kind="service", detail={"role": "Squire"})
    inst_srv_cap = {
        "id": "inst_p5b_srvcap", "kind": "service", "from_cid": pid, "to_cid": r2,
        "state": "arrived", "sent_day": state["d"], "arrive_day": state["d"],
        "due_day": state["d"] + 30,
        "payload": {"ours": pid, "theirs": srv_cap, "kind": "service",
                    "detail": c_srv_cap["detail"], "contract": c_srv_cap},
    }
    conn.execute(
        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
        "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 50}]->(t)",
        {"c": srv_cap, "t": any_cap_title, "d": state["d"]},
    )
    try:
        for prow in c_srv_cap["parties"]:
            prow["knows"] = True
            prow["answered"] = True
            prow["answer"] = "yes"
            prow["reply_day"] = state["d"]
            prow["reached"] = True
        contracts._try_bind(conn, inst_srv_cap, c_srv_cap, state["d"])
        check(
            "R3 N3: captive target at seal time voids service contract",
            c_srv_cap.get("state") == contracts.VOID,
            f"state={c_srv_cap.get('state')} why={c_srv_cap.get('end_why')}",
        )
    finally:
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
            {"c": srv_cap},
        )


def main():
    print("=== contract probe ===")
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
