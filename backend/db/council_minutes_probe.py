"""
council_minutes_probe.py - the minutes of the last sitting (batch-1129b
WP-MINUTES): every risen sitting keeps its own minutes on its EventNode
(`detail.resolution.minutes`), and GET /api/council/minutes gives the council
chamber the last one.

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_minutes_probe

THE LAW UNDER TEST
------------------
  M1  A SITTING HE SAT  two divisions (one accepted, one overruled) are on the
                        register with who stood where, survive a reload of the
                        register, and are minuted as two items with names at
                        the rising (main._rise_the_sitting)
  M2  NO MODEL          the minutes stand mechanically: items, no text, nothing
                        queued
  M3  ONE HE MISSED     council_session.sit_without_lord minutes the sitting too
  M4  THE ROUTE         the last risen sitting's minutes; never the live one; the
                        words land on it when they come (the clerk's, or the
                        chair's note above the letter)
  M5  REVIEW 11-29      a put-off chair's note is asked again once its letter is
                        read; a division counted but never ratified is minuted
                        undecided with its hands; the clerk gets only words
                        spoken since the sitting opened, and heard at its table
"""
import datetime
import io
import contextlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import parley_session as ps  # noqa: E402

from db import council_cover as cc  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return fn(*a, **kw)


def set_abs(m):
    main.conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": datetime.date.fromordinal(int(m) // 1440), "t": int(m) % 1440})


def minutes_of(ev_id):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
    det = json.loads((r[0][0] if r else "") or "{}")
    return ((det.get("resolution") or {}).get("minutes")), det


probe_harness.assert_single_identity()
conn = main.conn
pid_row = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id LIMIT 1")
if not pid_row:
    print("SKIP: no player character")
    sys.exit(0)
pid = pid_row[0][0]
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
if len(seated) < 3:
    print("SKIP: too small a table to divide")
    sys.exit(0)
SEATED = [m["cid"] for m in seated]
NAMES = {c: n for c, n in rows("MATCH (c:Character) WHERE c.id IN $ids "
                              "RETURN c.id, c.name", {"ids": SEATED})}
elsewhere = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
    "RETURN r.id ORDER BY r.id", {"f": fort, "h": HALL_ID})
if not elsewhere:
    print("SKIP: no second room")
    sys.exit(0)
OTHER = elsewhere[0][0]

today = de.date_of_abs(de.now_abs(conn))
FUT = [d for d in (today + datetime.timedelta(days=i) for i in range(1, 30))
       if cs.is_council_day(d)][:3]
if len(FUT) < 3:
    print("SKIP: the calendar gave too few council days")
    sys.exit(0)


def mint(day):
    matter = cs.ensure_matter(conn, fort, day)
    ev = cs.mint_sitting(conn, fort, pid, day, matter_ev=matter)
    return (ev or cs.event_id(fort, day)), cs.sitting_abs(day)


# ===========================================================================
print("\n--- M0: a world with no minuted sitting ---")
# ===========================================================================
_r0 = main.council_minutes()
check("M0 the route answers ok", _r0.get("ok") is True)
check("M0 ...and nothing (or an older world's) is not this probe's sitting",
      _r0.get("minutes") is None or isinstance(_r0.get("minutes"), dict))

# ===========================================================================
print("\n--- M1: a sitting he sat, two divisions ---")
# ===========================================================================
EVP, ABSP = mint(FUT[0])
set_abs(ABSP + 5)
main.character_locations[pid] = HALL_ID
ps.set_formal(True, chair_id=SEATED[0], ev_id=EVP, ends_abs=ABSP + 120,
              seated=SEATED, room_id=HALL_ID)
A, B, C = SEATED[0], SEATED[1], SEATED[2]
ps.set_matter_line("the bridge at the ford")
ps.set_counted_pending("That the bridge be mended at the lord's cost", True,
                       {"for": 2, "against": 1, "abstain": 0},
                       votes={A: "for", B: "for", C: "against"})
ps.mark_ratified(accepted=True, carry=True, applied=True)
ps.set_matter_line("the miller's toll")
ps.set_counted_pending("That the miller's toll be halved", True,
                       {"for": 1, "against": 1, "abstain": 1},
                       votes={A: "for", B: "abstain", C: "against"})
ps.mark_ratified(accepted=False, applied=False)       # the lord overrules
items = ps.formal_minutes_items()
check("M1 the register keeps both divisions", len(items) == 2, str(items))
check("M1 ...the first as it fell, with its matter and its hands",
      items and items[0]["verdict"] == "carried" and not items[0]["by_lord"]
      and items[0]["matter"] == "the bridge at the ford"
      and items[0]["votes"] == {A: "for", B: "for", C: "against"})
check("M1 ...the second overruled: rejected by the lord's own word",
      len(items) > 1 and items[1]["verdict"] == "rejected" and items[1]["by_lord"])
_snap = ps.formal_snapshot()
ps.set_formal(False)
check("M1 a reload mid-sitting keeps them (snapshot/restore)",
      ps.restore_formal(_snap) and ps.formal_minutes_items() == items)

# what was said, for the clerk (the no-model run never sends it)
main.session_history.append((NAMES.get(A) or "A", "The bridge must stand."))
set_abs(ABSP + 40)
_rose = quiet(main._rise_the_sitting, lord_present=True)
check("M1 the sitting rose", bool(_rose and _rose.get("adjourned")))
mn, detp = minutes_of(EVP)
check("M1 the minutes are on the sitting's node", isinstance(mn, dict), str(detp)[:300])
mn = mn or {}
check("M1 ...two items", len(mn.get("items") or []) == 2, str(mn.get("items")))
_it = mn.get("items") or [{}, {}]
check("M1 ...the first carried, its hands by NAME",
      _it[0].get("verdict") == "carried"
      and sorted(_it[0].get("for") or []) == sorted([NAMES.get(A), NAMES.get(B)])
      and _it[0].get("against") == [NAMES.get(C)])
check("M1 ...the second by the lord's word, the abstainer named",
      _it[1].get("verdict") == "rejected" and _it[1].get("by_lord") is True
      and _it[1].get("abstained") == [NAMES.get(B)])
check("M1 ...the chair, who sat, the room and the day",
      mn.get("chair") == NAMES.get(A)
      and sorted(mn.get("sat") or []) == sorted(NAMES.get(c) for c in SEATED)
      and mn.get("title") == HALL_NAME and int(mn.get("day") or 0) > 0
      and mn.get("month") and int(mn.get("year") or 0) > 0)
check("M1 the register is clear for the next sitting",
      ps.formal_minutes_items() == [])

# ===========================================================================
print("\n--- M2: no model, the mechanical minutes stand ---")
# ===========================================================================
check("M2 no words were written (no model)", (mn.get("text") or "") == "")
check("M2 ...and none is queued",
      not any(e[0] == EVP for e in cc._pending_min + cc._retry_min)
      and cc.queue_minutes(conn, EVP, {"items": []}) is False)

# ===========================================================================
print("\n--- M4a: the route gives the last risen sitting ---")
# ===========================================================================
_r1 = main.council_minutes()
check("M4 the route returns the sitting that just rose",
      (_r1.get("minutes") or {}).get("ev_id") == EVP, str(_r1)[:300])
# mid-sitting the chamber shows the PREVIOUS sitting's minutes, never the live one
EVL, ABSL = mint(FUT[2])
ps.set_formal(True, chair_id=SEATED[0], ev_id=EVL, ends_abs=ABSL + 120,
              seated=SEATED, room_id=HALL_ID)
_r2 = main.council_minutes()
check("M4 ...and mid-sitting, still the previous one",
      (_r2.get("minutes") or {}).get("ev_id") == EVP)
ps.set_formal(False)
# the clerk's words land on the node (drain, here through the route)
with cc._LOCK:
    cc._pending_min.append((EVP, "The council sat and mended the bridge."))
_r3 = main.council_minutes()
check("M4 the clerk's words land on the minutes",
      ((_r3.get("minutes") or {}).get("text") or "")
      == "The council sat and mended the bridge.")
check("M4 ...capped at 1200 characters",
      cc.lay_minutes_text(conn, EVP, "y" * 5000)
      and len((minutes_of(EVP)[0] or {}).get("text") or "") == 1200)

# ===========================================================================
print("\n--- M3: a sitting he never came to ---")
# ===========================================================================
EVA, ABSA = mint(FUT[1])
main.character_locations[pid] = OTHER
quiet(cs.call_the_table, conn, fort, ABSA - cs.CALL_LEAD_MIN,
      locations=main.character_locations)
NOWA = ABSA + cs.COUNCIL_DURATION_MIN + 15
set_abs(NOWA)
closed = quiet(cs.sit_without_lord, conn, fort, NOWA,
               locations=main.character_locations)
check("M3 the sitting without him rose", EVA in (closed or []), str(closed))
ma, deta = minutes_of(EVA)
check("M3 ...and is minuted", isinstance(ma, dict), str(deta)[:300])
ma = ma or {}
check("M3 ...who sat, and each item the table advised on",
      bool(ma.get("sat")) and all(it.get("advised") for it in ma.get("items") or []))
_ra = main.council_minutes()
check("M3 the route now gives the one that rose last",
      (_ra.get("minutes") or {}).get("ev_id") == EVA, str(_ra)[:300])
# the chair's note above the letter is its words (a letter read or not)
with cc._LOCK:
    cc._pending.append(("ltr_none", "the chair",
                        {"body": "My lord, the table weighed your business."}, EVA))
main.council_minutes()
check("M3 the chair's note lands as the minutes' words",
      (minutes_of(EVA)[0] or {}).get("text")
      == "My lord, the table weighed your business.")

# ===========================================================================
print("\n--- M5: review 11-29 - retry after the letter is read; a counted division at the rising ---")
# ===========================================================================
# a chair's note the busy slot put off is asked again even once its letter is
# read (or gone): the sitting still wants its minutes text
_asked = []
_real_queue = cc.queue
cc.queue = lambda conn_, lid, chair_cid, pid_, facts, client=None: _asked.append(
    (lid, (facts or {}).get("ev_id"))) or True
try:
    with cc._LOCK:
        cc._retry.append(("ltr_none", A, pid, {"ev_id": EVA}))
    cc.drain(conn)
finally:
    cc.queue = _real_queue
check("M5 a put-off chair's note is asked again once its letter is read",
      ("ltr_none", EVA) in _asked, str(_asked))

# the lord adjourns while a division waits on his Accept / Overrule: minuted,
# undecided, with its hands; and the clerk is handed only the sitting's words
from db import when as _wh  # noqa: E402
set_abs(ABSL + 5)
_wh.note_clock(datetime.date.fromordinal((ABSL + 5) // 1440), (ABSL + 5) % 1440)
main.session_history.append((NAMES.get(B) or "B", _wh.said("Before the sitting.", at=ABSL - 60)))
main.character_locations[pid] = HALL_ID
ps.set_formal(True, chair_id=SEATED[0], ev_id=EVL, ends_abs=ABSL + 120,
              seated=SEATED, room_id=HALL_ID)
_st5 = ps.formal_state().get("started_abs")
ps.set_sitting_mark(max(0, len(main.session_history) - 1))   # as a reload leaves it: too early
_locs5 = {c: main.character_locations.get(c) for c in SEATED}
for c in SEATED:
    main.character_locations[c] = HALL_ID          # the table in its hall: in earshot
main.session_history.append((NAMES.get(A) or "A", _wh.said("The well is foul.", at=ABSL + 10)))
main.character_locations[pid] = OTHER              # excused: a word in another room
main.session_history.append(("Someone", _wh.said("A word in another room.", at=ABSL + 12)))
main.character_locations[pid] = HALL_ID
ps.set_matter_line("the well")
ps.set_counted_pending("That the well be dug anew", True,
                       {"for": 2, "against": 1, "abstain": 0},
                       votes={A: "for", B: "for", C: "against"})
_payload = []
_real_qm = cc.queue_minutes
cc.queue_minutes = lambda conn_, ev, payload, client=None: _payload.append(payload) or False
try:
    set_abs(ABSL + 30)
    _rose5 = quiet(main._rise_the_sitting, lord_present=True)
finally:
    cc.queue_minutes = _real_qm
m5, _d5 = minutes_of(EVL)
_i5 = (m5 or {}).get("items") or []
check("M5 a division counted but not ratified is minuted, undecided, with its hands",
      len(_i5) == 1 and _i5[0].get("verdict") == "undecided"
      and _i5[0].get("motion") == "That the well be dug anew"
      and sorted(_i5[0].get("for") or []) == sorted([NAMES.get(A), NAMES.get(B)]),
      str(_i5))
_words5 = json.dumps([p_.get("words") for p_ in _payload], default=str)
check("M5 the clerk is handed the sitting's words, none from before it opened",
      bool(_payload) and "The well is foul." in _words5 and "Before the sitting." not in _words5,
      f"started {_st5}: {_words5[:400]}")
check("M5 ...nor one the table did not hear (a word in another room)",
      "A word in another room." not in _words5, _words5[:400])
for c, r_ in _locs5.items():
    if r_:
        main.character_locations[c] = r_
    else:
        main.character_locations.pop(c, None)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
