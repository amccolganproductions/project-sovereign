"""The lover bond is MUTUAL, and its secrecy is a predicate — not a mood.

Two things are pinned here, both of them one-line fixes with a long tail:

  1. MUTUALITY. `drama_engine._ensure_flag_edge` checked for the edge
     UNDIRECTED but created exactly ONE direction, so every reader that
     matched directionally (and most do) saw the bond from one side only.
     It now writes both. The check stays undirected, so the helper remains
     idempotent, and `_delete_flag_edge` — which already severed both ways —
     still clears a one-way edge seeded straight into the graph by world-gen.

  2. SECRECY. `bond_rules.lover_is_open` decides whether a lover bond is an
     open courtship or a secret affair, and it is a fact about MARRIAGE, not
     about love: open iff NEITHER endpoint holds a MARRIED_TO edge. Written
     as two plain undirected matches with the logic in Python, because Kuzu's
     correlated EXISTS{} answers differently on different worlds.

Deterministic, no LLM, no clock. Runs on its OWN copy of the world (opening a
Kuzu DB read-write mutates it), seeds five throwaway souls, and deletes the
copy on the way out.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lover_bond_probe
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


# The five souls. Ids are ch_-shaped and probe-tagged so nothing collides with
# a real cast (character ids have two shapes; neither is parseable as hex).
A = "ch_lbprobe_a"      # single
B = "ch_lbprobe_b"      # single
C = "ch_lbprobe_c"      # single, used for the one-way delete case
D = "ch_lbprobe_d"      # single, used for the one-way delete case
M1 = "ch_lbprobe_m1"    # married to M2
M2 = "ch_lbprobe_m2"    # married to M1
W = "ch_lbprobe_w"      # married to M1 too (so M1 is a spouse from both sides)

ALL_SOULS = (A, B, C, D, M1, M2, W)


def edge_count(conn, table, frm, to):
    """Rows on the DIRECTED edge frm -> to. Never trust an undirected count
    here: the whole point of the fix is which directions exist."""
    return len(ph.rows(
        conn,
        f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r",
        {"a": frm, "b": to}))


def main():
    work = tempfile.mkdtemp(prefix="lover_bond_probe_")
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            print(f"FAIL harness — no source world at {src}")
            print("\n0 passed, 1 failed")
            return 1
        db, conn = ph.open_world(ph.fresh_world(work, src, "lover_bond"))
        ph.assert_single_identity()

        from db import drama_engine as de  # noqa: E402
        from db.bond_rules import lover_is_open  # noqa: E402

        # -------------------------------------------------------------------
        # Fixtures. Bare id+name Characters; every other column stays null,
        # which is all these two mechanisms ever read.
        # -------------------------------------------------------------------
        for cid in ALL_SOULS:
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
        for cid in ALL_SOULS:
            probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $n})",
                         {"id": cid, "n": "Probe " + cid[-2:].upper()})
        for x, y in ((M1, M2), (W, M1)):
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:MARRIED_TO]->(b)", {"a": x, "b": y})

        check("fixtures seeded",
              len(ph.rows(conn, "MATCH (c:Character) WHERE c.id STARTS WITH "
                                "'ch_lbprobe_' RETURN c.id")) == len(ALL_SOULS))

        # -------------------------------------------------------------------
        # (a) _ensure_flag_edge writes BOTH directions.
        # -------------------------------------------------------------------
        check("A and B start with no lover bond at all",
              edge_count(conn, "IS_LOVER", A, B) == 0
              and edge_count(conn, "IS_LOVER", B, A) == 0)

        de._ensure_flag_edge(conn, A, B, "IS_LOVER")
        fwd, back = edge_count(conn, "IS_LOVER", A, B), edge_count(conn, "IS_LOVER", B, A)
        check("_ensure_flag_edge writes the FORWARD direction", fwd == 1, f"got {fwd}")
        check("_ensure_flag_edge writes the REVERSE direction too — the bond is mutual",
              back == 1, f"got {back}")

        # -------------------------------------------------------------------
        # (b) Idempotence — a second call adds nothing.
        # -------------------------------------------------------------------
        de._ensure_flag_edge(conn, A, B, "IS_LOVER")
        de._ensure_flag_edge(conn, B, A, "IS_LOVER")  # ...from the other side, too
        fwd, back = edge_count(conn, "IS_LOVER", A, B), edge_count(conn, "IS_LOVER", B, A)
        check("a repeat call duplicates nothing forward", fwd == 1, f"got {fwd}")
        check("a repeat call duplicates nothing backward", back == 1, f"got {back}")

        # A one-way edge already standing is NOT doubled: the existence check is
        # undirected, so the helper reads the bond as already made.
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_LOVER]->(b)", {"a": C, "b": D})
        de._ensure_flag_edge(conn, C, D, "IS_LOVER")
        check("an existing one-way edge is left alone, not duplicated",
              edge_count(conn, "IS_LOVER", C, D) == 1,
              f"got {edge_count(conn, 'IS_LOVER', C, D)}")

        # -------------------------------------------------------------------
        # (c) _delete_flag_edge clears a directly-seeded ONE-WAY edge.
        # -------------------------------------------------------------------
        de._delete_flag_edge(conn, D, C, "IS_LOVER")  # called from the far side
        check("_delete_flag_edge severs a one-way edge whichever way it points",
              edge_count(conn, "IS_LOVER", C, D) == 0
              and edge_count(conn, "IS_LOVER", D, C) == 0)

        de._delete_flag_edge(conn, A, B, "IS_LOVER")
        check("_delete_flag_edge severs a mutual bond on both sides",
              edge_count(conn, "IS_LOVER", A, B) == 0
              and edge_count(conn, "IS_LOVER", B, A) == 0)

        # -------------------------------------------------------------------
        # (d) lover_is_open — the truth table.
        # -------------------------------------------------------------------
        check("both single -> an OPEN courtship", lover_is_open(conn, A, B) is True)
        check("open is symmetric", lover_is_open(conn, B, A) is True)
        check("one party married -> a SECRET affair", lover_is_open(conn, M1, A) is False)
        check("married on the OTHER side counts the same",
              lover_is_open(conn, A, M1) is False)
        check("the spouse's own side is married too — MARRIED_TO is read undirected",
              lover_is_open(conn, M2, B) is False)
        check("both married -> a SECRET affair", lover_is_open(conn, M1, M2) is False)
        check("both married to different people -> still SECRET",
              lover_is_open(conn, M2, W) is False)
        # Falsy-zero law's cousin: an empty id is not a single soul, it is no
        # soul, and must never be reported as an open courtship.
        check("a missing endpoint is never called open", lover_is_open(conn, A, "") is False)

        # -------------------------------------------------------------------
        # Cleanup: the copy is thrown away, but leave the graph tidy anyway so
        # a --keep-temp run is readable.
        # -------------------------------------------------------------------
        for cid in ALL_SOULS:
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
