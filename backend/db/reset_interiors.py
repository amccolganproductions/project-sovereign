import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
r"""
Purge generated interiors so they rebuild with the current generator.

Rooms, windows and asset points are regenerated lazily (ensure_structure_interior)
the next time a building is opened, so after this script the world simply
re-furnishes itself with the new layouts on visit. Characters standing in a
purged room are moved up to their structure; SLEEPS_AT bed assignments into
purged rooms are dropped and re-assigned on the next visit.

The backend must be STOPPED first (Kuzu is single-writer):

    cd backend && .venv\Scripts\python.exe db\reset_interiors.py

A timestamped copy of db/kuzu_data is made first; pass --no-backup to skip,
--dry-run to only list what would be reset.
"""
import argparse
import os
import shutil
import sys
import time

import kuzu

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kuzu_data")


def rows(res):
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def reset_interiors(conn, dry_run=False):
    structures = rows(conn.execute(
        """
        MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode)
        WHERE s.type = 'Structure' AND r.type = 'Room'
        RETURN DISTINCT s.id, s.name
        """
    ))
    print(f"{len(structures)} structure(s) with materialized interiors")
    if dry_run:
        for sid, name in structures:
            print(f"  would reset: {name} ({sid})")
        return len(structures)

    for sid, name in structures:
        # Anyone standing in a doomed room steps out to the structure itself.
        movers = rows(conn.execute(
            """
            MATCH (s:LocationNode {id: $id})-[:CONTAINS*1..2]->(n:LocationNode),
                  (n)<-[:LOCATED_IN]-(c:Character)
            WHERE n.type IN ['Room', 'Window', 'AssetPoint']
            RETURN DISTINCT c.id
            """,
            {"id": sid},
        ))
        for (cid,) in movers:
            conn.execute(
                "MATCH (c:Character {id: $cid})-[l:LOCATED_IN]->(:LocationNode) DELETE l",
                {"cid": cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid}) "
                "CREATE (c)-[:LOCATED_IN]->(s)",
                {"cid": cid, "sid": sid},
            )

        # Bed assignments into these rooms dissolve; they re-assign on visit.
        conn.execute(
            """
            MATCH (c:Character)-[sl:SLEEPS_AT]->(n:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $id})
            DELETE sl
            """,
            {"id": sid},
        )

        # The interior itself: asset points first, then rooms and windows.
        conn.execute(
            """
            MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode)
            WHERE a.type = 'AssetPoint'
            DETACH DELETE a
            """,
            {"id": sid},
        )
        conn.execute(
            """
            MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(n:LocationNode)
            WHERE n.type IN ['Room', 'Window']
            DETACH DELETE n
            """,
            {"id": sid},
        )
        print(f"  reset {name} ({sid}) - moved {len(movers)} occupant(s) out")
    return len(structures)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-backup", action="store_true", help="skip the kuzu_data backup copy")
    ap.add_argument("--dry-run", action="store_true", help="list structures, change nothing")
    args = ap.parse_args()

    if not os.path.exists(DB_PATH):
        sys.exit(f"no database at {DB_PATH}")

    if not args.no_backup and not args.dry_run:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        # Kuzu stores the DB as a single file (plus a .wal) in recent
        # versions, a directory in older ones — back up whichever exists.
        for src in (DB_PATH, f"{DB_PATH}.wal"):
            if not os.path.exists(src):
                continue
            backup = f"{src}.backup-{stamp}"
            print(f"backing up {src} -> {backup}")
            if os.path.isdir(src):
                shutil.copytree(src, backup)
            else:
                shutil.copy2(src, backup)

    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    try:
        n = reset_interiors(conn, dry_run=args.dry_run)
    finally:
        del conn
        del db
    if not args.dry_run:
        print(f"done - {n} interior(s) purged; they regenerate on next visit")


if __name__ == "__main__":
    main()
