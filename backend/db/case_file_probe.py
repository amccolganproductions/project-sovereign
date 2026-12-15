"""
case_file_probe.py - cases C5e-1: the Deeds sheet shows what the lord KNOWS, and the case file
(deeds_api.detail, cases_api.case_file, testimony facts; plan section 10h).

Runs on a COPY of the world (never the live file), synthetic fixtures only (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_file_probe

  A. the sheet never lists a beneficiary; a tale (ALLEGED_IN cast) and a true deed the lord holds
     the same way render the same parties
  B. reactions: only from souls whose stance he could have seen (a teller, one he asked, the parties
     he is shown); an unobserved soul's stance is absent
  C. of_deed maps the stance (condemns / excuses / glad; a victim's neutral is a condemnation);
     of_doer shield >= 40 / punish <= -20 with a condemning stance / '' else, and '' when the doer
     is hidden from him
  D. the case file holds only the testimony the lord holds and the findings of done missions; the
     facts keep descriptor / record / story; `lacking` reflects what is missing; 404 (None) for a
     case he does not know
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
from db import deeds, case_trail as ct, justice_engine as je, testimony as ty  # noqa: E402
from db import name_knowledge as nk  # noqa: E402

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


def char(conn, cid, roles=()):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: '', "
        "visible_traits: [], hidden_traits: [], stewardship: 10, is_noble: false, is_dead: false})",
        {"id": cid, "r": list(roles)})


def stance(conn, cid, did, st):
    conn.execute("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) SET k.stance = $s",
                 {"c": cid, "d": did, "s": st})


def opinion(conn, a, b, score):
    conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) DELETE o",
                 {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": score})


def by_cid(rs):
    return {r["cid"]: r for r in rs}


def main():
    print("=== case file probe (cases C5e-1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        import cases_api
        import deeds_api
        import justice_api
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        nk.ensure_schema(conn)
        je.configure(conn)
        justice_api.configure(conn)
        cases_api.configure(conn)
        char(conn, "cf_lord", ["Player"])
        for c in ("cf_doer", "cf_ben", "cf_vic", "cf_tell", "cf_asked", "cf_stranger", "cf_fond",
                  "cf_foe", "cf_wit"):
            char(conn, c)
        for c in ("cf_doer", "cf_ben", "cf_vic", "cf_tell", "cf_asked", "cf_stranger", "cf_fond",
                  "cf_foe", "cf_wit"):
            nk.ensure_knows_name(conn, "cf_lord", c, "told", 1)
        did = deeds.record(conn, "embezzlement", "cf_doer", victim_id="cf_vic", minute=399000,
                           origin="opening", ref_id="cf_skim", facts=["pence:500"],
                           deed_id="deed_cf_a", crime_key="embezzlement", beneficiary_ids=["cf_ben"])
        roles = {r for _c, r in deeds.involved(conn, did)}
        check("fixture: the deed's real cast holds a beneficiary", "beneficiary" in roles, str(roles))
        deeds.learn(conn, "cf_lord", did, "told", 399100, source="cf_tell", queue=False)
        for c in ("cf_tell", "cf_asked", "cf_stranger", "cf_fond", "cf_foe", "cf_vic"):
            deeds.learn(conn, c, did, "saw", 399050, queue=False)
        for c in ("cf_fond", "cf_foe", "cf_stranger"):
            nk.ensure_knows_name(conn, "cf_lord", c, "told", 1)

        print("\nA. what he knows of the cast")
        sh = deeds_api.detail(conn, "cf_lord", did)
        got = {p["cid"] for p in sh["parties"]}
        check("the beneficiary is never listed", "cf_ben" not in got and "cf_doer" in got, str(got))
        # a tale: the same cast alleged, the lord told it the same way
        did_t = deeds.record(conn, "embezzlement", "cf_doer", victim_id="cf_vic", minute=399000,
                             origin="opening", ref_id="cf_skim_t", facts=["pence:500"],
                             deed_id="deed_cf_t", crime_key="embezzlement", beneficiary_ids=["cf_ben"])
        conn.execute("MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) DELETE r", {"d": did_t})
        conn.execute("MATCH (d:Deed {id: $d}) SET d.rumour = true", {"d": did_t})
        for c, r in (("cf_doer", "actor"), ("cf_vic", "victim"), ("cf_ben", "beneficiary")):
            conn.execute("MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                         "CREATE (c)-[:ALLEGED_IN {role: $r, text: ''}]->(d)", {"c": c, "d": did_t, "r": r})
        deeds.learn(conn, "cf_lord", did_t, "told", 399100, source="cf_tell", queue=False)
        st = deeds_api.detail(conn, "cf_lord", did_t)
        shape = lambda s: sorted((p["cid"], p["role_label"]) for p in s["parties"])
        check("a tale and a true deed render the same parties", shape(st) == shape(sh),
              f"{shape(st)} vs {shape(sh)}")

        print("\nB. reactions only from what he could have seen")
        for c, s in (("cf_tell", "against"), ("cf_asked", "glad"), ("cf_stranger", "against"),
                     ("cf_fond", "against"), ("cf_vic", "neutral")):
            stance(conn, c, did, s)
        for c in ("cf_wit",):
            deeds.learn(conn, c, did, "saw", 399050, queue=False)
            stance(conn, c, did, "against")
        case_id = je.open_inquiry(conn, did, opened_by="cf_lord", minute=399500)["case_id"]
        je.note_asked(conn, case_id, "cf_asked")
        je.note_asked(conn, case_id, "cf_vic")       # he spoke with her: only then is her stance his to see
        # crime-flow FR11a N10: being on detail.asked no longer makes a reactor (an officer's undelivered
        # questioning would name a hidden witness); the souls he asked must have TOLD him something on the
        # case (a testified deed he holds, not dont_know / refuse) - the same for a right or wrong suspect
        for c in ("cf_asked", "cf_vic"):
            deeds.record(conn, "testified", c, minute=399600, facts=["topic:what_saw", "claim:saw"],
                         ref_id=case_id, deed_id=f"deed_cf_ty_{c}", crime_key="", origin="play")
            deeds.learn(conn, "cf_lord", f"deed_cf_ty_{c}", "saw", 399600, queue=False)
        stance(conn, "cf_ben", did, "glad")
        je.note_asked(conn, case_id, "cf_ben")
        rs = by_cid(deeds_api.detail(conn, "cf_lord", did)["reactions"])
        check("his teller and the one he asked are heard", "cf_tell" in rs and "cf_asked" in rs, str(list(rs)))
        check("the victim he is shown AND asked is heard", "cf_vic" in rs)
        check("a hidden-role soul he asked is labelled by how he met him, never by his role",
              "cf_ben" not in rs or rs["cf_ben"]["role_label"] == "You asked them of it", str(rs.get("cf_ben")))
        check("a shown party he never spoke with has no reaction line",
              "cf_doer" not in rs, str(list(rs)))
        check("an unobserved soul's stance is absent", "cf_wit" not in rs and "cf_stranger" not in rs
              and "cf_fond" not in rs, str(list(rs)))

        print("\nC. the two axes")
        check("against condemns, glad is glad", rs["cf_tell"]["of_deed"] == "condemns"
              and rs["cf_asked"]["of_deed"] == "glad", str(rs))
        check("a victim's neutral is a condemnation", rs["cf_vic"]["of_deed"] == "condemns")
        stance(conn, "cf_asked", did, "reluctant")
        opinion(conn, "cf_tell", "cf_doer", -50)
        opinion(conn, "cf_asked", "cf_doer", 60)
        rs = by_cid(deeds_api.detail(conn, "cf_lord", did)["reactions"])
        check("a non-victim's reluctance excuses", rs["cf_asked"]["of_deed"] == "excuses")
        check("fond (>= 40) would shield", rs["cf_asked"]["of_doer"] == "shield", str(rs["cf_asked"]))
        check("hostile (<= -20) and condemning would punish", rs["cf_tell"]["of_doer"] == "punish")
        opinion(conn, "cf_tell", "cf_doer", 0)
        rs = by_cid(deeds_api.detail(conn, "cf_lord", did)["reactions"])
        check("neither fond nor hostile: none", rs["cf_tell"]["of_doer"] == "")
        # the doer hidden from him: no of_doer at all
        conn.execute("MATCH (c:Character {id: 'cf_lord'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) SET k.via = 'saw_unknown'",
                     {"d": did})
        opinion(conn, "cf_tell", "cf_doer", -50)
        rs = deeds_api.detail(conn, "cf_lord", did)["reactions"]
        check("an unknown doer leaves of_doer empty", all(r["of_doer"] == "" for r in rs), str(rs))
        conn.execute("MATCH (c:Character {id: 'cf_lord'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) SET k.via = 'told'",
                     {"d": did})

        for c in ("cf_asked", "cf_vic"):     # (the reactor testimony above is not under test in D)
            conn.execute("MATCH (d:Deed {id: $d}) DETACH DELETE d", {"d": f"deed_cf_ty_{c}"})

        print("\nD. the case file")
        check("the facts keep descriptor / record / story", all(
            k in " ".join(ty._facts("what_saw", {"kind": "x", "refs": {k: "a, b"}})) for k in
            ("descriptor", "record", "story")) and not any(
            "," in f for f in ty._facts("t", {"kind": "x", "refs": {"story": "a, b"}})))
        ct.lay(conn, did, "steward_skim", place="cf_fort", room="cf_room", minute=399000,
               present=["cf_doer", "cf_wit"], keep=["cf_doer"],
               means={"kind": "chest", "id": "chest_cf", "holders": ["cf_doer"], "office_holders": ["cf_wit"]},
               record={"mode": "short_render", "entered": 1700, "real": 2000, "short": 300,
                       "known_by": ["cf_wit"]}, witnesses=[("cf_wit", "saw")])
        f = cases_api.case_file(conn, "cf_lord", case_id)
        check("the file has the contract's keys (and the proof he holds, deeds book P6)",
              f and set(f) == {"ok", "case", "deed", "items", "lacking", "oath",
                               "leads", "choices", "board", "suspects", "proof",
                               "ridings", "orders_failed",
                               # crime-flow D/E/G: the page explains itself (judge, people, audit, withdraw, lord_cid)
                               "judge", "people", "audit", "can_withdraw", "lord_cid"},
              str(f and list(f)))   # orders travel: his orders about it
        keys = {x["key"] for x in f["lacking"]}
        check("lacking: means, opportunity, record and witness are all missing",
              keys == {"means", "opportunity", "record", "witness"}, str(keys))
        check("leads: the questions not yet put", {x["topic"] for x in f["leads"] if x["kind"] == "ask"} ==
              {"what_saw", "whereabouts", "who_with", "keys", "the_record"})
        case = je.case_of(conn, case_id)
        deeds.learn(conn, "cf_lord", did, "told", 399100, queue=False)
        opt = {"id": "saw", "kind": "saw", "refs": {"doer": ["cf_doer"]}}
        td = ty.record(conn, "cf_wit", case, "what_saw", opt, ears={"cf_lord"})
        td2 = ty.record(conn, "cf_asked", case, "whereabouts", {"id": "elsewhere", "kind": "elsewhere",
                                                                "refs": {}}, ears={"cf_foe"})   # he was NOT there
        f = cases_api.case_file(conn, "cf_lord", case_id)
        its = [i for i in f["items"] if i["kind"] == "testimony"]
        check("only testimony the lord holds", td and td2 and [i["by"] for i in its] == ["cf_wit"], str(its))
        check("the testimony decodes (kind, doer named)", its and its[0]["claim"]["kind"] == "saw"
              and its[0]["claim"]["refs_named"].get("doer") == "cf_doer", str(its))
        check("a said sight lifts the witness lack", "witness" not in {x["key"] for x in f["lacking"]})
        check("opportunity still lacking before any cover", "opportunity" in {x["key"] for x in f["lacking"]})
        ty.record(conn, "cf_wit", case, "whereabouts", {"id": "cover1", "kind": "cover",
                                                        "refs": {"story": "I was abed, with a fever"}}, ears={"cf_lord"})
        f = cases_api.case_file(conn, "cf_lord", case_id)
        check("a cover lifts its lack exactly as an honest answer does (it never shows through lacking)",
              "opportunity" not in {x["key"] for x in f["lacking"]}
              and "whereabouts" not in {x.get("topic") for x in f["leads"]}, str(f["lacking"]))
        check("the story keeps its commas as a semicolon, not a double space",
              any("abed; with" in (i["claim"]["refs_named"].get("story") or "") for i in f["items"]),
              str([i["claim"] for i in f["items"]]))
        from db import officer_missions as om
        det = dict(case["detail_obj"] or {})
        det["found"] = [{"k": "keys", "c": ["cf_wit"], "r": "", "by": "cf_foe", "d": 399},
                        {"k": "unmask", "c": ["cf_doer"], "r": "cf_wit", "by": "cf_foe", "d": 399}]
        je._set_case(conn, case_id, detail=json.dumps(det))
        f = cases_api.case_file(conn, "cf_lord", case_id)
        check("a finding with no finished mission is not his", not [i for i in f["items"] if i["kind"] == "finding"])
        st = om._fe()._load_state(conn)
        om._missions(st).append({"id": "m_cf", "kind": "inquire", "case_id": case_id, "owner_pid": "cf_lord",
                                 "officer_cid": "cf_foe", "state": "done", "word_id": "ev_not_delivered"})
        om._fe()._save_state(conn, st)
        f = cases_api.case_file(conn, "cf_lord", case_id)
        check("a done inquiry whose report word was NOT delivered shows nothing",
              not [i for i in f["items"] if i["kind"] == "finding"])
        st = om._fe()._load_state(conn)
        om._missions(st)[-1].pop("word_id")
        om._fe()._save_state(conn, st)
        f = cases_api.case_file(conn, "cf_lord", case_id)
        fi = [i for i in f["items"] if i["kind"] == "finding"]
        check("a finding from a received report is shown, no answer beyond it, and unmask is never voiced",
              len(fi) == 1 and fi[0]["claim"]["kind"] == "keys"
              and "means" not in {x["key"] for x in f["lacking"]}, str(f["items"]))
        from db import matters as _mt
        crow = _mt.case_rows(conn, "cf_lord", ["cf_wit"], set())
        check("the talk lists his known case with kind + ref and no verbs, even with no card about the talk",
              [r["ref"] for r in crow] == [{"case_id": case_id}] and crow[0]["kind"] and crow[0]["verbs"] == [],
              str(crow))
        check("a case already listed is not listed twice",
              _mt.case_rows(conn, "cf_lord", ["cf_wit"], {f"case:{case_id}"}) == [])
        check("a case he does not know is None (the route's 404)",
              cases_api.case_file(conn, "cf_lord", "case_nope") is None)
        check("a case on a deed he never heard of is none to him",
              cases_api.case_file(conn, "cf_stranger", case_id) is None)
        print("\nP1-B. a grievance case the lord knows opens its file")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'grievance'", {"k": case_id})
        gf = cases_api.case_file(conn, "cf_lord", case_id)
        check("a known grievance case opens its file, with its own standing words",
              bool(gf) and gf["case"]["state"] == "grievance" and gf["case"]["standing"] != "grievance",
              str(gf and gf.get("case")))
        check("the same grievance is none to a stranger (the route's 404)",
              cases_api.case_file(conn, "cf_stranger", case_id) is None)
        check("/known never lists a grievance (KNOWN_STATES unchanged)",
              case_id not in [k["case_id"] for k in cases_api.known_cases(conn, "cf_lord")])
        check("the wergild and grievance card kinds are file kinds",
              {"wergild", "grievance", "inquiry"} <= set(_mt._FILE_KINDS))
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'inquiry'", {"k": case_id})

        print("\nO. the officer's own belief on testimony he heard out of court")
        from db import case_board as _cb, drama_engine as _de, dungeon as _dg

        def set_trust(a, b, val):
            cur = deeds._score(conn, a, b, "TRUST_OF")
            if int(val) != cur:
                _de._bump_edge(conn, a, b, "TRUST_OF", int(val) - cur)

        for c in ("cf_off_hi", "cf_off_lo", "cf_off_leg", "cf_wit_o"):
            char(conn, c)
            nk.ensure_knows_name(conn, "cf_lord", c, "told", 1)
        case_o = je.case_of(conn, case_id)
        set_trust("cf_off_hi", "cf_wit_o", 80)
        set_trust("cf_off_lo", "cf_wit_o", 10)
        td_o1 = ty.record(conn, "cf_wit_o", case_o, "who_with",
                          {"id": "o1", "kind": "with", "refs": {"who": ["cf_doer"]}}, ears={"cf_off_hi"})
        check("O1 high-trust officer hears testimony out of court -> edge is believed",
              bool(td_o1) and _dg._knows_belief(conn, "cf_off_hi", td_o1)[1] == "believed",
              str(_dg._knows_belief(conn, "cf_off_hi", td_o1 or "")))
        td_o2 = ty.record(conn, "cf_wit_o", case_o, "keys",
                          {"id": "o2", "kind": "keys", "refs": {"who": ["cf_doer"]}}, ears={"cf_off_lo"})
        check("O2 low-trust officer hears testimony out of court -> edge is heard",
              bool(td_o2) and _dg._knows_belief(conn, "cf_off_lo", td_o2)[1] == "heard",
              str(_dg._knows_belief(conn, "cf_off_lo", td_o2 or "")))
        pid_o = deeds._player_id_of(conn, {}) or "cf_lord"
        set_trust(pid_o, "cf_wit_o", 10)
        td_o3 = ty.record(conn, "cf_wit_o", case_o, "the_record",
                          {"id": "o3", "kind": "dont_know", "refs": {}}, ears={"cf_off_lo", pid_o})
        bel_o3_init = _dg._knows_belief(conn, pid_o, td_o3)[1]
        deeds.set_belief(conn, pid_o, td_o3, "disbelieved", feel=False)
        ty.record(conn, "cf_wit_o", case_o, "the_record",
                  {"id": "o3", "kind": "dont_know", "refs": {}}, ears={"cf_off_hi", pid_o})
        bel_o3_kept = _dg._knows_belief(conn, pid_o, td_o3)[1]
        check("O3 player present at questioning keeps whatever belief he had (C1 never writes his edge)",
              bel_o3_init == "certain" and bel_o3_kept == "disbelieved",
              f"init={bel_o3_init} kept={bel_o3_kept}")
        td_dir = ty.record(conn, "cf_wit_o", case_o, "whereabouts",
                           {"id": "o4_dir", "kind": "elsewhere", "refs": {}}, ears={"cf_lord", "cf_off_hi"})
        td_leg = ty.record(conn, "cf_wit_o", case_o, "what_saw",
                           {"id": "o4_leg", "kind": "dont_know", "refs": {}}, ears={"cf_off_leg"})
        deeds.set_belief(conn, "cf_off_leg", td_leg, "certain", feel=False)
        deeds.learn(conn, "cf_lord", td_o1, "told", 399600, feel=False, queue=False, source="cf_off_hi")
        deeds.learn(conn, "cf_lord", td_dir, "told", 399600, feel=False, queue=False, source="cf_off_hi")
        deeds.learn(conn, "cf_lord", td_o2, "told", 399600, feel=False, queue=False, source="cf_off_lo")
        deeds.learn(conn, "cf_lord", td_leg, "told", 399600, feel=False, queue=False, source="cf_off_leg")
        f_o = cases_api.case_file(conn, "cf_lord", case_id)
        by_k = {i["key"]: i for i in f_o["items"] if i["kind"] == "testimony"}
        no_told = [i for i in by_k.values() if not i["told_by"]]
        check("O4a rows without told_by (including one an officer also heard) have officer_belief == ''",
              bool(no_told) and _cb.item_key_t(td_dir) in {i["key"] for i in no_told}
              and all(i.get("officer_belief") == "" for i in no_told), str(no_told))
        check("O4b rows with told_by show that officer's belief (believed / heard) and map certain to ''",
              by_k[_cb.item_key_t(td_o1)].get("officer_belief") == "believed"
              and by_k[_cb.item_key_t(td_o2)].get("officer_belief") == "heard"
              and by_k[_cb.item_key_t(td_leg)].get("officer_belief") == "",
              str({k: (v.get("told_by"), v.get("officer_belief")) for k, v in by_k.items()}))
    finally:
        pass
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
