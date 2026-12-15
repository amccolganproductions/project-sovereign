"""
edge_memory_onesided_probe.py - one-sided memories (user 2026-11-03).

Children under db.ages.NO_MEMORY_AGE remember nothing, but their PARENT
remembers them. Against an isolated world COPY (any world: the toddler and the
older child are minted here under the world's player):
  1. select_turn0_pairs picks the toddler (age 2) and the older child (age 6).
  2. The toddler's pair is ONE-SIDED: build_pair_payload marks it, the year
     window opens at the child's birth, generate_pair makes ONE model call (no
     stage 2), write_edge_memories writes the parent's memory of the child and
     NOTHING for the child (no HAS_MEMORY row, no memory about the parent).
  3. The older child's pair is as it always was: two calls, two memories.
  4. The existing two-sided window is unchanged (both souls 6 years on).

Run: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe edge_memory_onesided_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _Msg:
    def __init__(self, content):
        self.message = type("M", (), {"content": content})()


class _FakeClient:
    """Answers every call with a fixed telling; counts the calls."""
    def __init__(self):
        self.calls = 0
        self.chat = type("C", (), {"completions": self})()

    def create(self, **kw):
        self.calls += 1
        body = ('{"perspective": "I remember the child.", "verdict": "Mine.", '
                '"shared_history": "The years.", "defining_moments": [], '
                '"relationship_tone": "warm"}')
        return type("R", (), {"choices": [_Msg(body)]})()


def main():
    from db import probe_harness as ph
    work = tempfile.mkdtemp(prefix="edge_onesided_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        db, conn = ph.open_world(ph.fresh_world(work, src, "edge_onesided_probe"))
        from db import edge_memory_engine as eme
        from db import placeholder_generator as pg

        gd = datetime.date(1066, 1, 1)
        pr = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id LIMIT 1")
        check("the world has a player", bool(pr))
        pid = pr[0][0]
        kids = {"toddler": ("ch_onesided_toddler", datetime.date(1063, 6, 15)),
                "older": ("ch_onesided_older", datetime.date(1060, 3, 1))}
        for _k, (cid, dob) in kids.items():
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
            pg.insert_placeholder_char(conn, cid, "Probe " + cid[-7:], dob, "Female",
                                       is_noble=True, roles=["Resident"])
            conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false", {"id": cid})
            conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $k}) "
                         "CREATE (a)-[:IS_PARENT_OF]->(b), (b)-[:IS_CHILD_OF]->(a)",
                         {"p": pid, "k": cid})
        tid, oid = kids["toddler"][0], kids["older"][0]

        pairs = eme.select_turn0_pairs(conn, max_pairs=18, game_date=gd)
        ids = {(a, b) for a, b, _r in pairs}
        check("the toddler (2) is selected for the parent's memory", (pid, tid) in ids)
        check("the older child (6) is still selected", (pid, oid) in ids)

        client = _FakeClient()
        pt = eme.build_pair_payload(conn, pid, tid, game_date=gd, dealer={})
        check("the toddler's payload is one-sided", bool(pt and pt.get("one_sided")))
        n0 = client.calls
        dt = eme.generate_pair(client, pt, "toddler")
        check("a one-sided pair makes ONE model call (no stage 2)", client.calls - n0 == 1,
              str(client.calls - n0))
        m1, m2 = eme.write_edge_memories(conn, pid, tid, dt, game_date=gd)
        check("the parent's memory of the toddler is written", bool(m1) and not m2)
        check("the parent holds an edge memory ABOUT the toddler",
              eme.has_edge_memories(conn, pid, tid))
        check("the toddler holds NO edge memory about the parent",
              not eme.has_edge_memories(conn, tid, pid))
        check("the toddler holds no memory at all",
              not _rows(conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
                              "RETURN m.id", {"id": tid}))
        again = {(a, b) for a, b, _r in eme.select_turn0_pairs(conn, max_pairs=18, game_date=gd)}
        check("a second selection does not pick the toddler again", (pid, tid) not in again)
        check("the year window opens at the toddler's birth year",
              eme._pair_year_window({"dob": "1040-01-01", "age": 26},
                                    {"dob": "1063-06-15", "age": 2, "memoryless": True},
                                    1066) == (1063, 1066))

        po = eme.build_pair_payload(conn, pid, oid, game_date=gd, dealer={})
        check("the older child's payload is NOT one-sided", bool(po) and not po.get("one_sided"))
        n0 = client.calls
        do = eme.generate_pair(client, po, "older")
        check("a two-sided pair still makes TWO model calls", client.calls - n0 == 2,
              str(client.calls - n0))
        a1, a2 = eme.write_edge_memories(conn, pid, oid, do, game_date=gd)
        check("both sides of the older child's pair are written",
              bool(a1) and bool(a2) and eme.has_edge_memories(conn, oid, pid))
        check("the two-sided window is unchanged (both six years on)",
              eme._pair_year_window({"dob": "1040-01-01", "age": 26},
                                    {"dob": "1060-03-01", "age": 6}, 1066) == (1066, 1066))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("the probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
