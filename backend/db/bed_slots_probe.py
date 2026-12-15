"""
Bed-slots probe — every bed takes two, and the ledger says so on both sides.

THE MIRROR LAW THIS PINS
------------------------
posture.FURNITURE_SLOTS now fans every bed-kind name into ("a","b") — the
same names SpotManager fans client-side (its bed row carries the MIRROR
comment). sleep_assign.BED_CAPACITY is deliberately untouched: it governs
household sleep ASSIGNMENT, not two bodies squeezing in. pose_book.claim
books two souls onto one bed, refuses the third with reason "full", and
honours a requested slot; act_engine threads the click's `:b` suffix
through instead of stripping it to the floor.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 bed_slots_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import posture, pose_book, sleep_assign  # noqa: E402
import act_engine      # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# 1. The capacity table: every bed-kind name yields two named places.
# ---------------------------------------------------------------------------
for _n in ("Bed", "Lord's Bed", "Canopy Bed", "Straw Pallet", "Cot",
           "Sleeping Mat", "Bunk Bed", "Infirmary Bed"):
    check(f"{_n} sleeps two", posture.slots_for(_n) == ("a", "b"))
check("a bench still seats three", posture.slots_for("Oak Bench")
      == ("a", "b", "c"))
check("a chair still seats one", posture.slots_for("Chair") == (None,))
check("sleep_assign.BED_CAPACITY is untouched (assignment, not squeezing)",
      sleep_assign.BED_CAPACITY.get("Straw Pallet") == 1
      and sleep_assign.BED_CAPACITY.get("Lord's Bed") == 2)

# ---------------------------------------------------------------------------
# 2. The ledger: two souls on one bed, the third refused honestly.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id LIMIT 3")]
A, B, C = named[0], named[1], named[2]
ROOM = rows("MATCH (l:LocationNode) WHERE l.type = 'Room' "
            "RETURN l.id LIMIT 1")[0][0]
# Bookings follow rooms (body authority): a booking holds a place only while
# the soul stands in the room, so the three must really BE in ROOM.
import move_engine  # noqa: E402
for _c in (A, B, C):
    move_engine._get_locations()[_c] = ROOM
BED = {"id": "probe_bed_1", "name": "Lord's Bed", "x": 0.0, "z": 0.0}

c1 = pose_book.claim(main.conn, A, ROOM, BED, "lie", 600)
check("the first soul takes a place", c1.get("ok") is True
      and c1.get("slot") in ("a", "b"))
c2 = pose_book.claim(main.conn, B, ROOM, BED, "lie", 600)
check("the second squeezes in beside them", c2.get("ok") is True
      and c2.get("slot") in ("a", "b") and c2.get("slot") != c1.get("slot"))
c3 = pose_book.claim(main.conn, C, ROOM, BED, "lie", 600)
check("the third is refused with reason 'full'",
      c3.get("ok") is False and c3.get("reason") == "full")
check("the refusal names an occupant", c3.get("occupant") in (A, B))
check("the wording is capacity-honest",
      "Both places" in act_engine._seat_refusal(main.conn, c3, "Lord's Bed"))

# ---------------------------------------------------------------------------
# 3. A requested slot is honoured when free.
# ---------------------------------------------------------------------------
pose_book.release(main.conn, A)
pose_book.release(main.conn, B)
pose_book.release(main.conn, C)
c4 = pose_book.claim(main.conn, A, ROOM, BED, "lie", 700, slot="b")
check("a clicked :b books place b", c4.get("ok") is True
      and c4.get("slot") == "b")
_occ = pose_book.occupants(main.conn, ROOM, 700)
check("the ledger records the slotted place the client fans",
      (A, "b") in (_occ.get("probe_bed_1") or []))
pose_book.release(main.conn, A)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
