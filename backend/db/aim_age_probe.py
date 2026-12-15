"""
Aim-age probe (user 11-08): a private aim ages out of the prompts after one
game day since it was last written; the node is kept; the mem_state_<cid>
errand-status node is a different kind and is not aged.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe aim_age_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import idle_engine as ie   # noqa: E402
from db import drama_engine as de  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


conn = main.conn
res = conn.execute("MATCH (c:Character) RETURN c.id LIMIT 1")
CID = res.get_next()[0]
now = de.now_abs(conn)

check("the age limit is one game day in one named constant",
      ie.AIM_MAX_AGE_MIN == 1440)

ie._write_plan_note(conn, CID, "I must be composed before the dinner hour.",
                    now, kind="aim")
ie._write_plan_note(conn, CID, "I looked for Osric and could not find him.",
                    now, kind="status")
r = conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary, "
                 "m.current_date, m.current_time", {"id": f"mem_plan_{CID}"})
t, d, tm = r.get_next()
check("the aim is stamped with its write date and time", bool(d) and t)
check("a fresh aim is not stale", not ie.aim_is_stale(d, tm, now))
check("an aim 1440 minutes old is still shown",
      not ie.aim_is_stale(d, tm, now + 1440))
check("an aim older than a game day is stale",
      ie.aim_is_stale(d, tm, now + 1441))
check("no stamp is never stale (never hide on a guess)",
      not ie.aim_is_stale(None, None, now + 99999))

# The idle reader (note_from_earlier) skips a stale aim; the node survives.
member = {"cid": CID}
n_row = conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                     {"id": f"mem_plan_{CID}"})
check("the node is kept", n_row.has_next())

# Rewriting renews: the clock restarts from the new write.
ie._write_plan_note(conn, CID, "Renewed aim.", now + 2000, kind="aim")
r = conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.current_date, "
                 "m.current_time", {"id": f"mem_plan_{CID}"})
d2, tm2 = r.get_next()
check("a renewed aim is fresh again", not ie.aim_is_stale(d2, tm2, now + 2100))

# mem_state_ is not touched by the age rule.
r = conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
                 {"id": f"mem_state_{CID}"})
check("the errand status node is a separate node and kept",
      r.has_next() and "Osric" in (r.get_next()[0] or ""))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
