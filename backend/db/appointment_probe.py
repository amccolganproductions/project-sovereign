"""
Appointment probe (calendar epic P3) - the lord's meeting, end to end, offline.

THE LAWS UNDER TEST
-------------------
  CREATE   - the EventNode names every string column (Kuzu law 10); a bound
             servant answers yes at once with no note; a non-servant gets an
             idle summons note kind 'appointment' carrying the appointment id.
  THE ASK  - the summons lane's understudy decides it (salt appt|<id>), the
             answer reaches appointment_engine.on_answer and NEVER
             errand_engine.on_summons_decided; no event is appended; the
             answer is hidden until word_at.
  THE CALL - call_due issues the HOLD (order) and the LEGS together, at
             abs-30 and not before; the undecided are force-settled at the
             hour; a soul under another order is skipped and noted.
  THE HOUR - /api/room reports the gathering, and with the lord in the venue
             at the hour the parley is seeded with EVERY attendee present;
             late arrivals join; the talk closing resolves it.
  LAPSE    - a lord who never came: the attendee who came keeps a memory and
             loses 3 regard; the node lapses; cancel lifts the orders.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe appointment_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import move_engine  # noqa: E402
from db import appointment_engine as ae  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import errand_engine as ee  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import door_locks  # noqa: E402
import json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name, flush=True)


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock(minute):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute)})


def memories_of(cid):
    return [str(r[0]) for r in rows(
        "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
        "RETURN m.subjective_summary", {"id": cid}) if r[0]]


def node(aid):
    return ae._node(conn, aid)


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort = noble_travel._fort_of(pid)
keep_rows = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
                 {"f": fort})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0])
main.travel_to_room(main.TravelRequest(room_id=keep_id))

# ---- the rooms: a venue (not barred), and two others for the cast ----------
room_rows = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)"
                 " WHERE r.type = 'Room' RETURN r.id, r.name, r.blob "
                 "ORDER BY r.id", {"s": keep_id})
plain = []
for rid, rname, rblob in room_rows:
    role = (json.loads(rblob or "{}") or {}).get("room_role") or ""
    if role in ("great_hall", "chapel", "kitchen", "buttery", "pantry",
                "servery", "council"):
        plain.append((rid, rname, role))
hall = next((r for r in plain if r[2] == "great_hall"), plain[0])
others = [r for r in plain if r[0] != hall[0]]
R_HALL, R_A, R_B = hall[0], others[0][0], others[1][0]
check("fixture: a hall and two other rooms in the keep",
      bool(R_HALL and R_A and R_B))

move_engine.place_player(R_HALL)
set_clock(10 * 60)                       # 10:00
now = de.now_abs(conn)
today = de.date_of_abs(now)

# ---- the cast --------------------------------------------------------------
import datetime as _dt  # noqa: E402
from db import clergy_gen as _cg  # noqa: E402
from db import generate_on_demand as _god  # noqa: E402
from db import placeholder_generator as _pg  # noqa: E402
from db import valet_engine  # noqa: E402

# GameState.orders_state is a lazy column added on first order write; ensure it
# exists on an unplayed world before clearing any stale orders.
oe.ensure_schema(conn)
conn.execute("MATCH (g:GameState) SET g.orders_state = ''")

# Ensure the seat county's town has its public structures/rooms materialized on
# an unplayed world copy so list_venues offers group == 'town' public houses.
_county = _cg._county_above(conn, R_HALL)
_town = _cg._county_town(conn, _county) if _county else None
if _town and not any(v.get("group") == "town" for v in ae.list_venues(conn)):
    _god.ensure_settlement_layout(conn, _town[0])

page = hg.ensure_page(conn, fort, pid)
councillors = {r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p RETURN c.id",
    {"p": pid})}


def _free_candidates():
    _rost = de._load_roster(conn, fort)
    _pool = sorted([m for m in _rost if not m.get("is_placeholder")
                    and m["cid"] not in ({pid, page} | councillors)
                    and not m.get("is_player")
                    and not ie.is_infant(m.get("age"))],
                   key=lambda m: m["cid"])
    if len(_pool) < 4:
        _pool += sorted([m for m in _rost if m["cid"] in councillors
                         and not ie.is_infant(m.get("age"))],
                        key=lambda m: m["cid"])
    _bnd = valet_engine.bound_servants_of(conn, [m["cid"] for m in _pool], pid)
    _rls = {m["cid"]: list((rows("MATCH (c:Character {id: $i}) RETURN c.roles",
                                 {"i": m["cid"]}) or [[[]]])[0][0] or [])
            for m in _pool}
    _fr = [m for m in _pool if m["cid"] not in _bnd
           and not ae._is_guard(_rls[m["cid"]])]
    return _fr, _pool


# The cast must be souls who may SAY no: a bound servant of the lord or a
# guard obeys a summons (appointment_engine.list_invitees 'obeys'), so on an
# unplayed keep whose only named folk are bound staff/guards we mint enough
# free adult residents at the keep to fill N1..N4 without weakening any check.
_free, cands = _free_candidates()
if len(_free) < 4:
    _dob = today - _dt.timedelta(days=28 * 365)
    for _idx, (_nm, _gn) in enumerate((
        ("Aldred Fletcher", "Male"),
        ("Beatrice Weaver", "Female"),
        ("Cuthbert Dyer", "Male"),
        ("Edith Chandler", "Female"),
    )):
        _cid = f"ch_appt_probe_{_idx}"
        if not rows("MATCH (c:Character {id: $i}) RETURN c.id", {"i": _cid}):
            _pg.insert_placeholder_char(
                conn, _cid, _nm, _dob, _gn, is_noble=False, roles=["Resident"]
            )
        conn.execute(
            "MATCH (c:Character {id: $i}) "
            "SET c.is_placeholder = false, c.home_id = $f",
            {"i": _cid, "f": fort},
        )
        move_engine._write_both(_cid, R_A)
    _free, cands = _free_candidates()

cands = _free + [m for m in cands if m not in _free]
N1, N2, N3, N4 = (cands[0]["cid"], cands[1]["cid"], cands[2]["cid"],
                  cands[3]["cid"])
for c in (page, N1, N2, N3, N4):
    move_engine._write_both(c, R_A)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "WHERE NOT (a)-[:HAS_MET]-(b) CREATE (a)-[:HAS_MET]->(b)",
                 {"a": pid, "b": c})
    ie._notes.pop(c, None)
# warm N1 (will say yes), cold N2 (will say no)
for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
    de._bump_edge(conn, N1, pid, t, 200)
    de._bump_edge(conn, N2, pid, t, -200)

# ---------------------------------------------------------------------------
print("\n--- VENUES & INVITEES ---")
# ---------------------------------------------------------------------------
venues = ae.list_venues(conn)
vids = {v["id"] for v in venues}
check("venues: the hall the lord stands in is a venue", R_HALL in vids)
barred = []
for v in venues:
    if v["kind"] != "room":
        continue
    b = json.loads(rows("MATCH (r:LocationNode {id: $i}) RETURN r.blob",
                        {"i": v["id"]})[0][0] or "{}")
    if (b.get("room_role") in door_locks.BARRED_KINDS) and not v["own"]:
        barred.append(v["name"])
check(f"venues: no barred chamber that is not the lord's own ({barred})",
      not barred)
check("venues: a barred gaol/stair is never offered",
      not any(v["name"] in ("Gaol", "Stairs") for v in venues))
check("venues: the seat town's public houses are offered",
      any(v["group"] == "town" for v in venues))
inv = ae.list_invitees(conn)
iids = {i["id"] for i in inv}
check("invitees: the cast he knows and stands with is listed",
      {page, N1, N2, N3, N4} <= iids)
check("invitees: the lord's page is marked as obeying",
      next(i for i in inv if i["id"] == page)["obeys"] is True)
check("invitees: a stranger-turned-acquaintance is not marked obeying",
      next(i for i in inv if i["id"] == N1)["obeys"] is False)

# ---------------------------------------------------------------------------
print("\n--- CREATE ---")
# ---------------------------------------------------------------------------
AT_MIN = 12 * 60                         # noon, two hours ahead
before_errands = len(ee._errands)
calls = {"errand": 0}
_orig_ee = ee.on_summons_decided


def _spy(*a, **k):
    calls["errand"] += 1
    return _orig_ee(*a, **k)


ee.on_summons_decided = _spy

body = ae.CreateBody(invitees=[page, N1, N2, N3], venue_id=R_HALL,
                     date=today.isoformat(), minute=AT_MIN,
                     duration_min=60, purpose="A word on the harvest.",
                     door="page")
appt = ae.create(conn, body)
aid = appt["id"]
n = node(aid)
check("create: the node stands, scheduled, at noon",
      n and n["state"] == "scheduled" and n["abs"] == now + 120)
cols = ("id", "description", "type", "fort_id", "room_id", "room_name",
        "subject_id", "target_id", "thread_id", "template_key", "state",
        "detail")
nulls = [c for c in cols if rows(
    f"MATCH (e:EventNode {{id: $i}}) WHERE e.{c} IS NULL RETURN e.id",
    {"i": aid})]
check(f"create: no string column is NULL ({nulls})", not nulls)
check("create: a bound servant answered yes at once, no note",
      n["detail"]["answers"].get(page) == "yes"
      and not (ie._notes.get(page) or {}).get("summons"))
s1 = (ie._notes.get(N1) or {}).get("summons") or {}
check("create: a non-servant has a summons note kind 'appointment' with the id",
      s1.get("kind") == "appointment" and s1["appt"]["id"] == aid)
check("create: the ask is a plain factual sentence naming where and when",
      "Great Hall" in ae.summons_ask(s1) or hall[1] in ae.summons_ask(s1))
check("create: the hall is not the council room: no clash warning",
      not appt["warnings"])
check("create: the answer is 'sent' for a soul who has not decided",
      next(i for i in appt["invitees"] if i["cid"] == N1)["answer"] == "sent")
# SHE KNOWS FROM THE MOMENT SHE SAYS YES (2026-10-11): asked about the
# meeting before the call, a soul who agreed must know the day and hour.
_pf = ae.attendee_facts(conn, page, now)
_pl = ae.attendee_line(_pf)
check("facts: a yes knows the meeting while it is still only scheduled",
      bool(_pf) and _pf["state"] == "scheduled" and _pf["day_words"] == "today"
      and "AN APPOINTMENT YOU KEEP" in _pl and "today at" in _pl)
check("facts: a soul who has not answered carries no appointment line",
      ae.attendee_line(ae.attendee_facts(conn, N1, now)) == "")
check("facts: day words name tomorrow, a weekday, and a far date",
      ae.day_words(now + 1440, now) == "tomorrow"
      and ae.day_words(now + 3 * 1440, now).startswith("on ")
      and " of " in ae.day_words(now + 10 * 1440, now))

# refusals
def refused(**kw):
    try:
        ae.create(conn, ae.CreateBody(**{**body.model_dump(), **kw}))
    except Exception as exc:
        return getattr(exc, "detail", {}).get("reason") if hasattr(
            exc, "detail") else str(exc)
    return None


check("create: the past is refused",
      refused(minute=9 * 60) == "past")
check("create: more than 28 days is refused",
      refused(date=de.date_of_abs(now + 30 * 1440).isoformat()) == "too_far")
check("create: the household night is refused",
      refused(minute=(3 * 60), date=de.date_of_abs(now + 1440).isoformat())
      == "household_night")
check("create: a venue off the list is refused",
      refused(venue_id="loc_nowhere") == "bad_venue")
check("create: an invitee not in reach is refused",
      refused(invitees=["nobody_here"]) == "bad_invitee")

# clash warning: a councillor across a Monday sitting
mon = now // 1440
while de.date_of_abs(mon * 1440).weekday() != 0 or mon * 1440 <= now:
    mon += 1
council_room = next((v for v in venues if v.get("council")), None)
if council_room:
    w = ae.create(conn, ae.CreateBody(
        invitees=[N3], venue_id=council_room["id"],
        date=de.date_of_abs(mon * 1440).isoformat(), minute=9 * 60 + 30,
        duration_min=60))
    check("clash: the council room across a sitting is warned, not refused",
          any(x["kind"] == "council_room" for x in w["warnings"]))
    ae.cancel(conn, w["id"])
    ie._notes.get(N3, {}).pop("summons", None)
    # restore the real ask for N3 below
    ie._note(N3)["summons"] = dict(s1, appt=dict(s1["appt"]))

# ---------------------------------------------------------------------------
print("\n--- THE ASK (the summons lane) ---")
# ---------------------------------------------------------------------------
# N3 stays undecided: withdraw its ask so the pump never answers it.
ie._notes[N3].pop("summons", None)
events = []
ie._pulse_tick["n"] += 0
base = 600
for i in range(6):
    set_clock(base + i + 1)
    ie.pump(conn, fort, main.character_locations, de._load_roster(conn, fort),
            pid, events, None, dispatch=True)
n = node(aid)
det = n["detail"]
check("ask: warm N1 said yes through the lane's understudy",
      det["answers"].get(N1) == "yes")
check("ask: cold N2 said no", det["answers"].get(N2) == "no")
check("ask: the errand engine was NEVER reached", calls["errand"] == 0
      and len(ee._errands) == before_errands)
check("ask: the lord holds no refusal memory (errand path untouched)",
      not any("refused" in m.lower() for m in memories_of(pid)))
check("ask: no line was canned", not det["answer_lines"].get(N1)
      and not det["answer_lines"].get(N2))
a_at, w_at = det["answered_at"][N1], det["word_at"][N1]
check("ask: word_at lies after the answer (a journey, not a toast)",
      w_at >= a_at + 2)
v_early = ae._view(conn, n, a_at)
v_late = ae._view(conn, n, w_at)
check("ask: the answer is hidden until word_at",
      next(i for i in v_early["invitees"] if i["cid"] == N1)["answer"] == "sent"
      and next(i for i in v_late["invitees"] if i["cid"] == N1)["answer"]
      == "yes")
check("ask: no event was appended to the feed",
      not any("appoint" in str(e).lower() or "meeting" in str(e).lower()
              for e in events))
check("ask: N1's note was claimed", not (ie._notes.get(N1) or {}).get("summons"))

# a decision of kind 'appointment' reaches on_answer, and only on_answer
seen = []
_orig_oa = ae.on_answer
ae.on_answer = lambda *a, **k: seen.append(a) or True
dec = {"intent": "summons_react", "accept": True, "line": None,
       "errand_id": None, "kind": "appointment", "appt_id": aid,
       "doing": None, "again_min": 30}
ie._execute(conn, fort, {"cid": N4, "name": "x", "intent": "summons_react",
                         "fort_id": fort, "now_min": 600}, dec,
            main.character_locations, pid, [])
ae.on_answer = _orig_oa
check("route: summons_react kind 'appointment' reached on_answer",
      len(seen) == 1 and seen[0][1] == aid and seen[0][2] == N4)
check("route: ...and NOT errand_engine", calls["errand"] == 0)
check("route: ...with a first-person doing line", bool(dec.get("doing")))

# ---------------------------------------------------------------------------
print("\n--- THE CALL (abs-30) ---")
# ---------------------------------------------------------------------------
set_clock(11 * 60)                       # 11:00 - an hour before: too early
r = ae.call_due(conn, de.now_abs(conn))
check("call: nothing is issued before abs-30",
      not oe.active_order(conn, N1, de.now_abs(conn))
      and not (ie._notes.get(N1) or {}).get("goto")
      and node(aid)["state"] == "scheduled")
set_clock(11 * 60 + 30)                  # 11:30 - the call
nowc = de.now_abs(conn)
ae.call_due(conn, nowc)
n = node(aid)
o1 = oe.active_order(conn, N1, nowc)
check("call: state is gathering",  n["state"] == "gathering")
check("call: yes-sayers hold a goto order to the venue",
      bool(o1) and o1.get("room") == R_HALL and o1.get("kind") == "goto"
      and (oe.active_order(conn, page, nowc) or {}).get("room") == R_HALL)
walking = lambda c: bool((ie._notes.get(c) or {}).get("goto")) \
    or main.character_locations.get(c) == R_HALL
check("call: ...and the LEGS (a walk begun, or already there)",
      walking(N1) and walking(page))
check("call: the order outlasts the hour and the grace",
      o1["until"] >= n["abs"] + n["dur"] + ae.APPT_GRACE_MIN)
check("call: the no-sayer is not sent for", not oe.active_order(conn, N2, nowc)
      and N2 not in n["detail"]["called"])
check("call: the called are recorded", {N1, page} <= set(n["detail"]["called"]))

# a soul under another order is skipped and noted
oe.give_order(conn, N4, "goto", R_B, "elsewhere", 120, nowc, by_cid=None)
n4 = node(aid)
d4 = n4["detail"]
d4["invitees"].append(N4)
d4["answers"][N4] = "yes"
d4["word_at"][N4] = nowc
d4["answered_at"][N4] = nowc
ae._save_detail(conn, aid, d4)
ae.call_due(conn, nowc)
d4 = node(aid)["detail"]
check("call: a soul under another order is skipped and the node says so",
      N4 not in d4["called"] and d4["skipped"].get(N4) == "under another order"
      and (oe.active_order(conn, N4, nowc) or {}).get("room") == R_B)
oe.clear(conn, N4)

check("call: the order's `by` is the lord (keeping his word, not the council's)",
      o1.get("by") == pid)
# her OWN resolve (a self-order) gives way to the lord's meeting
oe.give_order(conn, N4, "goto", R_B, "elsewhere", 120, nowc, by_cid=N4)
d4 = node(aid)["detail"]
d4.get("skipped", {}).pop(N4, None)
ae._save_detail(conn, aid, d4)
ae.call_due(conn, nowc)
d4 = node(aid)["detail"]
check("call: a soul under her OWN self-order IS called",
      N4 in d4["called"] and N4 not in (d4.get("skipped") or {})
      and (oe.active_order(conn, N4, nowc) or {}).get("room") == R_HALL
      and (oe.active_order(conn, N4, nowc) or {}).get("by") == pid)
oe.clear(conn, N4)
d4["called"].pop(N4, None)
d4["answers"][N4] = "no"
ae._save_detail(conn, aid, d4)

# ---------------------------------------------------------------------------
print("\n--- THE HOUR ---")
# ---------------------------------------------------------------------------
set_clock(12 * 60)
nowh = de.now_abs(conn)
ae.call_due(conn, nowh)
d = node(aid)["detail"]
check("hour: the undecided are force-settled by the die",
      d["answers"].get(N3) in ("yes", "no"))
check("hour: the force-settled answer is known at once",
      d["word_at"][N3] <= nowh)
if d["answers"].get(N3) == "yes":
    check("hour: a late yes is sent for too", N3 in d["called"])

# ---------------------------------------------------------------------------
print("\n--- /api/room: THE GATHERING AND THE OPENING ---")
# ---------------------------------------------------------------------------
# everyone who said yes is in the hall; the lord is there; no parley is open
yes_c = [c for c in (page, N1, N3, N4) if d["answers"].get(c) == "yes"
         or c in (page, N1)]
for c in (page, N1):
    move_engine._write_both(c, R_HALL)
main.active_parley_members.clear()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'exploration'")
move_engine.place_player(R_HALL)
set_clock(12 * 60 + 2)
rp = main.get_room_details()
ap = rp.get("appointment")
check("room: the payload carries an appointment field", bool(ap))
check("room: ...here, with its venue and the attendees present",
      bool(ap) and ap["here"] is True and ap["venue"]["id"] == R_HALL
      and {a["cid"] for a in ap["attendees"]} >= {page, N1})
check("room: the meeting OPENED (state open)",
      node(aid)["state"] == "open")
check("room: the parley holds the lord and EVERY attendee present",
      {pid, page, N1} <= set(main.active_parley_members))
ee_ev = rp.get("entry_event") or {}
check("room: an entry event opens the dialogue panel, with NO opening line",
      ee_ev.get("appointment") is True and not ee_ev.get("speech")
      and not ee_ev.get("action"))
check("room: current_mode is parley",
      rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "parley")
# a late arrival joins through _admit_to_parley
if d["answers"].get(N3) == "yes":
    move_engine._write_both(N3, R_HALL)
    rp = main.get_room_details()
    check("room: a late arrival is admitted to the open talk",
          N3 in main.active_parley_members)
facts = ae.attendee_facts(conn, N1, de.now_abs(conn))
check("facts: an attendee knows who asked, where, and who else",
      bool(facts) and facts["lord_id"] == pid and facts["venue"] == hall[1]
      and facts["purpose"] == "A word on the harvest."
      and any(facts["others"]))
# the talk closes -> the meeting is resolved
main.active_parley_members.clear()
rp = main.get_room_details()
check("room: when the parley closes the meeting resolves",
      node(aid)["state"] == "resolved")
check("room: ...and the orders are lifted",
      not oe.active_order(conn, N1, de.now_abs(conn)))

# ---------------------------------------------------------------------------
print("\n--- THE NO-SHOW ---")
# ---------------------------------------------------------------------------
set_clock(13 * 60)
move_engine.place_player(R_B)
main.active_parley_members.clear()
for c in (N1, page):
    move_engine._write_both(c, R_A)
    ie._notes.pop(c, None)
now2 = de.now_abs(conn)
a2 = ae.create(conn, ae.CreateBody(invitees=[page, N1], venue_id=R_HALL,
                                   date=today.isoformat(), minute=14 * 60 + 30,
                                   duration_min=60, door="desk"))["id"]
ae.on_answer(conn, a2, N1, True, None, now2, main.character_locations)
ie._notes.get(N1, {}).pop("summons", None)
set_clock(14 * 60)
ae.call_due(conn, de.now_abs(conn))
move_engine._write_both(N1, R_HALL)            # she comes; the lord does not
op0 = ie._rel_score(conn, N1, pid, "OPINION_OF")
set_clock(14 * 60 + 30)
ae.call_due(conn, de.now_abs(conn))
set_clock(15 * 60 + 2)
ae.call_due(conn, de.now_abs(conn))
n2 = node(a2)
check("noshow: the grace passes and the node lapses", n2["state"] == "lapsed")
check("noshow: the attendee who came keeps a memory of it",
      any("did not come" in m for m in memories_of(N1)))
check("noshow: her regard for the lord falls by 3",
      ie._rel_score(conn, N1, pid, "OPINION_OF") == op0 - 3)
check("noshow: her order is lifted",
      not oe.active_order(conn, N1, de.now_abs(conn)))
check("noshow: the servant who obeyed was not penalised (never arrived)",
      page not in n2["detail"].get("noshow", []))

# ---------------------------------------------------------------------------
print("\n--- CANCEL ---")
# ---------------------------------------------------------------------------
set_clock(16 * 60)
now3 = de.now_abs(conn)
a3 = ae.create(conn, ae.CreateBody(invitees=[page], venue_id=R_HALL,
                                   date=today.isoformat(), minute=16 * 60 + 40,
                                   duration_min=60))["id"]
move_engine._write_both(page, R_A)
set_clock(16 * 60 + 15)
now3 = de.now_abs(conn)
ae.call_due(conn, now3)
check("cancel: the servant was sent for",
      (oe.active_order(conn, page, now3) or {}).get("room") == R_HALL)
ae.cancel(conn, a3)
check("cancel: the node is cancelled", node(a3)["state"] == "cancelled")
check("cancel: the orders are lifted",
      not oe.active_order(conn, page, now3))
lst = [a["id"] for a in
       ae.api_list()["appointments"]]
check("list: the lord's meetings are listed", {aid, a2, a3} <= set(lst))

print("\n--- room_view: the meeting HERE, not the first in the world ---")
set_clock(16 * 60 + 55)
move_engine.place_player(R_HALL)
now4 = de.now_abs(conn)
a_far = ae.create(conn, ae.CreateBody(invitees=[N1], venue_id=R_B,
                                      date=today.isoformat(), minute=17 * 60 + 20,
                                      duration_min=60))["id"]
a_here = ae.create(conn, ae.CreateBody(invitees=[page], venue_id=R_HALL,
                                       date=today.isoformat(), minute=17 * 60 + 20,
                                       duration_min=60))["id"]
for _a in (a_far, a_here):
    ae._set_state(conn, _a, "gathering")
for _order in ([a_far, a_here], [a_here, a_far]):
    pay, _seed, _late = ae.room_view(conn, R_HALL, main.character_locations,
                                     now4, set())
    check("room_view: with two live meetings it returns the one HERE",
          bool(pay) and pay["id"] == a_here and pay["here"] is True)
pay, _s, _l = ae.room_view(conn, R_A, main.character_locations, now4, set())
check("room_view: a room with no meeting gets none",
      pay is None)
ae.cancel(conn, a_far)
ae.cancel(conn, a_here)

# ---------------------------------------------------------------------------
print("\n--- OUTDOORS (P3.4): grounds venues, embedded castle, town call, parley beat ---")
# ---------------------------------------------------------------------------
from db import location_chain  # noqa: E402

move_engine.place_player(fort)
v_grounds = ae.list_venues(conn)
check("outdoors: venues from the castle grounds list the keep's rooms",
      R_HALL in {v["id"] for v in v_grounds}
      and any(v["id"] == R_HALL and v["group"] == "here" for v in v_grounds))
move_engine._write_both(N1, R_A)
check("outdoors: invitees from the castle grounds still include folk in the keep",
      N1 in {i["id"] for i in ae.list_invitees(conn)})

# Embedded-castle invitee: use a real castle_link pair if present, else stub one on the copy.
_all_towns = [r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id")]
_emb = None
for _t in _all_towns:
    _lk = move_engine.castle_link(_t)
    if _lk and _lk.get("town_id") == _t and _lk.get("fort_id") and _lk["fort_id"] != _t:
        _emb = (_t, _lk["fort_id"])
        break
_orig_cl = None
if _emb is None and _all_towns:
    _emb = (_all_towns[0], fort)
    _orig_cl = move_engine.castle_link
    move_engine.castle_link = lambda n: (
        {"town_id": _emb[0], "fort_id": _emb[1], "feat": {}}
        if n in _emb else _orig_cl(n))
if _emb:
    try:
        move_engine.place_player(_emb[0])
        move_engine._write_both(N1, _emb[1])
        check("outdoors: an embedded-castle invitee is listed from the town",
              N1 in {i["id"] for i in ae.list_invitees(conn)})
        move_engine.place_player(_emb[1])
        move_engine._write_both(N1, _emb[0])
        check("outdoors: a town invitee is listed from its embedded castle",
              N1 in {i["id"] for i in ae.list_invitees(conn)})
    finally:
        if _orig_cl is not None:
            move_engine.castle_link = _orig_cl

# Town venue's _call_one passes the settlement id (not '') as fort to send_to.
town_v = next((v for v in venues if v.get("group") == "town"), None)
town_sid = location_chain.place_of_location(conn, town_v["id"]) if town_v else None
if town_v and town_sid:
    set_clock(17 * 60)
    now_tv = de.now_abs(conn)
    move_engine.place_player(town_sid)
    move_engine._write_both(page, town_sid)
    oe.clear(conn, page)
    ie._notes.pop(page, None)
    a_town = ae.create(conn, ae.CreateBody(
        invitees=[page], venue_id=town_v["id"],
        date=today.isoformat(), minute=17 * 60 + 30, duration_min=60))["id"]
    sent_forts = []
    _orig_send_to = ie.send_to

    def _spy_send_to(c_, fort_id_, *a, **kw):
        sent_forts.append(fort_id_)
        return _orig_send_to(c_, fort_id_, *a, **kw)

    ie.send_to = _spy_send_to
    try:
        ae._call_one(conn, ae._node(conn, a_town), page, now_tv, main.character_locations)
    finally:
        ie.send_to = _orig_send_to
        ae.cancel(conn, a_town)
    check("outdoors: a town venue's call passes the settlement as fort",
          sent_forts == [town_sid])

# main.note_parley_beat: files to session_history and witnessed_history for live members only.
main.active_parley_members.clear()
check("parley_beat: no-op when no talk is live",
      main.note_parley_beat("Lord", "*beat*") is False)
main.active_parley_members.update({pid, N1})
_sh_len = len(main.session_history)
_wh_len = len(main.witnessed_history.get(N1, []))
_pid_wh_len = len(main.witnessed_history.get(pid, []))
_filed = main.note_parley_beat("Lord", "*beat*")
check("parley_beat: appends to session_history and live member witnessed_history",
      _filed is True
      and len(main.session_history) == _sh_len + 1
      and str(main.session_history[-1][1]) == "*beat*"
      and len(main.witnessed_history.get(N1, [])) == _wh_len + 1
      and str(main.witnessed_history[N1][-1][1]) == "*beat*"
      and len(main.witnessed_history.get(pid, [])) == _pid_wh_len)
main.active_parley_members.clear()

ee.on_summons_decided = _orig_ee

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("FAILED: " + f)
sys.exit(1 if FAILED else 0)
