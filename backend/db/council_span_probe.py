"""
The council that sits without the lord, and the sitting that is never lost.

THE LAW UNDER TEST (council-fixes epic, 2026-10-07)
---------------------------------------------------
  A1 EARLY CONVENE   a sitting opened in its gathering window keeps its id on
                     the register, so adjourn closes the EventNode (it used to
                     stay 'scheduled' and the world went on saying the council
                     "gathers" after it had sat).
  A2 THE NO-SHOW     a sitting the lord never attends is closed in absentia
                     once ABSENT_CUTOFF_MIN has passed with him elsewhere: the
                     event resolves, its hall orders are released, the council
                     word to the lord lapses, the table remembers and goes to
                     tell him, a page carries word. Skipped while the lord
                     stands in the hall or a sitting is live. A sitting from
                     long ago is closed silently.
  A3 EVERYONE KNOWS  `last_held` answers "did the council sit today" for the
                     dialogue clause and the idle prompt.
  A4 THE LORD LEFT   a sitting he is no longer at rises on its own (an hour
                     after he left it, at its end, or when its business is
                     done - db/council_absent) and is told.
  A5 THE LEAK        a private talk with a councillor who is not standing in
                     the hall is not the sitting.
  A6 OVERRULE        the last counted division survives its motion, and the
                     lord's word is written over it.
  A7 RELOAD          the register and the votes ride the scene_company snapshot.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_absent_probe
"""
import datetime
import inspect
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import parley_session as ps  # noqa: E402

from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import idle_render as ir  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import probe_harness  # noqa: E402
from db import word as wd  # noqa: E402
from db.scene_company import restore_into, snapshot_scene_company  # noqa: E402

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


def set_abs(m):
    """Put the world clock at an absolute minute."""
    main.conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": datetime.date.fromordinal(int(m) // 1440), "t": int(m) % 1440})


probe_harness.assert_single_identity()
conn = main.conn
pid_row = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id LIMIT 1")
if not pid_row:
    print("SKIP: no player character")
    sys.exit(0)
pid = pid_row[0][0]

# The lord must stand in a Room of his own keep (a stranded journey leaves him
# on the structure node - see council_probe's setup note).
try:
    if main.player_journey(conn):
        conn.execute("MATCH (g:GameState) SET g.journeys = ''")
        main.seat_lord_indoors(conn)
except Exception as _sx:
    print(f"  [setup] road clearance skipped: {_sx}")
if not main.character_locations.get(pid):
    _lrow = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                 "RETURN l.id", {"p": pid})
    if _lrow:
        main.character_locations[pid] = _lrow[0][0]
fort = ie.fort_of_room(conn, main.character_locations.get(pid))
if not fort:
    print("SKIP: the lord is not in a fort")
    sys.exit(0)
ce.ensure_council(conn, pid)
hall = cs.council_room(conn, fort)
if not hall:
    print("SKIP: this keep has no council hall")
    sys.exit(0)
HALL_ID, HALL_NAME = hall
seated, _excused = cs.attendees(conn, fort, pid)
if len(seated) < 2:
    print("SKIP: no table to seat")
    sys.exit(0)
SEATED = [m["cid"] for m in seated]
elsewhere = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
    "RETURN r.id ORDER BY r.id", {"f": fort, "h": HALL_ID})
if not elsewhere:
    print("SKIP: no second room")
    sys.exit(0)
OTHER = elsewhere[0][0]
roster = de._load_roster(conn, fort) or []


def sitting_row(ev_id):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail",
             {"id": ev_id})
    if not r:
        return None, {}
    try:
        return r[0][0], json.loads(r[0][1] or "{}")
    except ValueError:
        return r[0][0], {}


def hall_orders():
    """Unauthored goto/avoid orders aimed at the hall (what release_the_hall
    lifts)."""
    out = []
    for cid, rec in (oe._load(conn) or {}).items():
        if isinstance(rec, dict) and rec.get("room") == HALL_ID \
                and rec.get("kind") in ("goto", "avoid") and not rec.get("by"):
            out.append(cid)
    return out


today = de.date_of_abs(de.now_abs(conn))
days = [today + datetime.timedelta(days=i) for i in range(1, 30)]
council_days = [d for d in days if cs.is_council_day(d)]
FUT = council_days[:6]
if len(FUT) < 5:
    print("SKIP: the calendar gave too few council days")
    sys.exit(0)


def mint(day):
    # With the county's standing matter on its agenda, as seed_day mints it.
    matter = cs.ensure_matter(conn, fort, day)
    ev = cs.mint_sitting(conn, fort, pid, day, matter_ev=matter)
    if ev:
        return ev, cs.sitting_abs(day)
    # already minted (a world that carries it): read it back
    ev = cs.event_id(fort, day)
    return ev, cs.sitting_abs(day)




from db import council_absent as _ca  # noqa: E402
from db import needs as _needs  # noqa: E402

print("\n--- SPAN: the council sits without the lord inside a day step ---")
EV1, ABS1 = mint(FUT[0])
main.character_locations[pid] = OTHER
cs.call_the_table(conn, fort, ABS1 - cs.CALL_LEAD_MIN, locations=main.character_locations)

letters = []
_real = _ca.write_letter


def _spy(c, client, facts, chair_id=None, lord_id=None):
    letters.append((facts.get("ev_id"), lord_id))
    return _real(c, client, facts, chair_id=chair_id, lord_id=lord_id)


_ca.write_letter = _spy
_real_lf = _ca.letter_facts
lf_seen = []


def _lf(c, sitting):
    lf_seen.append((sitting or {}).get("ev_id"))
    return _real_lf(c, sitting)


_ca.letter_facts = _lf
_real_hs = _ca.headless_sitting


def _hs(*a, **k):
    r = _real_hs(*a, **k)
    if r[1]:
        return r
    print("  (world docket empty: a stand-in item exercises the plumbing)")
    return ("The table advised.", [{"key": "probe_k", "verdict": "advised", "applied": False}], "advised")


_ca.headless_sitting = _hs

# The next day's landing (~17h after the call), past the 12h tell window.
set_abs(ABS1 + 17 * 60)
del cs.SPAN_SAT_WITHOUT[:]
_needs.SPAN_SUSPEND = True
try:
    cs.on_tick(conn, fort)
finally:
    _needs.SPAN_SUSPEND = False
_ca.write_letter = _real
_ca.letter_facts = _real_lf
_ca.headless_sitting = _real_hs
st, det = sitting_row(EV1)
res = det.get("resolution") or {}
check("S1 the sitting a span step reaches is resolved in absentia",
      st == "resolved" and res.get("in_absentia") is True)
items = res.get("items") or []
if items:
    check("S2 the table weighed the lord's business (advice, nothing enacted)",
          all(x.get("applied") is False for x in items))
    check("S3 the chair's minutes letter was written for the lord",
          EV1 in lf_seen or any(e == EV1 for e, l in letters))
    check("S4 the sitting is flagged for the day's 'sat without you' line",
          EV1 in cs.SPAN_SAT_WITHOUT)
else:
    check("S2 the span-closed sitting weighed business (headless_sitting ran)", False)

# Outside a span an equally old sitting is still closed without ceremony.
EV2, ABS2 = mint(FUT[1])
set_abs(ABS2 + 17 * 60)
del cs.SPAN_SAT_WITHOUT[:]
cs.on_tick(conn, fort)
check("S5 outside a span the same old sitting is closed unattended, no line",
      sitting_row(EV2)[0] == "resolved" and not cs.SPAN_SAT_WITHOUT
      and not (sitting_row(EV2)[1].get("resolution") or {}).get("items"))

import inspect as _insp
from db import span_engine as _se
check("S6 the span's day step adds the 'sat without you' line",
      "Your council sat without you." in _insp.getsource(_se._pass_one_day))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
