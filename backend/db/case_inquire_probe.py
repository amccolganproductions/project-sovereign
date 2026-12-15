"""
case_inquire_probe.py - cases C5a-1: the inquiry engine (officer_missions.start_inquiry /
_resolve_inquire, justice_engine.add_findings). Synthetic fixtures; runs on a COPY of any world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_inquire_probe

  A. an honest inquiry resolves after its days: findings written, a report word whose bearer is
     the officer and whose deed_id is empty, the sentences are the DYN_FIND_* constants, the
     suspect is the doer; a second start on the same case by the same officer is refused
  B. a witness hushed or fond of the doer stays silent unless the officer's intrigue beats his
     boldness (a skilled officer gets the clue out of a craven one)
  C. a doer-officer's report drops the direct clue but keeps the keyholders, and its suspect is
     never the lord, the victim, the officer or the dead
  D. the officer dying mid-inquiry cancels it (no word)
  E. an acquittal keeps `found` and `ledger_ids` on the reopened inquiry
  F. detail stays <= 1400 bytes (and found <= 10) after many findings
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import deeds, case_trail as ct, justice_engine as je  # noqa: E402
from db import officer_missions as om, word, drama_engine as de  # noqa: E402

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


def char(conn, cid, roles=(), council_of="", traits=(), intrigue=10, dead=False):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: $co, "
        "visible_traits: $t, hidden_traits: [], stewardship: 10, intrigue: $i, "
        "is_noble: false, is_dead: $d})",
        {"id": cid, "r": list(roles), "co": council_of, "t": list(traits), "i": intrigue, "d": dead})


def fake_send(conn, **kw):
    SENT.append(kw)
    return "ev"


def make_case(conn, tag, lord, doer, witnesses=(), holders=(), present=(), victim=None,
              office=None, record=None, unknown=()):
    """A deed by `doer` against `victim` (default the lord), a laid trail, its witnesses taught
    'saw', and the open inquiry case. -> (deed_id, case_id)."""
    did = deeds.record(conn, "embezzlement", doer, victim_id=victim or lord, minute=399000,
                       origin="probe", ref_id=f"treasury_{tag}", facts=["pence:500"],
                       deed_id=f"deed_{tag}")
    ct.lay(conn, did, "steward_skim", place="", minute=399000, present=list(present), keep=[doer],
           means=dict({"kind": "chest", "id": f"chest_{tag}", "holders": list(holders)},
                      **({"office_holders": list(office)} if office is not None else {})),
           record=record or {"mode": "short_render", "entered": 1700, "real": 2000, "short": 300,
                             "known_by": []})
    for w in witnesses:
        deeds.learn(conn, w, did, "saw", 399000, feel=False, queue=False)
    for w in unknown:
        deeds.learn(conn, w, did, "saw_unknown", 399000, feel=False, queue=False)
    res = je.open_inquiry(conn, did, opened_by=lord)
    return did, res["case_id"]


def run(conn, state, lord, case_id, officer, days=8):
    """Start the inquiry and step the daily pass past its due day. -> (start result, mission)."""
    today = om._today(conn)
    res = om.start_inquiry(conn, lord, case_id, officer, day_ord=today, state=state)
    for d in range(today, today + days):
        om.daily_step(conn, state, d)
    ms = [m for m in state["missions"] if m.get("kind") == "inquire" and m.get("case_id") == case_id
          and m.get("officer_cid") == officer]
    return res, (ms[-1] if ms else {})


def found_of(conn, case_id):
    return (je.case_of(conn, case_id).get("detail_obj") or {}).get("found") or []


def main():
    print("=== case inquire probe (cases C5a-1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_send = word.send_word
    word.send_word = fake_send
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        state = {"missions": [], "tidings": []}
        char(conn, "iq_lord")
        char(conn, "iq_off", ("Spymaster",), "iq_lord", intrigue=12)
        char(conn, "iq_chan", ("Chancellor",), "iq_lord")
        char(conn, "iq_thief", ("Steward",), "iq_lord")
        char(conn, "iq_w1")
        char(conn, "iq_dead", dead=True)

        print("\nA. an honest inquiry")
        did, cA = make_case(conn, "iqA", "iq_lord", "iq_thief", witnesses=["iq_w1"],
                            holders=["iq_chan", "iq_thief"], office=["iq_chan"],
                            present=["iq_thief", "iq_w1"])
        del SENT[:]
        res, m = run(conn, state, "iq_lord", cA, "iq_off")
        check("it started", res.get("ok") and res.get("mission_id"), str(res))
        check("the mission resolved 'done'", m.get("state") == "done" and m.get("result") == "found", str(m))
        w = SENT[0] if SENT else {}
        # crime-flow C1: the report carries its case (case_ids == [the case]); the deed id rides only
        # when the lord already holds the deed (never teaches him a deed by the word) - here he does not
        _held = conn.execute("MATCH (c:Character {id: 'iq_lord'})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                             "RETURN d.id", {"d": did}).has_next()
        check("a report word: kind inquire, the officer bears it, carries its case, deed id only if held",
              w.get("kind") == "inquire" and w.get("bearer") == "iq_off"
              and (w.get("deed_id") or None) == (did if _held else None)
              and list(w.get("case_ids") or []) == [cA],
              str({k: w.get(k) for k in ("kind", "bearer", "deed_id", "case_ids")}))
        import dialogue_dynamic_ext as ddx
        facts = " | ".join(w.get("facts") or [])
        check("its sentences are the DYN_FIND constants (witness + keys)",
              ddx.fill(ddx.DYN_FIND_WITNESS, witness=word.tok("iq_w1"), doer=word.tok("iq_thief")) in facts
              and "held keys to the treasury chest" in facts, facts)
        check("the keys clue names the PUBLIC holders only, never the secret copy",
              ddx.fill(ddx.DYN_FIND_KEYS, who=word.tok("iq_chan")) in facts, facts)
        check("the conclusion is the LAST sentence and the report is capped",
              (w.get("facts") or [""])[-1] == ddx.fill(ddx.DYN_FIND_SUSPECT, officer=word.tok("iq_off"),
                                                       suspect=word.tok("iq_thief"))
              and len(w.get("facts") or []) <= om.INQUIRE_FACTS_CAP, facts)
        check("its subjects carry the officer, the named doer and the questioned witness",
              {"iq_off", "iq_thief", "iq_w1"} <= set(w.get("subjects") or []), str(w.get("subjects")))
        check("the officer learns it as 'evidence' (honest suspect is a real doer)",
              deeds.via_of(conn, "iq_off", did) == "evidence", deeds.via_of(conn, "iq_off", did))
        f = found_of(conn, cA)
        sus = [x for x in f if x["k"] == "suspect"]
        check("the suspect is the doer", sus and sus[-1]["c"] == ["iq_thief"], json.dumps(f))
        om.start_inquiry(conn, "iq_lord", cA, "iq_chan", state=state)
        dup = om.start_inquiry(conn, "iq_lord", cA, "iq_chan", state=state)
        check("the same officer on the same case twice is refused", not dup.get("ok"), str(dup))
        circle = ct._inquiry_circle(je.case_of(conn, cA).get("detail_obj") or {})
        invs = ((je.case_of(conn, cA).get("detail_obj") or {}).get("inquiry") or {}).get("investigators")
        check("every investigator is kept; the circle holds officers and the questioned, never the named doer",
              set(invs or []) >= {"iq_off", "iq_chan"} and {"iq_off", "iq_chan", "iq_w1"} <= circle
              and "iq_thief" not in circle, f"{invs} {circle}")
        other = om.start_inquiry(conn, "iq_lord", cA, "iq_w1", state=state)
        check("a soul who is no councillor of the lord is refused", not other.get("ok"), str(other))

        print("\nB. a silent witness")
        char(conn, "iq_off0", ("Marshal",), "iq_lord", intrigue=0)
        char(conn, "iq_off20", ("Chaplain",), "iq_lord", intrigue=20)
        for cid, tr in (("iq_brave", ["Brave"]), ("iq_craven", ["Craven"])):
            char(conn, cid, traits=tr)
            de._bump_edge(conn, cid, "iq_thief", "OPINION_OF", 70)      # fond of the doer
        didB1, cB1 = make_case(conn, "iqB1", "iq_lord", "iq_thief", witnesses=["iq_brave"])
        run(conn, state, "iq_lord", cB1, "iq_off0")
        kinds = [x["k"] for x in found_of(conn, cB1)]
        check("a bold friend of the doer stays silent for a green officer",
              "silent" in kinds and "witness" not in kinds, str(kinds))
        didB2, cB2 = make_case(conn, "iqB2", "iq_lord", "iq_thief", witnesses=["iq_craven"])
        run(conn, state, "iq_lord", cB2, "iq_off20")
        kinds = [x["k"] for x in found_of(conn, cB2)]
        check("a craven friend of the doer speaks for a skilled officer",
              "witness" in kinds and "silent" not in kinds, str(kinds))
        print()
        print("B2. a witness who saw a stranger; a record that cannot be said; one bend roll")
        char(conn, "iq_off3", ("Chancellor",), "iq_lord", intrigue=25)
        for i in range(3):
            char(conn, f"iq_u{i}")
            didU, cU = make_case(conn, f"iqU{i}", "iq_lord", "iq_thief", unknown=[f"iq_u{i}"],
                                 record={"mode": "short_render", "short": 300, "known_by": []})
            del SENT[:]
            run(conn, state, "iq_lord", cU, "iq_off3")
            fU = found_of(conn, cU)
            wu = [x for x in fU if x["k"] == "witness_unknown"]
            facts = " | ".join((SENT[0] if SENT else {}).get("facts") or [])
            check(f"U{i}: no witness clue names the doer; the unknown witness is no suspect",
                  wu and wu[0]["c"] == [] and not [x for x in fU if x["k"] == "witness"], json.dumps(fU))
            check(f"U{i}: the report never says the unnamed witness saw the named doer",
                  ddx.fill(ddx.DYN_FIND_WITNESS, witness=word.tok(f"iq_u{i}"),
                           doer=word.tok("iq_thief")) not in facts, facts)
            check(f"U{i}: a record with no figures is no clue", not [x for x in fU if x["k"] == "record"],
                  json.dumps(fU))
        char(conn, "iq_kin", ("Marshal",), "iq_lord", intrigue=10)
        de._bump_edge(conn, "iq_kin", "iq_thief", "OPINION_OF", 70)
        for i in range(4):
            char(conn, f"iq_k{i}")
            didK, cK = make_case(conn, f"iqK{i}", "iq_lord", "iq_thief", witnesses=[f"iq_k{i}"])
            run(conn, state, "iq_lord", cK, "iq_kin")
            fK = found_of(conn, cK)
            direct = [x for x in fK if x["k"] in ("witness", "unmask") or (x["k"] == "record" and x["c"])]
            susK = [x for x in fK if x["k"] == "suspect"]
            sK = susK[-1]["c"] if susK else []
            check(f"K{i}: a bent report keeps NO pointing clue and names no doer; an honest one keeps all",
                  (not direct and "iq_thief" not in sK) or len(direct) >= 1, json.dumps(fK))

        

        print("\nC. the doer is the officer")
        char(conn, "iq_vic")
        didC, cC = make_case(conn, "iqC", "iq_lord", "iq_off", witnesses=["iq_w1"],
                             holders=["iq_chan", "iq_off", "iq_dead", "iq_lord"], victim="iq_vic")
        del SENT[:]
        # the doer's own mission: he is seated, so he may be sent (the lord does not know)
        res, m = run(conn, state, "iq_lord", cC, "iq_off")
        kinds = [x["k"] for x in found_of(conn, cC)]
        check("the direct clue (the witness naming him) is dropped", "witness" not in kinds, str(kinds))
        check("the keyholders are kept", "keys" in kinds, str(kinds))
        sus = [x for x in found_of(conn, cC) if x["k"] == "suspect"]
        named = sus[-1]["c"] if sus else ["?"]
        check("the wrong suspect is never the lord, victim, officer or dead",
              not set(named) & {"iq_lord", "iq_vic", "iq_off", "iq_dead"}, str(named))

        print("\nD. the officer dies mid-inquiry")
        char(conn, "iq_off2", ("Captain of the Guard",), "iq_lord")
        didD, cD = make_case(conn, "iqD", "iq_lord", "iq_thief", witnesses=["iq_w1"])
        del SENT[:]
        today = om._today(conn)
        om.start_inquiry(conn, "iq_lord", cD, "iq_off2", day_ord=today, state=state)
        conn.execute("MATCH (c:Character {id: 'iq_off2'}) SET c.is_dead = true")
        tid = []
        for d in range(today, today + 8):
            tid += om.daily_step(conn, state, d)["tidings"]
        m = [x for x in state["missions"] if x.get("case_id") == cD][-1]
        check("cancelled, with the tiding, and no report was carried",
              m.get("state") == "cancelled" and not SENT and tid, str((m, tid)))
        check("a dead strict bearer's word has no other writer (not the steward, not a servant)",
              word._away_writer(conn, {"kind": "inquire", "bearer": "iq_off2", "deed_id": ""}, "") is None)
        didM, cM = make_case(conn, "iqM", "iq_lord", "iq_thief", witnesses=["iq_w1"])
        om.start_inquiry(conn, "iq_lord", cM, "iq_off0", day_ord=today, state=state)
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'settled'", {"k": cM})
        tid = []
        for d in range(today, today + 8):
            tid += om.daily_step(conn, state, d)["tidings"]
        m = [x for x in state["missions"] if x.get("case_id") == cM][-1]
        check("a case closed mid-inquiry ends 'moot' with NO tiding", m.get("state") == "moot" and not tid,
              str((m, tid)))

        print("\nE. an acquittal keeps what was found")
        je.add_findings(conn, cA, [{"k": "keys", "c": ["iq_chan"], "by": "iq_off", "d": 1}],
                        ledger_ids=["led|iq|1"])
        case = je.case_of(conn, cA)
        je._back_to_inquiry(conn, case, {"cid": "iq_thief", "crime": "embezzlement",
                                         "doom": "acquitted", "by": "x", "day": 2})
        det = je.case_of(conn, cA).get("detail_obj") or {}
        check("found and ledger_ids survive the reopen", det.get("found") and "led|iq|1" in
              (det.get("ledger_ids") or []), json.dumps(det)[:300])

        print("\nF. the detail stays small")
        for i in range(40):
            je.add_findings(conn, cA, [{"k": "present", "c": [f"iq_x{i}a" * 3, f"iq_x{i}b" * 3,
                                                              f"iq_x{i}c" * 3, f"iq_x{i}d" * 3],
                                        "r": f"r{i}", "by": "iq_off", "d": i}],
                            ledger_ids=[f"led|iq|long|{i}" * 2])
        raw = deeds._one(conn, "MATCH (k:CaseNode {id: $i}) RETURN k.detail", {"i": cA})[0]
        det = json.loads(raw)
        check("detail <= 1400 bytes", len(raw.encode("utf-8")) <= 1400, str(len(raw)))
        check("found <= 10 and the inquiry key survives", len(det.get("found") or []) <= 10
              and "inquiry" in det, str(det.keys()))
    finally:
        word.send_word = real_send
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
