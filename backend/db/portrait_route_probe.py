"""
Portrait ROUTE probe — the face on disk must reach the dossier.

portrait_probe.py tests the PAINTER (and needs a GPU and ComfyUI for it). This
tests the far cheaper thing that broke: the URL the painted file is served on.

THE BUG THIS PINS
-----------------
`/api/character/{cid}/portrait` guards its cid against path traversal, and the
guard was written as though every soul were a uuid4: `^[0-9a-fA-F-]{8,64}$`.
Only WORLD-GEN mints uuids. Every soul hired or born in play gets a crc32
`ch_<hex>` id (household_generator, council_engine, lifecycle_engine,
death_engine) — and 'h' and '_' are not hex. So the lord's own pages and
handmaids were queued, painted, and written to disk; portrait_engine.state_of()
found the file and reported "ready" (the dossier even offered the reroll ↻); and
then every request for the face itself came back 400 Bad character id and the
client dropped the plate. A face that exists and cannot be fetched.

The guard is a TRAVERSAL guard, not an id schema. It must admit the alphabet the
world actually mints and keep refusing anything that could leave portraits/.

Pins:
  M1  every id shape in the world passes the guard
  M2  a `ch_` soul's painted file is really served (bytes, not 400)
  M3  traversal is still refused
  M4  an unpainted soul is a 404 (missing), never a 400 (malformed)
  M5  the face_known gate: a soul the lord has never met, painted on disk
      (a tutorial template paints ahead), is the same honest 404 as an
      unpainted one; the route reads the gate through world_api._conn (main's
      configure sets it; this probe sets it directly) (AFK-1129)

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 portrait_route_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu                                   # noqa: E402
from fastapi import HTTPException             # noqa: E402

import world_api                              # noqa: E402
from db import world_paths                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


def serve(cid, kind="avatar"):
    """Call the route as the client does. Returns ('ok', path) or ('err', code)."""
    try:
        return "ok", world_api.character_portrait(cid, kind=kind).path
    except HTTPException as e:
        return "err", e.status_code


# --- the world's real id shapes ------------------------------------------------
import portrait_engine                       # noqa: E402

db = kuzu.Database(world_paths.db_file(), read_only=True)
conn = kuzu.Connection(db)
made = []


def paint(cid):
    """Put a stand-in face for `cid` on disk (both kinds); remember what we made."""
    for suffix in ("_avatar.png", ".png"):
        p = os.path.join(pdir, f"{cid}{suffix}")
        if not os.path.exists(p):
            with open(p, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n")     # enough to exist; the route only stats
            made.append(p)


try:
    res = conn.execute("MATCH (c:Character) RETURN c.id ORDER BY c.id")
    ids = []
    while res.has_next():
        ids.append(res.get_next()[0])
    check("M0 world has souls", bool(ids), f"{len(ids)} characters")

    rejected = [i for i in ids if not world_api._CID_RE.match(i)]
    check("M1 every id in the world passes the portrait guard", not rejected,
          f"{len(rejected)} rejected, e.g. {rejected[:3]}")

    # The two families that must BOTH pass, named outright so a future narrowing of
    # the regex fails here loudly rather than going quiet in one dossier.
    for shape, sample in (("uuid4", "0d1a9ae3-5c17-4a36-b77b-c2c90a9b7722"),
                          ("ch_ (hired/born in play)", "ch_4675d0d5ceb0")):
        check(f"M1 {shape} id accepted", bool(world_api._CID_RE.match(sample)), sample)

    # The route's face_known gate reads world_api._conn, which main sets through
    # configure() (set directly here: configure also runs DDL, and this is a
    # read-only handle); without it the gate is skipped and M5 tests nothing.
    world_api._conn = conn

    # --- a real file, really served ------------------------------------------------
    # Written into the PROBE world's assets (never the live one — SOVEREIGN_WORLD_DIR
    # points at the throwaway copy), so this exercises _asset_path's first branch.
    # The soul must be one whose face the lord may see (met, his council, the dead):
    # an unmet stranger is a 404 by the gate, which is M5's case, not M2's. A world
    # with no face-known ch_ soul falls back to an id no row holds (face_known: True).
    pdir = world_paths.portraits_dir()
    os.makedirs(pdir, exist_ok=True)
    ch_id = next((i for i in ids if i.startswith("ch_")
                  and portrait_engine.face_known(conn, i)), "ch_4675d0d5ceb0")
    paint(ch_id)

    for kind in ("avatar", "full"):
        status, val = serve(ch_id, kind)
        check(f"M2 {kind} of a ch_ soul is served", status == "ok",
              f"HTTP {val}" if status == "err" else "")

    # --- traversal is still refused ------------------------------------------------
    for bad in ("..", "../../secret", "..\\..\\secret", "a/b/c", "world.kuzu",
                "portraits/../../world.kuzu", "sh", "x" * 65):
        status, val = serve(bad)
        check(f"M3 refused: {bad!r}", status == "err" and val == 400,
              f"got {status} {val}")

    # --- missing is 404, not 400 ---------------------------------------------------
    unpainted = next((i for i in ids
                      if not os.path.exists(os.path.join(pdir, f"{i}_avatar.png"))), None)
    if unpainted:
        status, val = serve(unpainted)
        check("M4 an unpainted soul is 404 (missing), not 400 (malformed)",
              status == "err" and val == 404, f"got {status} {val}")

    status, val = serve(ch_id, kind="sideways")
    check("M4 an unknown kind is 404", status == "err" and val == 404, f"got {status} {val}")

    # --- the face waits for the meeting (face_known) ---------------------------------
    stranger = next((i for i in ids
                     if not os.path.exists(os.path.join(pdir, f"{i}_avatar.png"))
                     and not portrait_engine.face_known(conn, i)), None)
    check("M5 the world has a living soul the lord has never met", stranger is not None)
    if stranger:
        paint(stranger)
        for kind in ("avatar", "full"):
            status, val = serve(stranger, kind)
            check(f"M5 {kind} of an unmet soul, painted on disk, is a 404 (the face "
                  "waits for the meeting)", status == "err" and val == 404,
                  f"got {status} {val}")
finally:
    world_api._conn = None
    for p in made:
        try:
            os.remove(p)
        except OSError:
            pass
    conn.close()
    db.close()

print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
