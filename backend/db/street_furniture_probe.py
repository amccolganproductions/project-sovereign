"""
Street furniture probe (on-foot P2.1b, S3.8) — street benches are real AssetPoints.

Pins POST /api/world/settlement/{id}/furniture and its invariants:
  1. Refuses (409) when the lord is not in that settlement; refuses (400) on invalid keys.
  2. Mints one AssetPoint per piece idempotently (second POST mints 0), with name == "Bench".
  3. All EIGHT LocationNode string columns (id, name, type, polygon, footprint, blob,
     visual_buildings, visual_roads) plus title are non-NULL (Kuzu law 10).
  4. act_engine.affordances_for(settlement) lists the bench; pose_book.claim seats a soul on it;
     /life draws the bench-seated soul at the bench's x/z.
  5. The town's lot listing (world_settlement layout.buildings), memory_gen's grounds for a
     townsman, and street_crowd.street_ctx are unchanged by minted benches.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe street_furniture_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from fastapi import HTTPException  # noqa: E402
import act_engine                  # noqa: E402
import main                        # noqa: E402
import move_engine                 # noqa: E402
import world_api                   # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import memory_gen          # noqa: E402
from db import noble_travel        # noqa: E402
from db import pose_book           # noqa: E402
from db import street_crowd        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
fort_id = noble_travel._fort_of(pid)

# Pick a Settlement (else a Village) on this world.
_st = rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id, l.name ORDER BY l.id LIMIT 1")
if not _st:
    _st = rows("MATCH (l:LocationNode) WHERE l.type = 'Village' RETURN l.id, l.name ORDER BY l.id LIMIT 1")
check("world has a settlement for street benches", bool(_st))
if not _st:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
SID, SNAME = _st[0][0], _st[0][1]

# Pick a real written soul (placed on SID for testing bench claims and memory_gen).
_soul_rows = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 1"
)
check("world has a non-player soul", bool(_soul_rows))
SOUL = _soul_rows[0][0]
move_engine._write_both(SOUL, SID)

# Find a townsman already anchored in SID (else SOUL itself, now anchored on SID).
_tm = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
    "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 1",
    {"sid": SID},
)
TOWNSMAN = _tm[0][0] if _tm else SOUL

# Warm world_settlement once (lazy reeve/layout caching) then snapshot before minting.
world_api.world_settlement(SID)
before_buildings = world_api.world_settlement(SID)["layout"].get("buildings")
before_grounds = memory_gen._places_of(conn, TOWNSMAN)

# 1. Refuse (409) when the lord is not in this settlement.
_away = fort_id if fort_id and fort_id != SID else None
if not _away:
    _other = rows(
        "MATCH (l:LocationNode) WHERE l.type IN ['Fortification', 'Settlement', 'Village'] "
        "AND l.id <> $sid RETURN l.id ORDER BY l.id LIMIT 1",
        {"sid": SID},
    )
    _away = _other[0][0] if _other else None
if _away:
    move_engine._write_both(pid, _away)
    main.character_locations[pid] = _away
    _got_409 = None
    try:
        world_api.world_settlement_furniture(
            SID, {"pieces": [{"key": "0_a", "kind": "bench", "x": 12.5, "z": 18.25, "yaw": 0.5}]}
        )
    except HTTPException as exc:
        _got_409 = exc.status_code
    check("refuses with 409 when lord is not in the settlement", _got_409 == 409, f"got {_got_409}")

# Move lord onto SID.
move_engine._write_both(pid, SID)
main.character_locations[pid] = SID

# 2. Invalid key refused with 400.
_got_400 = None
try:
    world_api.world_settlement_furniture(
        SID, {"pieces": [{"key": "Bad-Key!", "kind": "bench", "x": 1.0, "z": 2.0, "yaw": 0.0}]}
    )
except HTTPException as exc:
    _got_400 = exc.status_code
check("refuses invalid key with 400", _got_400 == 400, f"got {_got_400}")

# 3. First POST mints one AssetPoint per piece; second POST is idempotent (minted == 0).
PIECES = [
    {"key": "0_a", "kind": "bench", "x": 12.5, "z": 18.25, "yaw": 0.5},
    {"key": "1_b", "kind": "bench", "x": 24.0, "z": 31.0, "yaw": 1.57},
]
r1 = world_api.world_settlement_furniture(SID, {"pieces": PIECES})
check("first POST mints both benches",
      r1.get("ok") is True and r1.get("minted") == 2 and len(r1.get("assets") or []) >= 2, str(r1))
r2 = world_api.world_settlement_furniture(SID, {"pieces": PIECES})
check("second POST is idempotent (minted == 0)",
      r2.get("ok") is True and r2.get("minted") == 0, str(r2))

# 4. All 8 string columns (+ title) non-NULL, name == "Bench".
BIDS = [f"asset_street_{SID}_0_a", f"asset_street_{SID}_1_b"]
db_rows = rows(
    "MATCH (a:LocationNode) WHERE a.id IN $ids "
    "RETURN a.id, a.name, a.type, a.polygon, a.footprint, a.blob, "
    "a.visual_buildings, a.visual_roads, a.title, a.local_x, a.local_y "
    "ORDER BY a.id",
    {"ids": BIDS},
)
check("both bench AssetPoints exist in Kuzu", len(db_rows) == 2, f"found {len(db_rows)}")
check("name is exactly 'Bench' and type is 'AssetPoint'",
      all(r[1] == "Bench" and r[2] == "AssetPoint" for r in db_rows), str(db_rows))
check("all 8 LocationNode string columns (+ title) are non-NULL",
      all(all(isinstance(r[i], str) for i in range(9)) for r in db_rows), str(db_rows))

# 5. affordances_for lists the benches; pose_book.claim seats a soul; /life draws her there.
aff = act_engine.affordances_for(conn, SID)["assets"]
bench_aff = next((a for a in aff if a.get("id") == BIDS[0]), None)
check("affordances_for(settlement) lists the minted bench as seat",
      bench_aff is not None and bench_aff.get("name") == "Bench" and bench_aff.get("kind") == "seat",
      str(bench_aff))

pose_book.release(conn, SOUL)
now = de.now_abs(conn)
cl = pose_book.claim(conn, SOUL, SID, bench_aff, "sit", now, assets=aff) if bench_aff else {"ok": False}
check("pose_book.claim seats a soul on the street bench",
      cl.get("ok") is True and cl.get("station") == f"{BIDS[0]}:a", str(cl))

life = world_api.world_settlement_life(SID, consume=False)
soul_row = next((p for p in life.get("people") or [] if p["id"] == SOUL), None)
check("/life draws the bench-seated soul at the bench's x/z",
      soul_row is not None
      and abs(soul_row["x"] - 12.5) < 1e-6 and abs(soul_row["z"] - 18.25) < 1e-6
      and (soul_row.get("pose") or {}).get("station_id") == f"{BIDS[0]}:a",
      str(soul_row))

# 6. Town lot listing, memory_gen grounds, and street_ctx unaffected by minted benches.
after_buildings = world_api.world_settlement(SID)["layout"].get("buildings")
check("world_settlement lot listing unchanged before/after minting",
      after_buildings == before_buildings)

after_grounds = memory_gen._places_of(conn, TOWNSMAN)
check("memory_gen grounds for townsman unchanged before/after minting",
      after_grounds == before_grounds and "Bench" not in (after_grounds[1] or []),
      f"{before_grounds} -> {after_grounds}")

sctx = street_crowd.street_ctx(conn, SID, [SOUL])
check("street_crowd.street_ctx excludes AssetPoint benches",
      all(bid not in sctx.loc for bid in BIDS))

pose_book.release(conn, SOUL)
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
