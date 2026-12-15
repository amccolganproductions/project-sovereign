"""
case_bind_probe.py - cases C5h: the binding-over mark, the council weighing proof, the moot hearing more
witnesses (plan §10m). Offline, deterministic, synthetic fixtures (any world), the player is the world's own:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_bind_probe

  1. charging from an inquiry mints ONE bound_over deed (twice -> still one), held by the accused (his
     own) and the accuser; render_known reads "bound over to answer for", past "was bound over";
     render_secret is his own line; learning it costs the learner a little regard, once
  2. _docket_table_facts("press_case") carries the proof line (talk only; with a sworn witness, a
     cracked one not counted) and the cost line
  3. the PLAYER binding on talk costs the accused's kin their regard of the lord, once, with a memory;
     binding with a sworn witness costs nothing; his own heart never moves
  4. the moot's WITNESS_CAP is six and _witnesses_of skips a cracked witness
  5. (review fixes) the mark reaches the household through word_spread's feel; kin / spouse / lovers /
     the fond and the dead lose no regard; one proof (an undelivered finding, a cracked saw count
     nothing; sworn + holder once; press_effect_line agrees); a reopen costs nothing twice and a
     second suspect gets his own mark; a council vote binds with no thin cost on the lord
"""
import json
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, rumours, deed_catalog  # noqa: E402
from db import justice_engine as je, moot_session  # noqa: E402

PASS = 0
FAIL = 0
M = 765000 * 1440            # a far day: nothing of the world's stands then


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main(only=None):
    print("=== case bind probe (cases C5h) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, gold=500):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: [], council_of: '', "
            "visible_traits: [], hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid, "g": gold})

    def knows(a, b):
        probe_fixtures.create_cypher(conn,
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME]->(b)",
            {"a": a, "b": b})

    def wed(a, b):
        probe_fixtures.create_cypher(conn,
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)", {"a": a, "b": b})

    def via(c, d):
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via",
                 {"c": c, "d": d})
        return r[0][0] if r else ""

    def opinion(a, b):
        r = rows("MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
                 {"a": a, "b": b})
        return int(r[0][0] or 0) if r else 0

    def mems(c):
        return [r[0] or "" for r in rows(
            "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) RETURN m.subjective_summary "
            "ORDER BY m.id", {"c": c})]

    def set_detail(cid, det):
        conn.execute("MATCH (k:CaseNode {id: $c}) SET k.detail = $d", {"c": cid, "d": json.dumps(det)})

    def charged(accused, n):
        """A fresh tale about `accused`, opened as an inquiry by the lord -> (deed id, case id)."""
        rid = rumours.plant(conn, pid, "theft", [(accused, "actor")], minute=M + n)
        op = je.open_inquiry(conn, rid, "", opened_by=pid, minute=M + n)
        return rid, op["case_id"]

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        justice_api.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        for c in ("bo_x", "bo_sp", "bo_w1", "bo_w2", "bo_y", "bo_ysp", "bo_z", "bo_zsp", "bo_q", "bo_qsp",
                  "bo_acc"):
            char(c)
        wed("bo_x", "bo_sp")
        wed("bo_y", "bo_ysp")
        wed("bo_z", "bo_zsp")
        wed("bo_q", "bo_qsp")
        for c in ("bo_r", "bo_rsp", "bo_t", "bo_tsp", "bo_hi", "bo_lov", "bo_dead", "bo_c", "bo_csp", "bo_h"):
            char(c)
        wed("bo_r", "bo_rsp")
        wed("bo_t", "bo_tsp")
        wed("bo_c", "bo_csp")
        for c in ("bo_x", "bo_sp", "bo_w1", "bo_w2", "bo_y", "bo_ysp", "bo_z", "bo_zsp", "bo_q", "bo_acc",
                  "bo_r", "bo_rsp", "bo_t", "bo_tsp", "bo_c", "bo_csp", "bo_h"):
            knows(pid, c)

        print("\n1. the bound_over mark")
        check("bound_over is in the catalogue", "bound_over" in deed_catalog.CATALOG)
        rid, cid = charged("bo_x", 1)
        res = je.charge_from_inquiry(conn, cid, "bo_x", "theft", accuser_cid="bo_acc")
        check("an inquiry charges", res.get("ok"), str(res))
        def bound_id(c, a):
            return f"deed_bound_{c}_{zlib.crc32(a.encode()):08x}"
        did = bound_id(cid, "bo_x")
        marks = rows("MATCH (d:Deed {kind: 'bound_over'}) WHERE d.ref_id = $c RETURN d.id", {"c": cid})
        check("one bound_over deed is minted for the case", [m[0] for m in marks] == [did], str(marks))
        je.bind_over(conn, cid, "bo_x", "bo_acc")
        marks = rows("MATCH (d:Deed {kind: 'bound_over'}) WHERE d.ref_id = $c RETURN d.id", {"c": cid})
        check("binding again leaves still one", len(marks) == 1, str(marks))
        check("the accused holds it as his own, the accuser saw it",
              via("bo_x", did) == "did" and via("bo_acc", did) == "saw",
              f"{via('bo_x', did)} {via('bo_acc', did)}")
        d = deeds.get(conn, did)
        line = deeds.render_known(conn, "bo_acc", d, "saw", M + 10)
        check("render_known reads 'bound over to answer for ... at the lord's moot' (its case's court, a commoner's)", "bound over to answer for a theft at the lord's moot" in line, line)
        line2 = deeds.render_known(conn, "bo_w1", d, "told", M + 10)
        check("the told form is past ('was bound over')", "was bound over to answer for" in line2, line2)
        sec = deeds.render_secret(conn, "bo_x", d)
        check("the accused's own line (its case's court named)", sec == "I was bound over to answer for a theft at the lord's moot.", sec)
        o0 = opinion("bo_w1", "bo_x")
        deeds.learn(conn, "bo_w1", did, "told", M + 20, queue=False)
        o1 = opinion("bo_w1", "bo_x")
        deeds.learn(conn, "bo_w1", did, "told", M + 21, queue=False)
        check("learning it costs the learner's regard of him a little, once",
              o1 - o0 == deeds.BOUND_REGARD and opinion("bo_w1", "bo_x") == o1, f"{o0} {o1}")

        # 5.1 / 5.2: the spread door's own feel, and who is spared
        from db import word_spread, drama_engine as de
        check("word_spread._feel_for moves hearts for a bound_over", word_spread._feel_for(d) is True)
        conn.execute("MATCH (c:Character {id: 'bo_dead'}) SET c.is_dead = true")
        probe_fixtures.create_cypher(conn,
            "MATCH (a:Character {id: 'bo_lov'}), (b:Character {id: 'bo_x'}) "
            "CREATE (a)-[:IS_LOVER]->(b), (b)-[:IS_LOVER]->(a)")
        de._bump_edge(conn, "bo_hi", "bo_x", "OPINION_OF", 70)
        before = {c: opinion(c, "bo_x") for c in ("bo_w2", "bo_sp", "bo_lov", "bo_hi", "bo_dead")}
        for c in before:
            deeds.learn(conn, c, did, "told", M + 30, queue=False, feel=word_spread._feel_for(d))
        after = {c: opinion(c, "bo_x") for c in before}
        check("a hearer by the spread's feel loses regard (BOUND_REGARD)",
              after["bo_w2"] - before["bo_w2"] == deeds.BOUND_REGARD, f"{before} {after}")
        check("his wife, his lover, the fond and the dead lose none",
              all(after[c] == before[c] for c in ("bo_sp", "bo_lov", "bo_hi", "bo_dead")), f"{before} {after}")

        print("\n2. the table weighs it")
        from db import council_division as cdv
        args = {"deed_id": rid, "case_id": cid, "doer_id": "bo_x", "doer_name": "bo_x", "matter": "a theft"}
        tf = cdv._docket_table_facts(conn, "press_case", args)
        check("talk only: the proof line says nothing but talk",
              "What bears it out, as the matter stands before you: nothing but talk." in tf, tf)
        check("the cost line is there", "To bind a man over marks him and his kin" in tf, tf)
        set_detail(cid, {"inquiry": {"by": pid}, "sworn": [{"cid": "bo_w1"}, {"cid": "bo_w2"}],
                         "cracked": ["bo_w2"]})
        tf = cdv._docket_table_facts(conn, "press_case", args)
        check("a sworn witness counts (the cracked one not)", "one sworn to it" in tf and "talk" not in tf, tf)

        print("\n3. the thin bind")
        rid2, cid2 = charged("bo_y", 2)
        je.charge_from_inquiry(conn, cid2, "bo_y", "theft", accuser_cid=pid)
        k = opinion("bo_ysp", pid)
        check("a player binding on talk costs the kin's regard of the lord (the ordinary binding cost, and the thin one)",
              k == je.BIND_COST["kin"][0] + je.BIND_THIN_COST[0], str(k))
        check("...and leaves a memory", any("little more than talk" in m for m in mems("bo_ysp")),
              str(mems("bo_ysp")))
        je.bind_over(conn, cid2, "bo_y", pid)
        check("...once per case", opinion("bo_ysp", pid) == k, str(opinion("bo_ysp", pid)))
        check("the lord's own heart never moved", opinion(pid, "bo_y") == 0 and opinion(pid, "bo_ysp") == 0)
        rid3, cid3 = charged("bo_z", 3)
        set_detail(cid3, {"inquiry": {"by": pid}, "sworn": [{"cid": "bo_w1"}]})
        je.charge_from_inquiry(conn, cid3, "bo_z", "theft", accuser_cid=pid)
        check("binding with a sworn witness costs the kin nothing",
              opinion("bo_zsp", pid) == je.BIND_COST["kin"][0] and not mems("bo_zsp")
              and not je.case_of(conn, cid3)["detail_obj"].get("thin_bound"),
              str(je.case_of(conn, cid3)["detail_obj"]))

        print("\n5. one proof, no oracle; latches; who bound him")
        # an undelivered finding does not count; the lord's own find does; unmask never
        rid5, cid5 = charged("bo_r", 5)
        base = je.case_of(conn, cid5)
        set_detail(cid5, dict(base["detail_obj"], found=[{"k": "witness", "by": "bo_off"},
                                                         {"k": "unmask", "by": pid}]))
        pp = je.case_proof_parts(conn, pid, je.case_of(conn, cid5), "bo_r")
        check("an officer's undelivered finding and an unmask count nothing", pp["found"] == 0, str(pp))
        set_detail(cid5, dict(base["detail_obj"], found=[{"k": "witness", "by": pid}]))
        pp = je.case_proof_parts(conn, pid, je.case_of(conn, cid5), "bo_r")
        check("the lord's own search find counts", pp["found"] == 1, str(pp))
        # a firsthand holder, cracked -> not counted; sworn + holder -> once, as sworn
        deeds.learn(conn, "bo_w1", rid5, "saw", M + 40, queue=False)
        kd0 = rows("MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) "
                   "RETURN r.via, r.belief, r.source, r.sources", {"p": pid, "d": rid5})[0]
        deeds.learn(conn, pid, rid5, "told", M + 41, source="bo_w1", queue=False)     # the word that reached the LORD runs back to him
        set_detail(cid5, dict(base["detail_obj"]))
        pp = je.case_proof_parts(conn, pid, je.case_of(conn, cid5), "bo_r")
        check("a firsthand holder is a soul who saw it", pp["saw"] == 1 and pp["sworn"] == 0, str(pp))
        set_detail(cid5, dict(base["detail_obj"], cracked=["bo_w1"]))
        pp = je.case_proof_parts(conn, pid, je.case_of(conn, cid5), "bo_r")
        check("a cracked saw does not count", pp["saw"] == 0, str(pp))
        set_detail(cid5, dict(base["detail_obj"], sworn=[{"cid": "bo_w1"}]))
        pp = je.case_proof_parts(conn, pid, je.case_of(conn, cid5), "bo_r")
        check("a soul sworn and holding it counts once, as sworn", pp["saw"] == 0 and pp["sworn"] == 1, str(pp))
        from db import matters
        eff = matters.press_effect(conn, pid, {"kind": "press_case", "args": {
            "deed_id": rid5, "case_id": cid5, "doer_id": "bo_r", "doer_name": "bo_r", "matter": "a theft"}})
        line = matters.press_effect_line(eff)
        check("press_effect_line names the sworn witness and proof_line agrees",
              "bo_w1" in line and "one sworn to it" in je.proof_line(conn, pid, je.case_of(conn, cid5), "bo_r"),
              line)
        conn.execute("MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) "      # back to what the lord held before
                     "SET r.via = $v, r.belief = $b, r.source = $s, r.sources = $ss",
                     {"p": pid, "d": rid5, "v": kd0[0] or "", "b": kd0[1] or "", "s": kd0[2] or "", "ss": kd0[3] or ""})
        # a reopen costs nothing twice; a second suspect gets his own mark
        set_detail(cid5, dict(base["detail_obj"]))
        je.charge_from_inquiry(conn, cid5, "bo_r", "theft", accuser_cid=pid)
        k1 = opinion("bo_rsp", pid)
        check("the first binding costs the kin (ordinary + thin)",
              k1 == je.BIND_COST["kin"][0] + je.BIND_THIN_COST[0], str(k1))
        wd = je.withdraw_press(conn, cid5, pid)
        r2 = je.charge_from_inquiry(conn, cid5, "bo_r", "theft", accuser_cid=pid)
        check("withdraw + re-charge costs nothing twice",
              wd.get("ok") and r2.get("ok") and opinion("bo_rsp", pid) == k1, f"{wd} {r2} {opinion('bo_rsp', pid)}")
        check("...and mints no second mark for the same man",
              len(rows("MATCH (d:Deed {kind: 'bound_over'}) WHERE d.ref_id = $c RETURN d.id", {"c": cid5})) == 1)
        je.withdraw_press(conn, cid5, pid)
        r3 = je.charge_from_inquiry(conn, cid5, "bo_t", "theft", accuser_cid=pid)
        check("a second suspect on the reopened inquiry gets his own mark",
              r3.get("ok") and rows("MATCH (d:Deed {id: $d}) RETURN d.id", {"d": bound_id(cid5, "bo_t")})
              and opinion("bo_tsp", pid) != 0, str(r3))
        # a council vote binds with no thin cost on the lord
        rid6, cid6 = charged("bo_c", 6)
        deeds.press(conn, pid, rid6, bound_by="")
        check("a council vote's binding costs the lord no thin cost",
              opinion("bo_csp", pid) == je.BIND_COST["kin"][0] and not mems("bo_csp"),
              f"{opinion('bo_csp', pid)} {mems('bo_csp')}")

        print("\n4. the moot hears more")
        check("WITNESS_CAP is six", moot_session.WITNESS_CAP == 6)
        ws = [f"bo_m{i}" for i in range(8)]
        for w in ws:
            char(w)
        rid4, cid4 = charged("bo_q", 4)
        je.charge_from_inquiry(conn, cid4, "bo_q", "theft", accuser_cid="bo_acc")
        set_detail(cid4, {"inquiry": {"by": "bo_acc"}, "sworn": [{"cid": w} for w in ws],
                          "cracked": [ws[0]]})
        got = moot_session._witnesses_of(conn, je.case_of(conn, cid4))
        check("up to six witnesses, the cracked one skipped", len(got) == 6 and ws[0] not in got, str(got))
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
