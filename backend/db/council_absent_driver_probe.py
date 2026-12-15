"""
The council that sits WITHOUT the lord works its agenda and ADVISES
(bug inbox 10-21, db/council_absent).

THE LAW UNDER TEST
------------------
  B1 EXCUSED       Take Leave hands the table to its own driver, not to a
                   background chat: no npc_scene opens, the driver's transcript
                   is seeded from the sitting's talk, the seated are busy.
  B2 THE AGENDA    with a voice (a stub client), each item is PUT by the chair
                   (propose_motion), ARGUED (the scene line builder, tone
                   'council'), DIVIDED voter by voter (poll_head / poll_one) -
                   one beat a pump - and RECORDED as a pending recommendation
                   (council_recs, by 'llm'); NOTHING IS ENACTED (no finance
                   decision, every item still on the agenda); the watching lord
                   sees the business as bubbles; between items the keep breathes.
  B3 THE RISING    a table whose business is done rises at once; its account
                   tells the advice ("puts it to the lord to seal"), the recs
                   stay pending, the agenda stays.
  B4 NO VOICE      with no client every item is taken mechanically (by
                   'mechanical'), one a pump, still never enacted.
  B5 CLOCK JUMP    the hour lost to one stride: the rising catches up the
                   untaken items mechanically before it rises.
  B6 REJOIN        back at the board mid-item: the beat in flight is dropped,
                   the driver stands aside, the table's lines are carried into
                   his transcript; excused again, the SAME item continues.
  B7 RELOAD        the cursor rides the register's snapshot: votes cast before
                   a reload stand after it, and the division finishes.
  B8 TWO SITTINGS  an item already advised on (pending) is not taken again.
  B9 IN PERSON     the chair's motion and the polled division still work with
                   the lord at the board (the shared core), and enact as before.
  B10 THE MOOT     a court on the register is never driven as a council.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_absent_driver_probe
"""
import datetime
import json
import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main  # noqa: E402
import parley_session as ps  # noqa: E402
import tick_engine  # noqa: E402

from db import council_absent as ca  # noqa: E402
from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import council_recs  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import matters  # noqa: E402
from db import npc_scene as ns  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if (detail and not cond) else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_abs(m):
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
try:
    if main.player_journey(conn):
        conn.execute("MATCH (g:GameState) SET g.journeys = ''")
        main.seat_lord_indoors(conn)
except Exception as _sx:
    print(f"  [setup] road clearance skipped: {_sx}")
if not main.character_locations.get(pid):
    _lrow = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                 "RETURN l.id ORDER BY l.id", {"p": pid})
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
    print("SKIP: no table of three to seat")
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
TID = matters.council_title_id(conn, pid)
if not TID:
    print("SKIP: the lord holds no title")
    sys.exit(0)
locations = main.character_locations

# The reckoning and the memory writers would reach for a model: stand-ins.
main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None


# --- the stub model --------------------------------------------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [types.SimpleNamespace(message=_Msg(content))]
        self.usage = None


class FakeClient:
    """Answers the council's three asks in their own shape: the chair's
    question, a councillor's debate line, a councillor's vote. Anything else
    (a sheet writer, a league decision) gets no model."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.cast = lambda n: "for"
        self.fail_polls = False
        self.n = 0
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def kinds(self):
        return [c for c in self.calls]

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        sysm = (msgs[0].get("content") if msgs else "") or ""
        if "must put a\nQUESTION" in sysm or "must put a QUESTION" in sysm:
            kind = "propose"
        elif sysm.startswith(cdiv.POLL_SYSTEM_HEAD[:60]):
            kind = "poll"
        elif kw.get("max_tokens") == 900:
            kind = "dialogue"
        elif ie.IDLE_STATIC_RULES[:80] in sysm:
            kind = "decision"
        else:
            kind = "other"
        with self.lock:
            self.calls.append(kind)
            self.n += 1
            n = self.n
        if kind == "propose":
            return _Resp(json.dumps({"motion": f"That the table do the thing, {n}"}))
        if kind == "poll":
            if self.fail_polls:
                raise RuntimeError("the voice is down")
            return _Resp(json.dumps({"cast": self.cast(n),
                                     "why": f"My own barns, reason {n}.",
                                     "note": ""}))
        if kind == "dialogue":
            return _Resp(json.dumps({
                "thought": "probe", "action": "",
                "speech": f"Debate line {n}, argued plainly and in full.",
                "stated_facts": {}, "whisper": False, "leave_room": False}))
        if kind == "decision":
            return _Resp(json.dumps({"reasoning": "probe", "intent": "brood",
                                     "target": None, "doing": "waits",
                                     "again_min": 5}))
        raise RuntimeError("no model in a probe")


fake = FakeClient()


def wait_until(fn, secs=15.0):
    t = time.monotonic()
    while time.monotonic() - t < secs:
        if fn():
            return True
        time.sleep(0.02)
    return fn()


def settle():
    wait_until(lambda: not tick_engine._ambient_busy, 30)


def pump_once(ai):
    events = []
    ie.pump(conn, fort, locations, de._load_roster(conn, fort) or [], pid,
            events, ai)
    settle()
    return events


def drive(ai, limit=400, until=None):
    for _ in range(limit):
        pump_once(ai)
        if (until or ca.agenda_done)():
            return True
    return (until or ca.agenda_done)()


def clean_agenda():
    st = fe._load_state(conn)
    st.pop("agenda", None)
    st.pop("proposal", None)
    st.pop("council_recommendations", None)
    fe._save_state(conn, st)
    matters.clear_floor(conn)
    matters.end_sitting()


def decisions():
    return list(fe._load_state(conn).get("decisions") or [])


def agenda_ids():
    return [x["matter_id"] for x in matters.agenda(conn, TID)]


def reset_pipeline():
    settle()
    ca.end_sitting()
    ie._llm_inflight["cid"] = None
    del ie._pending_decisions[:]
    ns.drop_job("probe reset")
    ns._scene = None
    ps.release_background()
    del ns._talk["lines"][:]


today = de.date_of_abs(de.now_abs(conn))
council_days = [d for d in (today + datetime.timedelta(days=i) for i in range(1, 60))
                if cs.is_council_day(d)]
if len(council_days) < 6:
    print("SKIP: the calendar gave too few council days")
    sys.exit(0)
_day_i = [0]


def open_sitting():
    """Mint a sitting, seat the table in the hall with the lord, convene."""
    day = council_days[_day_i[0]]
    _day_i[0] += 1
    matter = cs.ensure_matter(conn, fort, day)
    ev = cs.mint_sitting(conn, fort, pid, day, matter_ev=matter) or cs.event_id(fort, day)
    # no dawn-baked structured matter: the probe's agenda is the business
    st = rows("MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev})
    det = json.loads((st[0][0] if st else "{}") or "{}")
    det.pop("matter_spec", None)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev, "d": json.dumps(det)})
    abs_ = cs.sitting_abs(day)
    for c in SEATED:
        locations[c] = HALL_ID
    locations[pid] = HALL_ID
    set_abs(abs_ - 10)
    out = main.council_convene(None)
    return ev, abs_, out


def excuse(in_hall=True):
    main.active_parley_members.clear()
    main.active_parley_members.update({pid, *SEATED})
    locations[pid] = HALL_ID
    r = main.post_parley_leave()
    if not in_hall:
        locations[pid] = OTHER
    return r


def table_three():
    a = matters.table(conn, TID, "", "set_tax", {"rate": "light"})
    b = matters.table(conn, TID, "", "set_policy", {"table": "lean"})
    c = matters.table(conn, TID, "", "set_drill", {"level": "none"})
    return [x["item"]["matter_id"] for x in (a, b, c) if x.get("ok")]


def pending_keys():
    return {r["key"]: r for r in council_recs.pending(conn, TID, delivered_only=False)}


ie._paused["on"] = False

# ===========================================================================
print("\n--- B1/B2: excused, the table works its agenda with a voice ---")
# ===========================================================================
clean_agenda()
reset_pipeline()
MIDS = table_three()
check("B setup: three items on the agenda", len(MIDS) == 3, str(MIDS))
EV1, ABS1, out1 = open_sitting()
check("B setup: the sitting is convened", out1.get("convened") is True, str(out1))
main.session_history.append((out1.get("chair", {}).get("name") or "chair",
                             "the table talks of the county"))
n_dec = len(decisions())
r_ex = excuse(in_hall=True)
check("B1 Take Leave excuses him; the table sits on",
      r_ex.get("excused") is True and ps.formal_live() and ps.excused_in_hall())
check("B1 no background CHAT is opened for the table (it used to bant)",
      ns.live() is None)
cur = ps.absent_cursor()
check("B1 the table's own driver holds a cursor, seeded from the sitting's talk",
      bool(cur) and cur.get("stage") == "pick"
      and any("the table talks of the county" in r[1] for r in cur.get("lines") or ()),
      str(cur and cur.get("lines")))
check("B1 the seated are busy to the league while the sitting is live",
      set(SEATED) <= ps.busy_cids())
_walker = SEATED[-1]
locations[_walker] = OTHER
check("B1 ...but a seated councillor still WALKING to the hall is not (the goto "
      "lane pauses every busy soul's walk)", _walker not in ps.busy_cids())
locations[_walker] = HALL_ID
check("B1 the lord in the hall, excused, is NOT at the board",
      not ps.lord_at_board(main, pid))

ca.TRUST_CLIENT = True
# First pump: the chair's question goes out on the slot.
pump_once(fake)
check("B2 the first beat is the chair's question (propose_motion)",
      fake.calls[:1] == ["propose"], str(fake.calls))
pump_once(fake)       # its commit; the first debate line goes out
cur = ps.absent_cursor()
item = cur.get("item") or {}
check("B2 the question stands on the floor, with the item's spec",
      ps.formal_motion().startswith("That the table do the thing")
      and (ps.formal_motion_spec() or {}).get("kind") == "set_tax"
      and ps.formal_phase() == ps.PHASE_DEBATE, ps.formal_motion())
check("B2 ...its agenda item is marked on the floor",
      any(x.get("on_floor") for x in matters.agenda(conn, TID)))
_lines_seen = [e["text"] for e in ns._talk["lines"]]
check("B2 the watching lord sees the chair put it, as a bubble",
      any("puts the question" in t for t in _lines_seen), str(_lines_seen))
del ns._talk["lines"][:]

# THE ITEM HOLDS THE SLOT: run to its record.
_first_key = item.get("key")
drive(fake, until=lambda: _first_key in pending_keys())
check("B2 the debate was written by the scene line builder",
      "dialogue" in fake.calls, str(fake.calls))
check("B2 each voter was polled on its own", fake.calls.count("poll") >= 2,
      str(fake.calls))
recs = pending_keys()
r1 = recs.get(_first_key) or {}
check("B2 the item became a PENDING recommendation, by the model",
      r1.get("status") == "pending" and r1.get("by") == "llm"
      and r1.get("verdict") == "carried", str(r1)[:300])
check("B2 ...carrying the docket id, the motion with its line, votes, reasons",
      r1.get("matter_id") == MIDS[0]
      and (r1.get("motion") or {}).get("kind") == "set_tax"
      and (r1.get("motion") or {}).get("line", "").startswith("That the table")
      and len(r1.get("votes") or {}) >= 2 and bool(r1.get("reasons"))
      and set(r1.get("seated") or ()) == set(SEATED), str(r1)[:300])
check("B2 NOTHING WAS ENACTED: no finance decision, the item is still on the agenda",
      len(decisions()) == n_dec and MIDS[0] in agenda_ids(),
      f"{decisions()[n_dec:]} {agenda_ids()}")
check("B2 ...and off the floor, the question gone as ADVICE (no overrule from the floor)",
      not any(x.get("on_floor") for x in matters.agenda(conn, TID))
      and ps.formal_motion() == "" and ps.formal_last_counted() is None
      and any(d.endswith(ps.ADVICE_TAIL) for d in ps.formal_decided()))
check("B2 the debate lines are in the table's own transcript",
      any("Debate line" in r[1] for r in ps.absent_cursor()["lines"]))
_c2 = ps.absent_cursor() or {}
check("B2 between two items the keep breathes (the pump that recorded it "
      "started no new beat: the next item waits a pump)",
      ca._job is None and _c2.get("stage") == "pick" and _c2.get("item") is None,
      f"{ca._job} {_c2.get('stage')}")
drive(fake)
recs = pending_keys()
check("B2 the whole agenda was weighed: three pending recommendations",
      all(any(r.get("matter_id") == m for r in recs.values()) for m in MIDS),
      str([r.get("matter_id") for r in recs.values()]))
check("B2 ...and still nothing enacted", len(decisions()) == n_dec
      and set(MIDS) <= set(agenda_ids()))
check("B2 ...the driver says its business is done", ca.agenda_done())

print("\n--- B3: its business done, the table rises ---")
r_rise = main.council_rise_check()
check("B3 the table rises at once (the hour need not run out)",
      bool(r_rise) and not ps.formal_live(), str(r_rise)[:200])
_st = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": EV1})
_det = json.loads(_st[0][1] or "{}") if _st else {}
_res = _det.get("resolution") or {}
check("B3 the account tells the advice, not a deed done",
      "puts it to the lord to seal" in (_res.get("account") or "")
      and "it was done" not in (_res.get("account") or ""), _res.get("account"))
check("B3 the sitting records each item as advised, never applied",
      len(_res.get("items") or []) == 3
      and all(x.get("applied") is False for x in _res.get("items") or []),
      str(_res.get("items")))
check("B3 the recommendations stay pending, the agenda stays",
      len(pending_keys()) == 3 and set(MIDS) <= set(agenda_ids()))
check("B3 the register and its cursor are gone", ps.absent_cursor() is None)

# ===========================================================================
print("\n--- B4: no voice - mechanical, one item a pump ---")
# ===========================================================================
clean_agenda()
reset_pipeline()
ca.TRUST_CLIENT = False
MIDS = table_three()
EV2, ABS2, out2 = open_sitting()
n_dec = len(decisions())
excuse(in_hall=False)
check("B4 walked out of the hall: not at the board", not ps.lord_at_board(main, pid))
pump_once(None)
check("B4 one pump, one item, by 'mechanical'",
      len(pending_keys()) == 1
      and all(r.get("by") == "mechanical" for r in pending_keys().values()))
drive(None)
check("B4 every item advised mechanically, nothing enacted",
      len(pending_keys()) == 3 and len(decisions()) == n_dec
      and set(MIDS) <= set(agenda_ids()))
check("B4 the mechanical vote is the keyed die/stakes (a reload lands the same)",
      all(v in ("for", "against") for r in pending_keys().values()
          for v in (r.get("votes") or {}).values()))
main.council_rise_check()
check("B4 it rises", not ps.formal_live())

# ===========================================================================
print("\n--- B8: two sittings in a week ---")
# ===========================================================================
reset_pipeline()
EV3, ABS3, out3 = open_sitting()
excuse(in_hall=False)
drive(None, limit=10)
check("B8 the next sitting does not take an item already advised on",
      ca.agenda_done() and len(pending_keys()) == 3
      and not ca.sitting_recs(), str(ca.sitting_recs()))
main.council_rise_check()
check("B8 ...and with nothing to weigh it rises", not ps.formal_live())

# ===========================================================================
print("\n--- B5: the clock jumps past the hour ---")
# ===========================================================================
clean_agenda()
reset_pipeline()
MIDS = table_three()
EV4, ABS4, out4 = open_sitting()
excuse(in_hall=False)
T4 = de.now_abs(conn)
check("B5 inside the hour, nothing has risen", main.council_rise_check() is None
      and ps.formal_live())
set_abs(T4 + main.COUNCIL_EXCUSED_RISE_MIN + 5)
r5 = main.council_rise_check()
check("B5 past the hour the table rises", bool(r5) and not ps.formal_live())
check("B5 ...having caught up every untaken item, mechanically",
      len(pending_keys()) == 3
      and all(r.get("by") == "mechanical" for r in pending_keys().values()),
      str(list(pending_keys())))
check("B5 the hour is an hour now", main.COUNCIL_EXCUSED_RISE_MIN == 60
      and main.MOOT_EXCUSED_RISE_MIN == 30)

# ===========================================================================
print("\n--- B6: he rejoins mid-item; excused again, it continues ---")
# ===========================================================================
clean_agenda()
reset_pipeline()
ca.TRUST_CLIENT = True
fake.calls.clear()
MIDS = table_three()
EV5, ABS5, out5 = open_sitting()
excuse(in_hall=True)
pump_once(fake)          # the chair's question out
pump_once(fake)          # committed; a debate line out
k5 = (ps.absent_cursor().get("item") or {}).get("key")
n_hist = len(main.session_history)
ps.rejoin_board()
check("B6 back at the board: the table's beat is dropped",
      ca._job is None and ps.lord_at_board(main, pid))
check("B6 ...the table's lines are carried into his transcript",
      len(main.session_history) > n_hist
      and any("puts the question" in str(t) for _s, t in
              list(main.session_history)[n_hist:]))
check("B6 ...and the driver stands aside while he is there",
      ca.pump_step(conn, fort, locations, [], pid, [], fake,
                   de.now_abs(conn)) == "none")
check("B6 the question still stands for him to argue",
      ps.formal_motion() != "" and ps.formal_phase() == ps.PHASE_DEBATE)
ps.set_excused(de.now_abs(conn), in_hall=True)
drive(fake, until=lambda: k5 in pending_keys())
check("B6 excused again, the SAME item continues to its record",
      k5 in pending_keys() and pending_keys()[k5].get("matter_id") == MIDS[0])

# ===========================================================================
print("\n--- B7: reload mid-division ---")
# ===========================================================================
drive(fake, until=lambda: (ps.absent_cursor() or {}).get("stage") == "divide"
      and len(((ps.absent_cursor() or {}).get("item") or {}).get("votes") or {}) >= 1)
cur7 = ps.absent_cursor() or {}
item7 = cur7.get("item") or {}
votes_before = dict(item7.get("votes") or {})
check("B7 mid-division, some hands are up", cur7.get("stage") == "divide"
      and len(votes_before) >= 1, str(cur7.get("stage")))
settle()
snap = ps.formal_snapshot()
ca.end_sitting()
ps.set_formal(False)
check("B7 the snapshot is plain JSON with the cursor",
      bool(json.dumps(snap)) and isinstance(snap.get("absent"), dict))
ps.restore_formal(snap)
ps.set_excused(de.now_abs(conn), in_hall=False)
locations[pid] = OTHER
cur7b = ps.absent_cursor() or {}
check("B7 restored: the cursor stands where it stood",
      cur7b.get("stage") == "divide"
      and (cur7b.get("item") or {}).get("key") == item7.get("key"))
k7 = item7.get("key")
drive(fake, until=lambda: k7 in pending_keys())
r7 = pending_keys().get(k7) or {}
check("B7 the division finished after the reload, the earlier votes standing",
      bool(r7) and all(r7.get("votes", {}).get(c) == v
                       for c, v in votes_before.items()), str(r7)[:200])

# ---- the voice goes down mid-division
fake.fail_polls = True
drive(fake)
check("B7 the voice down mid-division: the table still finishes (mechanically)",
      ca.agenda_done() and len(pending_keys()) == 3)
fake.fail_polls = False
main.council_rise_check()
check("B7 ...and rises", not ps.formal_live())

# ===========================================================================
print("\n--- B9: the in-person sitting is unchanged ---")
# ===========================================================================
clean_agenda()
reset_pipeline()
MIDS = table_three()
EV6, ABS6, out6 = open_sitting()
main.active_parley_members.clear()
main.active_parley_members.update({pid, *SEATED})
_orig_ai = main.ai_client
_orig_pm = cdiv.propose_motion
main.ai_client = fake
cdiv.propose_motion = lambda *a, **k: "That the render be set light"
try:
    r9 = main.council_chair_motion()
    check("B9 the chair puts the agenda's first item (the one put door)",
          r9.get("motion") == "That the render be set light"
          and (ps.formal_motion_spec() or {}).get("kind") == "set_tax"
          and ps.formal_mover() == ps.formal_chair()
          and any(x.get("on_floor") for x in matters.agenda(conn, TID)))
    n_dec = len(decisions())
    fake.cast = lambda n: "for"
    resp = main.council_division_stream()
    import asyncio

    async def _drain(it):
        got = []
        async for chunk in it:
            got.append(chunk if isinstance(chunk, str) else chunk.decode())
        return "".join(got)
    body = asyncio.run(_drain(resp.body_iterator))
    check("B9 the polled division streams its hands and its count",
          "event: done" in body and '"standing": "carried"' in body, body[-300:])
    check("B9 ...and pauses at PHASE_COUNTED_PENDING awaiting the lord's ratification",
          ps.formal_phase() == ps.PHASE_COUNTED_PENDING
          and len(decisions()) == n_dec and MIDS[0] in agenda_ids(),
          f"phase={ps.formal_phase()} decs={len(decisions()) - n_dec}")
    rat9 = main.council_ratify(main.CouncilRatify(accept=True))
    check("B9 ...and ratifying a carried motion in person enacts it once and moves to Step 5",
          rat9.get("ok") and rat9.get("carried") is True
          and ps.formal_phase() == ps.PHASE_BETWEEN_MATTERS
          and len(decisions()) == n_dec + 1 and MIDS[0] not in agenda_ids(),
          f"{rat9} {decisions()[n_dec:]}")
    check("B9 no recommendation is filed for a sitting he attended",
          not pending_keys())
finally:
    main.ai_client = _orig_ai
    cdiv.propose_motion = _orig_pm
check("B9 the lord at the board: the driver never steps",
      ca.pump_step(conn, fort, locations, [], pid, [], fake,
                   de.now_abs(conn)) == "none")
main.council_adjourn()

# ===========================================================================
print("\n--- B10: the moot is not a council ---")
# ===========================================================================
reset_pipeline()
T10 = de.now_abs(conn)
ps.set_formal(True, chair_id=SEATED[0], ev_id="ev_moot_probe",
              ends_abs=T10 + 60, seated=SEATED[:3], room_id=HALL_ID,
              mode=ps.MODE_COURT, judge_id=pid)
locations[pid] = OTHER
check("B10 a court with the lord away is never driven",
      ca.pump_step(conn, fort, locations, [], pid, [], fake, T10) == "none"
      and ps.absent_cursor() is None and ca.catch_up(conn, T10) == 0)
ps.set_formal(False)
locations[pid] = HALL_ID
ca.TRUST_CLIENT = False


# ===========================================================================
# bug inbox 10-21 eve: THE SITTING HE NEVER CAME TO, AND THE WAIT
#   B11 NEVER CAME   with the lord in the keep, a sitting he never came to is
#                    OPENED LIVE once its half hour (from the hour, or from a
#                    LATE call) is out: the register set as if he had sat and
#                    excused himself, the driver puts/argues/divides by the
#                    model, and it rises as sat WITHOUT him (not left early),
#                    his own talk and mode untouched.
#   B12 WALKS IN     he walks into the hall mid-sitting: he WATCHES (the table
#                    goes on); convene rejoins it (never re-seats it).
#   B13 AWAY / JUMP  the lord away from the castle, a jump past the whole span,
#                    or a day+ skip: the mechanical (headless) close, as before.
#   B14 THE WAIT     a wait under a day stops ON the council's call with a
#                    notice, and the table is called on the landing minute; a
#                    second wait is not cut again and lands it live.
#   B15 OVERNIGHT    a short wait across midnight into a council day (its
#                    sitting not yet on the calendar) still stops at the call.
#   B16 LATE CALL    a table called late in its span keeps its half hour from
#                    the call past the span's end, and sits live a full span.
#   B17 SNAPSHOT     the lord alone in a room while the table sits without him:
#                    the save still carries the register, and it restores.
#   B18 LEAVERS      his private talk elsewhere keeps its memories while the
#                    table sits without him.
#   B19 PRIVATE LEAVE  taking leave of a private talk while excused in the hall
#                    closes that talk (reckoned) and leaves the excusal alone.
# ===========================================================================
def mint_only():
    day = council_days[_day_i[0]]
    _day_i[0] += 1
    matter = cs.ensure_matter(conn, fort, day)
    ev = cs.mint_sitting(conn, fort, pid, day, matter_ev=matter) or cs.event_id(fort, day)
    st = rows("MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev})
    det = json.loads((st[0][0] if st else "{}") or "{}")
    det.pop("matter_spec", None)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev, "d": json.dumps(det)})
    return ev, cs.sitting_abs(day)


def ev_row(ev):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": ev})
    if not r:
        return None, {}
    return r[0][0], json.loads(r[0][1] or "{}")


def held_words_for(text):
    return [d for (d,) in rows("MATCH (e:EventNode) WHERE e.template_key = "
                               "'word_council_held' RETURN e.detail") if text in d]


print("\n--- B11: the lord never came; the table sits LIVE without him ---")
clean_agenda()
reset_pipeline()
fake.calls.clear()
MIDS = table_three()
EV11, ABS11 = mint_only()
for c in SEATED:
    locations[c] = HALL_ID
locations[pid] = OTHER
main.active_parley_members.clear()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
# THE LATE CALL (the report: called 15:16 for 15:00).
set_abs(ABS11 + 16)
cs.on_tick(conn, fort, locations)
_st11, _det11 = ev_row(EV11)
check("B11 a table not called before its hour is called late, on the tick",
      _det11.get("called") == ABS11 + 16 and _st11 == "scheduled"
      and not ps.formal_live(), str(_det11.get("called")))
set_abs(ABS11 + cs.ABSENT_CUTOFF_MIN + 5)
cs.on_tick(conn, fort, locations)
check("B11 ...and gets its half hour FROM THE CALL (it did not sit at the hour's "
      "half hour, 14 minutes after it was called)",
      not ps.formal_live() and ev_row(EV11)[0] == "scheduled")
T11 = ABS11 + 16 + cs.ABSENT_CUTOFF_MIN
set_abs(T11)
cs.on_tick(conn, fort, locations)
_fs = ps.formal_state()
check("B11 the half hour out, the lord in the keep: the sitting OPENS LIVE",
      ps.formal_is_council() and _fs.get("ev_id") == EV11
      and _fs.get("room_id") == HALL_ID
      and set(_fs.get("seated") or ()) == set(SEATED)
      # its span runs from the late call (Argon 10-21 eve; B16 pins why)
      and _fs.get("ends_abs") == ABS11 + 16 + cs.COUNCIL_DURATION_MIN,
      str(_fs)[:300])
check("B11 ...as if he had excused himself, NOT in the hall, never having come",
      ps.formal_excused_at() == T11 and not ps.excused_in_hall()
      and ps.formal_absentia() and not ps.lord_at_board(main, pid))
check("B11 ...the event stays scheduled (it is sitting), the driver holds a "
      "cursor with nothing said in his hearing",
      ev_row(EV11)[0] == "scheduled" and bool(ps.absent_cursor())
      and not (ps.absent_cursor() or {}).get("lines"))
check("B11 ...his own talk and mode are untouched",
      not main.active_parley_members
      and rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "solo")
ca.TRUST_CLIENT = True
drive(fake)
recs11 = pending_keys()
check("B11 the table PUTS, ARGUES and DIVIDES by the model (not the headless "
      "mechanical close)",
      "propose" in fake.calls and "poll" in fake.calls
      and all(any(r.get("matter_id") == m for r in recs11.values()) for m in MIDS)
      and all(r.get("by") == "llm" for r in recs11.values()),
      f"{fake.calls[:12]} {[r.get('by') for r in recs11.values()]}")
check("B11 ...each rec names its chair, mover and seat officer by cid",
      all(r.get("chair_id") in SEATED and r.get("mover_id") in SEATED
          for r in recs11.values()), str([(r.get("chair_id"), r.get("mover_id"))
                                          for r in recs11.values()]))
_n_nc = len(held_words_for("without the lord and has risen"))
r11 = main.council_rise_check()
_st11b, _det11b = ev_row(EV11)
_res11 = _det11b.get("resolution") or {}
check("B11 its business done, it rises through the one rising",
      bool(r11) and not ps.formal_live() and _st11b == "resolved")
check("B11 ...told as sat WITHOUT him, not as one he left early",
      _res11.get("in_absentia") is True and _res11.get("left_early") is False,
      str({k: _res11.get(k) for k in ("in_absentia", "left_early")}))
check("B11 ...a page carries word that it sat without him (not 'after the lord "
      "had left it')",
      len(held_words_for("without the lord and has risen")) > _n_nc)
check("B11 ...and his talk and mode are still untouched by the rising",
      not main.active_parley_members
      and rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "solo")
check("B11 ...nothing enacted, the advice pending", len(pending_keys()) == 3)

print("\n--- B12: he walks in mid-sitting, watches, and rejoins ---")
clean_agenda()
reset_pipeline()
MIDS = table_three()
EV12, ABS12 = mint_only()
for c in SEATED:
    locations[c] = HALL_ID
locations[pid] = OTHER
set_abs(ABS12 - cs.CALL_LEAD_MIN)
cs.on_tick(conn, fort, locations)
set_abs(ABS12 + cs.ABSENT_CUTOFF_MIN)
cs.on_tick(conn, fort, locations)
check("B12 a sitting called on time opens live at the hour's half hour",
      ps.formal_is_council() and ps.formal_state().get("ev_id") == EV12
      and ps.formal_absentia())
ca.TRUST_CLIENT = False
pump_once(None)
_n12 = len(pending_keys())
locations[pid] = HALL_ID
check("B12 he walks into the hall: he WATCHES - not at the board, nothing rises",
      main.council_rise_check() is None and ps.formal_live()
      and not ps.lord_at_board(main, pid) and ps.excused_in_hall())
check("B12 ...the table is not sat into a talk he is not in",
      main._council_absorb() == [] and not main.active_parley_members)
drive(None, limit=4, until=lambda: len(pending_keys()) > _n12)
check("B12 ...and the table goes on with its business while he watches",
      len(pending_keys()) > _n12, f"{_n12} -> {len(pending_keys())}")
_dec12 = list(ps.formal_decided())
r12 = main.council_convene(None)
check("B12 'take your seat' REJOINS the live sitting, never re-seats it",
      r12.get("rejoined") is True and ps.formal_state().get("ev_id") == EV12
      and list(ps.formal_decided()) == _dec12 and bool(ps.absent_cursor()),
      str(r12)[:200])
check("B12 ...the excusal ends, he attended, he and the table are in one talk",
      ps.formal_excused_at() is None and not ps.formal_absentia()
      and pid in main.active_parley_members
      and set(SEATED) <= set(main.active_parley_members)
      and ps.lord_at_board(main, pid))
main.council_adjourn()
check("B12 he rises it himself", not ps.formal_live())
main.active_parley_members.clear()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")

print("\n--- B13: away, a jump, a day's skip: the mechanical close ---")
_away = rows("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
             "RETURN l.id ORDER BY l.id")
_away = [r[0] for r in _away if ie.fort_of_room(conn, r[0]) != fort]
if _away:
    clean_agenda()
    reset_pipeline()
    MIDS = table_three()
    EV13, ABS13 = mint_only()
    set_abs(ABS13 - cs.CALL_LEAD_MIN)
    cs.on_tick(conn, fort, locations)
    locations[pid] = _away[0]
    set_abs(ABS13 + cs.ABSENT_CUTOFF_MIN + 10)
    cs.on_tick(conn, fort, locations)
    _st13, _det13 = ev_row(EV13)
    check("B13 the lord away from the castle: closed headless, never opened live",
          _st13 == "resolved" and not ps.formal_live()
          and (_det13.get("resolution") or {}).get("in_absentia") is True)
    check("B13 ...its advice filed mechanically",
          len(pending_keys()) >= 1
          and all(r.get("by") == "mechanical" for r in pending_keys().values()))
    locations[pid] = OTHER
else:
    print("  (no place outside the fort: the away case is not checked)")
clean_agenda()
reset_pipeline()
MIDS = table_three()
EV13b, ABS13b = mint_only()
locations[pid] = OTHER
set_abs(ABS13b - cs.CALL_LEAD_MIN)
cs.on_tick(conn, fort, locations)
set_abs(ABS13b + cs.COUNCIL_DURATION_MIN + 10)
cs.on_tick(conn, fort, locations)
check("B13 a jump past the sitting's whole span: closed headless",
      ev_row(EV13b)[0] == "resolved" and not ps.formal_live())
clean_agenda()
EV13c, ABS13c = mint_only()
set_abs(ABS13c - cs.CALL_LEAD_MIN)
cs.on_tick(conn, fort, locations)
set_abs(ABS13c + cs.ABSENT_CUTOFF_MIN + 10)
cs.LONG_SKIP["on"] = True
try:
    cs.on_tick(conn, fort, locations)
finally:
    cs.LONG_SKIP["on"] = False
check("B13 a day's skip running through it: closed headless",
      ev_row(EV13c)[0] == "resolved" and not ps.formal_live())

print("\n--- B14: a short wait stops at the call ---")
clean_agenda()
reset_pipeline()
EV14, ABS14 = mint_only()
locations[pid] = OTHER
for c in SEATED:
    locations[c] = OTHER
set_abs(ABS14 - cs.CALL_LEAD_MIN - 60)
r14 = tick_engine.post_tick(tick_engine.TickRequest(minutes=180, skip_idle=True))
check("B14 a three-hour wait lands ON the call",
      de.now_abs(conn) == ABS14 - cs.CALL_LEAD_MIN, str(de.now_abs(conn) - ABS14))
check("B14 ...with the notice that the table will sit without him",
      any("the council is called" in e and "sit without you" in e
          for e in (r14.get("events") or [])), str(r14.get("events"))[:300])
check("B14 ...and the table IS called on the landing minute",
      ev_row(EV14)[1].get("called") == ABS14 - cs.CALL_LEAD_MIN)
r14b = tick_engine.post_tick(tick_engine.TickRequest(minutes=60, skip_idle=True))
check("B14 a second wait is not cut again",
      de.now_abs(conn) == ABS14 + cs.ABSENT_CUTOFF_MIN
      and not any("the council is called" in e for e in (r14b.get("events") or [])),
      str(de.now_abs(conn) - ABS14))
check("B14 ...it lands on the half hour, and the table sits live without him",
      ps.formal_is_council() and ps.formal_state().get("ev_id") == EV14
      and ps.formal_absentia())
_c14 = cs.call_within(conn, fort, ABS14 + 5, 600)
check("B14 a table already called never stops a wait again",
      _c14 is None or _c14.get("ev_id") != EV14)
main._rise_the_sitting(lord_present=False)
check("B14 (it rises)", not ps.formal_live())
for c in SEATED:
    locations[c] = HALL_ID
locations[pid] = HALL_ID

print("\n--- B15: a night's wait into a council day stops at its call ---")
clean_agenda()
reset_pipeline()
D15 = council_days[_day_i[0]]
_day_i[0] += 1
EV15 = cs.event_id(fort, D15)
ABS15 = cs.sitting_abs(D15)
if rows("MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": EV15}):
    print("  (the day was already on the calendar: the overnight case is not checked)")
else:
    locations[pid] = OTHER
    for c in SEATED:
        locations[c] = OTHER
    set_abs(D15.toordinal() * 1440 - 120)       # 22:00 the evening before
    r15 = tick_engine.post_tick(tick_engine.TickRequest(minutes=720, skip_idle=True))
    check("B15 a twelve-hour wait from the evening before lands ON the call",
          de.now_abs(conn) == ABS15 - cs.CALL_LEAD_MIN,
          str(de.now_abs(conn) - ABS15))
    check("B15 ...with the notice, and the table called on the landing minute",
          any("the council is called" in e for e in (r15.get("events") or []))
          and ev_row(EV15)[1].get("called") == ABS15 - cs.CALL_LEAD_MIN,
          str(r15.get("events"))[:300])
    check("B15 ...the sitting keeps its own hour", rows(
        "MATCH (e:EventNode {id: $id}) RETURN e.abs_minute",
        {"id": EV15})[0][0] == ABS15)
    if ps.formal_live():
        main._rise_the_sitting(lord_present=False)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'resolved'",
                 {"id": EV15})

print("\n--- B16: a table called late keeps its half hour past the span ---")
clean_agenda()
reset_pipeline()
EV16, ABS16 = mint_only()
for c in SEATED:
    locations[c] = HALL_ID
locations[pid] = OTHER
main.active_parley_members.clear()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
_late = cs.COUNCIL_DURATION_MIN - 25
set_abs(ABS16 + _late)
cs.on_tick(conn, fort, locations)
check("B16 a table not called until late in its span is called then",
      ev_row(EV16)[1].get("called") == ABS16 + _late, str(ev_row(EV16)[1].get("called")))
set_abs(ABS16 + cs.COUNCIL_DURATION_MIN)
cs.on_tick(conn, fort, locations)
check("B16 the span's end comes inside his half hour: NOT closed headless",
      ev_row(EV16)[0] == "scheduled" and not ps.formal_live())
T16 = ABS16 + _late + cs.ABSENT_CUTOFF_MIN
set_abs(T16)
cs.on_tick(conn, fort, locations)
check("B16 the half hour out: it sits live, its span running from the call",
      ps.formal_is_council() and ps.formal_state().get("ev_id") == EV16
      and ps.formal_absentia()
      and ps.formal_state().get("ends_abs") == ABS16 + _late + cs.COUNCIL_DURATION_MIN,
      str(ps.formal_state().get("ends_abs")))
check("B16 ...and does not rise on the spot", main.council_rise_check() is None
      and ps.formal_live())

print("\n--- B17: the lord alone while the table sits: the save keeps it ---")
from db import scene_company as _scm  # noqa: E402
_snap17 = ps.formal_snapshot()
_blob17 = _scm.snapshot_scene_company(
    player_room=OTHER, parley_members=set(), follow_notes={}, player_id=pid,
    now_min=de.now_abs(conn), character_locations={pid: OTHER},
    conn=conn, formal=_snap17, parley_votes={})
check("B17 alone in a room, the company snapshot still carries the register",
      bool(_blob17) and (json.loads(_blob17).get("formal") or {}).get("ev_id") == EV16,
      str(_blob17)[:200])
_cur17 = json.loads(json.dumps(ps.absent_cursor() or {}))
ca.end_sitting()
ps.set_formal(False)
conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": _blob17 or ""})
_scm.restore_into(conn, pid, OTHER, {pid: OTHER}, set(), {}, ie, main_module=main)
conn.execute("MATCH (g:GameState) SET g.scene_company = ''")
check("B17 ...and the reload puts the sitting back: absent, excused, its cursor",
      ps.formal_is_council() and ps.formal_state().get("ev_id") == EV16
      and ps.formal_absentia() and ps.formal_excused_at() is not None
      and (ps.absent_cursor() or {}).get("stage") == _cur17.get("stage"))
check("B17 with no sitting and nobody by him, nothing is saved",
      _scm.snapshot_scene_company(
          player_room=OTHER, parley_members=set(), follow_notes={},
          player_id=pid, now_min=0, character_locations={pid: OTHER},
          conn=conn, formal=None) is None)

print("\n--- B18/B19: his private talk while the table sits without him ---")
_alive = [r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                             "RETURN c.id ORDER BY c.id")]
_x = next((c for c in _alive if c != pid and c not in SEATED), None)
if _x is None:
    print("  (no soul off the table to talk with: B18/B19 not checked)")
else:
    _orig_stm = main.write_scene_stm
    _stm = []
    main.write_scene_stm = lambda cid, *a, **k: _stm.append(cid)
    try:
        locations[_x] = OTHER
        main.active_parley_members.clear()
        main.active_parley_members.update({pid, _x})
        main.summarized_characters.discard(_x)
        main.witnessed_history[_x] = [("Lord", "a"), ("Her", "b"), ("Lord", "c")]
        main.check_and_summarize_leavers([])
        check("B18 a soul leaving his private talk elsewhere keeps its record",
              _x in _stm, str(_stm))
    finally:
        main.write_scene_stm = _orig_stm
        main.witnessed_history.pop(_x, None)
        main.summarized_characters.discard(_x)
    _orig_rk = main.fire_reckoning
    _rk = []
    main.fire_reckoning = lambda *a, **k: _rk.append(k.get("tag"))
    try:
        locations[pid] = HALL_ID
        locations[_x] = HALL_ID
        main.active_parley_members.clear()
        main.active_parley_members.update({pid, _x})
        _ex19 = ps.formal_excused_at()
        set_abs(de.now_abs(conn) + 7)
        r19 = main.post_parley_leave()
        check("B19 leave of a private talk in the hall closes THAT talk, reckoned",
              not r19.get("excused") and "reckoning/leave" in _rk
              and not main.active_parley_members, f"{r19} {_rk}")
        check("B19 ...the table sits on, his excusal untouched",
              ps.formal_live() and ps.formal_excused_at() == _ex19
              and not ps.lord_at_board(main, pid))
    finally:
        main.fire_reckoning = _orig_rk
        locations[_x] = OTHER
main._rise_the_sitting(lord_present=False)
check("B16 (it rises)", not ps.formal_live())
main.active_parley_members.clear()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
for c in SEATED:
    locations[c] = HALL_ID
locations[pid] = HALL_ID

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
