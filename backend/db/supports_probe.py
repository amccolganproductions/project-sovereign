"""
supports_probe.py - SUPPORTS (Realm Statecraft 1.8): the glad side of a deed.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe supports_probe

  A. the gift - a gift under 12d records a `gift` deed (no crime) and makes no
     one a supporter; 12d from a skimming steward makes the chamberlain a
     beneficiary of his NEWEST unpunished crime deed (one per gift); a gift to
     the wronged lord, from a clean soul, or after the doom makes none
  B. the knower - stake_of is positive, witness_choice never presses
  C. compurgation - the beneficiary swears for the accused (no roll), leads the
     canvass, adds exactly one oath; an Honest beneficiary refuses; the
     wronged are never asked; a stranger's roll is the old formula
  D. the audit - supporters the auditor owes bend the margin by 6 each (a
     supporter he does not owe changes nothing); an auditor fed by the skim
     finds nothing
  E. the council - a beneficiary councillor votes against dismiss_officer; one
     who holds the lord at 60+ is left to his own vote; other motions untouched
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_audit as fa  # noqa: E402
from db import deeds, supports  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import council_division as cdiv  # noqa: E402
from db import challenge as chx  # noqa: E402
import dialogue_actions as dax  # noqa: E402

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


def char(conn, cid, roles=(), traits=(), stw=10, gold=0):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: $r, "
        "visible_traits: $t, hidden_traits: [], stewardship: $s, "
        "is_noble: false})",
        {"id": cid, "g": gold, "r": list(roles), "t": list(traits), "s": stw})


def edge(conn, a, b, rel, score):
    conn.execute("MATCH (a:Character {id: $a})-[e:" + rel + "]->"
                 "(b:Character {id: $b}) DELETE e", {"a": a, "b": b})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:" + rel + " {score: $s}]->(b)",
                 {"a": a, "b": b, "s": score})


def where(conn, nid, cids):
    conn.execute("MATCH (n:LocationNode {id: $id}) DETACH DELETE n", {"id": nid})
    conn.execute("CREATE (n:LocationNode {id: $id, name: $id, type: 'Room', "
                 "blob: '{}', polygon: '', footprint: '', visual_buildings: '', "
                 "visual_roads: ''})", {"id": nid})
    for c in cids:
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": c, "n": nid})


def title(conn, tid, lord):
    conn.execute("MATCH (t:TitleNode {id: $id}) DETACH DELETE t", {"id": tid})
    conn.execute("CREATE (t:TitleNode {id: $id, name: $id, tier: 'Count', "
                 "gold: 10000, military_strength: 0, succession_law: '', "
                 "polygon: ''})", {"id": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lord, "t": tid})


def gold_of(conn, cid):
    return int(deeds._one(conn, "MATCH (c:Character {id: $c}) RETURN "
                                "coalesce(c.gold, 0)", {"c": cid})[0])


def skim(conn, steward, lord, tid, key, minute):
    return deeds.record(
        conn, "embezzlement", steward, victim_id=lord, ref_id=f"treasury_{tid}",
        facts=["pence:300"], origin="overnight", minute=minute,
        deed_id=f"deed_embezzlement_{steward}_{tid}_{key}")


def section_a(conn):
    print("\nA. the gift")
    for c, g in (("sp_S", 5000), ("sp_C", 0), ("sp_P", 0), ("sp_L", 0),
                 ("sp_clean", 500)):
        char(conn, c, gold=g)
    d1 = skim(conn, "sp_S", "sp_L", "sp_t", "1066-06", 1000 * 1440)
    d2 = skim(conn, "sp_S", "sp_L", "sp_t", "1066-07", 1030 * 1440)
    check("fixture: two skim deeds are crimes", bool(d1 and d2)
          and deeds.get(conn, d1)["crime_key"] == "embezzlement")
    check("a gift deed is no crime and not shameful",
          deeds.KINDS["gift"] == ("favour", "")
          and not deeds.is_shameful({"kind": "gift", "crime_key": ""}))
    moved = dax._give_gold(conn, "sp_S", "sp_C", 11)
    check("11d moved (the coin lane is unchanged)",
          moved == 11 and gold_of(conn, "sp_C") == 11)
    check("11d is under the threshold: no supporter",
          deeds.beneficiaries(conn, d2) == [])
    gifts = deeds._rows(conn, "MATCH (d:Deed {kind: 'gift'}) RETURN d.id, "
                              "d.crime_key")
    check("an 11d coin is change, not a favour: no gift deed", len(gifts) == 0,
          str(gifts))
    dax._give_gold(conn, "sp_S", "sp_C", 12)
    gifts = deeds._rows(conn, "MATCH (d:Deed {kind: 'gift'}) RETURN d.id, "
                              "d.crime_key")
    check("the 12d gift is a deed, with no crime", len(gifts) == 1
          and all(not g[1] for g in gifts), str(gifts))
    check("12d makes the chamberlain a beneficiary of the NEWEST skim only",
          deeds.beneficiaries(conn, d2) == ["sp_C"]
          and deeds.beneficiaries(conn, d1) == [], str(
              (deeds.beneficiaries(conn, d1), deeds.beneficiaries(conn, d2))))
    dax._give_gold(conn, "sp_S", "sp_C", 40)
    check("a second gift adds no second role (keyed, bounded)",
          deeds.beneficiaries(conn, d2) == ["sp_C"]
          and sum(1 for c, r in deeds.involved(conn, d2)
                  if c == "sp_C") == 1)
    dax._give_gold(conn, "sp_S", "sp_P", 20)
    check("the chaplain follows", deeds.beneficiaries(conn, d2)
          == ["sp_C", "sp_P"], str(deeds.beneficiaries(conn, d2)))
    dax._give_gold(conn, "sp_S", "sp_L", 50)
    check("a gift to the wronged makes him no supporter",
          "sp_L" not in deeds.beneficiaries(conn, d2))
    dax._give_gold(conn, "sp_clean", "sp_C", 100)
    check("a gift from a soul with no crime makes no supporter anywhere",
          supports.live_crime_deed(conn, "sp_clean") is None)
    deeds.set_outcome(conn, d2, "fined 5s", absolved=False)
    dax._give_gold(conn, "sp_S", "sp_C", 30)
    check("a punished deed takes no new supporter: the gift falls to the "
          "older unpunished skim",
          "sp_C" in deeds.beneficiaries(conn, d1)
          and deeds.beneficiaries(conn, d2) == ["sp_C", "sp_P"])
    deeds.set_outcome(conn, d2, "", absolved=False)


def section_b(conn):
    print("\nB. the knower")
    d = deeds.get(conn, "deed_embezzlement_sp_S_sp_t_1066-07")
    kind, w = deeds.stake_of(conn, "sp_C", d)
    check("stake_of is positive (glad)", kind == "beneficiary" and w > 0,
          str((kind, w)))
    ch = {deeds.witness_choice(conn, "sp_C", d),
          deeds.witness_choice(conn, "sp_P", d)}
    check("witness_choice never presses, tells or confronts for a supporter",
          ch <= {"silent", "leverage"}, str(ch))


def section_c(conn):
    print("\nC. compurgation")
    did = "deed_embezzlement_sp_S_sp_t_1066-07"
    for c, tr in (("sp_H", ("Honest",)), ("sp_stranger", ())):
        char(conn, c, traits=tr)
    where(conn, "sp_room", ["sp_S", "sp_C", "sp_P", "sp_H", "sp_stranger",
                            "sp_L"])
    deeds.add_beneficiary(conn, did, "sp_H")
    conn.execute("MATCH (k:CaseNode {id: 'case_sp_trial'}) DELETE k")
    cid = je.mint_case(conn, "sp_trial", "embezzlement", accused_id="sp_S",
                       victim_id="sp_L", county_id="", court="shire",
                       minted_minute=1440 * 1040, state="grievance",
                       deed_id=did)
    je._set_case(conn, cid, state="bound_over")
    case = je.case_of(conn, cid)
    cands = je.oath_candidates(conn, case)
    check("the supporters lead the canvass; the wronged are not in it",
          cands[:3] == ["sp_C", "sp_H", "sp_P"] and "sp_L" not in cands,
          str(cands[:5]))
    sw, p = je.oath_answer(conn, case, "sp_C")
    check("the beneficiary swears for the accused", sw is True and p == 1.0)
    swh, ph = je.oath_answer(conn, case, "sp_H")
    check("an Honest beneficiary refuses to perjure", swh is False and ph == 0.0)
    r = je.canvass_oath(conn, case, "sp_C")
    check("canvass_oath: the oath count rises by exactly one",
          r.get("ok") and r["swears"] and r["sworn"] == 1, str(r))
    r2 = je.canvass_oath(conn, case, "sp_H")
    check("canvass_oath: the honest one is on record as refusing",
          r2.get("ok") and not r2["swears"] and r2["sworn"] == 1, str(r2))
    check("the wronged are never asked to swear",
          je.canvass_oath(conn, case, "sp_L").get("ok") is False)
    sworn, _w, _s = je.proof_of(conn, je.case_of(conn, cid))
    check("the court's own count carries the supporters (C and P, not H)",
          "sp_C" in sworn and "sp_P" in sworn and "sp_H" not in sworn,
          str(sworn))
    rel = chx._rel(conn, "sp_stranger", "sp_S")
    p_old = jm.oath_swear_p(rel["opinion"], rel["trust"], 0, False,
                            is_household=False)
    _sw, p_s = je.oath_answer(conn, case, "sp_stranger")
    check("a non-supporter's roll is the old formula, untouched",
          abs(p_s - p_old) < 1e-9, f"{p_s} vs {p_old}")


BASE = 400000


def _state_with(conn, tid, steward):
    st = fe._load_state(conn)
    st.setdefault("steward", {})[tid] = {"cid": steward, "stw": 10,
                                         "honest": False,
                                         "honest_cid": steward}
    st.pop("audit", None)
    fe._save_state(conn, st)


def section_d(conn):
    print("\nD. the audit")
    for c, s in (("sa_lord", 10), ("sa_S", 10), ("sa_A", 12), ("sa_x", 10),
                 ("sa_y", 10), ("sa_z", 10)):
        char(conn, c, stw=s)
    title(conn, "sa_t", "sa_lord")
    ids = []
    for key, back in (("1066-07", 100), ("1066-08", 70)):
        ids.append(skim(conn, "sa_S", "sa_lord", "sa_t", key,
                        (BASE - back) * 1440 + 600))
    for c in ("sa_x", "sa_y", "sa_z"):
        edge(conn, "sa_A", c, "OPINION_OF", 0)

    def run(die=0.0, by="sa_A"):
        _state_with(conn, "sa_t", "sa_S")
        ok = fa.start_audit(conn, "sa_lord", "sa_t", by, day_ord=BASE)
        s = fe._load_state(conn)
        res = fa.resolve_audits(conn, s, ok["due_day"], lambda k: die)[0]
        fe._save_state(conn, s)
        return res

    def forget():
        conn.execute("MATCH (c:Character {id: 'sa_lord'})-[k:KNOWS_DEED]->"
                     "(d:Deed) DELETE k")

    base = run()
    check("no supporters: support_mod 0, margin 0, even odds",
          base["support_mod"] == 0 and base["margin"] == 0
          and abs(base["p"] - 0.5) < 1e-9 and base["success"], str(base))
    forget()
    deeds.add_beneficiary(conn, ids[1], "sa_x")
    r = run()
    check("a supporter the auditor does NOT owe changes nothing",
          r["support_mod"] == 0 and abs(r["p"] - 0.5) < 1e-9, str(r))
    forget()
    edge(conn, "sa_A", "sa_x", "OPINION_OF", 40)
    one = run(die=0.4)
    check("one supporter he owes: 6 points, p 0.50 -> 0.26",
          one["support_mod"] == 6 and abs(one["p"] - 0.26) < 1e-9
          and not one["success"], str(one))
    forget()
    deeds.add_beneficiary(conn, ids[0], "sa_y")      # on the OLDER skim
    conn.execute("MATCH (a:Character {id: 'sa_A'}), (b:Character {id: 'sa_y'}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)")
    two = run(die=0.1)
    check("two supporters (one owed by opinion, one by kin): 12 points, "
          "the 5% floor", two["support_mod"] == 12
          and abs(two["p"] - 0.05) < 1e-9 and not two["success"]
          and two["clean"], str(two))
    forget()
    low = run(die=0.01)
    check("...but not impossible: a die under the floor still finds it",
          low["success"] and not low["clean"], str(low))
    forget()
    deeds.add_beneficiary(conn, ids[1], "sa_A")
    bad = run(die=0.0)
    check("an auditor who is himself a beneficiary finds nothing, even on a "
          "die of 0.0", bad["crooked"] and not bad["success"] and bad["clean"]
          and bad["found"] == [], str(bad))


def section_e(conn):
    print("\nE. the council")
    for c in ("se_lord", "se_S", "se_fed", "se_fed_loyal", "se_other"):
        char(conn, c)
    title(conn, "se_t", "se_lord")
    _state_with(conn, "se_t", "se_S")
    day = fa._today_ord(conn)
    d = skim(conn, "se_S", "se_lord", "se_t", "1066-09",
             (day - 5) * 1440 + 600)
    deeds.add_beneficiary(conn, d, "se_fed")
    deeds.add_beneficiary(conn, d, "se_fed_loyal")
    edge(conn, "se_fed_loyal", "se_lord", "OPINION_OF", 60)
    edge(conn, "se_fed", "se_lord", "OPINION_OF", 59)
    spec = {"kind": "dismiss_officer", "args": {"office": "steward"}}
    seated = ["se_S", "se_fed", "se_fed_loyal", "se_other"]

    def f(v, sp=spec):
        return cdiv.supporter_cast(conn, "se_lord", "se_t", sp, v, seated)

    check("a beneficiary councillor votes against dismissal",
          f("se_fed") == "against")
    check("opinion of the lord 60+: his own vote stands (59 still against)",
          f("se_fed_loyal") is None and f("se_fed") == "against")
    check("a councillor fed by nothing is left alone", f("se_other") is None)
    check("the officer himself is left to his own vote", f("se_S") is None)
    check("another motion is untouched",
          f("se_fed", {"kind": "build_walls", "args": {}}) is None)
    # Bug 222804: the officer SITS OUT his own dismissal, on an ad-hoc sitting too
    # (empty ev_id), and on no other motion.
    down = cdiv.note_hands_down(conn, "", spec, seated, "se_t", "se_lord")
    check("the officer himself is hands-down on his own dismissal", down == {"se_S"}, str(down))
    other = cdiv.note_hands_down(conn, "", {"kind": "build_walls", "args": {}},
                                 seated, "se_t", "se_lord")
    check("...and on no other motion", other == set(), str(other))
    cdiv.note_hands_down(conn, "", None)


def section_f(conn):
    print("\nF. a coin and a thing in one minute (review 2026-11-12)")
    for c, g in (("sp_G", 5000), ("sp_R", 0)):
        char(conn, c, gold=g)
    m = 1100 * 1440
    o_coin = supports.note_gift(conn, "sp_G", "sp_R", 30, minute=m)
    o_ring = supports.note_gift(conn, "sp_G", "sp_R", 0, minute=m, item_name="a gold ring",
                                extra_facts=["engraved_cid:sp_R"])
    o_two = supports.note_gift(conn, "sp_G", "sp_R", 0, minute=m, item_name="a silver cup")
    ids = [o_coin["gift"], o_ring["gift"], o_two["gift"]]
    check("a coin, an engraved ring and a cup handed over in ONE minute are three deeds",
          all(ids) and len(set(ids)) == 3, str(ids))
    ring = deeds.get(conn, o_ring["gift"]) or {}
    check("...and the ring's deed kept its engraved_cid fact (the doubled weight is not lost)",
          "engraved_cid:sp_R" in str(ring.get("facts")), str(ring.get("facts")))
    # FX4 B10: two things of ONE display name, two ids, one minute: two deeds, the engraved one's fact kept
    t1 = supports.note_gift(conn, "sp_G", "sp_R", 0, minute=m + 1, item_name="a silver ring", item_id="it_a")
    t2 = supports.note_gift(conn, "sp_G", "sp_R", 0, minute=m + 1, item_name="a silver ring", item_id="it_b",
                            extra_facts=["engraved_cid:sp_R"])
    check("two silver rings of one name (plain, engraved) given in one minute are two deeds",
          t1["gift"] and t2["gift"] and t1["gift"] != t2["gift"], f"{t1['gift']} {t2['gift']}")
    check("...and the engraved one kept its engraved_cid fact",
          "engraved_cid:sp_R" in str((deeds.get(conn, t2["gift"]) or {}).get("facts")))
    again = supports.note_gift(conn, "sp_G", "sp_R", 0, minute=m, item_name="a gold ring",
                               extra_facts=["engraved_cid:sp_R"])
    check("...while the same thing noted twice is still one deed (check-before-create)",
          again["gift"] == o_ring["gift"], str(again["gift"]))


def main():
    print("=== supports probe (the glad side of a deed) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        je.configure(conn)
        section_a(conn)
        section_b(conn)
        section_c(conn)
        section_d(conn)
        section_e(conn)
        section_f(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
