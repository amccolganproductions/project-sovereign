"""Run the night painters on a CLOSED world, offline.

    backend/.venv/Scripts/python.exe tools/paint_world.py --world <id> [--dry-run]

Paints everyone in the world's portrait queue (GameState.portrait_queue): the
souls the player has met, which after the first boot is the household, the
council, the kin and the ruler circle (world_doctors -> ruler_circle.meet).
That is exactly what the in-game sleep drain would paint, without playing a
night. Made for the distributable's ready-made worlds (2026-10-30), so a
player whose card cannot run the painter (Vulkan/AMD) still gets a world with
faces.

The game must be CLOSED: this opens world.kuzu read-write, and ComfyUI needs
the GPU to itself (it kills any llama-server it finds, as world-gen does).
"""
import argparse
import os
import socket
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(REPO, "backend")


def _port_open(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--world", required=True, help="world id under backend/worlds")
    ap.add_argument("--dry-run", action="store_true", help="list who would be painted, paint nothing")
    ap.add_argument("--cast", default=None,
                    help="also paint these cids (a JSON list, e.g. the world's template_cast.json), met or not")
    args = ap.parse_args()

    world_dir = os.path.join(BACKEND, "worlds", args.world)
    if not os.path.isfile(os.path.join(world_dir, "world.kuzu")):
        sys.exit(f"no world.kuzu in {world_dir}")
    if _port_open(8000):
        sys.exit("the game is running (port 8000) - close it first")

    os.environ["SOVEREIGN_WORLD_DIR"] = world_dir
    if args.cast:
        args.cast = os.path.abspath(args.cast)     # before the chdir below
    os.chdir(BACKEND)
    sys.path.insert(0, BACKEND)
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()           # Kuzu Law 12: no in-process auto_checkpoint
    import kuzu
    import portrait_engine

    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"), read_only=args.dry_run)
    conn = kuzu.Connection(db)
    try:
        _paint(args, conn, portrait_engine)
    finally:
        conn.close()
        db.close()


def _paint(args, conn, portrait_engine):
    if not portrait_engine.enabled(conn) or portrait_engine.gpu_blocks_painting():
        sys.exit("portraits are off for this world or this machine (Settings, or the Vulkan build)")

    todo = [c for c in portrait_engine.pending(conn) if portrait_engine.may_paint(conn, c)]
    # A tutorial template also paints its wider cast ahead of meeting (user 11-21):
    # db/succession_prep leaves template_cast.json beside the world when the
    # backend ran with SOVEREIGN_TEMPLATE_PREBAKE=1. The face stays hidden until
    # met (portrait_engine.face_known gates the image route).
    if args.cast:
        import json
        with open(args.cast, encoding="utf-8") as f:
            wide = json.load(f)
        alive = set()
        r = conn.execute("MATCH (c:Character) WHERE c.id IN $ids "
                         "AND coalesce(c.is_dead, false) = false RETURN c.id", {"ids": wide})
        while r.has_next():
            alive.add(r.get_next()[0])
        todo += [c for c in wide if c in alive and c not in todo
                 and not portrait_engine.is_painted(c)]
    names = {}
    for cid in todo:
        r = conn.execute("MATCH (c:Character) WHERE c.id = $c RETURN c.name, c.roles", {"c": cid})
        if r.has_next():
            n, roles = r.get_next()
            names[cid] = f"{n} ({', '.join((roles or [])[:3])})"
    print(f"[paint_world] {len(todo)} to paint in {args.world}:")
    for cid in todo:
        print(f"  {names.get(cid, cid)}")
    if args.dry_run or not todo:
        return

    painted = portrait_engine.paint_cast(conn, todo)
    portrait_engine._save_queue(
        conn, [c for c in portrait_engine._load_queue(conn) if not portrait_engine.is_painted(c)])
    left = len(portrait_engine.pending(conn))
    print(f"[paint_world] painted {painted} of {len(todo)}; {left} still queued (unmet souls wait for play)")


if __name__ == "__main__":
    main()
