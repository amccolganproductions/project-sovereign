"""
bulk_reads EQUIVALENCE probe (movement-overhaul W1).

Every bulk helper must answer exactly what the point-read it replaced
answered — proven here per character against the original queries, on a
world copy. Run:
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 bulk_reads_probe.py -World <id>
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import bulk_reads  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def naive_family(viewer, cid):
    for q in (
        "MATCH (a:Character {id: $aid})-[r:MARRIED_TO]-(b:Character {id: $bid}) RETURN r",
        "MATCH (a:Character {id: $aid})-[:IS_CHILD_OF]->(b:Character {id: $bid}) RETURN b",
        "MATCH (a:Character {id: $aid})<-[:IS_CHILD_OF]-(b:Character {id: $bid}) RETURN b",
        "MATCH (a:Character {id: $aid})-[:IS_CHILD_OF]->(p:Character)<-[:IS_CHILD_OF]-(b:Character {id: $bid}) RETURN p",
        "MATCH (a:Character {id: $aid})-[:IS_PARENT_OF]->(c:Character)<-[:IS_PARENT_OF]-(b:Character {id: $bid}) RETURN c",
    ):
        if rows(q, {"aid": viewer, "bid": cid}):
            return True
    return False


def run():
    print(f"world copy: {os.environ['SOVEREIGN_WORLD_DIR']}")
    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]

    # A meaty, biased sample: kin and met souls first (real edges), then a
    # broad slice of the world — 80 ids or so. On an unplayed world most
    # residents are still placeholders, so top up from living characters and
    # seed a handful of met + regard edges so both populated and empty rows are
    # exercised against the point-read oracles.
    sample = [r[0] for r in rows("""
        MATCH (a:Character {id: $v})-[:MARRIED_TO|IS_CHILD_OF|IS_PARENT_OF|HAS_MET]-(b:Character)
        RETURN DISTINCT b.id ORDER BY b.id LIMIT 30""", {"v": pid})]
    sample += [r[0] for r in rows("""
        MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false
          AND coalesce(c.is_dead, false) = false
        RETURN c.id ORDER BY c.id LIMIT 60""")]
    if len(set(sample) - {pid}) < 30:
        sample += [r[0] for r in rows("""
            MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false
            RETURN c.id ORDER BY c.id LIMIT 60""")]
    sample = sorted(set(sample) - {pid})

    existing_met = rows(
        "MATCH (a:Character {id: $v})-[:HAS_MET]-(b:Character) "
        "WHERE b.id IN $ids RETURN DISTINCT b.id ORDER BY b.id",
        {"v": pid, "ids": sample},
    )
    if len(existing_met) < 4 and len(sample) >= 4:
        for idx, cid in enumerate(sample[:4]):
            if not rows(
                "MATCH (a:Character {id: $a})-[r:HAS_MET]-(b:Character {id: $b}) RETURN r",
                {"a": pid, "b": cid},
            ):
                main.conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:HAS_MET]->(b)",
                    {"a": pid, "b": cid},
                )
            for rel_idx, rel in enumerate(("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO")):
                if not rows(
                    f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) RETURN r",
                    {"a": cid, "b": pid},
                ):
                    main.conn.execute(
                        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                        f"CREATE (a)-[:{rel} {{score: $s}}]->(b)",
                        {"a": cid, "b": pid, "s": (idx - 1) * 15 + rel_idx * 5},
                    )

    check("substrate: a real sample", len(sample) >= 20)

    # relations_to == get_relations, id by id
    bulk_rel = bulk_reads.relations_to(main.conn, sample, pid)
    bad = [cid for cid in sample
           if bulk_rel.get(cid) != main.get_relations(main.conn, cid, pid)]
    if bad:
        cid = bad[0]
        print(f"  (first mismatch {cid}: bulk={bulk_rel.get(cid)} "
              f"naive={main.get_relations(main.conn, cid, pid)})")
    check(f"relations_to == get_relations for all {len(sample)} sampled",
          not bad)

    # family_set == the five point checks
    bulk_fam = bulk_reads.family_set(main.conn, pid, sample)
    bad = [cid for cid in sample
           if (cid in bulk_fam) != naive_family(pid, cid)]
    check(f"family_set == five point checks for all {len(sample)} sampled "
          f"({len(bulk_fam)} kin found)", not bad)
    if not bulk_fam:
        # World-dependent: a kinless player still proves emptiness agrees;
        # the kin-rich paths get their coverage from W2's circle probe.
        print("  (note: this world's player has no kin edges — "
              "membership paths exercised as empty)")

    # met_set == the point HAS_MET check
    bulk_met = bulk_reads.met_set(main.conn, pid, sample)
    bad = []
    for cid in sample:
        naive = bool(rows(
            "MATCH (a:Character {id: $aid})-[r:HAS_MET]-(b:Character {id: $bid}) RETURN r",
            {"aid": pid, "bid": cid}))
        if (cid in bulk_met) != naive:
            bad.append(cid)
    check(f"met_set == point HAS_MET for all {len(sample)} sampled "
          f"({len(bulk_met)} met)", not bad)

    # enrichment_maps == the four point queries (nobles bias: title holders)
    nobles = [r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
        "RETURN DISTINCT c.id ORDER BY c.id LIMIT 20")]
    enr_ids = sorted(set(nobles + sample[:20]))
    t_map, h_map, r_map, s_map = bulk_reads.enrichment_maps(main.conn, enr_ids)
    bad = []
    for cid in enr_ids:
        titles = [r[0] for r in rows(
            "MATCH (c:Character {id: $cid})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.name",
            {"cid": cid})]
        heirs = [(r[0], r[1]) for r in rows(
            "MATCH (c:Character {id: $cid})-[r:HEIR_TO]->(t:TitleNode) RETURN t.name, r.line_of_succession",
            {"cid": cid})]
        rel_rows = rows(
            "MATCH (c:Character {id: $cid})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.name",
            {"cid": cid})
        religion = rel_rows[0][0] if rel_rows else None
        # Every spouse, not the first: a lord may have several wives now, so
        # the map is a sorted, id-deduped list (the undirected match hands
        # each pair back twice) and the point query must be built the same way.
        sp_seen = {}
        for s_id, s_name in rows(
                "MATCH (c:Character {id: $cid})-[:MARRIED_TO]-(s:Character) RETURN s.id, s.name",
                {"cid": cid}):
            sp_seen.setdefault(s_id, s_name)
        spouse = sorted(sp_seen.values())
        if (sorted(t_map.get(cid, [])) != sorted(titles)
                or sorted(h_map.get(cid, [])) != sorted(heirs)
                or r_map.get(cid) != religion
                or sorted(s_map.get(cid) or []) != spouse):
            bad.append(cid)
    check(f"enrichment_maps == four point queries for all {len(enr_ids)} "
          f"sampled ({len(nobles)} titled)", not bad)
    check("enrichment sample includes real title holders", len(nobles) >= 1)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print("  FAILED: " + f)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(run())
