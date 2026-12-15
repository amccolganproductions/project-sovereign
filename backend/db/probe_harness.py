"""Shared probe plumbing (module-identity epic).

assert_single_identity is the tripwire that RETIRES the old "crank BOTH
instances" machinery: since the import unification there must be exactly one
module object per db engine. If a bare twin ever loads again (a stray
sys.path insert, a new dual-import shim), fail loudly instead of letting
knobs and caches silently split across two copies.

Shared probe fixtures (probe runner & test-harness epic):
Parameterised helpers for world copying, migration bootstrapping, query
helpers, engine wiring, and topological room graph traversal across probe suites.
"""
import os
import re
import shutil
import sys

import kuzu


def assert_single_identity():
    """Raise if any db.* module also exists under its bare leaf name."""
    dupes = []
    for name, mod in list(sys.modules.items()):
        if not name.startswith("db.") or mod is None:
            continue
        leaf = name.split(".", 1)[1]
        if "." in leaf:
            continue
        twin = sys.modules.get(leaf)
        if twin is not None and twin is not mod:
            dupes.append(leaf)
    if dupes:
        raise AssertionError(
            "module duality is BACK — bare twins loaded for: "
            + ", ".join(sorted(set(dupes))))
    return True


def _normalize_windows_path(p):
    """Convert MSYS /c/foo paths to C:\\foo.

    Kuzu native binary rejects POSIX/MSYS path syntax on Windows with
    opaque file-not-found / invalid drive errors.
    """
    if not p:
        return p
    p = str(p).strip()
    m = re.match(r"^/([a-zA-Z])(/.*)?$", p)
    if m:
        drive = m.group(1).upper()
        rest = (m.group(2) or "").replace("/", "\\")
        p = f"{drive}:{rest}"
    return os.path.normpath(p)


def resolve_src_db(backend_dir=None):
    """Determine the source world.kuzu path.

    Honours in order:
      1. SOVEREIGN_PROBE_SRC_DB (explicit file path)
      2. SOVEREIGN_WORLD_DIR / world.kuzu (directory containing world.kuzu)
      3. worlds/legacy/world.kuzu fallback relative to backend_dir
    """
    env_src = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env_src:
        return _normalize_windows_path(env_src)

    env_dir = os.environ.get("SOVEREIGN_WORLD_DIR")
    if env_dir:
        return _normalize_windows_path(os.path.join(env_dir, "world.kuzu"))

    if not backend_dir:
        backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    return _normalize_windows_path(os.path.join(backend_dir, "worlds", "legacy", "world.kuzu"))


def fresh_world(work_dir, src_db, tag):
    """Create a pristine copy of src_db in work_dir for a test scenario.

    Probes open databases read-write which mutates the WAL and replays it;
    copying per scenario ensures test pollution cannot bake forward.
    """
    work_dir = _normalize_windows_path(work_dir)
    src_db = _normalize_windows_path(src_db)
    os.makedirs(work_dir, exist_ok=True)
    dst = os.path.join(work_dir, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            try:
                os.remove(dst + suffix)
            except OSError:
                pass
        if os.path.exists(src_db + suffix):
            shutil.copyfile(src_db + suffix, dst + suffix)
    return dst


def open_world(path):
    """Open a Kuzu database connection and run schema migrations.

    Real worlds run schema migrations on first boot; probe fixtures operating
    on snapshots or fresh copies must run migrations to guarantee lazily-created
    tables and soul columns exist.
    """
    path = _normalize_windows_path(path)
    db = kuzu.Database(path)
    conn = kuzu.Connection(db)
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    return db, conn


def close_world(db, conn):
    """Release the Kuzu single-writer lock cleanly.

    Relying on GC / __del__ alone leaves file locks active across subsequent
    process steps on Windows.
    """
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def rows(conn, q, p=None):
    """Execute a query and fetch all result rows into a list."""
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def wire(conn):
    """Configure core engine modules with the connection and a location cache."""
    import tick_engine
    locations = {}
    tick_engine.configure(conn, None, lambda: locations)
    return locations


def world_ids(conn):
    """Locate the player character id and their containing fort id."""
    pid = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")[0][0]
    from db import post_engine as pe
    return pid, pe.place_of_char(conn, pid)


def set_clock(conn, minutes):
    """Set GameState.current_time to the given minute timestamp."""
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minutes)})


def fort_room_chain(conn, fort_id, want=4):
    """Find a chain of rooms R0-R1-R2-... one CONNECTS_TO hop apart via BFS.

    Used by movement and tail tests requiring controlled hop distances.
    """
    from db import sneak_state
    room_rows = rows(conn, """
        MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id ORDER BY r.id""", {"f": fort_id})
    all_rooms = [r[0] for r in room_rows]
    for start in all_rooms:
        parent = {start: None}
        frontier = [start]
        far = start
        while frontier:
            nxt = []
            for r in frontier:
                for adj in sneak_state._adjacent_rooms(conn, r):
                    if adj in parent or adj not in set(all_rooms):
                        continue
                    parent[adj] = r
                    nxt.append(adj)
                    far = adj
            frontier = nxt
        chain = [far]
        while parent[chain[-1]] is not None:
            chain.append(parent[chain[-1]])
        chain.reverse()
        if len(chain) >= want:
            return chain
    return None
