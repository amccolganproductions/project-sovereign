"""
THE MULTI-PERSON PARLEY GATE (user, 2026-10-06), pinned.

In the lord's parley of TWO OR MORE NPCs every player turn runs a bid call on the
background slot, on his critical path. The conductor keeps that slot busy, so the
bid queued behind a background job (3-4 s a turn). The idle engine therefore starts
NO new background MODEL job while the circle sits (parley_session.multi_live), and
carries on with everything that calls no model.

  A. THE PREDICATE. multi_live: the NPCs of the player's live parley, the lord not
     counted - True at two or more, False for a lone lord, a one-on-one, no parley;
     it fails OPEN when it cannot tell the lord from his company.
  B. THE POOL OF LEAGUE JOBS. With the circle sitting, twelve pulses start no model
     job at all - no league decision - and the round is neither opened nor spent
     nor logged "spent". The monitor says once that the background is held.
  C. A SCENE KEEPS ITS STATE. A live NPC scene starts no line (not even the prepare)
     while the circle sits: no job, no history, no counters; the moment it lifts the
     scene's next line is prepared and the talk resumes where it stood.
  D. A JOB IN FLIGHT FINISHES. A decision, and a scene line, already running when the
     circle forms are allowed to finish and are APPLIED by the next pump - which
     starts nothing new.
  E. WHAT NEEDS NO MODEL KEEPS RUNNING. A soul walking on her own account still steps
     (a room per pulse) with the circle sitting.
  F. THE PULSE. With the gate closed the pulse advertises the feet beat when anything
     is afoot, else the quiet beat - never the 1.5 s ready beat - on the real pump and
     on main.idle_pulse's response.
  G. ONE-ON-ONE IS NOT GATED. A parley of one NPC (even with a bystander in the room)
     starts decisions and scene lines exactly as before.
  H. IT RESUMES. Dropping to one NPC, or ending the parley, restarts the pipeline on
     the NEXT pump, the round where it stood (the same round, the next soul's turn);
     the monitor says so once.
  I. EVERY OTHER STARTER. tick_engine.queue_background (letters, word drafts, a
     parked warm-up: every other model job on the ambient slot) refuses while the
     circle sits and is open again after it; a painter (llm=False) is never held. An
     enrichment is parked by the gate (parley_session.defer_while_parley) and starts
     when the talk is over - and so is the enrichment a staged arrival would start; the
     valet's once-ever hello is not staged.
  J. THE GATE'S EDGE (db/conductor.py) unit by unit.

No real LLM: a fake client, gated by threading.Events so each state of the pipeline
is held still. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe mp_pause_probe
"""
import contextlib
import io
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

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import move_engine  # noqa: E402
import parley_session as ps  # noqa: E402
import tick_engine  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import romance_engine as rom  # noqa: E402
from db.ages import is_infant  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
MAIN_THREAD = threading.get_ident()


def rows(q, p=None):
    return ph.rows(conn, q, p)


fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
player_id = prow[0][0]
chain = ph.fort_room_chain(conn, fort, want=2)
if not chain or len(chain) < 2:
    print("SKIP: no two connected rooms in this fort.")
    sys.exit(0)
R0, R_FAR = chain[0], chain[-1]

# Mid-morning, everyone awake.
ph.set_clock(conn, 11 * 60)
BASE = de.now_abs(conn)
roster = de._load_roster(conn, fort)
cands = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != player_id and not m.get("is_player")
         and not is_infant(m.get("age"))]
souls = []
for m in cands:
    if npc_scene._fit_to_speak(conn, m["cid"]):
        souls.append(m)
    if len(souls) == 3:
        break
if len(souls) < 3:
    print("SKIP: fewer than three enriched souls fit to speak.")
    sys.exit(0)
SA = {"cid": souls[0]["cid"], "name": souls[0]["name"]}
SB = {"cid": souls[1]["cid"], "name": souls[1]["name"]}
A, B, W = souls[0]["cid"], souls[1]["cid"], souls[2]["cid"]   # W: the walker
locations = main.character_locations
# THE WALKER'S PLACE: the far end of the chain she can really WALK to. The chain
# is the fort's longest room path and takes no account of doors; a world whose
# boot rolled an iron-locked door on it (the boot's castle is not the same twice)
# left the walker stalled at the lock and her goto ended "barred", so E3 never
# saw her arrive. The probe tests the feet beat, not the door law: stop short of
# the first door the walker's own say-so cannot pass.
from db import door_locks as _dlk  # noqa: E402
R_WALK = R0
for _prev, _room in zip(chain, chain[1:]):
    if not _dlk.door_verdict(conn, {"id": W}, _room, BASE, locations=locations,
                             from_room=_prev)[0]:
        break
    R_WALK = _room
if chain.index(R_WALK) < 2:
    print("SKIP: the walker cannot pass two doors of the chain (a lock).")
    sys.exit(0)
# The circle: two NPC ids the lord has drawn in. They need not be real souls - the
# gate counts members - and fake ids keep the real league untouched by them.
P1, P2 = "probe_circle_one", "probe_circle_two"
print(f"[probe] fort {fort}\n  rooms: {R0} / {R_FAR}\n"
      f"  scene: {SA['name']} / {SB['name']}; walker: {souls[2]['name']}")


# --- the fake model -------------------------------------------------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [types.SimpleNamespace(message=_Msg(content))]
        self.usage = None


class FakeClient:
    """Answers every request in the right SHAPE: an idle decision (brood), or a
    parley turn (one unique plain line). `gate` holds the next calls on an Event."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.gate = None
        self.inflight = 0
        self.max_inflight = 0
        self.n_lines = 0
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def kinds(self):
        return [c["kind"] for c in self.calls]

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        sysm = (msgs[0].get("content") if msgs else "") or ""
        kind = ("decision" if ie.IDLE_STATIC_RULES[:80] in sysm
                else "referee" if "REFEREE" in sysm[:80]
                else "dialogue" if kw.get("max_tokens") == 900 else "other")
        rec = {"kind": kind, "thread": threading.get_ident(),
               "t": time.monotonic()}
        gate = self.gate
        if kind == "other":
            raise RuntimeError("no model in a probe")
        with self.lock:
            self.calls.append(rec)
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            if gate is not None:
                gate.wait(30)
            if kind == "decision":
                body = {"reasoning": "probe", "intent": "brood", "target": None,
                        "doing": "stares at the wall", "again_min": 5}
            else:
                with self.lock:
                    self.n_lines += 1
                    n = self.n_lines
                body = {"thought": "probe", "action": "",
                        "speech": f"Line number {n}, said plainly and in full.",
                        "stated_facts": {}, "whisper": False,
                        "leave_room": False}
            return _Resp(json.dumps(body))
        finally:
            with self.lock:
                self.inflight -= 1


fake = FakeClient()

_RECK = {"n": 0}
_orig = {
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "parley": getattr(main, "active_parley_members", set()),
    "ai": getattr(main, "ai_client", None),
    "pq": ie.priority_queue,
    "mail": None,
    "date_due": rom.date_due,
}
from db import order_engine as _oe_orig  # noqa: E402
_orig["active_order"] = _oe_orig.active_order
from db import door_locks as _dl  # noqa: E402
from db import post_engine as _pe  # noqa: E402
_orig["mail"] = _pe.souls_with_unanswered_mail
_orig_shut = _dl.shut_in
_orig_exec = ie._execute
EXEC_LOG = []


def _spy_exec(conn_, fort_, ctx, decision, *a, **kw):
    EXEC_LOG.append((ctx.get("cid"), (decision or {}).get("intent"),
                     threading.get_ident()))
    return _orig_exec(conn_, fort_, ctx, decision, *a, **kw)


def orders_off():
    from db import order_engine as _oe
    _oe.active_order = lambda *a, **k: None


def orders_on():
    from db import order_engine as _oe
    _oe.active_order = _orig["active_order"]


def league_off():
    """Nobody of import can act: the league is empty, no mail, no date due."""
    ie.priority_queue = lambda *a, **k: []
    _pe.souls_with_unanswered_mail = lambda *a, **k: {}
    rom.date_due = lambda *a, **k: None


def league_on():
    ie.priority_queue = _orig["pq"]
    _pe.souls_with_unanswered_mail = _orig["mail"]
    rom.date_due = _orig["date_due"]


def wait_until(fn, timeout=20.0, step=0.02):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def settle():
    g = fake.gate
    if g is not None:
        g.set()
    wait_until(lambda: not tick_engine._ambient_busy, 15)
    fake.gate = None


def clear_deferred():
    with ps._deferred_lock:
        del ps._deferred[:]
        ps._deferred_keys.clear()


def reset():
    settle()
    npc_scene.drop_job("probe reset")
    npc_scene._scene = None
    ps.release_background()
    clear_deferred()
    ie._notes.clear()
    del ie._pending_decisions[:]
    ie._llm_inflight["cid"] = None
    ie._paused["on"] = False
    conductor.reset()
    main.active_parley_members = set()
    for c in (A, B, W):
        locations[c] = R0
    locations[player_id] = R_FAR
    fake.calls.clear()
    fake.max_inflight = 0
    del EXEC_LOG[:]


def circle():
    """The lord and TWO NPCs: the circle that bids every turn."""
    main.active_parley_members = {player_id, P1, P2}


def one_on_one():
    main.active_parley_members = {player_id, P1}


def no_parley():
    main.active_parley_members = set()


def open_scene():
    ok = npc_scene.open_scene(conn, fort, SA, SB, R0, de.now_abs(conn),
                              opening=None, reason="probe", tone=None,
                              locations=locations)
    sc_ = npc_scene.live()
    if sc_ is not None:
        sc_["labels"] = {}
        sc_["sess"].label_maps = {}
    return ok, sc_


def pump_once():
    events = []
    ie.pump(conn, fort, locations, de._load_roster(conn, fort), player_id,
            events, fake)
    return events


def pump_log(n=1):
    """Pump `n` times, capturing what is printed (the monitor's lines)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for _ in range(n):
            pump_once()
    return buf.getvalue()


def hist_len():
    sc_ = npc_scene.live()
    return len(sc_["sess"].history) if sc_ else None


HELD_LINE = "[conductor] multi-person parley: background held"
RESUMED_LINE = "[conductor] multi-person parley: background resumed"


def walker_arm(cid=None):
    cid = cid or W
    tick = ie._pulse_tick["n"]       # a walk begun NOW: elapsed counts from here
    ie._note(cid)["goto"] = {"dest": R_WALK, "dest_name": "there", "name": "x",
                             "stalls": 0, "started_min": BASE,
                             "last_step_min": BASE, "last_step_tick": tick - 1,
                             "started_tick": tick}


try:
    main.fire_reckoning = lambda **kw: _RECK.__setitem__("n", _RECK["n"] + 1)
    main.generate_single_character_memory = lambda *a, **kw: None
    _dl.shut_in = lambda *a, **kw: False
    main.ai_client = fake
    ie._execute = _spy_exec
    orders_off()

    # =======================================================================
    # A. THE PREDICATE
    # =======================================================================
    print("\n--- A. parley_session.multi_live ---")
    reset()
    for label, members, want in (
            ("no parley", set(), False),
            ("the lord alone", {player_id}, False),
            ("a one-on-one", {player_id, P1}, False),
            ("the lord and two", {player_id, P1, P2}, True),
            ("the lord and three", {player_id, P1, P2, "probe_circle_three"}, True),
            ("two NPCs, the lord not listed", {P1, P2}, True),
            ("one NPC, the lord not listed", {P1}, False)):
        main.active_parley_members = members
        got = ps.multi_live()
        check(f"A1 {label}: multi_live is {want}", got is want, str(got))
    circle()
    check("A2 the NPCs are the members less the lord",
          ps.player_npc_members() == {P1, P2}
          and ps.player_npc_members(player_id) == {P1, P2})
    check("A3 the lord's id may be handed in (no lookup)",
          ps.multi_live(player_id) is True)
    _pid_real = move_engine.player_id
    move_engine.player_id = lambda: None
    try:
        check("A4 it fails OPEN when it cannot tell the lord from his company "
              "(background life goes on, as it always did)",
              ps.multi_live() is False and ps.player_npc_members() == set())
        check("A5 ...but a caller who knows the lord is not helpless",
              ps.multi_live(player_id) is True)
    finally:
        move_engine.player_id = _pid_real
    no_parley()

    # =======================================================================
    # B. NO LEAGUE JOB, THE ROUND UNTOUCHED
    # =======================================================================
    print("\n--- B. the league is held while the circle sits ---")
    reset()
    league_on()
    fake.gate = None
    circle()
    out = pump_log(12)
    check("B1 twelve pulses with the circle sitting start NO model job: no "
          "request, the slot never held, nothing executed",
          not fake.calls and not ie._slot_busy() and not tick_engine._ambient_busy
          and not EXEC_LOG and not ie._pending_decisions,
          f"calls={fake.kinds()} exec={EXEC_LOG}")
    check("B2 ...the round was not opened (no round, no turn taken, nothing "
          "logged as opening or spent)",
          conductor.round_number() == 0 and conductor.round_turns() == 0
          and "[league] round" not in out,
          f"n={conductor.round_number()} turns={conductor.round_turns()}")
    check("B3 ...and the monitor says ONCE that the background is held",
          out.count(HELD_LINE) == 1 and RESUMED_LINE not in out
          and conductor.is_held(), out[-300:])
    ms = main._next_pulse_ms()
    check("B4 ...and the pulse is not the 1.5 s ready beat", ms is not None
          and ms != conductor.READY_MS, str(ms))

    # --- the round is not LOST by the pause --------------------------------
    reset()
    league_on()
    fake.gate = None
    out = pump_log(1)                                   # gate open: one soul acts
    first_ok = wait_until(lambda: len(fake.calls) == 1) and \
        wait_until(lambda: len(ie._pending_decisions) == 1)
    n_round, n_turns = conductor.round_number(), conductor.round_turns()
    soul_x = (ie._pending_decisions[0][0] or {}).get("cid") \
        if ie._pending_decisions else None
    circle()
    out = pump_log(6)                      # applies X's decision, starts nothing
    check("B5 the stage: a round is open with one soul's turn taken; the circle "
          "forms; her decision is APPLIED, and nothing new starts",
          first_ok and n_round == 1 and n_turns == 1 and len(EXEC_LOG) == 1
          and EXEC_LOG[0][0] == soul_x and len(fake.calls) == 1,
          f"{first_ok} round={n_round} turns={n_turns} exec={EXEC_LOG} "
          f"calls={fake.kinds()}")
    check("B6 ...six held pulses leave the round exactly where it stood (same "
          "round, same one turn, her turn still hers, no 'spent')",
          conductor.round_number() == 1 and conductor.round_turns() == 1
          and conductor.round_has_acted(soul_x)
          and "[league] round" not in out
          and len(fake.calls) == 1, out[-300:])
    no_parley()
    fake.gate = threading.Event()
    out = pump_log(1)
    check("B7 the circle breaks: the NEXT pump starts the next soul's turn in "
          "the SAME round (round 1, two turns), and says 'resumed' once",
          wait_until(lambda: len(fake.calls) == 2) and ie._slot_busy()
          and conductor.round_number() == 1 and conductor.round_turns() == 2
          and out.count(RESUMED_LINE) == 1 and not conductor.is_held(),
          f"calls={fake.kinds()} round={conductor.round_number()} "
          f"turns={conductor.round_turns()} out={out[-300:]}")
    settle()

    # =======================================================================
    # C. A SCENE KEEPS ITS STATE
    # =======================================================================
    print("\n--- C. a live scene waits ---")
    reset()
    league_off()
    ok, sc = open_scene()
    check("C0 the stage: a scene is open between two souls", ok and sc is not None)
    turns0 = dict(sc["turns"])
    circle()
    fake.gate = None
    out = pump_log(8)
    check("C1 eight pulses with the circle sitting: the scene starts no line - "
          "no job (not even a prepare), no request, the slot free",
          npc_scene.pending_job() is None and not fake.calls
          and not ie._slot_busy(), f"calls={fake.kinds()}")
    check("C2 ...and its state is untouched: no history, no counters, no last "
          "speaker, still live",
          hist_len() == 0 and dict(sc["turns"]) == turns0
          and sc["last_speaker"] is None and not sc["lines"]
          and npc_scene.live() is sc)
    ms = main._next_pulse_ms()
# HELD IS ALWAYS THE FEET BEAT (orchestrator, 2026-10-06): the quiet 20 s left the keep dead for up to 20 s after the circle broke; a held pulse costs no model call.
    check("C3 ...and the pulse is the feet beat even with nothing afoot, not ready",
          ms == conductor.FEET_MS, str(ms))
    no_parley()
    fake.gate = threading.Event()
    pump_once()
    check("C4 the gate lifts: the scene's next line is prepared on the very "
          "next pump (a dialogue request under way), the talk where it stood",
          wait_until(lambda: len(fake.calls) == 1)
          and fake.calls[0]["kind"] == "dialogue"
          and npc_scene.pending_job() is not None and npc_scene.live() is sc)
    settle()

    # =======================================================================
    # D. A JOB IN FLIGHT FINISHES AND IS APPLIED
    # =======================================================================
    print("\n--- D. what was already running is applied ---")
    reset()
    league_on()
    fake.gate = threading.Event()
    pump_once()
    check("D0 the stage: a decision is in flight",
          wait_until(lambda: len(fake.calls) == 1) and ie._slot_busy()
          and fake.calls[0]["kind"] == "decision")
    circle()
    out = pump_log(3)
    check("D1 the circle forms: pulses while it runs start NOTHING (one request, "
          "never two)", len(fake.calls) == 1 and fake.max_inflight == 1,
          f"calls={fake.kinds()}")
    ms = main._next_pulse_ms()
    check("D2 ...and the pulse follows the job in flight (its expected finish, "
          "1500..10000)", ms is not None and 1500 <= ms <= 10000, str(ms))
    fake.gate.set()
    check("D3 the job answers: its decision waits to be applied",
          wait_until(lambda: not ie._slot_busy()
                     and len(ie._pending_decisions) == 1))
    fake.gate = None
    out = pump_log(1)
    check("D4 the next pump (circle still sitting) APPLIES it on the request "
          "thread - and starts nothing new",
          len(EXEC_LOG) == 1 and EXEC_LOG[0][2] == MAIN_THREAD
          and len(fake.calls) == 1 and not ie._slot_busy()
          and not ie._pending_decisions, f"exec={EXEC_LOG} calls={fake.kinds()}")
    no_parley()

    reset()
    league_off()
    ok, sc = open_scene()
    fake.gate = threading.Event()
    pump_once()
    job = npc_scene.pending_job()
    check("D5 the stage: a scene line is in flight",
          job is not None and wait_until(lambda: len(fake.calls) == 1)
          and ie._slot_busy())
    circle()
    pump_log(2)
    check("D6 the circle forms: nothing more starts (still one request)",
          len(fake.calls) == 1 and npc_scene.pending_job() is job)
    fake.gate.set()
    check("D7 the line answers", wait_until(lambda: job.done
                                            and not ie._slot_busy()))
    fake.gate = None
    pump_log(1)
    check("D8 the next pump (circle sitting) COMMITS the line - it is in the "
          "scene's history - and prepares NO next line",
          hist_len() is not None and hist_len() >= 1
          and npc_scene.pending_job() is None and len(fake.calls) == 1
          and not ie._slot_busy(), f"hist={hist_len()} calls={fake.kinds()}")
    pump_log(3)
    check("D9 ...and the talk then waits, line count unchanged",
          len(fake.calls) == 1 and npc_scene.live() is sc)
    no_parley()
    fake.gate = threading.Event()
    pump_once()
    check("D10 the gate lifts: the next line is prepared at once",
          wait_until(lambda: len(fake.calls) == 2)
          and npc_scene.pending_job() is not None)
    settle()

    # =======================================================================
    # E. FEET KEEP RUNNING
    # =======================================================================
    print("\n--- E. walks go on ---")
    reset()
    league_off()
    walker_arm()
    circle()
    fake.gate = None
    out = pump_log(1)
    room_after_1 = locations.get(W)
    check("E1 a soul walking on her own account takes a step with the circle "
          "sitting (and no model job starts)",
          room_after_1 != R0 and not fake.calls, f"{room_after_1} vs {R0}")
    check("E2 ...and with a walker still afoot the pulse keeps the FEET beat",
          conductor.is_feet() and main._next_pulse_ms() == conductor.FEET_MS
          == 6000, f"feet={conductor.is_feet()} ms={main._next_pulse_ms()}")
    for _i in range(40):                       # a room a pulse, until she is there
        if not ie._notes.get(W, {}).get("goto"):
            break
        pump_log(1)
    pump_log(1)
# HELD IS ALWAYS THE FEET BEAT (orchestrator, 2026-10-06): the quiet 20 s left the keep dead for up to 20 s after the circle broke; a held pulse costs no model call.
    check("E3 ...she arrives (the goto note ends) and the held keep keeps the feet "
          "beat (never quiet while held), nothing started",
          not ie._notes.get(W, {}).get("goto") and locations.get(W) == R_WALK
          and main._next_pulse_ms() == conductor.FEET_MS and not fake.calls,
          f"{locations.get(W)} goto={ie._notes.get(W, {}).get('goto')} "
          f"ms={main._next_pulse_ms()}")
    no_parley()

    # =======================================================================
    # F. THE PULSE RESPONSE (main.idle_pulse)
    # =======================================================================
    print("\n--- F. next_pulse_ms on the pulse response ---")

    def http_pulse():
        main._last_pulse["t"] = 0.0
        return main.idle_pulse(main.IdlePulseRequest())

    reset()
    league_on()
    locations[player_id] = R_FAR
    circle()
    r1 = http_pulse()
    r2 = http_pulse()
# HELD IS ALWAYS THE FEET BEAT (orchestrator, 2026-10-06): the quiet 20 s left the keep dead for up to 20 s after the circle broke; a held pulse costs no model call.
    check("F1 the response with the circle sitting and nothing afoot: 6000 "
          "(the held feet beat), never the ready beat, and nothing dispatched",
          r2.get("next_pulse_ms") == 6000 and not fake.calls, str(r2))
    walker_arm()
    r3 = http_pulse()
    check("F2 ...with a walker afoot: 6000 (feet)",
          r3.get("next_pulse_ms") == 6000 and not fake.calls, str(r3))
    check("F3 ...never 1500 in either",
          r1.get("next_pulse_ms") != 1500 and r2.get("next_pulse_ms") != 1500
          and r3.get("next_pulse_ms") != 1500)
    no_parley()
    fake.gate = threading.Event()
    ie._notes.pop(W, None)
    r4 = http_pulse()
    check("F4 the circle gone: a job starts and the response follows it "
          "(1500..10000)", wait_until(lambda: len(fake.calls) == 1)
          and 1500 <= (r4.get("next_pulse_ms") or 0) <= 10000, str(r4))
    settle()

    # =======================================================================
    # G. ONE-ON-ONE IS NOT GATED
    # =======================================================================
    print("\n--- G. a one-on-one carries on ---")
    reset()
    league_on()
    one_on_one()
    fake.gate = threading.Event()
    out = pump_log(1)
    check("G1 a parley of ONE NPC: the league's decision starts as ever",
          wait_until(lambda: len(fake.calls) == 1)
          and fake.calls[0]["kind"] == "decision" and ie._slot_busy()
          and not conductor.is_held() and HELD_LINE not in out,
          f"calls={fake.kinds()}")
    settle()
    reset()
    league_off()
    ok, sc = open_scene()
    one_on_one()
    fake.gate = threading.Event()
    pump_once()
    check("G2 ...and a live scene takes its line",
          wait_until(lambda: len(fake.calls) == 1)
          and fake.calls[0]["kind"] == "dialogue"
          and npc_scene.pending_job() is not None)
    settle()
    reset()
    one_on_one()
    check("G3 ...multi_live is False for it, and the pulse is not held",
          ps.multi_live() is False and not conductor.is_held())

    # =======================================================================
    # H. IT RESUMES
    # =======================================================================
    print("\n--- H. dropping out of the circle ---")
    reset()
    league_on()
    circle()
    fake.gate = threading.Event()
    pump_log(4)
    check("H0 the stage: held, nothing running", conductor.is_held()
          and not fake.calls)
    one_on_one()                                   # the circle drops to ONE npc
    out = pump_log(1)
    check("H1 the circle drops to one NPC: the NEXT pump starts the pipeline, "
          "and says 'resumed' once",
          wait_until(lambda: len(fake.calls) == 1) and ie._slot_busy()
          and out.count(RESUMED_LINE) == 1 and not conductor.is_held(), out[-200:])
    settle()
    reset()
    league_on()
    circle()
    pump_log(3)
    check("H2 the stage again: held", conductor.is_held() and not fake.calls)
    fake.gate = threading.Event()
    no_parley()                                    # the parley ENDS
    out = pump_log(1)
    check("H3 the parley ends: the NEXT pump starts the pipeline, and says "
          "'resumed' once",
          wait_until(lambda: len(fake.calls) == 1) and ie._slot_busy()
          and out.count(RESUMED_LINE) == 1, out[-200:])
    settle()
    reset()
    league_on()
    circle()
    pump_log(2)
    circle()
    out = pump_log(2)
    check("H4 a gate that stays closed does not repeat itself in the monitor",
          HELD_LINE not in out and RESUMED_LINE not in out)
    no_parley()

    # =======================================================================
    # I. EVERY OTHER STARTER
    # =======================================================================
    print("\n--- I. the ambient slot's other starters ---")
    reset()
    ran = []
    circle()
    got = tick_engine.queue_background(lambda evs: ran.append("held"))
    time.sleep(0.2)
    check("I1 queue_background refuses a model job while the circle sits (False, "
          "the job never runs, the slot is not taken)",
          got is False and not ran and not tick_engine._ambient_busy,
          f"{got} {ran}")
    got2 = tick_engine.queue_background(lambda evs: ran.append("painter"),
                                        llm=False)
    check("I2 ...a painter (llm=False) is not held",
          got2 is True and wait_until(lambda: "painter" in ran)
          and wait_until(lambda: not tick_engine._ambient_busy))
    one_on_one()
    got3 = tick_engine.queue_background(lambda evs: ran.append("one"))
    check("I3 ...a one-on-one is not held between turns",
          got3 is True and wait_until(lambda: "one" in ran)
          and wait_until(lambda: not tick_engine._ambient_busy))
    with ps.player_lane():
        got3b = tick_engine.queue_background(lambda evs: ran.append("inflight"))
    check("I3b ...while a player turn is in flight, queue_background refuses (False)",
          got3b is False and "inflight" not in ran, f"{got3b} {ran}")
    no_parley()
    got4 = tick_engine.queue_background(lambda evs: ran.append("free"))
    check("I4 ...and the gate lifted, it is open again",
          got4 is True and wait_until(lambda: "free" in ran)
          and wait_until(lambda: not tick_engine._ambient_busy))

    # an enrichment is parked by the gate and starts when the talk is over
    reset()
    _env = os.environ.get("SOVEREIGN_NO_LLM")
    _orig_enrich = ie._enrich_job
    _enriched = []
    ie._enrich_job = lambda conn_, cid_: _enriched.append(cid_)
    ie._ENRICH_INFLIGHT.discard("probe_thin_soul")
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    try:
        circle()
        with contextlib.redirect_stdout(io.StringIO()):
            ie.enqueue_enrichment(conn, "probe_thin_soul", why="probe")
        time.sleep(0.2)
        check("I5 an enrichment asked for while the circle sits is PARKED: no "
              "thread, nothing written, one job waiting",
              not _enriched and ps.deferred_count() == 1, f"{_enriched}")
        no_parley()
        with contextlib.redirect_stdout(io.StringIO()):
            ps.drain_deferred()
        check("I6 ...and it starts the moment the talk is over",
              wait_until(lambda: _enriched == ["probe_thin_soul"]), str(_enriched))
    finally:
        ie._enrich_job = _orig_enrich
        ie._ENRICH_INFLIGHT.discard("probe_thin_soul")
        if _env is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = _env
        clear_deferred()

    # the enrichment a staged arrival would start (idle_engine._stage_arrival)
    reset()
    from db import door_engine as _door_e  # noqa: E402
    _saved = {"accost": ie._accost_enrich, "door": ie._door_allows,
              "knock": ie._knock_if_parley, "intercept": _door_e.try_intercept}
    _accost = []
    ie._accost_enrich = lambda conn_, cid_: _accost.append(cid_)
    ie._door_allows = lambda *a, **k: True
    ie._knock_if_parley = lambda *a, **k: False
    _door_e.try_intercept = lambda *a, **k: None
    try:
        member_w = next(m for m in roster if m["cid"] == W)

        def stage():
            ctx_ = ie._snapshot_context(conn, fort, member_w, roster, locations,
                                        player_id, de.now_abs(conn))
            with contextlib.redirect_stdout(io.StringIO()):
                return ie._stage_arrival(
                    conn, ctx_, {"opening": "My lord, a word.", "flags": {}},
                    locations, player_id, [], R_FAR, True, de.now_abs(conn))

        circle()
        stage()
        time.sleep(0.2)
        check("I7 a seeker staged while the circle sits: her enrichment is "
              "PARKED (no thread), one job waiting",
              not _accost and ps.deferred_count() == 1,
              f"{_accost} {ps.deferred_count()}")
        no_parley()
        with contextlib.redirect_stdout(io.StringIO()):
            ps.drain_deferred()
        check("I8 ...and starts when the talk is over",
              wait_until(lambda: _accost == [W]), str(_accost))
        del _accost[:]
        clear_deferred()
        one_on_one()
        stage()
        time.sleep(0.2)
        check("I9 ...a one-on-one also parks accost enrichment until talk ends (#14)",
              not _accost and ps.deferred_count() == 1,
              f"{_accost} {ps.deferred_count()}")
        no_parley()
        with contextlib.redirect_stdout(io.StringIO()):
            ps.drain_deferred()
        check("I9b ...and starts once the one-on-one ends",
              wait_until(lambda: _accost == [W]), str(_accost))
        # _enrich_slot holds non-urgent pre-queued enrichment during parley and wakes on gate
        _slot_ran = threading.Event()
        def _slot_worker():
            with ie._enrich_slot(cid="probe_slot_hold"):
                _slot_ran.set()
        one_on_one()
        _th = threading.Thread(target=_slot_worker, daemon=True)
        _th.start()
        time.sleep(0.2)
        check("I11 _enrich_slot holds non-urgent enrichment during parley",
              not _slot_ran.is_set())
        no_parley()
        ie.wake_enrich_gate()
        check("I11b ...and wakes promptly when wake_enrich_gate() runs",
              _slot_ran.wait(timeout=1.5))
        _th.join(timeout=1.0)
    finally:
        ie._accost_enrich = _saved["accost"]
        ie._door_allows = _saved["door"]
        ie._knock_if_parley = _saved["knock"]
        _door_e.try_intercept = _saved["intercept"]
        clear_deferred()

    # the valet's once-ever hello is not staged into the circle
    reset()
    from db import pastime_engine as _pt_e  # noqa: E402
    from db import valet_engine as _ve  # noqa: E402
    _saved_v = {"load": _ve._load, "active": _pt_e.active}
    _reached = []
    _ve._load = lambda c_: {"intro_staged": 0}
    _pt_e.active = lambda c_: (_reached.append(1), True)[1]
    try:
        circle()
        r_circle = _ve.intro_pass(conn, [], de.now_abs(conn))
        reached_circle = bool(_reached)
        del _reached[:]
        no_parley()
        _ve.intro_pass(conn, [], de.now_abs(conn))
        check("I10 the valet's hello is not staged while the circle sits (the "
              "pass returns before it looks any further), and is looked at "
              "again once it is gone",
              r_circle is False and not reached_circle and bool(_reached),
              f"{r_circle} circle_reached={reached_circle} later={_reached}")
    finally:
        _ve._load = _saved_v["load"]
        _pt_e.active = _saved_v["active"]

    # =======================================================================
    # J. THE GATE'S EDGE
    # =======================================================================
    print("\n--- J. conductor.note_hold ---")
    conductor.reset()
    check("J1 open at the start", conductor.is_held() is False)
    check("J2 closing is reported once", conductor.note_hold(True) == "closed"
          and conductor.is_held() is True)
    check("J3 staying closed reports nothing", conductor.note_hold(True) is None)
    check("J4 opening is reported once", conductor.note_hold(False) == "lifted"
          and conductor.is_held() is False)
    check("J5 staying open reports nothing", conductor.note_hold(False) is None)
    conductor.note_hold(True)
    conductor.reset()
    check("J6 reset forgets the gate", conductor.is_held() is False)
    j7_open = conductor.next_pulse_ms(False, quiet=False, feet=False)
    conductor.note_hold(True)
    j7_quiet = conductor.next_pulse_ms(False, quiet=False, feet=False)
    j7_feet = conductor.next_pulse_ms(False, quiet=False, feet=True)
    j7_busy = conductor.next_pulse_ms(True, since=1000.0, now=1000.0)
# HELD IS ALWAYS THE FEET BEAT (orchestrator, 2026-10-06): the quiet 20 s left the keep dead for up to 20 s after the circle broke; a held pulse costs no model call.
    check("J7 open: ready (1500); held with nothing afoot: the feet beat (6000), "
          "never ready or quiet; held with feet afoot: 6000; held with a job in "
          "flight: its expected finish, as ever",
          j7_open == 1500 and j7_quiet == 6000 and j7_feet == 6000
          and 1500 <= j7_busy <= 10000,
          f"{j7_open} {j7_quiet} {j7_feet} {j7_busy}")
    conductor.reset()

finally:
    try:
        settle()
    except Exception:
        pass
    npc_scene.drop_job("probe over")
    npc_scene._scene = None
    ps.release_background()
    clear_deferred()
    ie._paused["on"] = False
    try:
        main.fire_reckoning = _orig["reck"]
        main.generate_single_character_memory = _orig["mem"]
        main.active_parley_members = _orig["parley"]
        main.ai_client = _orig["ai"]
        ie._execute = _orig_exec
        _dl.shut_in = _orig_shut
        league_on()
        orders_on()
        conductor.reset()
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")
    time.sleep(0.3)      # daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
