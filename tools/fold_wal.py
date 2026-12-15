"""Fold a killed backend's WAL back into world.kuzu (open read-write, CHECKPOINT, close).

  backend/.venv/Scripts/python.exe tools/fold_wal.py <world dir>
"""
import os, sys

if len(sys.argv) != 2:
    sys.exit(__doc__)
wd = os.path.abspath(sys.argv[1])
B = os.path.join(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")), "backend")
os.environ["SOVEREIGN_WORLD_DIR"] = wd
sys.path.insert(0, B)
os.chdir(B)
import kuzu_stmt_cache
kuzu_stmt_cache.install()           # Kuzu Law 12: no in-process auto_checkpoint
import kuzu
db = kuzu.Database(os.path.join(wd, "world.kuzu"))
c = kuzu.Connection(db)
r = c.execute("MATCH (c:Character) RETURN count(*)")
print("characters:", r.get_next()[0])
c.execute("CHECKPOINT")
c.close()
db.close()
print("wal left:", os.path.exists(os.path.join(wd, "world.kuzu.wal")))
