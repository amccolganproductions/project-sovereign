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


# ===========================================================================
print("\n--- A2: the lord never comes ---")
# ===========================================================================
EV1, ABS1 = mint(FUT[0])
check("A2 a sitting is on the calendar, scheduled",
      sitting_row(EV1)[0] == "scheduled")
check("A2 nothing has been held today yet",
      cs.last_held(conn, fort, ABS1 - 40) is None)

# The gathering: the table is called (its summons are standing orders on the
# hall) and the page is sent to tell the lord, who is elsewhere in the keep.
main.character_locations[pid] = OTHER
set_abs(ABS1 - cs.CALL_LEAD_MIN)
called = cs.call_the_table(conn, fort, ABS1 - cs.CALL_LEAD_MIN,
                           locations=main.character_locations)
check("A2 the calendar calls the table", bool(called))
check("A2 the summons stand as orders on the hall", len(hall_orders()) >= 1)
set_abs(ABS1 + 1)
wd._council_word(conn, pid, main.character_locations, ABS1 + 1)
_, det = sitting_row(EV1)
check("A2 the page is sent with the council word (pending)",
      (det.get("word") or {}).get("kind") == "council"
      and (det.get("word") or {}).get("state") == "pending")

# Inside the cutoff the table still waits.
set_abs(ABS1 + cs.ABSENT_CUTOFF_MIN - 1)
cs.on_tick(conn, fort)
check("A2 a lord 29 minutes late still finds the table sitting",
      sitting_row(EV1)[0] == "scheduled")

# A lord standing in the hall keeps the sitting open (he may take his seat).
main.character_locations[pid] = HALL_ID
set_abs(ABS1 + cs.ABSENT_CUTOFF_MIN + 5)
cs.on_tick(conn, fort)
check("A2 ...and one standing in the hall past the cutoff is never closed on",
      sitting_row(EV1)[0] == "scheduled")
# ...nor is a live register (the lord is sitting).
main.character_locations[pid] = OTHER
ps.set_formal(True, chair_id="ch_x", ev_id="evc_other", ends_abs=ABS1 + 120,
              seated=SEATED, room_id=HALL_ID)
cs.on_tick(conn, fort)
check("A2 a live sitting skips the no-show close entirely",
      sitting_row(EV1)[0] == "scheduled")
ps.set_formal(False)

# Past the cutoff with the lord elsewhere: the table sits without him.
# (bug inbox 10-21 eve) inside its span with the lord in the keep, a no-show
# sitting now opens LIVE (council_absent_driver_probe B11); this close is the
# mechanical one, for a clock jump past the sitting's whole span.
NOW1 = ABS1 + cs.COUNCIL_DURATION_MIN + 15
set_abs(NOW1)
n_mem_before = len(rows("MATCH (m:MemoryNode) WHERE m.id STARTS WITH 'mem_will_' "
                        "RETURN m.id"))
cs.on_tick(conn, fort)
state1, det1 = sitting_row(EV1)
res1 = det1.get("resolution") or {}
check("A2 the sitting is RESOLVED", state1 == "resolved")
check("A2 ...in absentia, with the minute it rose",
      res1.get("in_absentia") is True and res1.get("closed_abs") == NOW1
      and det1.get("closed_abs") == NOW1)
words = {"carried": "carried the matter", "deferred": "put the matter off"}
# (bug inbox 10-21) a no-show whose agenda held business ADVISES on it
# (council_absent.headless_sitting): the verdict reads 'advised' and the
# account tells the advice after the same opening.
_advised1 = res1.get("verdict") == "advised"
check("A2 ...with the account the household is told",
      (res1.get("account") or "").startswith(
          "The table weighed the lord's business without the lord.")
      if _advised1 else
      res1.get("account") == f"The table {words.get(res1.get('verdict'))} "
                             f"without the lord.")
check("A2 ...the table that sat is on the record",
      sorted(res1.get("attended") or []) == sorted(
          s["cid"] for s in det1.get("seats") or []))
check("A2 the keyed die lands the same way on a replay",
      _advised1 or
      cs.dooms_without_you(conn, EV1, [{"cid": c} for c in SEATED],
                           {"cid": det1.get("chair")}, NOW1)["verdict"]
      == res1.get("verdict"))
check("A2 a no-show sitting ENACTS nothing: whatever it weighed is advice, "
      "never applied (bug inbox 10-21)",
      all(x.get("applied") is False for x in res1.get("items") or []))
check("A2 the councillors' hall orders are gone", hall_orders() == [])
check("A2 the page's summons lapsed — it cannot be carried to a risen table",
      (det1.get("word") or {}).get("state") == "lapsed")

councillor = SEATED[0]
day_ord = de.date_of_abs(NOW1).toordinal()
mem = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary, "
           "m.memory_type", {"id": f"mem_will_{councillor}_{day_ord}_{NOW1 % 1440}"})
check("A2 each councillor remembers it, short term",
      bool(mem) and mem[0][1] == "short_term"
      and mem[0][0].startswith("The lord's council sat in the ")
      and "who never came" in mem[0][0])
check("A2 ...and goes to tell him (the sitting is their subject)",
      (ie._notes.get(councillor) or {}).get("council_topic", {}).get("ev_id")
      == EV1
      and "without the lord, who never came" in
      ((ie._notes.get(councillor) or {}).get("council_topic", {})
       .get("verdict") or ""))
held_words = rows(
    "MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' "
    "RETURN e.id, e.detail")
check("A2 a page carries word to the lord (kind council_held, HERE, urgent)",
      any("without the lord and has risen" in d and '"scope": "here"' in d
          and '"state": "pending"' in d for _i, d in held_words))
# idempotent: the next tick does not re-sit it
cs.on_tick(conn, fort)
check("A2 the next tick does not sit it twice",
      len(rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' "
               "RETURN e.id")) == len(held_words))

# ===========================================================================
print("\n--- A3: everyone knows it was held ---")
# ===========================================================================
held = cs.last_held(conn, fort, NOW1)
check("A3 last_held finds the sitting that rose today",
      bool(held) and held["id"] == EV1 and held["in_absentia"] is True)
check("A3 ...in the morning's words",
      held and held["when"] == "this morning" and cs.held_when(15 * 60) ==
      "this afternoon" and cs.held_when(19 * 60) == "this evening")
check("A3 ...with the account, and the room",
      held and held["account"] == res1.get("account")
      and held["room_name"] == HALL_NAME)
check("A3 ...and not tomorrow", cs.last_held(conn, fort, NOW1 + 1440) is None)
check("A3 ...and not before it rose", cs.last_held(conn, fort, NOW1 - 1) is None)
ctx_held = {"age": 30, "council_held": {
    "when": held["when"], "room_name": held["room_name"],
    "in_absentia": True, "left_early": False, "account": held["account"]}}
msg = ir.render(ctx_held)
check("A3 the idle prompt says it sat and has risen, and that he never came",
      "has risen." in msg and "The lord never came; it sat without him." in msg
      and held["account"] in msg)
try:
    mem_m = next(m for m in roster if m["cid"] == councillor)
    ctx_real = ie._snapshot_context(conn, fort, mem_m, roster,
                                    main.character_locations, pid, NOW1)
    check("A3 the real idle snapshot carries council_held",
          bool(ctx_real.get("council_held"))
          and ctx_real["council_held"]["in_absentia"] is True)
    check("A3 ...and the real render says the council has risen",
          "has risen." in ir.render(ctx_real))
except Exception as _cx:
    check(f"A3 the real idle snapshot ran ({_cx})", False)
_main_src = open(main.__file__, encoding="utf-8").read()
check("A3 the dialogue prompt carries the held clause, before the upcoming one",
      "your lord's council sat {_held['when']}" in _main_src
      and "_council_clause = _held_clause + _council_clause" in _main_src)

# A stale backlog closes silently: no word, no memory, no sitting-by-sitting
# ceremony, and the hall of TODAY's table is not released under it.
n_held_nodes = len(rows("MATCH (e:EventNode) WHERE e.template_key = "
                        "'word_council_held' RETURN e.id"))
old_day = [d for d in (today - datetime.timedelta(days=k) for k in range(8, 30))
           if cs.is_council_day(d)][0]
EV_OLD = cs.mint_sitting(conn, fort, pid, old_day) or cs.event_id(fort, old_day)
set_abs(NOW1 + 60)
cs.on_tick(conn, fort)
st_old, det_old = sitting_row(EV_OLD)
check("A2 an old world's past sitting is closed too", st_old == "resolved")
check("A2 ...silently: nobody is told of a week-old Monday",
      len(rows("MATCH (e:EventNode) WHERE e.template_key = "
               "'word_council_held' RETURN e.id")) == n_held_nodes
      and not rows("MATCH (m:MemoryNode) WHERE m.id STARTS WITH 'mem_will_' "
                   "AND m.id ENDS WITH $s RETURN m.id",
                   {"s": f"_{old_day.toordinal()}_{(NOW1 + 60) % 1440}"}))

# ===========================================================================
print("\n--- A1: an early convene keeps the sitting ---")
# ===========================================================================
EV2, ABS2 = mint(FUT[1])
for cid in SEATED:
    main.character_locations[cid] = HALL_ID
main.character_locations[pid] = HALL_ID
GATHER2 = ABS2 - 20            # inside the half hour before the hour
set_abs(GATHER2)
check("A1 the sitting is gathering, not yet live",
      cs.live_sitting(conn, fort, GATHER2) is None
      and (cs.gathering(conn, fort, GATHER2) or {}).get("id") == EV2)
# a council word is out for it
wd._council_word(conn, pid, {**main.character_locations, pid: OTHER}, GATHER2)
check("A1 a council word stands on it",
      (sitting_row(EV2)[1].get("word") or {}).get("state") == "pending")
# The sitting's baked matter may already be ADVISED by an earlier section's
# lordless table (holloway-b56ab6: the opening:feud hook, carried 5-4 and put
# to the lord) — then convene rightly opens free (matters.sitting_matter_skipped,
# the 11-29 "advised baked matter skipped everywhere" rule) and the agenda's
# words are none. Read it BEFORE convening, which reshapes the floor.
from db import matters as _mt_a1  # noqa: E402
_det_a1 = sitting_row(EV2)[1]
_a1_skipped = _mt_a1.sitting_matter_skipped(
    conn, ps, {"found": bool(_det_a1.get("matter_id") or _det_a1.get("matter_spec")),
               "matter_id": str(_det_a1.get("matter_id") or ""),
               "spec": _det_a1.get("matter_spec")})
try:
    out = main.council_convene(None)
    check("A1 convene opened the sitting", out.get("convened") is True)
except Exception as _cvx:
    out = {}
    check(f"A1 convene opened the sitting ({_cvx})", False)
check("A1 the register carries the SITTING'S id (it was '')",
      ps.formal_state().get("ev_id") == EV2)
check("A1 ...and its own end, not a guess",
      ps.formal_state().get("ends_abs") == ABS2 + cs.COUNCIL_DURATION_MIN)
check(f"A1 ...and the agenda's words (baked matter already advised: "
      f"{_a1_skipped})",
      ps.formal_matter_line() == ("" if _a1_skipped
                                  else _det_a1.get("matter_line", "")))
check("A1 convening lapses the page's summons",
      (sitting_row(EV2)[1].get("word") or {}).get("state") == "lapsed")
st_json = main.council_state()
check("A1 /api/council/state names the matter",
      st_json.get("live") is True
      and st_json.get("matter") == sitting_row(EV2)[1].get("matter_line", ""))

# A7 and A5 ride this live register, before it rises.
print("\n--- A7: the register survives a reload ---")
ps.put_motion("raise the levy")
ps.settle_motion("raise the levy", "carried",
                 tally={"for": 3, "against": 1, "abstain": 0})
main.parley_votes.clear()
main.parley_votes.update({SEATED[0]: "for", SEATED[1]: "against"})
snap = ps.formal_snapshot()
check("A7 the register is plain JSON (no frozenset)",
      json.dumps(snap) and isinstance(snap["seated"], list))
blob = snapshot_scene_company(
    HALL_ID, {pid, *SEATED}, {}, pid, de.now_abs(conn),
    main.character_locations, session_history=[("x", "y")], conn=conn,
    formal=snap, parley_votes=dict(main.parley_votes))
data = json.loads(blob)
check("A7 the snapshot carries the register and the votes",
      data.get("formal", {}).get("ev_id") == EV2
      and data.get("parley_votes", {}).get(SEATED[0]) == "for")
check("A7 ...and the pre-save hook passes both",
      "formal=_ps_snap.formal_snapshot()" in _main_src
      and "parley_votes=dict(parley_votes)" in _main_src)
# the world reloads: the register is gone from memory
ps.set_formal(False)
main.parley_votes.clear()
main.active_parley_members.clear()
conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob})
restore_into(conn, player_id=pid, player_room=HALL_ID,
             character_locations=main.character_locations,
             active_parley_members=main.active_parley_members,
             turns_since_last_speech=main.turns_since_last_speech,
             idle_engine=ie, session_history=main.session_history,
             main_module=main)
rs = ps.formal_state()
check("A7 the sitting is live again, with its chair, seats and room",
      rs["live"] and rs["ev_id"] == EV2 and rs["room_id"] == HALL_ID
      and set(rs["seated"]) == set(SEATED))
check("A7 ...its settled business and the last count",
      any("raise the levy — carried" in d for d in rs["decided"])
      and (ps.formal_last_counted() or {}).get("verdict") == "carried")
check("A7 ...and the votes cast",
      main.parley_votes.get(SEATED[0]) == "for"
      and main.parley_votes.get(SEATED[1]) == "against")
# an old save restores nothing
ps.set_formal(False)
main.parley_votes.clear()
old_blob = json.loads(blob)
old_blob.pop("formal", None)
old_blob.pop("parley_votes", None)
conn.execute("MATCH (g:GameState) SET g.scene_company = $v",
             {"v": json.dumps(old_blob)})
restore_into(conn, player_id=pid, player_room=HALL_ID,
             character_locations=main.character_locations,
             active_parley_members=main.active_parley_members,
             turns_since_last_speech=main.turns_since_last_speech,
             idle_engine=ie, session_history=main.session_history,
             main_module=main)
check("A7 an old save (no register) restores no sitting",
      not ps.formal_live())
main.active_parley_members.clear()

# Back to the live sitting for A5 / A6 / A4.
ps.set_formal(True, chair_id=snap["chair_id"], ev_id=EV2,
              ends_abs=ABS2 + cs.COUNCIL_DURATION_MIN, seated=SEATED,
              room_id=HALL_ID)
ps.set_matter_line(sitting_row(EV2)[1].get("matter_line", ""))
ps.put_motion("raise the levy")
ps.settle_motion("raise the levy", "carried",
                 tally={"for": 3, "against": 1, "abstain": 0})
main.active_parley_members.clear()

print("\n--- A5: the leak ---")
view = ps.PlayerParley(main, pid)
main.active_parley_members.update({pid, SEATED[0]})
main.character_locations[pid] = HALL_ID
main.character_locations[SEATED[0]] = HALL_ID
check("A5 the lord at the board is in the sitting", view.formal is True)
main.character_locations[pid] = OTHER
check("A5 a councillor AT the board, the lord placed elsewhere: NOT the "
      "sitting (the excused-lord leak, live test 10-07)", view.formal is False)
_noid = ps.PlayerParley(main, None)
check("A5 ...but a view with no player id still counts the hall-standing "
      "member (the settle bug)", _noid.formal is True)
main.character_locations[SEATED[0]] = OTHER
check("A5 a private word with a councillor who is NOT in the hall is not "
      "the sitting", view.formal is False)
main.character_locations[SEATED[0]] = HALL_ID
main.active_parley_members.clear()
main.character_locations[pid] = HALL_ID

print("\n--- A6: the lord overrules a counted division ---")
check("A6 the division survives its motion",
      ps.formal_motion() == "" and
      (ps.formal_last_counted() or {}).get("motion") == "raise the levy")
check("A6 /api/council/state exposes it",
      (main.council_state().get("last_counted") or {}).get("verdict")
      == "carried")
try:
    r6 = main.council_decree(main.CouncilDecree(carry=False, overrule=True))
    check("A6 he overrules: the table carried it, his word rejects it",
          r6.get("overruled") is True and r6.get("standing") == "rejected")
except Exception as _dx:
    r6 = {}
    check(f"A6 he overrules ({_dx})", False)
dec = ps.formal_decided()
check("A6 the settled list reads HIS ruling, not the verdict he set aside",
      "raise the levy — rejected by the lord's own word" in dec
      and "raise the levy — carried" not in dec)
check("A6 ...and the count is spent", ps.formal_last_counted() is None)
try:
    main.council_decree(main.CouncilDecree(carry=False, overrule=True))
    check("A6 nothing is left to overrule (409)", False)
except Exception as _dx2:
    check("A6 nothing is left to overrule (409)",
          getattr(_dx2, "status_code", None) == 409)
ps.settle_motion("open the granary", "rejected",
                 tally={"for": 1, "against": 3, "abstain": 0})
try:
    main.council_decree(main.CouncilDecree(carry=False, overrule=True))
    check("A6 ruling the way the table ruled is refused (409)", False)
except Exception as _dx3:
    check("A6 ruling the way the table ruled is refused (409)",
          getattr(_dx3, "status_code", None) == 409)
ps.put_motion("a new question")
check("A6 a new motion retires the old count", ps.formal_last_counted() is None)
ps.put_motion("")

print("\n--- A4: the lord left; the table rises on its own ---")
main.character_locations[pid] = HALL_ID
main.active_parley_members.clear()
main.active_parley_members.update({pid, *SEATED[:2]})
main.session_history.append(("probe", "the table talks"))
T0 = de.now_abs(conn)
try:
    r4 = main.post_parley_leave()
    check("A4 Take Leave excuses him; the table sits on",
          r4.get("excused") is True and ps.formal_live())
except Exception as _lx:
    check(f"A4 Take Leave excuses him ({_lx})", False)
check("A4 ...and the excusal is stamped on the register",
      ps.formal_excused_at() is not None)
# (bug inbox 10-21) The board goes on WITHOUT a background chat: Take Leave
# hands it to the table's own driver (db/council_absent), which works the
# agenda and advises. No scene is opened for it.
from db import npc_scene as ns  # noqa: E402
check("A4 the table goes on through its own driver, not a background chat",
      ns.live() is None and ps.absent_cursor() is not None)
# (bug inbox 10-21: "I clicked excuse myself but the council does not seem to
# be running in my absence.") Excused but still standing in the hall, he is
# NOT at the board: the excusal holds, the table is not sat back into his
# talk, and nothing has risen yet.
check("A4 still standing in the hall, excused: the excusal holds, nothing rises yet",
      main.council_rise_check() is None and ps.formal_live()
      and ps.formal_excused_at() == T0 and ps.excused_in_hall())
check("A4 ...and /api/room's absorb does not sit the table back into his talk",
      main._council_absorb() == [] and not (set(SEATED) & set(main.active_parley_members)))
main.character_locations[pid] = OTHER
check("A4 he walks out: the clock starts, the table sits on",
      main.council_rise_check() is None and ps.formal_live()
      and ps.formal_excused_at() == T0)
set_abs(T0 + main.COUNCIL_EXCUSED_RISE_MIN - 1)
check("A4 an hour less a minute: still sitting",
      main.council_rise_check() is None and ps.formal_live())
# a private talk with a councillor elsewhere, while the register is live
main.active_parley_members.clear()
main.active_parley_members.update({pid, SEATED[0]})
main.character_locations[SEATED[0]] = OTHER
check("A4 ...and a talk with a councillor in the passage is not the sitting",
      ps.PlayerParley(main, pid).formal is False)
main.active_parley_members.clear()
main.character_locations[SEATED[0]] = HALL_ID
set_abs(T0 + main.COUNCIL_EXCUSED_RISE_MIN)
r4b = main.council_rise_check()
check("A4 the hour: the table rises without him", bool(r4b)
      and not ps.formal_live())
st2, det2 = sitting_row(EV2)
res2 = det2.get("resolution") or {}
check("A4 the event is resolved, left_early, with the minute and the account",
      st2 == "resolved" and res2.get("left_early") is True
      and res2.get("closed_abs") == T0 + main.COUNCIL_EXCUSED_RISE_MIN
      and bool(res2.get("account")) and res2.get("in_absentia") is False)
check("A4 the settled business is in the account",
      "raise the levy" in (res2.get("account") or ""))
check("A4 the hall's orders are released", hall_orders() == [])
check("A4 no talk of the table's is left behind it",
      ns.live() is None and ps.absent_cursor() is None)
held2 = cs.last_held(conn, fort, T0 + main.COUNCIL_EXCUSED_RISE_MIN)
check("A4 last_held carries left_early",
      bool(held2) and held2["id"] == EV2 and held2["left_early"] is True
      and held2["in_absentia"] is False)
msg2 = ir.render({"age": 30, "council_held": {
    "when": held2["when"], "room_name": held2["room_name"],
    "in_absentia": False, "left_early": True, "account": held2["account"]}})
check("A4 the idle prompt says he left before it rose",
      "The lord left before it rose." in msg2 and "never came" not in msg2)
check("A4 the dialogue prompt has the same sentence",
      '" The lord left before it rose."' in _main_src)
words2 = rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' "
              "RETURN e.detail")
check("A4 a page carries word that it rose after he left",
      any("rose after the lord had left it." in d for (d,) in words2))
check("A4 a talk after the rising is no sitting at all",
      ps.PlayerParley(main, pid).formal is False)

print("\n--- A1b: an early-convened sitting closes on adjourn ---")
EV3, ABS3 = mint(FUT[2])
for cid in SEATED:
    main.character_locations[cid] = HALL_ID
main.character_locations[pid] = HALL_ID
set_abs(ABS3 - 10)
try:
    out3 = main.council_convene(None)
    check("A1b convened inside the gathering window", out3.get("convened"))
except Exception as _cv3:
    check(f"A1b convened inside the gathering window ({_cv3})", False)
try:
    adj = main.council_adjourn()
    check("A1b adjourn answers", adj.get("adjourned") is True)
except Exception as _ad:
    check(f"A1b adjourn answers ({_ad})", False)
st3, det3 = sitting_row(EV3)
res3 = det3.get("resolution") or {}
check("A1b the EventNode is RESOLVED (it stayed 'scheduled' before)",
      st3 == "resolved")
check("A1b ...with the minute it rose and its account",
      det3.get("closed_abs") == ABS3 - 10 and bool(res3.get("account"))
      and res3.get("in_absentia") is False and not res3.get("left_early"))
check("A1b ...and the page, the clause and the snapshot stop saying it gathers",
      cs.gathering(conn, fort, ABS3 - 10) is None
      and cs.upcoming(conn, fort, ABS3 - 10) is None
      or (cs.upcoming(conn, fort, ABS3 - 10) or {}).get("id") != EV3)
check("A1b ...and it is held today", (cs.last_held(conn, fort, ABS3 - 10)
                                     or {}).get("id") == EV3)
check("A1b the register is cleared", not ps.formal_live())

print("\n--- A7: the lord's moot (mode 'court') is not a council ---")
# The formal register is one singleton shared by the council and the lord's
# weekly moot (Crimes & Punishment C5a). council_rise_check closes ANY live
# register as a council unless it is gated on mode; this pins that it leaves a
# court alone even when every condition that would rise a council holds (the
# lord away, the end past, the half hour spent).
ps.set_formal(False)
check("A7 a council register defaults to mode 'council'",
      (ps.set_formal(True, chair_id=SEATED[0], ev_id="ev_probe_default",
                     ends_abs=0, seated=SEATED[:2], room_id=HALL_ID)
       or True) and ps.formal_mode() == "council" and ps.formal_is_council()
      and not ps.formal_is_court())
ps.set_formal(False)
T7 = de.now_abs(conn)
ps.set_formal(True, chair_id=SEATED[0], ev_id="ev_moot_probe",
              ends_abs=T7 + 5, seated=SEATED[:3], room_id=HALL_ID,
              mode=ps.MODE_COURT, judge_id=pid)
ps.set_court(["case_a", "case_b"], 0, [(SEATED[0], "chair"),
                                       (SEATED[1], "accuser")], "case_a")
check("A7 the register is a court, judged by the lord",
      ps.formal_is_court() and not ps.formal_is_council()
      and ps.formal_mode() == "court" and ps.formal_judge() == pid)
check("A7 the court queue pops in order",
      ps.court_pop() == (SEATED[0], "chair")
      and ps.court_state()["called"] == "case_a"
      and ps.court_state()["queue"] == [[SEATED[1], "accuser"]])
snap7 = ps.formal_snapshot()
ps.set_formal(False)
check("A7 closing the register resets the mode and the court",
      ps.formal_mode() == "council" and ps.court_state() is None)
check("A7 a saved court restores as a court (mode, judge, queue)",
      ps.restore_formal(snap7) and ps.formal_is_court()
      and ps.formal_judge() == pid
      and ps.court_state()["queue"] == [[SEATED[1], "accuser"]])
# the lord is away, the end is past, the half hour is spent: a council would
# rise here. A court must not be touched by the council's rise check.
main.character_locations[pid] = OTHER
ps.set_excused(T7 - main.COUNCIL_EXCUSED_RISE_MIN - 10)
set_abs(T7 + main.COUNCIL_EXCUSED_RISE_MIN + 60)
check("A7 council_rise_check must NOT close a formal session in court mode",
      main.council_rise_check() is None and ps.formal_live()
      and ps.formal_is_court())
try:
    main.council_adjourn()
    check("A7 /api/council/adjourn refuses a court (409)", False)
except Exception as _a7:
    check("A7 /api/council/adjourn refuses a court (409)",
          getattr(_a7, "status_code", None) == 409)
check("A7 /api/council/state does not present a court as a council",
      main.council_state().get("live") is False
      and ps.formal_live())
check("A7 the sitting-without-lord sweep leaves the live register alone",
      cs.sit_without_lord(conn, fort, de.now_abs(conn)) == [])
ps.set_formal(False)
set_abs(T7)
main.character_locations[pid] = HALL_ID
check("A7 closing a court leaves no register behind",
      not ps.formal_live() and ps.formal_mode() == "council")

print("\n--- A3b: the pieces are wired ---")
check("A3b adjourn hands the afterwards the settled business, not the "
      "cleared motion",
      '"; ".join(_settled) if _settled' in _main_src)
check("A3b the world clock, the pulse and the room refresh all look",
      "council_rise_check" in open(os.path.join(
          os.path.dirname(main.__file__), "world_clock.py"),
          encoding="utf-8").read()
      and _main_src.count("council_rise_check()") >= 3)
check("A3b the carried council word has a lapse door",
      callable(getattr(wd, "lapse_council_word", None)))
check("A3b lapse leaves another kind of word alone",
      wd.lapse_council_word(conn, "evc_nonexistent") is False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
