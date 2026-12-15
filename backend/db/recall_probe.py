"""
recall_probe.py - Past as Deeds D1-memory: the ONE recall ranker and the
columns/hygiene around it.

Pins:
  A. PURE   - db/recall.py: a 10-year-old importance-7 memory outranks a
              3-day-old importance-2 one; core (8+) never fades and lands in
              core; edge_history is in no lane; a memory about a present
              person lands in `relevant`; caps hold; age_factor is monotone.
  B. DB     - a MemoryNode written by memory_gen.write_moment carries
              deed_id = '' (not NULL) and takes a deed_id when given one;
              daily_prune keeps the importance-8 row, the edge_history row and
              a sharp old memory, and drops dull recent ones.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe recall_probe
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
from db import recall  # noqa: E402
from db import memory_gen  # noqa: E402
from db import memory_hygiene as mh  # noqa: E402
from db import schema  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


TODAY = datetime.date(1076, 6, 1)


def rec(i, imp, days, res=0, about=(), mtype="long_term"):
    return {"id": i, "importance": imp, "resonance": res,
            "date": TODAY - datetime.timedelta(days=days),
            "about": set(about), "memory_type": mtype}


def section_pure():
    old7 = rec("old7", 7, 3650)
    new2 = rec("new2", 2, 3)
    check("a 10-year-old importance-7 outranks a 3-day-old importance-2",
          recall.record_score(old7, TODAY) > recall.record_score(new2, TODAY),
          f"{recall.record_score(old7, TODAY)} vs {recall.record_score(new2, TODAY)}")
    check("age_factor is 1 at day 0 and falls monotonically",
          recall.age_factor(0) == 1.0
          and recall.age_factor(1) > recall.age_factor(30)
          > recall.age_factor(3650) > 0.1)
    check("core memories never fade (score identical at any age)",
          recall.score(8, 0) == recall.score(8, 20000)
          and recall.score(8, 5000) > recall.score(7, 0, 10))
    check("is_core at 8, not at 7", recall.is_core(8) and not recall.is_core(7))
    recs = [rec("c_old", 9, 5000), rec("c_new", 8, 2), rec("c_oldish", 8, 400),
            rec("e", 9, 1, mtype="edge_history"),
            rec("p", 3, 40, about={"bob"}), rec("far", 6, 10),
            rec("far2", 2, 1)]
    core, relevant, rest = recall.rank(recs, TODAY, core_cap=3, rest_cap=5,
                                       present_ids={"bob"})
    ids = lambda L: [r["id"] for r in L]
    check("importance-9 ten-year-old and the 8s land in core, 9 first",
          ids(core) == ["c_old", "c_new", "c_oldish"], str(ids(core)))
    check("edge_history appears in no lane",
          not any("e" in ids(L) for L in (core, relevant, rest)))
    check("a memory about a present person lands in relevant",
          ids(relevant) == ["p"], str(ids(relevant)))
    check("the rest is ranked by score (importance 6 beats fresh 2)",
          ids(rest) == ["far", "far2"], str(ids(rest)))
    core2, _r, rest2 = recall.rank(recs, TODAY, core_cap=1, rest_cap=1)
    check("caps hold", len(core2) == 1 and len(rest2) == 1)
    check("rank takes a custom key",
          ids(recall.rank([rec("a", 3, 1), rec("b", 4, 1)], TODAY, core_cap=0,
                          rest_cap=2, key=lambda r: -r["importance"])[2])
          == ["a", "b"])


def pick_npc(conn):
    r = rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                   "RETURN c.id ORDER BY c.id LIMIT 1")
    return r[0][0] if r else None


def mk(conn, cid, mid, imp, res, date, mtype="long_term"):
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: 'x', "
        "memory_type: $mt, current_date: $d, current_time: 600, "
        "importance: $imp, emotional_resonance: $res, moments: '', "
        "deed_id: ''})",
        {"id": mid, "mt": mtype, "d": date, "imp": imp, "res": res})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})


def section_db(conn):
    schema.ensure_migrations(conn)
    cid = pick_npc(conn)
    check("an NPC to write memories for", bool(cid))
    if not cid:
        return
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": TODAY})
    mid = memory_gen.write_moment(conn, cid, "A moment of the probe.", 6,
                                  (TODAY.toordinal()) * 1440 + 600)
    check("write_moment returned an id", bool(mid))
    r = rows(conn, "MATCH (m:MemoryNode {id: $i}) RETURN m.deed_id",
             {"i": mid})
    check("write_moment's deed_id is '' not NULL",
          bool(r) and r[0][0] == "", str(r))
    mid2 = memory_gen.write_moment(conn, cid, "A moment of a deed.", 6,
                                   (TODAY.toordinal()) * 1440 + 601,
                                   deed_id="deed_probe_1")
    r = rows(conn, "MATCH (m:MemoryNode {id: $i}) RETURN m.deed_id",
             {"i": mid2})
    check("write_moment stores a given deed_id",
          bool(r) and r[0][0] == "deed_probe_1", str(r))
    check("edge_history is hygiene-protected",
          "edge_history" in mh.PROTECTED_TYPES)

    mk(conn, cid, "rp_core", 8, 8, datetime.date(1070, 1, 5))
    mk(conn, cid, "rp_edge", 2, 2, datetime.date(1070, 1, 6), "edge_history")
    mk(conn, cid, "rp_sharp", 7, 7, datetime.date(1066, 1, 5))
    for i in range(70):
        mk(conn, cid, f"rp_dull_{i:02d}", 1, 1,
           TODAY - datetime.timedelta(days=1 + i % 10))
    deleted = mh.daily_prune(conn)
    left = {r[0] for r in rows(
        conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
              "RETURN m.id", {"c": cid})}
    check("daily_prune deleted some dull rows", deleted > 0, str(deleted))
    check("daily_prune keeps the importance-8 row", "rp_core" in left)
    check("daily_prune keeps the edge_history row", "rp_edge" in left)
    check("daily_prune keeps a sharp 10-year-old over dull recent ones",
          "rp_sharp" in left)
    check("daily_prune dropped dull rows",
          sum(1 for i in left if i.startswith("rp_dull_")) < 70)


def section_prune_deeds(conn):
    """prune_deeds spares a parent affair that still has occurrences and a
    salience >= 6 deed; a low-salience feast of guests may age out."""
    from db import deeds
    cids = [r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
              "RETURN c.id ORDER BY c.id LIMIT 4")]
    if len(cids) < 4:
        check("four souls for the deed prune (skipped)", True)
        return
    a, b, g1, g2 = cids
    now = TODAY.toordinal() * 1440
    old = now - (mh.DEED_KEEP_DAYS + 300) * 1440
    deeds.configure(conn)
    parent = deeds.record(conn, "tenderness", a, partner_ids=[b], minute=old,
                          facts=["unwed"], crime_key="", origin="play",
                          deed_id="deed_rp_parent")
    deeds.record(conn, "tenderness", a, partner_ids=[b], minute=old + 1440,
                 facts=["unwed"], crime_key="", origin="play",
                 deed_id="deed_rp_occ", part_of=parent)
    ctrl = deeds.record(conn, "tenderness", g1, partner_ids=[g2], minute=old,
                        facts=["unwed"], crime_key="", origin="play",
                        deed_id="deed_rp_ctrl")
    death = deeds.record(conn, "death_natural", g1, minute=old, crime_key="",
                         origin="play", deed_id="deed_rp_death")
    feast = deeds.record(conn, "feast", a, minute=old, crime_key="",
                         origin="play", deed_id="deed_rp_feast",
                         roles={g1: "guest", g2: "guest"})
    deeds.learn(conn, g1, feast, "saw", old)
    deeds.learn(conn, g2, feast, "saw", old)
    mh.prune_deeds(conn, now)
    have = lambda d: deeds.get(conn, d) is not None
    check("prune_deeds drops an old, unknown, innocent control", not have(ctrl))
    check("prune_deeds spares a parent affair whose occurrences stand",
          have(parent))
    check("prune_deeds spares a salience-8 death", have(death))
    check("a low-salience feast known only to its guests ages out",
          not have(feast))


def main():
    print("=== recall probe (Past as Deeds D1-memory) ===")
    section_pure()
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        section_db(conn)
        section_prune_deeds(conn)
    finally:
        del conn
        db.close()
    finish()


if __name__ == "__main__":
    main()
