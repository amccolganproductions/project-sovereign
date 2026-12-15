"""
case_torture_probe.py - cases C6c-1: torture aimed at a case, false `coerced` confessions, prisoners at
their moot (plan 10q). Offline, synthetic fixtures (any world); known_cases is stubbed (the lord knows
the case) and the dice are pinned by key:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_torture_probe

  1. a doer broken confesses: a testified confess (coerced fact) + confessed + the OWNS line
  2. a witness holding a true sighting tells it (testified saw) + the TELLS line
  3. an innocent broken, the false-confession roll forced: a `coerced` rumour, a coerced confess, his
     memory, and the SAME owns line; held out / nothing to tell: the same NOTHING line
  4. a coerced confession weighs half in prosecution_witnesses, and does not bar the oath
  5. the recantation at the hearing zeroes it, is told once, and is not re-rolled
  6. a PRISONER_OF accused is a held soul (brought up), freed on acquittal of THAT case; _p_crack + 0.10
  7. (review) a coerced confess teaches no true deed (the lord holds the coerced rumour); half a witness
     is credited once, straight from the record; the recant latch is a per-accused map; a repeat torture
     mints nothing twice; an unknown case is refused before any wound; a case question yields no
     generic secret; a man held without a deed cause is stamped with the case and freed when cleared;
     moot_session.cast_of marks an accused in ANY heard case as accused
"""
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
from db import deeds, dungeon, testimony, case_trail as ct, case_board  # noqa: E402
from db import justice_engine as je, moot_session  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440
D = 765000


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main():
    print("=== case torture probe (cases C6c-1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: [], council_of: '', "
            "visible_traits: [], hidden_traits: [], is_noble: false, is_dead: false})", {"id": cid})

    def testified(cid, case_id):
        return rows("MATCH (c:Character {id: $c})-[i:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'testified' "
                    "AND d.ref_id = $k AND i.role = 'actor' RETURN d.facts ORDER BY d.id", {"c": cid, "k": case_id})

    def via(c, d):
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via", {"c": c, "d": d})
        return r[0][0] if r else ""

    real_h01, real_known = dungeon.h01, None
    pins = {}

    def pinned(key):
        for pre, v in pins.items():
            if key.startswith(pre):
                return v
        return real_h01(key)

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import cases_api
        import justice_api
        import dialogue_dynamic_ext as ddx
        justice_api.configure(conn)
        cases_api.configure(conn)
        for c in ("tq_lord", "tq_doer", "tq_wit", "tq_inn", "tq_ear", "tq_vic"):
            char(c)
        did = deeds.record(conn, "theft", "tq_doer", victim_id="tq_vic", minute=M, origin="probe",
                           ref_id="tq_plate", facts=["pence:300"], deed_id="deed_tq_plate")
        ct.lay(conn, did, "steward_skim", place="", minute=M, present=["tq_doer", "tq_wit"], keep=["tq_doer"],
               means={"kind": "chest", "id": "chest_tq", "holders": []},
               record={"mode": "short_render", "entered": 1700, "real": 2000, "short": 300, "known_by": []})
        deeds.learn(conn, "tq_wit", did, "saw", M, feel=False, queue=False)
        case_id = je.open_inquiry(conn, did, opened_by="tq_lord")["case_id"]
        known = {"case_id": case_id, "label": "a theft", "state": "inquiry"}
        real_known = cases_api.known_cases
        cases_api.known_cases = lambda _c, _p: [known]
        dungeon.h01 = pinned
        owns = lambda who: ddx.DYN_TORTURE_OWNS.format(name=who, matter="a theft")

        print("\n1. a doer broken confesses")
        line = dungeon._torture_case(conn, "tq_lord", "tq_doer", case_id, D, "tq_doer", 0, True)
        facts = [r[0] for r in testified("tq_doer", case_id)]
        check("the OWNS line", line == owns("tq_doer"), line)
        check("a testified confess carrying the coerced fact",
              any("claim:confess" in f and "coerced:1" in f for f in facts), str(facts))
        check("the lord is NOT taught the true deed by a coerced confess", via("tq_lord", did) != "confessed")
        check("...he holds the coerced rumour instead", bool(rows(
            "MATCH (c:Character {id: 'tq_lord'})-[k:KNOWS_DEED]->(d:Deed) WHERE d.rumour_origin = 'coerced' "
            "AND d.rumour_by = 'tq_doer' RETURN d.id")))

        print("\n2. a witness tells")
        line = dungeon._torture_case(conn, "tq_lord", "tq_wit", case_id, D, "tq_wit", 0, True)
        facts = [r[0] for r in testified("tq_wit", case_id)]
        check("the TELLS line", line == ddx.DYN_TORTURE_TELLS.format(name="tq_wit", matter="a theft"), line)
        check("his true sighting is on the case (a saw, no coerced mark)",
              any("claim:saw" in f for f in facts) and not any("coerced" in f for f in facts), str(facts))

        print("\n3. an innocent: false confession, or nothing")
        pins["tortureown|"] = 0.0
        line = dungeon._torture_case(conn, "tq_lord", "tq_inn", case_id, D, "tq_inn", 0, True)
        facts = [r[0] for r in testified("tq_inn", case_id)]
        check("the SAME owns line", line == owns("tq_inn"), line)
        check("a coerced rumour alleging him", bool(rows(
            "MATCH (d:Deed) WHERE d.rumour = true AND d.rumour_origin = 'coerced' AND d.rumour_by = 'tq_inn' "
            "RETURN d.id")))
        check("a coerced confess on the case", any("claim:confess" in f and "coerced:1" in f for f in facts), str(facts))
        n_rum = rows("MATCH (d:Deed) WHERE d.rumour_origin = 'coerced' RETURN count(d)")[0][0]
        n_test = len(testified("tq_inn", case_id))
        line2 = dungeon._torture_case(conn, "tq_lord", "tq_inn", case_id, D + 40, "tq_inn", 0, True)
        check("a repeat torture: he repeats (the OWNS line), no second rumour or confession",
              line2 == owns("tq_inn")
              and rows("MATCH (d:Deed) WHERE d.rumour_origin = 'coerced' RETURN count(d)")[0][0] == n_rum
              and len(testified("tq_inn", case_id)) == n_test)
        n_w = len(testified("tq_wit", case_id))
        lw = dungeon._torture_case(conn, "tq_lord", "tq_wit", case_id, D + 40, "tq_wit", 0, True)
        check("one who already told keeps his telling (no second record)",
              lw == ddx.DYN_TORTURE_TELLS.format(name="tq_wit", matter="a theft")
              and len(testified("tq_wit", case_id)) == n_w)
        pins["tortureown|"] = 0.99
        n1 = dungeon._torture_case(conn, "tq_lord", "tq_ear", case_id, D, "tq_ear", 0, True)
        pins["torture|"] = 0.99
        n2 = dungeon._torture_case(conn, "tq_lord", "tq_ear", case_id, D, "tq_ear", 0, False)
        nothing = ddx.DYN_TORTURE_NOTHING.format(name="tq_ear", matter="a theft")
        check("knowing nothing and holding out are the same line", n1 == n2 == nothing, f"{n1!r} {n2!r}")

        print("\n4. a coerced confession weighs half")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'tq_inn'", {"k": case_id})
        case = je.case_of(conn, case_id)
        testimony.record(conn, "tq_inn", case, "what_saw",
                         {"id": "confess", "kind": "confess", "refs": {}, "coerced": True}, ears=("tq_ear",))
        check("it is a coerced confession", je.coerced_confession(conn, case))
        w = {c: b for c, b, _cr in je.prosecution_witnesses(conn, case)}
        check("half a witness, once, straight from his record (whoever heard it)",
              [b for c, b in w.items() if c.startswith("coerced:")] == [0.5], str(w))

        print("\n5. the recantation")
        pins["torture|"] = None
        pins = {k: v for k, v in pins.items() if v is not None}
        je_h01 = je.h01
        je.h01 = lambda key: 0.0 if "|coerced_recant|" in key else je_h01(key)
        out = []
        je.waver_at_hearing(conn, case, D, minute=M, words_out=out)
        recant = ddx.DYN_COERCED_RECANT.format(name=je._tok("tq_inn"))
        check("he takes it back (the court's line, once)", out.count(recant) == 1, str(out))
        check("recorded in detail, per accused",
              je.case_of(conn, case_id)["detail_obj"].get("coerced_recant") == {"tq_inn": "yes"})
        check("the latch survives an acquittal's reopening", "coerced_recant" in je.INQUIRY_KEEP)
        check("no weight now", je.coerced_weight(conn, case) == 0.0
              and not [c for c, _b, _cr in je.prosecution_witnesses(conn, case) if c.startswith("coerced:")])
        je.h01 = lambda key: 0.99
        je.waver_at_hearing(conn, case, D, minute=M, words_out=out)
        check("not re-rolled (still one line, still yes)", out.count(recant) == 1
              and je.case_of(conn, case_id)["detail_obj"].get("coerced_recant") == {"tq_inn": "yes"})
        je.h01 = je_h01

        print("\n6. a prisoner")
        before = case_board._p_crack(conn, "tq_lord", "tq_inn", False)
        probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: 'tq_title'})")
        ok = dungeon.capture(conn, "tq_inn", "tq_title", D, "probe")
        st = dungeon.load_state(conn)
        if ok and "tq_inn" in st["p"]:
            st["p"]["tq_inn"]["deed_id"] = did
            dungeon.save_state(conn, st)
        check("held (PRISONER_OF)", bool(dungeon.edge_of(conn, "tq_inn")) and moot_session._held_prisoner(conn, "tq_inn"))
        after = case_board._p_crack(conn, "tq_lord", "tq_inn", False)
        check("a held soul cracks more easily (+0.10)", abs((after - before) - 0.10) < 1e-6, f"{before} {after}")
        case = je.case_of(conn, case_id)
        freed = je.release_case_prisoner(conn, case, D)
        check("an acquittal of THAT case frees the hold", freed and not dungeon.edge_of(conn, "tq_inn"))

        print("\n7. a seized man, the question, the cast")
        dungeon.capture(conn, "tq_ear", "tq_title", D, "tyranny")
        pins["torture|"] = 0.0
        pins["tortureown|"] = 0.0
        res = dungeon._fate_torture(conn, "tq_lord", "tq_ear", {}, case_id, D + 100, "tq_ear")
        check("a case question yields no generic secret and no tail that says he broke",
              res.get("ok") and not res.get("yielded") and "secret" not in res["lines"][0],
              str(res))
        check("a man held without a deed cause is stamped with the case",
              dungeon.load_state(conn)["p"]["tq_ear"].get("case") == case_id)
        h0 = rows("MATCH (c:Character {id: 'tq_wit'}) RETURN coalesce(c.health, 100)")[0][0]
        bad = dungeon._fate_torture(conn, "tq_lord", "tq_wit", {}, "case_nope", D + 100, "tq_wit")
        check("an unknown case is refused before any wound",
              not bad.get("ok") and rows("MATCH (c:Character {id: 'tq_wit'}) RETURN coalesce(c.health, 100)")[0][0] == h0,
              str(bad))
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'tq_ear'", {"k": case_id})
        check("cleared on that case he goes free", je.release_case_prisoner(conn, je.case_of(conn, case_id), D)
              and not dungeon.edge_of(conn, "tq_ear"))
        dungeon.capture(conn, "tq_vic", "tq_title", D, "tyranny")
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.accused_id = 'tq_vic'", {"k": case_id})
        check("a tyranny hold with no stamp is freed too when its case is acquitted",
              je.release_case_prisoner(conn, je.case_of(conn, case_id), D) and not dungeon.edge_of(conn, "tq_vic"))
        real_cc, real_co = moot_session.case_cast, je.case_of
        fake = {"c_a": {"id": "c_a", "state": je.DOCKET_STATES[0], "detail_obj": {}},
                "c_b": {"id": "c_b", "state": je.DOCKET_STATES[0], "detail_obj": {}}}
        casts = {"c_a": {"accuser": "tq_vic", "accused": "tq_doer", "witnesses": ["tq_ear"]},
                 "c_b": {"accuser": "tq_doer", "accused": "tq_ear", "witnesses": []}}
        moot_session.case_cast = lambda _c, case: casts[case["id"]]
        je.case_of = lambda _c, i: fake.get(i)
        try:
            cast = moot_session.cast_of(conn, {"detail": {"heard": ["c_a", "c_b"]}})
        finally:
            moot_session.case_cast, je.case_of = real_cc, real_co
        roles = {m["cid"]: m["role"] for m in cast}
        check("a soul first cast as witness / accuser but accused in another case is 'accused'",
              roles.get("tq_ear") == "accused" and roles.get("tq_doer") == "accused", str(roles))
    finally:
        dungeon.h01 = real_h01
        if real_known is not None:
            import cases_api as _ca
            _ca.known_cases = real_known
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
