"""
case_detective_probe.py - cases C7b: the investigator as detective (plan 10d / 4f.4). Offline, deterministic,
synthetic fixtures (any world), no LLM, the scene opener stubbed:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_detective_probe

  A. the officer's leads: the witnesses, the keyholders and the record's keepers - never the lord or himself
  B. a running day questions ONE lead by the dice when the lord is elsewhere: a `testified` deed the officer
     HEARD (and the lord did not), the soul in detail.asked, the claim on the board
  C. a hushed witness gives his cover / dont_know, never the honest sighting
  D. the voiced scene is chosen only when the lord is in the room, and only once a game-day
  E. the report weighs what he heard: a heard `saw` raises the suspect; two claims that gainsay each other
     about a soul add one
  F. a bent officer's withheld claim is neither reported nor taught; the rest is taught
  G. the lord sees the testimony only after the report has reached him
  H. the report taught on its DELIVERY (word's hook), once; testimony is never spread as gossip; the first
     question is picked the day he is sent; the trail's present roster gives leads; a C7a cover, a doer's
     public hold and a bought sighting are answered as the soul would
"""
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
from db import probe_fixtures, world_paths  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import deeds, case_trail as ct, justice_engine as je, testimony  # noqa: E402
from db import officer_missions as om, word  # noqa: E402

PASS = 0
FAIL = 0
SENT = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def char(conn, cid, roles=(), council_of="", traits=(), intrigue=10):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: $co, "
        "visible_traits: $t, hidden_traits: [], stewardship: 10, intrigue: $i, "
        "is_noble: false, is_dead: false})",
        {"id": cid, "r": list(roles), "co": council_of, "t": list(traits), "i": intrigue})


def room(conn, rid):
    probe_fixtures.create_cypher(conn, "CREATE (l:LocationNode {id: $i, name: $i, type: 'room'})", {"i": rid})


def put(conn, cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": rid})


def fake_send(conn, **kw):
    SENT.append(kw)
    return "ev"


def make_case(conn, tag, lord, doer, witnesses=(), unknown=(), office=(), present=(), known_by=(), record=None):
    did = deeds.record(conn, "embezzlement", doer, victim_id=lord, minute=399000, origin="probe",
                       ref_id=f"treasury_{tag}", facts=["pence:500"], deed_id=f"deed_{tag}")
    ct.lay(conn, did, "steward_skim", place="", minute=399000, present=list(present), keep=[doer],
           means={"kind": "chest", "id": f"chest_{tag}", "holders": list(office), "office_holders": list(office)},
           record=record or {"mode": "short_render", "entered": 1700, "real": 2000, "short": 300,
                             "known_by": list(known_by)})
    for w in witnesses:
        deeds.learn(conn, w, did, "saw", 399000, feel=False, queue=False)
    for w in unknown:
        deeds.learn(conn, w, did, "saw_unknown", 399000, feel=False, queue=False)
    deeds.learn(conn, lord, did, "told", 399000, feel=False, queue=False)     # the lord knows the matter
    res = je.open_inquiry(conn, did, opened_by=lord)
    return did, res["case_id"]


def mission_of(state, case_id, officer):
    ms = [m for m in state["missions"] if m.get("kind") == "inquire" and m.get("case_id") == case_id
          and m.get("officer_cid") == officer]
    return ms[-1] if ms else {}


def tested(conn, case_id):
    return [r[0] for r in deeds._rows(
        conn, "MATCH (d:Deed) WHERE d.kind = 'testified' AND d.ref_id = $k RETURN d.id ORDER BY d.id",
        {"k": case_id})]


def main():
    print("=== case detective probe (cases C7b) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_send, real_open = word.send_word, om._open_question_scene
    word.send_word = fake_send
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        today = om._today(conn)
        state = {"missions": [], "tidings": []}
        for cid in ("dt_lord", "dt_thief", "dt_chan", "dt_w1", "dt_w2", "dt_w3", "dt_clerk"):
            char(conn, cid)
        char(conn, "dt_off", ("Spymaster",), "dt_lord", intrigue=12)
        for r in ("dt_r1", "dt_r2"):
            room(conn, r)
        for cid in ("dt_lord", "dt_thief", "dt_chan", "dt_w1", "dt_w2", "dt_w3", "dt_clerk", "dt_off"):
            put(conn, cid, "dt_r1")
        put(conn, "dt_lord", "dt_r2")

        print("\nA. the officer's leads")
        didA, cA = make_case(conn, "dtA", "dt_lord", "dt_thief", witnesses=["dt_w1", "dt_w2"],
                             office=["dt_chan", "dt_lord", "dt_off"], present=["dt_thief", "dt_w1", "dt_w2"],
                             known_by=["dt_clerk"])
        caseA = je.case_of(conn, cA)
        leads = om.inquire_leads(conn, {"id": "x"}, caseA, ct.trail_of(conn, didA), "dt_off", "dt_lord")
        ids = {l["c"]: l["t"] for l in leads}
        check("the witnesses are leads (what_saw), the keyholder (keys), the record keeper (the_record)",
              ids.get("dt_w1") == "what_saw" and ids.get("dt_w2") == "what_saw" and ids.get("dt_chan") == "keys"
              and ids.get("dt_clerk") == "the_record", str(leads))
        check("never the lord or the officer himself", "dt_lord" not in ids and "dt_off" not in ids, str(ids))
        didP, cP = make_case(conn, "dtP", "dt_lord", "dt_thief", present=["dt_w1", "dt_w2", "dt_lord", "dt_off"])
        leadsP = om.inquire_leads(conn, {"id": "p"}, je.case_of(conn, cP), ct.trail_of(conn, didP),
                                  "dt_off", "dt_lord")
        idsP = {l["c"]: l["t"] for l in leadsP}
        check("an unwitnessed matter still has leads: the present roster (whereabouts), never lord / officer",
              idsP.get("dt_w1") == "whereabouts" and idsP.get("dt_w2") == "whereabouts"
              and "dt_lord" not in idsP and "dt_off" not in idsP, str(leadsP))

        print("\nB. a running day: one question on the dice, the lord elsewhere")
        res = om.start_inquiry(conn, "dt_lord", cA, "dt_off", day_ord=today, state=state)
        check("it started", res.get("ok"), str(res))
        m = mission_of(state, cA, "dt_off")
        check("the first question is picked the day he is sent", (m.get("q") or {}).get("d") == today
              and (m.get("q") or {}).get("c") in ids, str(m.get("q")))
        m["q"]["done"] = 1                  # (the day-0 walk is not the subject here)
        m["board"]["asked"] = []
        scenes = []
        om._open_question_scene = lambda *a, **k: scenes.append(a) or True
        om.daily_step(conn, state, today + 1)            # a running day (before the due day)
        fe._save_state(conn, state)                      # the pump reads the mission from the store
        q = m.get("q") or {}
        check("the day picked a lead from his board", q.get("c") in ids and q.get("t") == ids.get(q.get("c")),
              str(m.get("q")))
        check("his board holds the leads", bool((m.get("board") or {}).get("leads")), str(m.get("board")))
        locs = {c: "dt_r1" for c in ("dt_thief", "dt_chan", "dt_w1", "dt_w2", "dt_w3", "dt_clerk", "dt_off")}
        locs["dt_lord"] = "dt_r2"
        how = om.question_met(conn, m["id"], locs, "dt_lord", (today + 1) * 1440 + 600, "", ())
        state = fe._load_state(conn)
        m = mission_of(state, cA, "dt_off")
        check("the dice answered it (no scene: the lord is not by)", how == "dice" and not scenes, how)
        tdeeds = tested(conn, cA)
        check("a testified deed was recorded", len(tdeeds) == 1, str(tdeeds))
        check("the officer HEARD it; the lord did not", tdeeds and deeds.via_of(conn, "dt_off", tdeeds[0]) == "saw"
              and not deeds.via_of(conn, "dt_lord", tdeeds[0]))
        asked = (je.case_of(conn, cA).get("detail_obj") or {}).get("asked") or []
        check("the soul is in detail.asked", q.get("c") in asked, str(asked))
        heard = (m.get("board") or {}).get("heard") or []
        check("the board gained the claim (cid, topic, kind)", len(heard) == 1 and heard[0]["c"] == q.get("c")
              and heard[0]["k"] and heard[0]["deed"] == tdeeds[0], str(heard))

        print("\nC. a hushed witness")
        conn.execute("MATCH (c:Character {id: 'dt_w3'}) SET c.is_dead = false")
        deeds.learn(conn, "dt_w3", didA, "saw", 399000, feel=False, queue=False)
        conn.execute("MATCH (c:Character {id: 'dt_w3'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.hushed_by = 'dt_thief', r.hush_how = 'threatened'", {"d": didA})
        caseA = je.case_of(conn, cA)
        opts = testimony.menu(conn, "dt_w3", caseA, "what_saw")
        pick = om._inq_pick(conn, m, caseA, opts, "dt_w3", "what_saw")
        check("a hushed witness (no cover) says he does not know: the hush holds",
              pick and pick["kind"] == "dont_know", str(pick))
        honest = om._inq_pick(conn, m, caseA, testimony.menu(conn, "dt_w1", caseA, "what_saw"), "dt_w1", "what_saw")
        check("an honest witness gives his true hold", honest and honest["kind"] in ("saw", "saw_unknown"),
              str(honest))

        caseCv = dict(caseA, detail_obj={"cover": [
            {"by": "dt_w1", "topic": "what_saw", "claim": "elsewhere", "place": "dt_r2"}]})
        pickCv = om._inq_pick(conn, m, caseCv, testimony.menu(conn, "dt_w1", caseCv, "what_saw"),
                              "dt_w1", "what_saw")
        check("a C7a structured alibi (id cover1, kind elsewhere) is given as the cover",
              pickCv and str(pickCv.get("id")).startswith("cover") and pickCv["kind"] == "elsewhere", str(pickCv))
        optsD = [{"id": "keys", "kind": "keys", "refs": {}}, {"id": "cover1", "kind": "cover", "refs": {}},
                 {"id": "dont_know", "kind": "dont_know", "refs": {}}, {"id": "deny", "kind": "deny", "refs": {}},
                 {"id": "refuse", "kind": "refuse", "refs": {}}, {"id": "confess", "kind": "confess", "refs": {}}]
        pubD = om._inq_pick(conn, m, caseA, optsD, "dt_thief", "keys")
        check("a doer on a public topic states his true public hold", pubD and pubD["id"] == "keys", str(pubD))
        coverD = om._inq_pick(conn, m, caseA, optsD, "dt_thief", "what_saw")
        check("a doer on his own whereabouts gives his cover", coverD and coverD["id"] == "cover1", str(coverD))
        caseB = dict(caseA, detail_obj={"sworn": [{"cid": "dt_w2", "suborned": True}]})
        optsB = [{"id": "saw", "kind": "saw", "refs": {"doer": ["dt_chan"]}},
                 {"id": "dont_know", "kind": "dont_know", "refs": {}}, {"id": "deny", "kind": "deny", "refs": {}}]
        pickB = om._inq_pick(conn, m, caseB, optsB, "dt_w2", "what_saw")
        check("a soul bought to swear gives his bought sighting", pickB and pickB["kind"] == "saw", str(pickB))
        from db import npc_scene as _ns
        check("the questioning scene is two turns each (four in all)", _ns.SCENE_TONES["question"]["turns"] == 2)

        print("\nD. the voiced scene only when the lord is by, once a game-day")
        didD, cD = make_case(conn, "dtD", "dt_lord", "dt_thief", witnesses=["dt_w1"], present=["dt_w1"])
        # a second officer, so the first's mission need not be over
        char(conn, "dt_off2", ("Chancellor",), "dt_lord", intrigue=12)
        put(conn, "dt_off2", "dt_r1")
        om.start_inquiry(conn, "dt_lord", cD, "dt_off2", day_ord=today, state=state)
        mD = mission_of(state, cD, "dt_off2")
        mD["q"] = {"c": "dt_w1", "t": "what_saw", "d": today + 2}
        state["inq_scene_day"] = None
        fe._save_state(conn, state)
        locs["dt_lord"] = "dt_r1"
        del scenes[:]
        how = om.question_met(conn, mD["id"], locs, "dt_lord", (today + 2) * 1440 + 600, "", ())
        check("the lord in the room -> the voiced scene", how == "scene" and len(scenes) == 1, how)
        stD = fe._load_state(conn)
        check("the day is marked: one question scene per game-day", stD.get("inq_scene_day") == today + 2,
              str(stD.get("inq_scene_day")))
        mD = mission_of(stD, cD, "dt_off2")
        mD["q"] = {"c": "dt_w1", "t": "what_saw", "d": today + 2}
        fe._save_state(conn, stD)
        how2 = om.question_met(conn, mD["id"], locs, "dt_lord", (today + 2) * 1440 + 700, "", ())
        check("a second question the same day goes to the dice", how2 == "dice", how2)

        print("\nE. the report weighs what he heard")
        char(conn, "dt_off3", ("Marshal",), "dt_lord", intrigue=10)
        char(conn, "dt_off5", ("Marshal",), "dt_lord", intrigue=0)       # intrigue 0: nothing is ever unmasked
        for tag, heard_claim in (("dtE1", True), ("dtE0", False)):
            didE, cE = make_case(conn, tag, "dt_lord", "dt_thief", unknown=["dt_w2"],
                                 record={"mode": "short_render", "short": 300, "known_by": []})
            om.start_inquiry(conn, "dt_lord", cE, "dt_off5", day_ord=today, state=state)
            mE = mission_of(state, cE, "dt_off5")
            mE.pop("q", None)
            mE["board"] = {"built": 1, "leads": [], "asked": ["dt_w1"], "heard": (
                [{"c": "dt_w1", "t": "what_saw", "k": "saw", "r": ["dt_thief"], "deed": ""}] if heard_claim else [])}
            for d in range(today, today + 9):
                om.daily_step(conn, state, d)
                if mE.get("state") != "running":
                    break
            sus = [x for x in (je.case_of(conn, cE).get("detail_obj") or {}).get("found") or []
                   if x["k"] == "suspect"]
            named = sus[-1]["c"] if sus else None
            if heard_claim:
                check("a heard `saw` naming the doer makes him the suspect", named == ["dt_thief"], str(sus))
            else:
                check("with nothing heard and an unnamed witness no blank suspect card is appended",
                      not sus and any("can name no one" in f for f in (SENT[-1].get("facts") or [])),
                      f"sus={sus} facts={SENT[-1].get('facts') if SENT else []}")
        sc = om._inq_heard_scores({"board": {"heard": [
            {"c": "dt_w1", "k": "saw", "r": ["dt_w2"]}, {"c": "dt_w2", "k": "elsewhere", "r": []}]}},
            {}, [], False)
        check("two claims that gainsay each other: +2 for the saw, +1 for the gainsaid", sc == {"dt_w2": 3}, str(sc))

        print("\nF. a bent officer's withheld claim")
        didF, cF = make_case(conn, "dtF", "dt_lord", "dt_off3", witnesses=["dt_w1"], present=["dt_w1"])
        caseF = je.case_of(conn, cF)
        optN = {"id": "saw", "kind": "saw", "refs": {"doer": ["dt_off3"]}}      # names the officer (a doer)
        optO = {"id": "with", "kind": "with", "refs": {"who": ["dt_clerk"]}}       # names no doer
        dN = testimony.record(conn, "dt_w1", caseF, "what_saw", optN, ears=("dt_off3",))
        dO = testimony.record(conn, "dt_w2", caseF, "who_with", optO, ears=("dt_off3",))
        om.start_inquiry(conn, "dt_lord", cF, "dt_off3", day_ord=today, state=state)
        mF = mission_of(state, cF, "dt_off3")
        mF.pop("q", None)
        mF["board"] = {"built": 1, "leads": [], "asked": ["dt_w1", "dt_w2"], "heard": [
            {"c": "dt_w1", "t": "what_saw", "k": "saw", "r": ["dt_off3"], "deed": dN},
            {"c": "dt_w2", "t": "who_with", "k": "with", "r": ["dt_clerk"], "deed": dO}]}
        del SENT[:]
        for d in range(today, today + 9):
            om.daily_step(conn, state, d)
            if mF.get("state") != "running":
                break
        held = {h["deed"]: h.get("hold") for h in mF["board"]["heard"]}
        check("the claim naming the officer-doer is held back, the other is not",
              held.get(dN) == 1 and not held.get(dO), str(held))
        factsF = " | ".join((SENT[0] if SENT else {}).get("facts") or [])
        check("the held claim does not reach the report's suspect", "dt_off3" not in str(
            [x.get("c") for x in (je.case_of(conn, cF).get("detail_obj") or {}).get("found") or [] if x["k"] == "suspect"]),
              factsF)
        om.teach_lord_heard(conn, mF, "dt_lord", 400000)
        check("the lord is taught the claim that was not held, never the held one",
              deeds.via_of(conn, "dt_lord", dO) == "told" and not deeds.via_of(conn, "dt_lord", dN))

        print("\nG. the lord sees the testimony only after the report reached him")
        import cases_api
        cases_api.configure(conn)
        didG, cG = make_case(conn, "dtG", "dt_lord", "dt_thief", witnesses=["dt_w1"], present=["dt_w1"])
        caseG = je.case_of(conn, cG)
        char(conn, "dt_off4", ("Marshal",), "dt_lord", intrigue=10)
        put(conn, "dt_off4", "dt_r1")
        om.start_inquiry(conn, "dt_lord", cG, "dt_off4", day_ord=today, state=state)
        mG = mission_of(state, cG, "dt_off4")
        mG.pop("q", None)
        dG = testimony.record(conn, "dt_w1", caseG, "what_saw",
                              {"id": "saw", "kind": "saw", "refs": {"doer": ["dt_thief"]}}, ears=("dt_off4",))
        mG["board"] = {"built": 1, "leads": [], "asked": ["dt_w1"], "heard": [
            {"c": "dt_w1", "t": "what_saw", "k": "saw", "r": ["dt_thief"], "deed": dG}]}
        for d in range(today, today + 9):
            om.daily_step(conn, state, d)
            if mG.get("state") != "running":
                break
        fe._save_state(conn, state)
        real_rr = cases_api._report_received
        cases_api._report_received = lambda c, mm: False
        before = [i for i in (cases_api.case_file(conn, "dt_lord", cG) or {}).get("items", [])
                  if i.get("kind") == "testimony"]
        check("before the report reaches him, no testimony card", not before and not deeds.via_of(conn, "dt_lord", dG))
        cases_api._report_received = lambda c, mm: True
        after = [i for i in (cases_api.case_file(conn, "dt_lord", cG) or {}).get("items", [])
                 if i.get("kind") == "testimony"]
        cases_api._report_received = real_rr
        check("after it, the testimony he was told appears as a card, told by the officer",
              len(after) == 1 and deeds.via_of(conn, "dt_lord", dG) == "told", str(after))
        again = [i for i in (cases_api.case_file(conn, "dt_lord", cG) or {}).get("items", [])
                 if i.get("kind") == "testimony"]
        check("taught once (the card does not double)", len(again) == 1, str(again))

        print("\nH. delivery teaches the report once; testimony is never gossip")
        didH, cH = make_case(conn, "dtH", "dt_lord", "dt_thief", witnesses=["dt_w1"], present=["dt_w1"])
        caseH = je.case_of(conn, cH)
        char(conn, "dt_off6", ("Marshal",), "dt_lord", intrigue=10)
        put(conn, "dt_off6", "dt_r1")
        om.start_inquiry(conn, "dt_lord", cH, "dt_off6", day_ord=today, state=state)
        mH = mission_of(state, cH, "dt_off6")
        mH.pop("q", None)
        dH = testimony.record(conn, "dt_w1", caseH, "what_saw",
                              {"id": "saw", "kind": "saw", "refs": {"doer": ["dt_thief"]}}, ears=("dt_off6",))
        mH["board"] = {"built": 1, "leads": [], "asked": ["dt_w1"], "heard": [
            {"c": "dt_w1", "t": "what_saw", "k": "saw", "r": ["dt_thief"], "deed": dH}]}
        for d in range(today, today + 9):
            om.daily_step(conn, state, d)
            if mH.get("state") != "running":
                break
        mH["word_id"] = "evH"
        fe._save_state(conn, state)
        check("before delivery the lord holds no testimony", not deeds.via_of(conn, "dt_lord", dH))
        n1 = om.teach_on_delivery(conn, "evH", "dt_lord", 400000)
        check("the report's delivery teaches him (told, the officer the source)",
              n1 == 1 and deeds.via_of(conn, "dt_lord", dH) == "told", str(n1))
        check("once only", om.teach_on_delivery(conn, "evH", "dt_lord", 400001) == 0)
        from db import word_spread
        lo = int(deeds._now(conn)) - 5 * 1440
        fresh = word_spread._fresh(conn, lo, lo + 10 * 1440)[0]
        check("a testified deed is never spread as news", dH not in fresh and not any(
            t in fresh for t in tested(conn, cA)), str(sorted(fresh)[:3]))

        print("\nI. diversified zero-oracle inquiry clues (item, hidden_tally, box, alibi) & delivery")
        probe_fixtures.create_cypher(conn, "CREATE (l:LocationNode {id: 'dt_fort', name: 'dt_fort', type: 'Fortification'})")
        conn.execute("MATCH (f:LocationNode {id: 'dt_fort'}), (r:LocationNode {id: 'dt_r1'}) CREATE (f)-[:CONTAINS]->(r)")
        conn.execute("MATCH (c:Character {id: 'dt_clerk'}), (r:LocationNode {id: 'dt_r1'}) CREATE (c)-[:SLEEPS_AT]->(r)")
        didI = deeds.record(conn, "embezzlement", "dt_thief", victim_id="dt_lord", fort_id="dt_fort",
                            minute=399080, origin="probe", ref_id="dt_extra", facts=["pence:200"], deed_id="deed_dtI")
        probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'dt_cup', name: 'A silver cup', value: 120, bonus: '', blob: $b})",
                                     {"b": json.dumps({"kind": "trace", "stolen_deed": didI})})
        conn.execute("MATCH (c:Character {id: 'dt_clerk'}), (i:ItemNode {id: 'dt_cup'}) CREATE (c)-[:OWNS_ITEM]->(i)")
        probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'dt_tally', name: 'Private tally', value: 0, bonus: 'statecraft_book', blob: $b})",
                                     {"b": json.dumps({"kind": "statecraft_book", "book_type": "hidden_tally", "steward_cid": "dt_clerk", "room_id": "dt_r1"})})
        probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'box_dt_clerk', name: 'A strongbox', value: 0, bonus: 'strongbox', blob: $b})",
                                     {"b": json.dumps({"kind": "strongbox", "owner": "dt_clerk", "coin": 180, "lock_epoch": 0, "unsellable": True, "room_id": "dt_r1"})})
        conn.execute("MATCH (i:ItemNode {id: 'box_dt_clerk'}), (r:LocationNode {id: 'dt_r1'}) CREATE (i)-[:ITEM_AT]->(r)")
        ct.lay(conn, didI, "steward_skim", place="dt_fort", room="dt_r1", minute=399080,
               present=["dt_thief", "dt_clerk", "dt_w1"], keep=["dt_thief"], items=["dt_cup"])
        deeds.learn(conn, "dt_lord", didI, "told_unknown", 399090, feel=False, queue=False)
        cI = je.open_inquiry(conn, didI, opened_by="dt_lord")["case_id"]
        real_iroll = om._iroll
        om._iroll = lambda *a, **k: 0.0
        try:
            om.start_inquiry(conn, "dt_lord", cI, "dt_off4", day_ord=today + 20, state=state)
            mI = mission_of(state, cI, "dt_off4")
            mI.pop("q", None)
            mI["board"] = {"built": 1, "leads": [], "asked": ["dt_clerk"], "heard": [
                {"c": "dt_clerk", "t": "whereabouts", "k": "elsewhere", "r": [], "deed": ""}]}
            for d in range(today + 20, today + 30):
                om.daily_step(conn, state, d)
                if mI.get("state") != "running":
                    break
        finally:
            om._iroll = real_iroll
        fe._save_state(conn, state)
        fI = (je.case_of(conn, cI).get("detail_obj") or {}).get("found") or []
        fkI = {x["k"] for x in fI}
        check("diversified zero-oracle clues surface item, hidden_tally, box & alibi (following physical holder dt_clerk, not secret doer)",
              {"item", "hidden_tally", "box", "present"} <= fkI
              and any(x["k"] == "item" and x["c"] == ["dt_clerk"] for x in fI)
              and any(x["k"] == "hidden_tally" and x["c"] == ["dt_clerk"] for x in fI)
              and any(x["k"] == "box" and x["c"] == ["dt_clerk"] and x["r"] == "180" for x in fI)
              and any(x["k"] == "present" and x.get("r") == "alibi" and "dt_clerk" in x["c"] for x in fI),
              str(fI))
        real_rr2 = cases_api._report_received
        cases_api._report_received = lambda c, mm: True
        try:
            cfI = cases_api.case_file(conn, "dt_lord", cI) or {}
        finally:
            cases_api._report_received = real_rr2
        shown_k = {it["claim"]["kind"] for it in cfI.get("items") or () if it.get("kind") == "finding"}
        check("inquiry-produced item, box & hidden_tally deliver through case_file() and never leak secret doer dt_thief",
              {"item", "box", "hidden_tally"} <= shown_k
              and "dt_clerk" in [s["cid"] for s in cfI.get("suspects") or ()],
              f"shown={shown_k} susp={cfI.get('suspects')}")
    finally:
        word.send_word, om._open_question_scene = real_send, real_open
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
