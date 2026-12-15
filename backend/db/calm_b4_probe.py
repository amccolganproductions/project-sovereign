"""
CALM-TIDE B4 probe:
  D  decisions.block / recent collapse same-day rows with equal (kind, with, outcome)
     before applying the SHOWN limit, and omit reasons already shown in WHAT YOU HAVE
     BEEN ABOUT or in an earlier row (normalised compare).
  P4 mem_state_<cid> ("Current business") ages out after 6 game hours (360 min); an
     unstamped status row counts as stale; the node is kept in DB.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe calm_b4_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import decisions, drama_engine as de, goals, idle_engine as ie  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
decisions.ensure_schema(conn)

fort, _staff = pick_fort(conn)
roster = de._load_roster(conn, fort)
subject = next(mm for mm in roster if not mm["is_placeholder"])
CID = subject["cid"]
now_min = de.now_abs(conn)
today = de.date_of_abs(now_min).toordinal()


def clear_decisions(cid):
    conn.execute(
        "MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) DETACH DELETE x",
        {"c": cid},
    )
    decisions._VER[0] += 1


# =================================================================== D. Deduplication
clear_decisions(CID)

# 1) Same-day collapse of (kind, with, outcome)
decisions.record(
    conn, CID, "sought_out",
    {"with": "Peter", "outcome": "waiting for the moment"},
    reason="I must ask Peter about the granary.",
    day=today, minute=600,
)
decisions.record(
    conn, CID, "sought_out",
    {"with": "Peter", "outcome": "waiting for the moment"},
    reason="Still looking for Peter by the hall!",
    day=today, minute=630,
)
lines2 = decisions.recent(conn, CID, today=today)
check(
    "D1 two same-day rows with equal (kind, with, outcome) collapse to one '(twice)'",
    len(lines2) == 1 and "(twice)" in lines2[0]
    and "reason: Still looking for Peter by the hall!" in lines2[0],
    str(lines2),
)

# 2) Third occurrence same day -> '(3 times)'; different day does not collapse
decisions.record(
    conn, CID, "sought_out",
    {"with": "Peter", "outcome": "waiting for the moment"},
    reason="Third try today.",
    day=today, minute=660,
)
decisions.record(
    conn, CID, "sought_out",
    {"with": "Peter", "outcome": "waiting for the moment"},
    reason="Yesterday's try.",
    day=today - 1, minute=600,
)
lines3 = decisions.recent(conn, CID, today=today)
check(
    "D2 three same-day rows -> '(3 times)'; previous day stays separate",
    len(lines3) == 2 and "(3 times)" in lines3[0] and "Yesterday's try." in lines3[1],
    str(lines3),
)

# 3) Different outcome or different person does not collapse; SHOWN=6 counts collapsed rows
decisions.record(
    conn, CID, "sought_out",
    {"with": "Peter", "outcome": "seek - found"},
    reason="Found him at last.",
    day=today, minute=700,
)
for idx in range(4):
    decisions.record(
        conn, CID, "talked_with",
        {"with": f"Guest{idx}", "outcome": "talk - done"},
        reason=f"Distinct talk reason {idx}.",
        day=today, minute=710 + idx,
    )
blk_lim = decisions.block(conn, CID, today=today)
check(
    "D3 SHOWN limit counts collapsed rows (1 header + 6 lines despite 8 raw rows)",
    len(blk_lim) == 1 + decisions.SHOWN and any("(3 times)" in x for x in blk_lim),
    str(blk_lim),
)

# 4) Reason dedupe against WHAT YOU HAVE BEEN ABOUT (normalised) and earlier rows
clear_decisions(CID)
decisions.record(
    conn, CID, "sought_out",
    {"with": "Anne", "outcome": "seek - found"},
    reason="  I Must Speak With Anne About The Keys!  ",
    day=today, minute=700,
)
decisions.record(
    conn, CID, "confronted",
    {"with": "Osric", "outcome": "did not come to pass"},
    reason="Osric hid the tally sticks.",
    day=today, minute=680,
)
decisions.record(
    conn, CID, "talked_with",
    {"with": "Osric", "outcome": "talk - done"},
    reason="osric hid the tally sticks...",
    day=today, minute=660,
)
blk_shown = decisions.block(
    conn, CID, today=today,
    shown_reasons={"i must speak with anne about the keys."},
)
check(
    "D4 reason matching WHAT YOU HAVE BEEN ABOUT is omitted (normalised)",
    len(blk_shown) == 4
    and "sought out" in blk_shown[1] and "reason:" not in blk_shown[1],
    str(blk_shown),
)
check(
    "D5 reason matching an earlier row is omitted on the later row",
    "reason: Osric hid the tally sticks." in blk_shown[2]
    and "talked with" in blk_shown[3] and "reason:" not in blk_shown[3],
    str(blk_shown),
)

# 5) Cache key isolates shown_reasons
blk_unfiltered = decisions.block(conn, CID, today=today)
check(
    "D6 cache distinguishes shown_reasons from unfiltered calls",
    any("I Must Speak With Anne About The Keys!" in x for x in blk_unfiltered),
    str(blk_unfiltered),
)

# 6) idle_engine snapshot passes goal reasons into decided_lately
goals.record_goal(conn, CID, {
    "aim": "seek_person",
    "whom_id": "ch_probe_other",
    "whom_name": "Anne",
    "why": "I must speak with Anne about the keys.",
    "how": "seek:found",
    "set_min": now_min,
    "until_min": now_min + 240,
    "state": "open",
}, now_min)
_ctx_lg = goals.live_goals(conn, CID, now_min)
_ctx_reasons = {r.get("why") or "" for r in _ctx_lg if r.get("why")}
_ctx_blk = decisions.block(conn, CID, today=today, shown_reasons=_ctx_reasons)
check(
    "D7 live_goals why suppresses duplicate reason in decisions.block",
    _ctx_blk and "reason:" not in _ctx_blk[1],
    str(_ctx_blk),
)

# =================================================================== P4. mem_state age-out
check("P1 STATE_MAX_AGE_MIN is 6 game hours (360 min)", ie.STATE_MAX_AGE_MIN == 360)

ie._write_plan_note(conn, CID, "The lord is in talk; I wait my moment.", now_min, kind="status")
row_s = conn.execute(
    "MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary, m.current_date, m.current_time",
    {"id": f"mem_state_{CID}"},
)
s_txt, s_date, s_time = row_s.get_next()
check("P2 status note stamps current_date and current_time", bool(s_date) and s_time is not None)
check("P3 fresh status is not stale", not ie.state_is_stale(s_date, s_time, now_min))
check("P4 status at exactly 6 hours (360 min) is still fresh",
      not ie.state_is_stale(s_date, s_time, now_min + 360))
check("P5 status older than 6 hours (361 min) is stale",
      ie.state_is_stale(s_date, s_time, now_min + 361))
check("P6 status row with no stamp (None date or None time) counts as stale",
      ie.state_is_stale(None, None, now_min)
      and ie.state_is_stale(s_date, None, now_min))
check("P7 midnight stamp (time == 0) is a valid stamp, not falsy-zero stale",
      not ie.state_is_stale(de.date_of_abs(now_min), 0, de.date_of_abs(now_min).toordinal() * 1440 + 60))

# Verify main.py source wires state_is_stale and shown_reasons
_main_src = open(os.path.join(os.path.dirname(ie.__file__), "..", "main.py"), encoding="utf-8").read()
_ie_src = open(ie.__file__, encoding="utf-8").read()
check(
    "P8 main.py and idle_engine.py wire state_is_stale and shown_reasons",
    "state_is_stale" in _main_src and "shown_reasons" in _main_src and "shown_reasons" in _ie_src,
)

clear_decisions(CID)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
