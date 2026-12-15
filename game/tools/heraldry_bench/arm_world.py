"""Run the branch's own house + arms passes on a world copy (what boot does)."""
import sys
sys.path.insert(0, sys.argv[2])
import kuzu
from db import houses, heraldry_store
from db.schema import ensure_migrations

db = kuzu.Database(sys.argv[1]); c = kuzu.Connection(db)
ensure_migrations(c)
print("houses stamped:", houses.backfill(c))
print("arms:", heraldry_store.ensure_world_arms(c))
