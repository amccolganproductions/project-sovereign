"""
governor_probe.py - military options: db/titles.py (the one door for a title
changing hands, governors, de jure claims, the Empire, independence).

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe governor_probe

  A  transfer moves HOLDS_TITLE inside an explicit transaction and returns a deed
  B  appoint_governor gates (not held, primary seat, child, claimant non-kin,
     already governing) + a good appoint writes GOVERNS and moves the residence;
     a kin claimant is allowed; recall restores
  C  governor_mult bands
  D  a de jure claim is minted at half held, and not twice
  E  proclaim_empire mints a title with every string column non-null, re-points
     the kingdoms' edges, is refused below two kingdoms
  F  set_independent deletes the edge and stamps; generate_rulers._mirror_vassalage
     does not recreate it; tolls.title_chain stops there; clear_independent
Fixtures are prefixed probe_ and removed at the start and the end.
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
from db import finance_engine as fe  # noqa: E402
from db import titles  # noqa: E402
from db import tolls  # noqa: E402
from db import generate_rulers as gr  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASS = 0
FAIL = 0
DAY = datetime.date(1066, 1, 1).toordinal()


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


def holder(conn, tid):
    r = one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                  "RETURN c.id ORDER BY c.id", {"t": tid})
    return r[0] if r else None


def loc_of(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN l.id ORDER BY l.id", {"c": cid})
    return r[0] if r else None


def mk_title(conn, tid, name, tier, law="primogeniture"):
    conn.execute("CREATE (t:TitleNode {id: $id, name: $n, tier: $tier, gold: 0, "
                 "military_strength: 0, succession_law: $law, polygon: ''})",
                 {"id": tid, "n": name, "tier": tier, "law": law})


def edge(conn, rel, a, b):
    conn.execute(f"MATCH (a:TitleNode {{id: $a}}), (b:TitleNode {{id: $b}}) "
                 f"CREATE (a)-[:{rel}]->(b)", {"a": a, "b": b})


def hold(conn, cid, tid):
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": tid})


def cap(conn, tid, loc):
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                 "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": tid, "l": loc})


def mk_char(conn, cid, born_year):
    insert_placeholder_char(conn, cid, cid, datetime.date(born_year, 3, 3), "Male",
                            is_noble=True, roles=[])


def set_opinion(conn, a, b, score):
    if one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                 "RETURN r.score", {"a": a, "b": b}):
        conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                     "SET r.score = $s", {"a": a, "b": b, "s": score})
    else:
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": score})


def cleanup(conn):
    conn.execute("MATCH (t:TitleNode) WHERE t.id STARTS WITH 'probe_' "
                 "OR t.id STARTS WITH 'title_empire_' DETACH DELETE t")
    conn.execute("MATCH (c:Character) WHERE c.id STARTS WITH 'probe_' DETACH DELETE c")


def main():
    print("=== governor probe (military options: titles.py) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        try:
            cleanup(conn)
        except Exception as exc:
            print(f"cleanup failed: {exc}")
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    fe.ensure_schema(conn)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date(1066, 1, 1)})
    cleanup(conn)

    counties = rows(conn,
                    "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                    "WHERE c.type = 'County' AND f.type = 'Fortification' "
                    "RETURN DISTINCT c.id ORDER BY c.id")
    check("setup: the world has counties with forts", len(counties) >= 3, str(len(counties)))
    cA, cB, cC = counties[0][0], counties[1][0], counties[2][0]
    fortA = titles._fort_of_county(conn, cA)
    fortB = titles._fort_of_county(conn, cB)
    check("setup: two different seat forts", fortA and fortB and fortA != fortB)

    # fixtures: a lord, a governor, a child, a non-kin claimant, a kinsman, a rival holder
    for cid, yr in (("probe_lord", 1030), ("probe_gov", 1035), ("probe_kid", 1056),
                    ("probe_claimant", 1032), ("probe_kin", 1040), ("probe_other", 1031),
                    ("probe_liege", 1020)):
        mk_char(conn, cid, yr)
    conn.execute("MATCH (a:Character {id: 'probe_lord'}), (b:Character {id: 'probe_kin'}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)")
    for cid in ("probe_gov", "probe_claimant", "probe_kin"):
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": cC})

    mk_title(conn, "probe_k_old", "Old Realm", "King")
    mk_title(conn, "probe_k1", "Kingdom One", "King", law="gavelkind")
    mk_title(conn, "probe_k2", "Kingdom Two", "King")
    mk_title(conn, "probe_duke", "Duchy Probe", "Duke")
    for t, n in (("probe_t1", "Alder"), ("probe_t2", "Birch"), ("probe_t3", "Cedar")):
        mk_title(conn, t, n, "Count")
        edge(conn, "DE_JURE_VASSAL_OF", t, "probe_duke")
        edge(conn, "DE_FACTO_VASSAL_OF", t, "probe_duke")
    cap(conn, "probe_t1", cA)
    cap(conn, "probe_t2", cB)
    cap(conn, "probe_t3", cC)
    for k in ("probe_k1", "probe_k2"):
        edge(conn, "DE_JURE_VASSAL_OF", k, "probe_k_old")
        edge(conn, "DE_FACTO_VASSAL_OF", k, "probe_k_old")
    edge(conn, "DE_JURE_VASSAL_OF", "probe_duke", "probe_k1")
    edge(conn, "DE_FACTO_VASSAL_OF", "probe_duke", "probe_k1")
    hold(conn, "probe_lord", "probe_t1")
    hold(conn, "probe_lord", "probe_t2")
    hold(conn, "probe_other", "probe_t3")
    hold(conn, "probe_liege", "probe_k_old")
    hold(conn, "probe_liege", "probe_duke")

    check("primary_seat: lowest tier, ORDER BY id -> probe_t1 and its county",
          titles.primary_seat(conn, "probe_lord") == ("probe_t1", cA),
          str(titles.primary_seat(conn, "probe_lord")))

    # ------------------------------------------------------------- A
    print("\nA. transfer")
    conn.execute("BEGIN TRANSACTION")
    deed = titles.transfer(conn, "probe_t3", "probe_lord", "probe", DAY)
    conn.execute("COMMIT")
    check("HOLDS_TITLE moved to the new holder", holder(conn, "probe_t3") == "probe_lord")
    check("and nobody else holds it",
          len(rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: 'probe_t3'}) "
                         "RETURN c.id")) == 1)
    check("a deed dict comes back",
          deed == {"kind": "title_transfer", "tid": "probe_t3", "from_cid": "probe_other",
                   "to_cid": "probe_lord", "cause": "probe", "day_ord": DAY}, str(deed))
    # return it for the later sections: the lord now holds three counties of the duchy
    conn.execute("MATCH (c:Character {id: 'probe_lord'})-[r:HOLDS_TITLE]->(t:TitleNode {id: 'probe_t3'}) DELETE r")
    hold(conn, "probe_other", "probe_t3")

    # ------------------------------------------------------------- B
    print("\nB. appoint / recall")
    ap = titles.appoint_governor
    r = ap(conn, "probe_other", "probe_t2", "probe_gov", DAY)
    check("refused: the county is not his", not r["ok"] and r["reason"] == "not_held", str(r))
    r = ap(conn, "probe_lord", "probe_t1", "probe_gov", DAY)
    check("refused: the primary seat", not r["ok"] and r["reason"] == "primary_seat", str(r))
    r = ap(conn, "probe_lord", "probe_t2", "probe_kid", DAY)
    check("refused: a child", not r["ok"] and r["reason"] == "not_adult", str(r))
    conn.execute("MATCH (c:Character {id: 'probe_claimant'}), (t:TitleNode {id: 'probe_t2'}) "
                 "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, expires_day: $e}]->(t)",
                 {"d": DAY, "e": DAY + 3650})
    r = ap(conn, "probe_lord", "probe_t2", "probe_claimant", DAY)
    check("refused: a non-kin claimant", not r["ok"] and r["reason"] == "claimant", str(r))
    r = ap(conn, "probe_lord", "probe_t2", "probe_liege", DAY)
    check("refused: one who holds a title", not r["ok"] and r["reason"] == "holds_title", str(r))

    r = ap(conn, "probe_lord", "probe_t2", "probe_gov", DAY, commit_safe=True)
    check("a good appointment", r["ok"], str(r))
    check("GOVERNS edge written",
          bool(one(conn, "MATCH (c:Character {id: 'probe_gov'})-[g:GOVERNS]->"
                         "(t:TitleNode {id: 'probe_t2'}) WHERE g.since_day = $d RETURN g",
                   {"d": DAY})))
    check("governor_of / governed_by agree",
          titles.governor_of(conn, "probe_t2") == "probe_gov"
          and titles.governed_by(conn, "probe_gov") == "probe_t2")
    check("the residence moved to the county's seat fort",
          loc_of(conn, "probe_gov") == fortB, f"{loc_of(conn, 'probe_gov')} vs {fortB}")
    r = ap(conn, "probe_lord", "probe_t2", "probe_gov", DAY)
    check("refused: already governing", not r["ok"] and r["reason"] == "already_governing", str(r))
    # a kin claimant is allowed
    conn.execute("MATCH (c:Character {id: 'probe_kin'}), (t:TitleNode {id: 'probe_t3'}) "
                 "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, expires_day: $e}]->(t)",
                 {"d": DAY, "e": DAY + 3650})
    hold(conn, "probe_lord", "probe_t3")
    conn.execute("MATCH (c:Character {id: 'probe_other'})-[r:HOLDS_TITLE]->(t:TitleNode {id: 'probe_t3'}) DELETE r")
    r = ap(conn, "probe_lord", "probe_t3", "probe_kin", DAY)
    check("allowed: a kinsman with a claim", r["ok"], str(r))
    conn.execute("MATCH (c:Character {id: 'probe_kin'})-[g:GOVERNS]->(t:TitleNode {id: 'probe_t3'}) DELETE g")

    # ------------------------------------------------------------- C
    print("\nC. governor_mult / garrison")
    gm = titles.governor_mult
    check("primary seat 1.0", gm(conn, "probe_lord", "probe_t1") == 1.0)
    set_opinion(conn, "probe_gov", "probe_lord", 0)
    check("governed, opinion 0 -> 0.8", abs(gm(conn, "probe_lord", "probe_t2") - 0.8) < 1e-9)
    set_opinion(conn, "probe_gov", "probe_lord", 100)
    check("opinion 100 clamps to 1.0", gm(conn, "probe_lord", "probe_t2") == 1.0)
    set_opinion(conn, "probe_gov", "probe_lord", -100)
    check("opinion -100 clamps to 0.6", gm(conn, "probe_lord", "probe_t2") == 0.6)
    check("a second county with no governor -> 0.7", gm(conn, "probe_lord", "probe_t3") == 0.7)
    conn.execute("MATCH (c:Character {id: 'probe_gov'}) SET c.martial = 12")
    check("garrison add = martial/40", abs(titles.governor_garrison_add(conn, "probe_t2") - 0.3) < 1e-9)
    conn.execute("MATCH (c:Character {id: 'probe_gov'}) SET c.martial = -1")
    check("unset martial adds 0", titles.governor_garrison_add(conn, "probe_t2") == 0)
    check("no governor adds 0", titles.governor_garrison_add(conn, "probe_t3") == 0)
    rec = titles.recall_governor(conn, "probe_lord", "probe_t2")
    check("recall deletes the edge", rec["ok"] and titles.governor_of(conn, "probe_t2") is None, str(rec))
    check("and brings him back to the lord's primary seat fort",
          loc_of(conn, "probe_gov") == fortA, f"{loc_of(conn, 'probe_gov')} vs {fortA}")

    # ------------------------------------------------------------- D
    print("\nD. de jure claims")
    hold(conn, "probe_lord", "probe_t3") if holder(conn, "probe_t3") != "probe_lord" else None
    conn.execute("MATCH (c:Character {id: 'probe_lord'})-[r:HOLDS_TITLE]->(t:TitleNode {id: 'probe_t3'}) DELETE r")
    hold(conn, "probe_other", "probe_t3")
    check("progress: 2 of 3 counties", titles.de_jure_progress(conn, "probe_lord", "probe_duke") == (2, 3))
    tid1 = titles.check_de_jure_claims(conn, "probe_lord", DAY)
    claims = rows(conn, "MATCH (c:Character {id: 'probe_lord'})-[cl:CLAIM_ON]->(t:TitleNode {id: 'probe_duke'}) "
                        "WHERE cl.kind = 'de_jure' RETURN cl.since_day, cl.expires_day")
    check("a claim is minted with the war_engine shape and a tiding",
          len(claims) == 1 and claims[0][0] == DAY and claims[0][1] == DAY + 3650 and len(tid1) == 1,
          f"{claims} {tid1}")
    tid2 = titles.check_de_jure_claims(conn, "probe_lord", DAY + 30)
    n = one(conn, "MATCH (c:Character {id: 'probe_lord'})-[cl:CLAIM_ON]->(t:TitleNode {id: 'probe_duke'}) "
                  "WHERE cl.kind = 'de_jure' RETURN count(cl)")[0]
    check("not minted twice", n == 1 and not tid2, f"{n} {tid2}")

    # ------------------------------------------------------------- E
    print("\nE. proclaim_empire")
    hold(conn, "probe_lord", "probe_k1")
    r = titles.proclaim_empire(conn, "probe_lord", DAY)
    check("refused below two kingdoms", not r["ok"] and r["reason"] == "need_two_kingdoms", str(r))
    hold(conn, "probe_lord", "probe_k2")
    r = titles.proclaim_empire(conn, "probe_lord", DAY)
    check("proclaimed", r["ok"] and r["deed"] and r["title_id"].startswith("title_empire_"), str(r))
    eid = r["title_id"]
    cols = one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.id, t.name, t.tier, t.gold, "
                     "t.military_strength, t.succession_law, t.polygon", {"t": eid})
    check("every column is non-null", cols is not None and all(c is not None for c in cols), str(cols))
    check("tier Emperor, name from the seat county, law = first kingdom's",
          cols[2] == "Emperor" and cols[1].startswith("the Empire of ") and cols[5] == "gavelkind"
          and cols[6] == "", str(cols))
    check("held by the lord", holder(conn, eid) == "probe_lord")
    check("kingdoms re-pointed (de jure and de facto) off the old realm and onto the empire",
          all(one(conn, f"MATCH (k:TitleNode {{id: $k}})-[:{rel}]->(x:TitleNode) RETURN x.id ORDER BY x.id",
                  {"k": k}) == [eid]
              for k in ("probe_k1", "probe_k2") for rel in ("DE_JURE_VASSAL_OF", "DE_FACTO_VASSAL_OF"))
          and not rows(conn, "MATCH (k:TitleNode)-[:DE_JURE_VASSAL_OF]->(x:TitleNode {id: 'probe_k_old'}) RETURN k.id"))
    check("capital is the primary seat county",
          one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN l.id",
              {"t": eid})[0] == cA)
    r2 = titles.proclaim_empire(conn, "probe_lord", DAY)
    check("a second proclamation is refused", not r2["ok"], str(r2))

    # ------------------------------------------------------------- F
    print("\nF. independence")
    check("not independent at first", not titles.is_independent(conn, "probe_t3"))
    titles.set_independent(conn, "probe_t3", DAY)
    check("the DE_FACTO edge is gone",
          not rows(conn, "MATCH (t:TitleNode {id: 'probe_t3'})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id"))
    check("DE_JURE stays",
          bool(rows(conn, "MATCH (t:TitleNode {id: 'probe_t3'})-[:DE_JURE_VASSAL_OF]->(l:TitleNode) RETURN l.id")))
    check("stamped", titles.is_independent(conn, "probe_t3")
          and one(conn, "MATCH (t:TitleNode {id: 'probe_t3'}) RETURN t.independent_since")[0] == DAY)
    gr._mirror_vassalage(conn)
    check("a reboot's _mirror_vassalage does NOT recreate it",
          not rows(conn, "MATCH (t:TitleNode {id: 'probe_t3'})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id"))
    check("title_chain stops at it", tolls.title_chain(conn, cC)[:1] == ["probe_t3"]
          and len(tolls.title_chain(conn, cC)) == 1, str(tolls.title_chain(conn, cC)))
    titles.clear_independent(conn, "probe_t3")
    check("cleared", not titles.is_independent(conn, "probe_t3"))
    gr._mirror_vassalage(conn)
    check("and the mirror may now re-create the liege edge",
          bool(rows(conn, "MATCH (t:TitleNode {id: 'probe_t3'})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id")))
    check("title_chain climbs again", len(tolls.title_chain(conn, cC)) > 1, str(tolls.title_chain(conn, cC)))


if __name__ == "__main__":
    main()
