"""
case_board_probe.py - cases C5d: the case board, press and confront (db/case_board.py, plan 10i).

Runs on a COPY of the world (never the live file), synthetic fixtures only (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_board_probe

  A. board ops: tag / link / unlink / mark round-trip through the column; a bad key, tag, rel or
     suspect is refused (ValueError); the JSON stays under BOARD_MAX by trimming old presses, links, tags
  B. the lie test reads the soul's own truth: dont_know by a soul who holds something = lie, by one who
     holds nothing = not; deny by a doer = lie, by the accused innocent = not; elsewhere on the roster = lie
  C. press on an honest soul stings (opinion / trust of the lord fall); a repeat holds (no second cost)
  D. press on a doer's dont_know can crack (the roll is pinned both ways): a crack mints a `false_witness`
     deed (facts "lord", topic, card; the lord holds it), the soul's next menu is truth only
     (confess, no dont_know / deny / cover / refuse), a repeat after the crack holds
  E. confront needs a LINK as contradicting; TRUE evidence (an honest testimony, a finding naming a real
     doer) cracks a liar, FALSE evidence (a finding naming the wrong soul) cracks nothing; an honest
     soul confronted is stung harder than pressed
  F. a testimony not by a soul present / not of the case is refused
  G. (review fixes) a real doer's dont_know is a lie; the first press costs the same, liar or honest;
     a confront needs a REAL contradiction (negative / irrelevant items hold); a confession teaches
     its hearers the deed; the crack's false_witness is a lie to the LORD (victim = him, not chargeable);
     notes never evict press records (a full board refuses a new note); suspects come from what he heard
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
from db import deeds, case_trail as ct, justice_engine as je  # noqa: E402
from db import testimony as ty, case_board as cb  # noqa: E402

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


def rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def ids(opts):
    return [o["id"] for o in opts]


def pick(conn, cid, case, topic, oid):
    return next(o for o in ty.menu(conn, cid, case, topic) if o["id"] == oid)


def score(conn, a, b, table):
    r = rows(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) RETURN r.score",
             {"a": a, "b": b})
    return int(r[0][0]) if r else 0


def main():
    print("=== case board probe (cases C5d) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_h01 = cb._h01
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        justice_api.configure(conn)
        char(conn, "cb_lord", ["Player"])
        for c in ("cb_doer", "cb_wit", "cb_away", "cb_vic", "cb_ear"):
            char(conn, c)
        did = deeds.record(conn, "embezzlement", "cb_doer", victim_id="cb_vic", minute=399000,
                           origin="opening", ref_id="cb_skim", facts=["pence:500"],
                           deed_id="deed_cb_a", crime_key="embezzlement")
        ct.lay(conn, did, "steward_skim", place="cb_fort", room="cb_room", minute=399000,
               present=["cb_doer", "cb_wit"], keep=["cb_doer"], witnesses=[("cb_wit", "saw")])
        cid = je.open_inquiry(conn, did, opened_by="cb_lord", minute=399500)["case_id"]
        case = je.case_of(conn, cid)
        here = {"cb_doer", "cb_wit", "cb_away"}

        # testimony: the doer says dont_know on whereabouts (a lie: he was there); cb_wit tells what he
        # saw (true); cb_away holds nothing and says dont_know on what_saw (true)
        t_doer = ty.record(conn, "cb_doer", case, "whereabouts", pick(conn, "cb_doer", case, "whereabouts", "dont_know"),
                           ears={"cb_lord"})
        t_wit = ty.record(conn, "cb_wit", case, "what_saw", pick(conn, "cb_wit", case, "what_saw", "saw"),
                          ears={"cb_lord"})
        t_away = ty.record(conn, "cb_away", case, "what_saw", pick(conn, "cb_away", case, "what_saw", "dont_know"),
                           ears={"cb_lord"})
        kd, kw, ka = cb.item_key_t(t_doer), cb.item_key_t(t_wit), cb.item_key_t(t_away)
        keys = {kd, kw, ka}

        print("\nA. board ops")
        b = cb.apply_op(conn, cid, {"op": "tag", "key": kd, "value": "d"}, keys, {"cb_doer"})
        check("tag stored, public shape", b == {"tags": {kd: "d"}, "links": [], "marks": {}}, str(b))
        cb.apply_op(conn, cid, {"op": "link", "a": kd, "b": kw, "rel": "c"}, keys, set())
        b = cb.apply_op(conn, cid, {"op": "link", "a": kw, "b": kd, "rel": "s"}, keys, set())
        check("a pair holds one link (the later replaces)", b["links"] == [[kw, kd, "s"]], str(b["links"]))
        b = cb.apply_op(conn, cid, {"op": "unlink", "a": kd, "b": kw}, keys, set())
        check("unlink removes either order", b["links"] == [])
        b = cb.apply_op(conn, cid, {"op": "mark", "cid": "cb_doer", "value": "s"}, keys, {"cb_doer"})
        check("mark stored", b["marks"] == {"cb_doer": "s"})
        b = cb.apply_op(conn, cid, {"op": "tag", "key": kd, "value": ""}, keys, set())
        check("an empty value clears a tag", b["tags"] == {})
        bad = 0
        for body in ({"op": "tag", "key": "tdeadbeef", "value": "b"}, {"op": "tag", "key": kd, "value": "x"},
                     {"op": "link", "a": kd, "b": kd, "rel": "c"}, {"op": "link", "a": kd, "b": kw, "rel": "z"},
                     {"op": "mark", "cid": "nobody", "value": "s"}, {"op": "burn"}):
            try:
                cb.apply_op(conn, cid, body, keys, {"cb_doer"})
            except ValueError:
                bad += 1
        check("every bad op is refused", bad == 6, str(bad))
        many = {f"t{i:08x}" for i in range(60)}
        b0 = cb._raw(conn, cid)
        b0["p"] = [f"{i:08x}" for i in range(20)]
        cb._save(conn, cid, b0)
        full = 0
        for i in range(60):
            for body in ({"op": "link", "a": f"t{i:08x}", "b": f"t{(i + 1) % 60:08x}", "rel": "c"},
                         {"op": "tag", "key": f"t{i:08x}", "value": "b"}):
                try:
                    cb.apply_op(conn, cid, body, many, set())
                except ValueError as exc:
                    full += "full" in str(exc)
        raw = rows(conn, "MATCH (k:CaseNode {id: $i}) RETURN k.board", {"i": cid})[0][0]
        check("the board JSON is capped", len(raw.encode()) <= cb.BOARD_MAX, str(len(raw.encode())))
        check("a full board refuses a NEW note, and keeps every press record",
              full > 0 and len(json.loads(raw)["p"]) == 20, f"{full} {raw[:80]}")
        b = cb.apply_op(conn, cid, {"op": "unlink", "a": "t00000000", "b": "t00000001"}, many, set())
        check("unlink still works on a full board",
              [x for x in b["links"] if {x[0], x[1]} == {"t00000000", "t00000001"}] == [])
        conn.execute("MATCH (k:CaseNode {id: $i}) SET k.board = ''", {"i": cid})

        print("\nB. the lie test")
        check("doer's dont_know on whereabouts (he was there) is a lie",
              cb.was_lie(conn, "cb_doer", case, "whereabouts", "dont_know"))
        check("dont_know from one who holds nothing is not",
              not cb.was_lie(conn, "cb_away", case, "what_saw", "dont_know"))
        check("a doer's deny is a lie, the innocent accused's is not",
              cb.was_lie(conn, "cb_doer", case, "what_saw", "deny")
              and not cb.was_lie(conn, "cb_away", dict(case, accused_id="cb_away"), "what_saw", "deny"))
        check("elsewhere while on the roster is a lie, off it is not",
              cb.was_lie(conn, "cb_wit", case, "whereabouts", "elsewhere")
              and not cb.was_lie(conn, "cb_away", case, "whereabouts", "elsewhere"))
        check("a real doer's dont_know on what_saw / who_with is a lie too (he knows his own act)",
              cb.was_lie(conn, "cb_doer", case, "what_saw", "dont_know")
              and cb.was_lie(conn, "cb_doer", case, "who_with", "dont_know"))
        check("a cover is always a lie; a held fact never is",
              cb.was_lie(conn, "cb_doer", case, "whereabouts", "cover")
              and not cb.was_lie(conn, "cb_wit", case, "what_saw", "saw"))

        print("\nC. press on an honest soul")
        op0, tr0 = score(conn, "cb_away", "cb_lord", "OPINION_OF"), score(conn, "cb_away", "cb_lord", "TRUST_OF")
        r = cb.press(conn, "cb_lord", here, cid, ka, None, ["cb_ear"])
        check("stung", r.get("ok") and r["outcome"] == "stung" and r["soul"] == "cb_away", str(r))
        check("opinion -6, trust -4 of the lord",
              score(conn, "cb_away", "cb_lord", "OPINION_OF") == op0 + cb.PRESS_COST[0]
              and score(conn, "cb_away", "cb_lord", "TRUST_OF") == tr0 + cb.PRESS_COST[1])
        r2 = cb.press(conn, "cb_lord", here, cid, ka, None, [])
        check("a repeat holds and costs nothing more", r2["outcome"] == "hold"
              and score(conn, "cb_away", "cb_lord", "OPINION_OF") == op0 + cb.PRESS_COST[0])
        check("not a testimony of anyone present: refused",
              not cb.press(conn, "cb_lord", {"cb_ear"}, cid, ka, None, [])["ok"]
              and not cb.press(conn, "cb_lord", here, cid, "tdeadbeef", None, [])["ok"])

        print("\nD. press on a liar")
        cb._h01 = lambda k: 0.999        # the keyed roll pinned: he holds
        od0 = score(conn, "cb_doer", "cb_lord", "OPINION_OF")
        r = cb.press(conn, "cb_lord", here, cid, kd, None, ["cb_ear"])
        check("a roll above his odds holds", r["outcome"] == "hold" and not cb.cracked(conn, "cb_doer", cid, "whereabouts"))
        check("NO ORACLE: the liar who holds pays the same opinion as the honest soul stung",
              score(conn, "cb_doer", "cb_lord", "OPINION_OF") == od0 + cb.PRESS_COST[0])
        conn.execute("MATCH (k:CaseNode {id: $i}) SET k.board = ''", {"i": cid})
        cb._h01 = lambda k: 0.0          # pinned the other way: he cracks
        r = cb.press(conn, "cb_lord", here, cid, kd, None, ["cb_ear"])
        check("a roll under his odds cracks", r["outcome"] == "crack" and "take it back" in r["line"], str(r))
        fw = rows(conn, "MATCH (d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k RETURN d.facts, d.id", {"k": cid})
        check("false_witness minted with the lord / topic / card facts",
              len(fw) == 1 and "lord" in fw[0][0].split(",") and "topic:whereabouts" in fw[0][0], str(fw))
        vic = rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.victim_id, d.crime_key", {"d": fw[0][1]})[0]
        check("a lie to the LORD: victim = him, not chargeable (no crime key)", vic[0] == "cb_lord" and not vic[1], str(vic))
        check("the lord holds it", bool(rows(conn, "MATCH (c:Character {id: 'cb_lord'})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                                                  "RETURN d.id", {"d": fw[0][1]})))
        check("his next menu on that topic is truth only", ids(ty.menu(conn, "cb_doer", case, "whereabouts")) == ["confess"],
              str(ids(ty.menu(conn, "cb_doer", case, "whereabouts"))))
        check("a repeat after the crack holds, no second deed",
              cb.press(conn, "cb_lord", here, cid, kd, None, [])["outcome"] == "hold"
              and len(rows(conn, "MATCH (d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k RETURN d.id", {"k": cid})) == 1)

        conf = ty.record(conn, "cb_doer", case, "whereabouts", pick(conn, "cb_doer", case, "whereabouts", "confess"),
                         ears={"cb_ear"})
        check("a confession teaches every hearer the deed (firsthand)", conf and bool(rows(
            conn, "MATCH (c:Character {id: 'cb_ear'})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via", {"d": did})))
        check("a cracked soul's testimony block has no tell line",
              "well hidden" not in ty.block(conn, "cb_doer", case, "whereabouts",
                                            ty.menu(conn, "cb_doer", case, "whereabouts"), "cb_lord"))

        print("\nE. confront")
        # a fresh case (the first one's doer is already cracked on whereabouts)
        did2 = deeds.record(conn, "cutpurse", "cb_doer", victim_id="cb_vic", minute=399100,
                            origin="opening", ref_id="cb_cut", deed_id="deed_cb_b", crime_key="cutpurse")
        ct.lay(conn, did2, "cutpurse", place="cb_fort", room="cb_room", minute=399100,
               present=["cb_doer", "cb_wit"], keep=["cb_doer"], witnesses=[("cb_wit", "saw")])
        cid = je.open_inquiry(conn, did2, opened_by="cb_lord", minute=399600)["case_id"]
        case = je.case_of(conn, cid)
        kd = cb.item_key_t(ty.record(conn, "cb_doer", case, "whereabouts",
                                     pick(conn, "cb_doer", case, "whereabouts", "dont_know"), ears={"cb_lord"}))
        kw = cb.item_key_t(ty.record(conn, "cb_wit", case, "what_saw",
                                     pick(conn, "cb_wit", case, "what_saw", "saw"), ears={"cb_lord"}))
        ka2 = cb.item_key_t(ty.record(conn, "cb_away", case, "what_saw",
                                      pick(conn, "cb_away", case, "what_saw", "dont_know"), ears={"cb_lord"}))
        keys = {kd, kw, ka2}
        cb._h01 = lambda k: 0.0
        check("no contradicting link: refused",
              not cb.press(conn, "cb_lord", here, cid, kd, kw, [])["ok"])
        cb.apply_op(conn, cid, {"op": "link", "a": kd, "b": kw, "rel": "s"}, keys, set())
        check("a SUPPORTS link is no confrontation", not cb.press(conn, "cb_lord", here, cid, kd, kw, [])["ok"])
        cb.apply_op(conn, cid, {"op": "link", "a": kd, "b": ka2, "rel": "c"}, keys, set())
        od1 = score(conn, "cb_doer", "cb_lord", "OPINION_OF")
        r = cb.press(conn, "cb_lord", here, cid, kd, ka2, [])
        check("an irrelevant TRUE card (a bystander's dont_know) HOLDS even on a pinned-low roll, at the confront cost",
              r["outcome"] == "hold" and not cb.cracked(conn, "cb_doer", cid, "whereabouts")
              and score(conn, "cb_doer", "cb_lord", "OPINION_OF") == od1 + cb.CONFRONT_COST[0], str(r))
        je.add_findings(conn, cid, [{"k": "suspect", "c": ["cb_doer"], "r": "", "by": "cb_ear", "d": 100},
                                    {"k": "suspect", "c": ["cb_away"], "r": "", "by": "cb_ear2", "d": 101},
                                    {"k": "present", "c": ["cb_doer", "cb_wit"], "r": "", "by": "cb_ear", "d": 102}])
        case = je.case_of(conn, cid)
        fs = case["detail_obj"]["found"]
        f_true = next(f for f in fs if f["c"] == ["cb_doer"])
        f_false = next(f for f in fs if f["c"] == ["cb_away"])
        check("a finding naming a real doer is true, the wrong soul false",
              cb.finding_true(conn, case, f_true) and not cb.finding_true(conn, case, f_false))
        f_pres = next(f for f in fs if f["k"] == "present")
        kt, kf, ks = cb.item_key_f(f_pres), cb.item_key_f(f_false), cb.item_key_f(f_true)
        keys2 = keys | {kt, kf, ks}
        cb.apply_op(conn, cid, {"op": "link", "a": kd, "b": kf, "rel": "c"}, keys2, set())
        check("FALSE evidence cracks nothing even on a pinned-low roll",
              cb.press(conn, "cb_lord", here, cid, kd, kf, [])["outcome"] == "hold"
              and not cb.cracked(conn, "cb_doer", cid, "whereabouts"))
        cb.apply_op(conn, cid, {"op": "link", "a": kd, "b": ks, "rel": "c"}, keys2, set())
        check("a suspect finding (bare opinion, even naming him) never contradicts: holds",
              cb.press(conn, "cb_lord", here, cid, kd, ks, [])["outcome"] == "hold"
              and not cb.cracked(conn, "cb_doer", cid, "whereabouts"))
        cb.apply_op(conn, cid, {"op": "link", "a": kd, "b": kt, "rel": "c"}, keys2, set())
        r = cb.press(conn, "cb_lord", here, cid, kd, kt, ["cb_ear"])
        check("a RELEVANT true finding (present, naming him) cracks him", r["outcome"] == "crack" and cb.cracked(conn, "cb_doer", cid, "whereabouts"), str(r))
        cb._h01 = real_h01
        # an honest soul confronted (evidence true) is stung harder than pressed
        o1 = score(conn, "cb_wit", "cb_lord", "OPINION_OF")
        cb.apply_op(conn, cid, {"op": "link", "a": kw, "b": kt, "rel": "c"}, keys2, set())
        r = cb.press(conn, "cb_lord", here, cid, kw, kt, [])
        import cases_api
        sus = cases_api._suspects(conn, "cb_lord", case, [], deeds.viewer_namer(conn, "cb_lord"), False,
                                  ["cb_doer", "cb_vic", "cb_lord"])
        check("suspects: the doer he heard named is in (with `known`), the victim and the lord never",
              [s["cid"] for s in sus] == ["cb_doer"] and "known" in sus[0], str(sus))
        check("an honest soul confronted: stung, harder",
              r["outcome"] == "stung" and score(conn, "cb_wit", "cb_lord", "OPINION_OF") == o1 + cb.CONFRONT_COST[0]
              and cb.CONFRONT_COST[0] < cb.PRESS_COST[0], str(r))
    finally:
        cb._h01 = real_h01
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
