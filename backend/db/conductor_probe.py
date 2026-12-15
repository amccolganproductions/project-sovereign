"""
THE CONDUCTOR, PHASE 1 - THE PIPELINE (plans/conductor.md), pinned.

  A. THE RHYTHM. conductor.next_pulse_ms: a job in flight -> its expected finish
     (the recent mean less what it has taken, clamped 1500..10000); nothing can
     act -> 20000; otherwise 1500. And the same three states read off the real
     pump and off main.idle_pulse's response.
  B. A DECISION: pulse N starts the job (the slot is held, nothing executes);
     pulse N+1 while it runs starts NOTHING (never two jobs); once it has
     answered, the next pulse APPLIES it and STARTS THE NEXT JOB in that same
     pulse.
  C. A SCENE LINE: prepared (prompt built, model call handed to a thread) on
     pulse N - history, counters and the scene untouched; committed on the pulse
     after it answered, with the next line's job started in that same pulse. The
     model call runs OFF the request thread and the Kuzu connection is never
     used from it.
  D. ALTERNATION. A live scene and a league soul with work take the slot one for
     one; with only one kind of work it gets every turn; a council sitting or a
     pump with no voice keeps its old gates.
  E. STALE RESULTS are discarded and logged, never applied: the talk closed
     under the line, a speaker walked out, a soul died (idle_engine.forget), the
     lord drew one of them into his parley.
  F. THE PROMPT IS BYTE-FOR-BYTE WHAT IT WAS. run_dialogue_generation as one call
     and as build (defer_call) + dialogue_call send the model the same messages
     and return the same turn, for the player's lane and the scene lane; the
     resolve_turn wrapper makes today's call (no defer_call, same thread); and a
     scene line prepared on the pipeline sends what its synchronous twin sends.
  G. THE BODY REFEREE IS GONE (user decision 2026-10-06): a scene line whose
     words are all sitting-and-standing costs exactly ONE model call, and moves
     nobody's body by its prose.

No real LLM: a fake client, gated by threading.Events so each state of the
pipeline is held still for inspection. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe conductor_probe
"""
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

import parley_session as ps  # noqa: E402
import parley_turn as pt  # noqa: E402
import tick_engine  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import romance_engine as rom  # noqa: E402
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
roster = de._load_roster(conn, fort)
cands = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != player_id and not m.get("is_player")]
souls = []
for m in cands:
    if npc_scene._fit_to_speak(conn, m["cid"]):
        souls.append(m)
    if len(souls) == 2:
        break
if len(souls) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
SA = {"cid": souls[0]["cid"], "name": souls[0]["name"]}
SB = {"cid": souls[1]["cid"], "name": souls[1]["name"]}
A, B = SA["cid"], SB["cid"]
locations = main.character_locations
print(f"[probe] fort {fort}\n  rooms: {R0} / {R_FAR}\n"
      f"  souls: {SA['name']} (mover), {SB['name']}")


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
    parley turn (one unique plain line). `gate` holds the next calls on an Event
    so the probe can inspect the pipeline while a job is in flight."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []             # one record per request, in arrival order
        self.others = []            # requests that are none of the pipeline's
        self.gate = None
        self.inflight = 0
        self.max_inflight = 0
        self.n_lines = 0
        self.speech_for = None      # optional (n) -> text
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
               "messages": [dict(m) for m in msgs], "t": time.monotonic()}
        gate = self.gate
        if kind == "other":
            # A soul's first-ever line writes its sheet inside the BUILD (a
            # model call on the request thread, once per soul - it always did).
            # The probe is not testing that: no model, the writer falls back.
            self.others.append(rec)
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
                text = (self.speech_for(n) if self.speech_for
                        else f"Line number {n}, said plainly and in full.")
                body = {"thought": "probe", "action": "", "speech": text,
                        "stated_facts": {}, "whisper": False,
                        "leave_room": False}
            return _Resp(json.dumps(body))
        finally:
            with self.lock:
                self.inflight -= 1


fake = FakeClient()

# --- stand-ins: the reckoning and the memory writers cost model calls -----------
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


# Every Kuzu statement, with the thread it ran on: the connection must never be
# used from the pipeline's background thread.
import kuzu  # noqa: E402
CONN_THREADS = []
_orig_kuzu_exec = kuzu.Connection.execute


def _spy_kuzu_exec(self, *a, **kw):
    CONN_THREADS.append(threading.get_ident())
    return _orig_kuzu_exec(self, *a, **kw)


def orders_off():
    """No standing order eats a pulse: an obedience turn is inline (no model) and
    takes the floor of its pulse, which would hide the pipeline's own rhythm."""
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
    """Let every background job finish: release any gate, wait for the slot."""
    g = fake.gate
    if g is not None:
        g.set()
    wait_until(lambda: not tick_engine._ambient_busy, 15)
    fake.gate = None


def reset(scene=False):
    settle()
    npc_scene.drop_job("probe reset")
    npc_scene._scene = None
    ps.release_background()
    ie._notes.clear()
    ie._live_approaches.clear()
    ie._room_waiters.clear()
    del ie._pending_decisions[:]
    ie._llm_inflight["cid"] = None
    ie._paused["on"] = False
    conductor.reset()
    main.active_parley_members = set()
    for c in (A, B):
        locations[c] = R0
    locations[player_id] = R_FAR
    fake.calls.clear()
    fake.max_inflight = 0
    del EXEC_LOG[:]


def open_scene(opening=None, tone=None):
    ok = npc_scene.open_scene(conn, fort, SA, SB, R0, de.now_abs(conn),
                              opening=opening, reason="probe", tone=tone,
                              locations=locations)
    sc_ = npc_scene.live()
    if sc_ is not None:
        sc_["labels"] = {}               # a known pair: nothing varies
        sc_["sess"].label_maps = {}
    return ok, sc_


def pump_once(ai=None):
    events = []
    ie.pump(conn, fort, locations, de._load_roster(conn, fort), player_id,
            events, fake if ai is None else ai)
    return events


def hist_len():
    sc_ = npc_scene.live()
    return len(sc_["sess"].history) if sc_ else None


try:
    main.fire_reckoning = lambda **kw: _RECK.__setitem__("n", _RECK["n"] + 1)
    main.generate_single_character_memory = lambda *a, **kw: None
    _dl.shut_in = lambda *a, **kw: False          # the door law is not on trial
    main.ai_client = fake
    ie._execute = _spy_exec
    kuzu.Connection.execute = _spy_kuzu_exec
    orders_off()
    main.character_locations[A] = R0
    main.character_locations[B] = R0

    # =======================================================================
    # A. THE RHYTHM
    # =======================================================================
    print("\n--- A. next_pulse_ms ---")
    conductor.reset()
    now = 1000.0
    check("A1 nothing measured yet: a job just started is expected in "
          "DEFAULT_JOB_S (+ margin), inside the clamp",
          conductor.next_pulse_ms(True, since=now, now=now)
          == int(max(1500, min(10000, conductor.DEFAULT_JOB_S * 1000 + 250))))
    conductor.reset()
    for s_ in (3.0, 3.0, 3.0):
        conductor.record_duration(s_)
    check("A2 the expectation is the recent mean: 3 s, 1 s taken -> 2.25 s "
          "(2 s left + the margin)",
          conductor.next_pulse_ms(True, since=now - 1.0, now=now) == 2250)
    check("A3 a job nearly done never advertises less than the floor (1500)",
          conductor.next_pulse_ms(True, since=now - 2.95, now=now) == 1500)
    check("A4 a job that is overdue is still the floor, never negative",
          conductor.next_pulse_ms(True, since=now - 99.0, now=now) == 1500)
    conductor.reset()
    conductor.record_duration(60.0)
    check("A5 a very slow model is clamped at the ceiling (10000)",
          conductor.next_pulse_ms(True, since=now, now=now) == 10000)
    check("A6 nothing in flight and nothing able to act: 20000",
          conductor.next_pulse_ms(False, quiet=True) == 20000)
    check("A7 nothing in flight but something able to act: the floor, 1500, "
          "so the next pulse starts the next job promptly",
          conductor.next_pulse_ms(False, quiet=False) == 1500)
    conductor.reset()
    for s_ in (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0):
        conductor.record_duration(s_)
    check("A8 only the last WINDOW durations count",
          abs(conductor.expected_job_s()
              - sum((3.0, 4.0, 5.0, 6.0, 7.0, 8.0)) / 6) < 1e-9)
    check("A9 the floor of the pulse throttle is the lowest the response may "
          "advertise (PULSE_MIN_GAP_S 1.5 s = FLOOR_MS)",
          main.PULSE_MIN_GAP_S == conductor.FLOOR_MS / 1000.0)

    # =======================================================================
    # B. A DECISION RIDES THE PIPELINE
    # =======================================================================
    print("\n--- B. a decision, applied on the next pulse ---")
    reset()
    league_on()
    fake.gate = threading.Event()                  # closed: the model is "thinking"
    pump_once()
    check("B1 pulse N starts ONE job: one model request, the slot held, "
          "nothing executed yet",
          wait_until(lambda: len(fake.calls) == 1) and ie._slot_busy()
          and not EXEC_LOG and not ie._pending_decisions,
          f"calls={fake.kinds()} busy={ie._slot_busy()}")
    check("B2 ...and it is a decision, on a thread that is not the request's",
          fake.calls and fake.calls[0]["kind"] == "decision"
          and fake.calls[0]["thread"] != MAIN_THREAD)
    pump_once()
    pump_once()
    check("B3 pulses while it runs start NOTHING (never two jobs in flight)",
          len(fake.calls) == 1 and fake.max_inflight == 1 and not EXEC_LOG,
          f"calls={fake.kinds()} max={fake.max_inflight}")
    ms = main._next_pulse_ms()
    check("B4 ...and the response advertises when it should be done "
          "(inside 1500..10000)", ms is not None and 1500 <= ms <= 10000,
          str(ms))
    first_soul = None
    old_gate = fake.gate
    old_gate.set()
    check("B5 the job answers: the slot is free and the decision waits to be "
          "applied by the request thread",
          wait_until(lambda: not ie._slot_busy()
                     and len(ie._pending_decisions) == 1))
    first_soul = (ie._pending_decisions[0][0] or {}).get("cid") \
        if ie._pending_decisions else None
    check("B6 ...nothing has been executed by the background thread",
          not EXEC_LOG)
    fake.gate = threading.Event()                  # job 2 will hold, closed
    pump_once()
    check("B7 the next pulse APPLIES the decision (executed on the request "
          "thread)...",
          len(EXEC_LOG) == 1 and EXEC_LOG[0][0] == first_soul
          and EXEC_LOG[0][2] == MAIN_THREAD, str(EXEC_LOG))
    check("B8 ...and STARTS THE NEXT JOB IN THAT SAME PULSE (a second request, "
          "for someone else)",
          wait_until(lambda: len(fake.calls) == 2) and ie._slot_busy()
          and fake.calls[1]["kind"] == "decision",
          f"calls={fake.kinds()}")
    settle()
    pump_once()          # applies job 2; starts job 3 (open gate: finishes)
    settle()
    check("B9 a decision's lifecycle never broke the single-flight slot "
          "(at most one request in flight, ever)", fake.max_inflight == 1)

    # =======================================================================
    # C. A SCENE LINE RIDES THE PIPELINE
    # =======================================================================
    print("\n--- C. a scene line: prepared on N, committed on N+1 ---")
    reset()
    league_off()
    ok, sc = open_scene()
    check("C0 the stage: a scene is open between the two, the lord elsewhere",
          ok and sc is not None)
    turns0 = dict(sc["turns"])
    fake.gate = threading.Event()
    del CONN_THREADS[:]
    pump_once()
    job = npc_scene.pending_job()
    check("C1 pulse N PREPARES the line: a job exists, the model call is under "
          "way on another thread, the prompt is built",
          job is not None and job.plan is not None
          and wait_until(lambda: len(fake.calls) == 1)
          and fake.calls[0]["kind"] == "dialogue"
          and fake.calls[0]["thread"] != MAIN_THREAD
          and ie._slot_busy())
    check("C2 ...and NOTHING of the turn has landed: no history, no counters, "
          "no last speaker",
          hist_len() == 0 and dict(sc["turns"]) == turns0
          and sc["last_speaker"] is None and not sc["lines"],
          f"hist={hist_len()} turns={sc['turns']}")
    speaker1 = job.speaker_cid if job else None
    pump_once()
    check("C3 a pulse while it runs does nothing more (still one request, no "
          "commit)",
          len(fake.calls) == 1 and hist_len() == 0
          and npc_scene.pending_job() is job)
    ms = main._next_pulse_ms()
    check("C4 ...and the response says to come back when it is done",
          ms is not None and 1500 <= ms <= 10000, str(ms))
    g1 = fake.gate
    g1.set()
    check("C5 the model answers: the job is done, still uncommitted",
          wait_until(lambda: job is not None and job.done and not ie._slot_busy())
          and hist_len() == 0)
    fake.gate = threading.Event()           # the NEXT line will hold, closed
    pump_once()
    check("C6 pulse N+1 COMMITS the line on the request thread: the turn is in "
          "the history, the counters moved, the speaker is recorded",
          hist_len() >= 1 and sc["turns"].get(speaker1) == 1
          and sc["last_speaker"] == speaker1 and sc["lines"],
          f"hist={hist_len()} turns={sc['turns']} last={sc['last_speaker']}")
    check("C7 ...and the NEXT line's job started in that same pulse, for the "
          "other soul",
          wait_until(lambda: len(fake.calls) == 2)
          and npc_scene.pending_job() is not None
          and npc_scene.pending_job() is not job
          and npc_scene.pending_job().speaker_cid not in (None, speaker1),
          f"calls={fake.kinds()}")
    check("C8 the model call never ran on the request thread, and the Kuzu "
          "connection was never used from a background thread",
          all(c["thread"] != MAIN_THREAD for c in fake.calls)
          and not (set(CONN_THREADS)
                   & {c["thread"] for c in fake.calls}) and bool(fake.calls),
          f"bg={[c['thread'] for c in fake.calls]} conn={set(CONN_THREADS)}")
    check("C9 the commit grew the line through the REAL finish (resolve_turn "
          "ran its post-call half: the voiced line is in the scene's record)",
          any("Line number 1" in ln for ln in sc["lines"]),
          str(sc["lines"]))
    settle()
    pump_once()
    settle()
    check("C10 only one request was ever in flight across the whole scene "
          "sequence", fake.max_inflight == 1)
    check("C11 with only a scene to serve, it gets EVERY turn (the league had "
          "nothing)", fake.kinds() and set(fake.kinds()) == {"dialogue"},
          str(fake.kinds()))

    # =======================================================================
    # D. ALTERNATION
    # =======================================================================
    print("\n--- D. a live scene and a league soul take turns ---")
    reset()
    league_on()
    ok, sc = open_scene()
    fake.gate = None
    seq = []
    for _i in range(8):
        before = len(fake.calls)
        pump_once()
        wait_until(lambda: len(fake.calls) > before or not ie._slot_busy(), 5)
        settle()
        # One entry per JOB STARTED: a decision may ask the model twice (a
        # re-ask for a missing `resolve`) and that is still one job.
        if len(fake.calls) > before:
            seq.append(fake.calls[before]["kind"])
        # keep the league's soul eligible each round: the point is the TURNS,
        # not how long the keep takes to tire.
        for k_ in [k for k in list(ie._notes) if k not in (A, B)]:
            ie._notes.pop(k_, None)
        if npc_scene.live() is None:
            break
    check("D1 the first starts alternate scene / league: no two of the same "
          "kind back to back while both have work",
          len(seq) >= 4 and all(seq[i] != seq[i + 1]
                                for i in range(min(len(seq), 6) - 1)),
          str(seq))
    check("D2 ...and both kinds really ran", "dialogue" in seq and "decision" in seq,
          str(seq))
    check("D3 never two in flight", fake.max_inflight == 1,
          str(fake.max_inflight))
    # a council holds the league's floor but not the scene's
    reset()
    league_on()
    ok, sc = open_scene()
    _orig_formal = ps.formal_live
    ps.formal_live = lambda: True
    try:
        fake.gate = threading.Event()
        conductor.note_start("scene")      # the league's turn: the scene is the fallback
        pump_once()
        check("D4 while a council sits NOTHING DECIDES, but the live scene still "
              "has its turns (the old gate, kept)",
              wait_until(lambda: len(fake.calls) >= 1)
              and fake.calls[0]["kind"] == "dialogue", str(fake.kinds()))
        settle()
    finally:
        ps.formal_live = _orig_formal
    reset()
    league_on()
    ok, sc = open_scene()
    ie._paused["on"] = True
    fake.gate = None
    pump_once()
    check("D5 a paused actor loop starts nothing at all and reports idle (20 s)",
          not fake.calls and main._next_pulse_ms() == 20000,
          f"{fake.kinds()} {main._next_pulse_ms()}")
    ie._paused["on"] = False
    # RE-POINTED 2026-10-06 (conductor phase 3). D6 was "a talk parked on a game
    # minute the lord has not spent starts nothing - the league gets the slot":
    # it set the scene's `beat_min` ahead of the clock and watched the pump skip
    # the scene. The gate is gone - a talk the lord can hear is no longer parked
    # on his clock - so D6 now pins the opposite, the user's rule: with the lord
    # IN the room and the game clock standing still, the scene takes its turn on
    # the pipeline exactly as one nobody hears does.
    reset()
    league_on()
    ok, sc = open_scene()
    locations[player_id] = R0                    # the lord is in the room...
    clock0 = de.now_abs(conn)                    # ...and the clock stands still
    fake.gate = threading.Event()
    pump_once()
    check("D6 a talk the lord can hear is not parked on his clock: it takes the "
          "slot on its turn (a scene line, not a league decision)",
          wait_until(lambda: len(fake.calls) == 1)
          and fake.calls[0]["kind"] == "dialogue"
          and "beat_min" not in sc and de.now_abs(conn) == clock0,
          f"{fake.kinds()} clock {clock0}->{de.now_abs(conn)}")
    settle()
    # no voice: the old synchronous lane, kept (the scene closes at once)
    reset()
    league_on()
    ok, sc = open_scene()
    _orig_adv = npc_scene.advance
    _adv2 = []
    npc_scene.advance = lambda *a, **k: _adv2.append(1)
    try:
        ie.pump(conn, fort, locations, de._load_roster(conn, fort), player_id,
                [], None)
    finally:
        npc_scene.advance = _orig_adv
    check("D7 a pump with NO voice (ai_client None) still advances the scene "
          "synchronously, exactly once, and returns", len(_adv2) == 1,
          str(_adv2))

    # =======================================================================
    # E. STALE RESULTS ARE DISCARDED
    # =======================================================================
    print("\n--- E. a result the world has moved on from ---")

    def staged_job():
        """A scene line prepared and answered, awaiting its commit."""
        reset()
        league_off()
        ok_, sc_ = open_scene()
        fake.gate = threading.Event()
        pump_once()
        job_ = npc_scene.pending_job()
        wait_until(lambda: len(fake.calls) == 1)
        return sc_, job_

    # E1: the other soul walked out
    sc, job = staged_job()
    locations[B] = R_FAR if R_FAR != R0 else "probe_elsewhere"
    fake.gate.set()
    wait_until(lambda: job.done)
    n_before = hist_len()
    fake.gate = threading.Event()
    pump_once()
    check("E1 a speaker who walked out: the line is DISCARDED - the history is "
          "exactly as it was",
          n_before == 0 and (hist_len() in (0, None)),
          f"before={n_before} after={hist_len()}")
    pump_once()
    check("E2 ...and the next prepare closes the talk, 'they parted'",
          npc_scene.live() is None)
    locations[B] = R0
    # E3: the scene closed under the line
    sc, job = staged_job()
    npc_scene.close("the probe closed it")
    check("E3 the talk closes while its line is in flight: the line is dropped "
          "at once (no job left, the suspended turn closed)",
          npc_scene.pending_job() is None)
    fake.gate.set()
    wait_until(lambda: job.done)
    h_hist = len(sc["sess"].history)
    pump_once()
    check("E4 ...and what the model said afterwards is never written",
          len(sc["sess"].history) == h_hist and npc_scene.live() is None)
    # E5: a soul died
    sc, job = staged_job()
    ie.forget(A)
    check("E5 a soul is forgotten (death, exile) mid-line: her line is dropped",
          npc_scene.pending_job() is None)
    fake.gate.set()
    settle()
    # E6: the lord drew one of them into his parley
    sc, job = staged_job()
    main.active_parley_members = {B}
    fake.gate.set()
    wait_until(lambda: job.done)
    h0 = len(sc["sess"].history)
    fake.gate = threading.Event()
    pump_once()
    check("E6 the lord drew a speaker into his parley: the line is discarded",
          len(sc["sess"].history) == h0)
    pump_once()
    check("E7 ...and the talk is closed ('the lord called one of them away')",
          npc_scene.live() is None)
    main.active_parley_members = set()
    settle()

    # =======================================================================
    # F. THE PROMPT IS BYTE-FOR-BYTE WHAT IT WAS
    # =======================================================================
    print("\n--- F. the prompt, rendered through both paths ---")
    reset()
    main.character_locations[A] = R0
    main.character_locations[B] = R0
    _p, _all = main.fetch_characters(conn, scene_ids={A, B})
    npc_a = next((c for c in _all if c["id"] == A), None)
    pair = [c for c in _all if c["id"] in (A, B)]
    hist = [(SB["name"], "Shall we take the air?")]
    check("F0 the stage: the mover is in the cast", npc_a is not None
          and len(pair) == 2)

    def render(lane, note=None, split=False):
        rec = FakeClient()
        sess_ = ps.NpcParley([A, B])
        kw = {"sess": sess_, "lane": lane}
        if note:
            kw["turn_note"] = note
        if split:
            plan = main.run_dialogue_generation(
                rec, npc_a, hist, conn, pair, defer_call=True, **kw)
            built = (plan.system_prompt, plan.user_prompt)
            out = main.dialogue_call(rec, plan)
        else:
            built = None
            out = main.run_dialogue_generation(rec, npc_a, hist, conn, pair, **kw)
        return rec.calls[-1]["messages"], out, built

    def _first_diff(a, b):
        """Where two message lists part (the failure detail only)."""
        for i, (x, y) in enumerate(zip(a or [], b or [])):
            cx, cy = str(x.get("content")), str(y.get("content"))
            if cx != cy:
                k = next((j for j in range(min(len(cx), len(cy))) if cx[j] != cy[j]),
                         min(len(cx), len(cy)))
                return f"msg {i} at {k}: {cx[max(0, k - 120):k + 200]!r} /// {cy[max(0, k - 120):k + 200]!r}"
        return f"lengths {len(a or [])} / {len(b or [])}"

    for lane, note in (("player", None), ("background", None),
                       ("background", "A walk is proposed. ")):
        m1, o1, _b = render(lane, note, split=False)
        m2, o2, built = render(lane, note, split=True)
        tag = f"{lane}{'+note' if note else ''}"
        check(f"F1 [{tag}] the model is sent EXACTLY the same messages "
              f"(system and user, byte for byte)", m1 == m2 and bool(m1), _first_diff(m1, m2))
        check(f"F2 [{tag}] ...and the plan's prompt IS what was sent",
              built == (m2[0]["content"], m2[1]["content"]))
        check(f"F3 [{tag}] ...and the turn that comes back is the same "
              f"twelve-tuple (words, action, order, prompt log)",
              o1[:9] == o2[:9] and o1[9] == o2[9] and o1[10] == o2[10]
              and len(o1) == len(o2) == 12, f"{o1[:3]} / {o2[:3]}")

    # the wrapper makes today's call: no defer_call, on the calling thread
    _seen = []
    _orig_rdg = main.run_dialogue_generation

    def _rdg_stub(client, npc, hist_, conn_, chars, **kw):
        _seen.append({"kw": dict(kw), "thread": threading.get_ident()})
        return ("t", "", "A plain stub line.", {}, None, False, False, None,
                "none", "prompt", None, {"deeds": None})

    main.run_dialogue_generation = _rdg_stub
    try:
        sess_f = ps.NpcParley([A, B])
        pt.resolve_turn(main, conn, fake, None, pair, {c["id"]: c for c in pair},
                        pair, pair[0], {"bid": 10, "interrupt": False,
                                        "motive": "probe"},
                        actor=None, source_text=None,
                        trade_side_effects=False, full_brackets=False,
                        sess=sess_f, tag="scene")
    finally:
        main.run_dialogue_generation = _orig_rdg
    check("F4 resolve_turn (the player's door and every other caller) makes "
          "today's call: build+call+parse in ONE run_dialogue_generation, no "
          "defer_call, the calling thread",
          len(_seen) == 1 and "defer_call" not in _seen[0]["kw"]
          and _seen[0]["thread"] == MAIN_THREAD
          and _seen[0]["kw"].get("lane") == "background", str(_seen))

    # a scene line on the pipeline sends what its synchronous twin sends
    def scene_steps_messages():
        """Prepare a scene line's turn to the model seam; return the messages
        a synchronous run would send and the pipeline's build+call would send."""
        reset()
        league_off()
        ok_, sc_ = open_scene()
        gen = npc_scene._advance_gen(
            conn, fort, locations, de._load_roster(conn, fort), player_id, [],
            fake, de.now_abs(conn), split=True, clock={"now_min": None})
        req = next(gen)
        n0 = len(fake.calls)
        plan = req.build()
        req.run()                       # the synchronous call (builds again)
        sync_msgs = fake.calls[n0]["messages"]
        req.call(plan)                  # the pipeline's second half
        pipe_msgs = fake.calls[n0 + 1]["messages"]
        gen.close()
        return sync_msgs, pipe_msgs

    sm, pm_ = scene_steps_messages()
    check("F5 a scene line prepared for the pipeline sends the model exactly "
          "what the synchronous call sends", bool(sm) and sm == pm_)

    # =======================================================================
    # G. THE BODY REFEREE IS GONE
    # =======================================================================
    print("\n--- G. no body referee on a scene line ---")
    reset()
    league_off()
    ok, sc = open_scene()
    fake.speech_for = lambda n: ("*She sits down on the bench by the fire and "
                                 "warms her hands, then rises and kneels.* "
                                 "I shall sit here a while.")
    fake.gate = None
    pump_once()
    wait_until(lambda: npc_scene.pending_job() is not None
               and npc_scene.pending_job().done)
    n_req = len(fake.calls)
    pump_once()
    wait_until(lambda: len(fake.calls) >= n_req, 5)
    settle()
    n_ref = fake.kinds().count("referee")
    from db import pose_store  # noqa: E402
    st_a = (pose_store.get_pose(conn, A) or {}).get("station")
    st_b = (pose_store.get_pose(conn, B) or {}).get("station")
    check("G1 the line is all sitting and standing words and costs exactly ONE "
          "model request - and committing it asks no referee anything",
          n_req == 1 and n_ref == 0 and set(fake.kinds()) <= {"dialogue"},
          f"requests before the commit: {n_req} {fake.kinds()}")
    check("G2 ...and her prose moved nobody's body (no pose written)",
          not st_a and not st_b, f"{st_a} / {st_b}")
    check("G3 the body referee is not in this build at all",
          not hasattr(main, "classify_body"))
    fake.speech_for = None

    # =======================================================================
    # H. THE PULSE RESPONSE (main.idle_pulse) advertises the rhythm
    # =======================================================================
    print("\n--- H. next_pulse_ms on the pulse response ---")

    def http_pulse():
        main._last_pulse["t"] = 0.0
        return main.idle_pulse(main.IdlePulseRequest())

    reset()
    league_off()
    ok, sc = open_scene()
    locations[player_id] = R_FAR                  # in the fort, not in their room
    fake.gate = threading.Event()
    r1 = http_pulse()
    check("H1 a job in flight: the response carries next_pulse_ms, inside "
          "1500..10000, and says it dispatched",
          isinstance(r1.get("next_pulse_ms"), int)
          and 1500 <= r1["next_pulse_ms"] <= 10000 and r1.get("dispatched")
          and wait_until(lambda: len(fake.calls) == 1), str(r1))
    settle()
    npc_scene.drop_job("probe H")
    npc_scene._scene = None
    ps.release_background()
    reset()
    league_off()
    locations[player_id] = R_FAR
    # "Nothing at all can act" holds the lord's day still too (db/lord_day,
    # 2026-10-19): its daily word - recorded by an earlier section's pulse -
    # would walk the page up with real news (word.deliver_pass). On an
    # unplayed world the page's once-ever introduction (valet_engine.intro_pass)
    # has not fired yet either and would stage a live approach (feet=True).
    from db import lord_day as _ld_h
    from db import word as _wd_h
    from db import valet_engine as _ve_h
    _ld_pass, _wd_pass, _ve_pass = (
        _ld_h.pass_, _wd_h.deliver_pass, _ve_h.intro_pass)
    _ld_h.pass_ = lambda *a, **k: {}
    _wd_h.deliver_pass = lambda *a, **k: None
    _ve_h.intro_pass = lambda *a, **k: False
    try:
        r2 = http_pulse()
        r2b = http_pulse()
    finally:
        _ld_h.pass_, _wd_h.deliver_pass, _ve_h.intro_pass = (
            _ld_pass, _wd_pass, _ve_pass)
    check("H2 nothing at all can act: next_pulse_ms is 20000",
          r2b.get("next_pulse_ms") == 20000 and not fake.calls, str(r2b))
    reset()
    league_on()
    r3 = None
    fake.gate = threading.Event()
    r3 = http_pulse()
    check("H3 a league soul acting: a job in flight again advertises its "
          "expected finish", wait_until(lambda: len(fake.calls) == 1)
          and 1500 <= (r3.get("next_pulse_ms") or 0) <= 10000, str(r3))
    settle()
    main._last_pulse["t"] = time.monotonic()
    r4 = main.idle_pulse(main.IdlePulseRequest())
    check("H4 a throttled pulse (inside PULSE_MIN_GAP_S) is answered at once "
          "and still carries the rhythm",
          r4.get("throttled") is True
          and isinstance(r4.get("next_pulse_ms"), int), str(r4))

finally:
    try:
        settle()
    except Exception:
        pass
    npc_scene.drop_job("probe over")
    npc_scene._scene = None
    ps.release_background()
    ie._paused["on"] = False
    try:
        kuzu.Connection.execute = _orig_kuzu_exec
        main.fire_reckoning = _orig["reck"]
        main.generate_single_character_memory = _orig["mem"]
        main.active_parley_members = _orig["parley"]
        main.ai_client = _orig["ai"]
        ie._execute = _orig_exec
        _dl.shut_in = _orig_shut
        league_on()
        orders_on()
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")
    time.sleep(0.3)      # daemon threads

# --- RG: the reading gap (user, 2026-10-06: "add 3 more seconds") ------------
conductor.reset()
check("RG1 with no line shown, the ready beat is the floor",
      conductor.next_pulse_ms(False) == conductor.READY_MS)
conductor.note_line_shown()
_rg = conductor.next_pulse_ms(False)
check("RG2 a line just shown holds the next pulse for the reading gap "
      "(LINE_GAP_S, ~7 s), not the 1.5 s ready beat",
      int(conductor.LINE_GAP_S * 1000) - 500 <= _rg <= int(conductor.LINE_GAP_S * 1000),
      str(_rg))
check("RG3 ...and a job in flight that would finish sooner waits for it too",
      conductor.next_pulse_ms(True, since=time.monotonic()) >= _rg - 500)
conductor.set_quiet(True)
check("RG4 a quiet beat (no line can come) is not touched by the gap",
      conductor.next_pulse_ms(False) == conductor.QUIET_MS)
conductor.reset()
check("RG5 a reset forgets the shown line",
      conductor.next_pulse_ms(False) == conductor.READY_MS)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
