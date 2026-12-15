"""
THE CONDUCTOR, PHASE 2 - THE LEAGUE IN ROUNDS, GATED BY GAME TIME
(plans/conductor.md), pinned.

The user's rule (2026-10-06): the league does not loop back around unless a number
of minutes passes IN GAME, so that a lord who is truly AFK does not come back to
hours of life done in two minutes of his clock. A pulse buys no game time - the
clock moves only with the lord's own actions - so AFK means a frozen clock.

  A. THE ROUND. Every eligible soul gets ONE ordinary turn per round, most urgent
     first; a soul who has acted is skipped for the rest of the round (even once
     her cooldown has run out - the round is the only gate left); a spent round on
     a frozen clock simply ENDS: twelve more pulses start nothing, the round
     number does not move, the pulse says lazy (20 s); the monitor says so once.
  B. GATED BY GAME TIME. ROUND_MIN - 1 minutes on the game clock open nothing;
     ROUND_MIN minutes open round 2 and everyone has a turn again.
  C. BUSY SOULS sit out and keep their turn: a soul occupied until a game minute
     in the future is passed over - the pulse does NOT discharge her - and takes
     her unspent turn when she is free, if the round is still open.
  D. THE URGENT JUMP. A soul who has had her turn and then has MAIL come onto her
     plate takes ONE extra turn in the same round; the same letter never grants
     it twice, and a second letter after the extra does not either. A soul with
     nothing new gets none. (priority_queue really reports the letter's token.)
  E. OUTSIDE THE ROUND. A due courtship date, a forced need at its critical band
     and an obedience turn (someone else's standing order) all run with the round
     SPENT, and spend no round turn.
  F. INLINE TURNS DO NOT EAT THE PULSE. An obedience turn, a courtship seek_person
     and a forced need each run inline AND a model job still starts in the same
     pulse; the pulse metronome ticks once, not twice; one inline turn per pulse.
  G. A DEFERRED TURN KEEPS ITS TURN: the round gives it back.
  H. FEET. A spent round with a soul still walking is not "quiet" (the 20 s beat
     would make her crawl): the pulse keeps the gait's own beat.
  I. THE ROUND'S BOOKKEEPING (db/conductor.py), unit by unit.

No real LLM: a fake client, gated by threading.Events so each state is held still.
The league is a small controlled list (a stand-in priority_queue), except in D
where the real one reports the letter. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe round_probe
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
import tick_engine  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import order_engine as oe  # noqa: E402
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

TOD0 = 11 * 60                      # mid-morning (minute of the game day): everyone awake
ph.set_clock(conn, TOD0)
BASE = de.now_abs(conn)             # ...as an ABSOLUTE game minute (what next_after counts)
DAY_KEY = de.date_of_abs(BASE).isoformat()
roster = de._load_roster(conn, fort)
cands = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != player_id and not m.get("is_player")
         and not is_infant(m.get("age"))
         and not ie._is_asleep(m, 11, DAY_KEY)]
if len(cands) < 5:
    print("SKIP: fewer than five awake adult enriched souls in this fort.")
    sys.exit(0)
SOULS = cands[:5]
S1, S2, S3, S4, S5 = [m["cid"] for m in SOULS]
FOUR = SOULS[:4]
locations = main.character_locations
print(f"[probe] fort {fort}  rooms {R0} / {R_FAR}\n"
      f"  league: " + ", ".join(m["name"] for m in FOUR))


# --- the fake model --------------------------------------------------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [types.SimpleNamespace(message=_Msg(content))]
        self.usage = None


class FakeClient:
    """Answers every idle decision with a brood. (A brood holds her OCCUPY_MIN
    ["brood"] game minutes now - the model's own `again_min` is not read - so a
    soul who has had her turn is busy past ROUND_MIN and past the urgent extra's
    floor slack: the sections below that need a soul "only past her floor" stamp
    that floor themselves.) `gate` holds the
    next calls on an Event so the probe can read the pipeline while a job is in
    flight."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.gate = None
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        sysm = (msgs[0].get("content") if msgs else "") or ""
        kind = "decision" if ie.IDLE_STATIC_RULES[:80] in sysm else "other"
        if kind == "other":
            raise RuntimeError("no model in a probe")
        with self.lock:
            self.calls.append({"kind": kind})
        gate = self.gate
        if gate is not None:
            gate.wait(30)
        body = {"reasoning": "probe", "intent": "brood", "target": None,
                "doing": "stares at the wall"}
        return _Resp(json.dumps(body))


fake = FakeClient()

# --- stand-ins ---------------------------------------------------------------------
from db import door_locks as _dl  # noqa: E402
from db import post_engine as _pe  # noqa: E402

_orig = {
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "parley": getattr(main, "active_parley_members", set()),
    "pq": ie.priority_queue,
    "mail": _pe.souls_with_unanswered_mail,
    "date_due": rom.date_due,
    "note_present": rom.note_present,
    "needs_read": ie._needs_read,
    "exec": ie._execute,
    "shut_in": _dl.shut_in,
    "gotos": ie._advance_gotos,
}

EXEC_LOG = []                # (cid, intent, obedience, why) of every _execute
STUB = {"forced": False, "courting": False}
LEAGUE = {"souls": FOUR, "urgent": {}}


def _spy_exec(conn_, fort_, ctx, decision, *a, **kw):
    d = decision or {}
    EXEC_LOG.append((ctx.get("cid"), d.get("intent"), bool(d.get("obedience")),
                     d.get("why")))
    if d.get("why") == "courting":
        return "seek:begin"                    # the hunt is not on trial
    if d.get("understudy") and d.get("intent") in ("eat", "rest", "feed"):
        return d.get("intent")                 # the forced lane's body act is not on trial
    return _orig["exec"](conn_, fort_, ctx, decision, *a, **kw)


def _fake_pq(conn_, fort_id, roster_, pid_, locs_, now_min_):
    ie._league_urgent = {c: frozenset(v) for c, v in LEAGUE["urgent"].items()}
    return [(10.0 - i, m, "probe") for i, m in enumerate(LEAGUE["souls"])]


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


def clock():
    return de.now_abs(conn)


def at(minutes_after_base):
    ph.set_clock(conn, TOD0 + minutes_after_base)


def reset(souls=None):
    """A clean slate: round, notes, orders, clock at BASE, the controlled league."""
    settle()
    npc_scene.drop_job("probe reset")
    npc_scene._scene = None
    ps.release_background()
    ie._notes.clear()
    del ie._pending_decisions[:]
    ie._llm_inflight["cid"] = None
    ie._paused["on"] = False
    ie._date_holds.clear()
    ie._league_urgent = {}
    conductor.reset()
    oe._save(conn, {})
    main.active_parley_members = set()
    for m in SOULS:
        locations[m["cid"]] = R0
    locations[player_id] = R_FAR
    LEAGUE["souls"] = souls or FOUR
    LEAGUE["urgent"] = {}
    STUB["forced"] = False
    rom.date_due = lambda *a, **k: None
    ie._needs_read = lambda *a, **k: None
    ph.set_clock(conn, TOD0)
    fake.calls.clear()
    del EXEC_LOG[:]
    ie._decision_log.clear()


def pump_once(ai=True):
    ie.pump(conn, fort, locations, de._load_roster(conn, fort), player_id, [],
            fake if ai else None)


def step():
    """One pulse with the model gated: returns the cid a job was started for (or
    None), then lets the job finish so the next pulse applies it."""
    fake.gate = threading.Event()
    pump_once()
    cid = ie._llm_inflight.get("cid")
    settle()
    return cid


def lazy_ms():
    return main._next_pulse_ms()


def round_lines(applied):
    return [e for e in list(ie._decision_log)
            if e.get("kind") == "round" and e.get("applied") == applied]


try:
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    _dl.shut_in = lambda *a, **kw: False
    ie._execute = _spy_exec
    ie.priority_queue = _fake_pq
    _pe.souls_with_unanswered_mail = lambda *a, **k: {}
    rom.note_present = lambda *a, **k: None
    ie._advance_gotos = lambda *a, **k: None       # a probe's goto note stays put

    # =======================================================================
    # A. THE ROUND
    # =======================================================================
    print("\n--- A. one turn each, most urgent first, then it is spent ---")
    reset()
    n_log0 = len(ie._decision_log)
    started = [step() for _ in range(4)]
    check("A1 a round gives each eligible soul ONE turn, most urgent first "
          "(the league's own order)",
          started == [S1, S2, S3, S4], str(started))
    check("A2 ...and it is round 1, four turns taken",
          conductor.round_number() == 1 and conductor.round_turns() == 4)
    check("A3 the monitor said the round opened (once)",
          len(round_lines("round opens")) == 1
          and "round 1 opens" in round_lines("round opens")[0]["doing"])
    pump_once()                    # applies the fourth decision (and starts nothing)
    settle()
    for c in (S1, S2, S3, S4):
        ie._note(c)["next_after"] = 0              # every cooldown is OVER
        ie._note(c).pop("_cooling_seen", None)
    n_calls = len(fake.calls)
    again = [step() for _ in range(6)]
    check("A4 a soul who acted is skipped for the rest of the round - even "
          "with her cooldown run out, the round is the only gate left",
          again == [None] * 6 and len(fake.calls) == n_calls, str(again))
    # twelve more pulses on the frozen clock: nothing
    for _ in range(12):
        pump_once()
    check("A5 the clock is frozen: twelve more pulses start nothing and do NOT "
          "open another round",
          len(fake.calls) == n_calls and conductor.round_number() == 1
          and not ie._slot_busy() and clock() == BASE,
          f"calls {len(fake.calls)}/{n_calls} round {conductor.round_number()}")
    check("A6 ...and the pulse says NOTHING CAN ACT (the lazy 20 s beat)",
          lazy_ms() == conductor.QUIET_MS == 20000 and conductor.is_quiet(),
          str(lazy_ms()))
    # Reworded 2026-10-06 (user: "no-one took a turn on the second round"): a
    # round with nobody free is WAITING, not over - busy souls take their turn
    # in it as they come free. The line is still said once per round.
    check("A7 the monitor says the round is waiting (nobody free) - ONCE, however "
          "many quiet pulses follow",
          len(round_lines("round waits")) == 1
          and "round 1: everyone is busy for now" in round_lines("round waits")[0]["doing"])

    # =======================================================================
    # B. GATED BY GAME TIME
    # =======================================================================
    print("\n--- B. a new round opens only when ROUND_MIN game minutes pass ---")
    at(conductor.ROUND_MIN - 1)
    pump_once()
    check("B1 ROUND_MIN - 1 game minutes later: no new round, nobody acts",
          conductor.round_number() == 1 and step() is None
          and len(fake.calls) == n_calls)
    at(conductor.ROUND_MIN)
    started = [step() for _ in range(4)]
    check("B2 ROUND_MIN game minutes later: round 2 opens and everyone has a "
          "turn again, most urgent first",
          conductor.round_number() == 2 and started == [S1, S2, S3, S4],
          f"{conductor.round_number()} {started}")
    check("B3 ...the monitor logged the second opening",
          len(round_lines("round opens")) == 2)
    at(conductor.ROUND_MIN * 7)
    pump_once()
    settle()
    check("B4 a new round opens on the minute count and not because the "
          "previous one ran out: a long gap (seventy minutes) opens exactly ONE "
          "round, round 3 - not rounds 3 to 8",
          conductor.round_number() == 3, str(conductor.round_number()))

    # =======================================================================
    # C. BUSY SOULS KEEP THEIR TURN
    # =======================================================================
    print("\n--- C. a busy soul sits out and keeps her turn ---")
    reset()
    ie._note(S2)["next_after"] = BASE + 4          # occupied four game minutes
    first = [step() for _ in range(4)]
    check("C1 a soul occupied until a game minute in the future is passed over; "
          "the rest take their turns, and she keeps hers",
          first[:3] == [S1, S3, S4] and first[3] is None
          and not conductor.round_has_acted(S2), str(first))
    for _ in range(12):
        pump_once()
    settle()
    check("C2 twelve frozen pulses do NOT discharge her (the pulse standing in "
          "for a minute is exactly what the rounds retire)",
          not conductor.round_has_acted(S2) and conductor.round_number() == 1)
    at(5)                                          # inside the open round
    got = step()
    check("C3 five game minutes on, the round still open: she takes her unspent "
          "turn", got == S2 and conductor.round_number() == 1, str(got))
    check("C4 ...and then the round is spent",
          step() is None and conductor.round_turns() == 4)

    # a LONG occupation: she sits the whole round out
    reset()
    ie._note(S2)["next_after"] = BASE + 600        # an afternoon's work
    first = [step() for _ in range(4)]
    check("C5 a soul at long work (hours of game time) takes no turn this round",
          first[:3] == [S1, S3, S4] and first[3] is None, str(first))
    # (their brood holds them OCCUPY_MIN["brood"] now, longer than ROUND_MIN:
    # the next round's turns are taken when they come free, so go past it)
    at(ie.OCCUPY_MIN["brood"] + 3)
    got = [step() for _ in range(4)]
    check("C6 ...nor the next one, while her work lasts (and the others go on)",
          got[:3] == [S1, S3, S4] and S2 not in got, str(got))

    # asleep, mid-walk, in a parley: not eligible either, and keep their turn
    reset()
    ie._note(S3)["goto"] = {"dest": R_FAR, "dest_name": "there", "name": "x",
                            "stalls": 0, "started_min": BASE,
                            "last_step_min": BASE, "last_step_tick": 0,
                            "started_tick": 0}
    main.active_parley_members = {S4}
    got = [step() for _ in range(4)]
    check("C7 a soul mid-walk (goto) and a soul in the lord's parley are passed "
          "over", got[:2] == [S1, S2] and got[2] is None
          and not conductor.round_has_acted(S3)
          and not conductor.round_has_acted(S4), str(got))
    main.active_parley_members = set()
    ie._notes[S3].pop("goto", None)
    got = [step(), step()]
    check("C8 ...and both take their unspent turns once the walk and the parley "
          "are over (the round still open)", got == [S3, S4], str(got))

    # held by the story or an engine: sits the round out, keeps her turn
    reset()
    _orig_ov, _orig_sf = de.live_overrides, ie.spoken_for_cids
    de.live_overrides = lambda conn_, fort_: {S2: R0}
    ie.spoken_for_cids = lambda: {S3}
    try:
        got = [step() for _ in range(4)]
        check("C9 a soul the story holds (gaol, sickbed, a staged beat) and a "
              "soul an engine holds (door, hail, muster) take no ordinary turn - "
              "and keep theirs",
              got[:2] == [S1, S4] and got[2] is None
              and not conductor.round_has_acted(S2)
              and not conductor.round_has_acted(S3), str(got))
    finally:
        de.live_overrides, ie.spoken_for_cids = _orig_ov, _orig_sf
    got = [step(), step()]
    check("C10 ...and take them once released, the round still open",
          got == [S2, S3], str(got))

    # =======================================================================
    # D. THE URGENT JUMP
    # =======================================================================
    print("\n--- D. mail after a turn grants ONE extra turn ---")
    reset()
    got = step()
    check("D0 the stage: S1 takes her turn", got == S1)
    check("D1 nothing new on anyone's plate: S1 does not get a second turn "
          "(the next soul goes)", step() == S2)
    # S1 is "only past her turn floor", as after a momentary act (the fake
    # model broods, which holds her OCCUPY_MIN["brood"] - a real occupation)
    ie._note(S1)["next_after"] = BASE + ie.TURN_COOLDOWN_MIN
    LEAGUE["urgent"] = {S1: {("mail", "L1")}}
    got = step()
    check("D2 a letter comes into S1's hand AFTER her turn: she takes ONE extra "
          "turn in the same round, ahead of the rest (most urgent first)",
          got == S1 and conductor.round_number() == 1, str(got))
    got = step()
    check("D3 the same letter never grants it twice (the next soul goes)",
          got == S3, str(got))
    LEAGUE["urgent"] = {S1: {("mail", "L1"), ("mail", "L2")}}
    got = step()
    check("D4 ...and a second letter after the extra does not either: ONE extra "
          "a round", got == S4, str(got))
    check("D5 a soul with nothing new gets no extra: the round is spent",
          step() is None)
    # the extra respects real occupation: a soul at long work is not dragged off
    reset()
    step()                                         # S1
    step()                                         # S2 (applies S1's decision)
    ie._note(S1)["next_after"] = BASE + 120        # she has gone to work
    LEAGUE["urgent"] = {S1: {("grievance", "5:ev1")}}
    got = step()
    check("D6 a fresh grievance after her turn would grant the extra, but a soul "
          "at long work is not dragged off it (the next soul goes)",
          got == S3, str(got))
    ie._note(S1)["next_after"] = BASE + 5          # only the turn floor
    got = step()
    check("D7 ...while a soul who is only past her turn FLOOR takes it",
          got == S1, str(got))

    # priority_queue itself reports the letter's token
    ie.priority_queue = _orig["pq"]
    reset()
    if not rows("MATCH (a:Character {id: $a})-[:SPOKE_WITH]-(b:Character "
                "{id: $b}) RETURN a.id", {"a": S1, "b": player_id}):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:SPOKE_WITH {minutes: 5}]->(b)",
                     {"a": S1, "b": player_id})
    roster_now = de._load_roster(conn, fort)
    lg0 = ie.priority_queue(conn, fort, roster_now, player_id, locations,
                            clock())
    if lg0:
        who = S1 if S1 in {m["cid"] for _s, m, _w in lg0} else lg0[0][1]["cid"]
        letter = {"id": "L_round_probe", "reply_due_minute": 10 ** 9}
        _pe.souls_with_unanswered_mail = lambda *a, **k: {who: letter}
        lg1 = ie.priority_queue(conn, fort, roster_now, player_id, locations,
                                clock())
        tok = ie._league_urgent.get(who, frozenset())
        check("D8 the real priority_queue reports a letter in hand as an urgent "
              "token carrying the LETTER's id (what 'newly given' is measured by)",
              ("mail", "L_round_probe") in tok, str(tok))
        _pe.souls_with_unanswered_mail = lambda *a, **k: {}
        ie.priority_queue(conn, fort, roster_now, player_id, locations, clock())
        check("D9 ...and drops it when the letter is answered",
              ("mail", "L_round_probe") not in
              ie._league_urgent.get(who, frozenset()))
    else:
        print("  (the real league is empty on this world copy; D8-D9 skipped)")
    ie.priority_queue = _fake_pq

    # =======================================================================
    # E. THE OUTSIDE LANES RUN WITH THE ROUND SPENT
    # =======================================================================
    print("\n--- E. courtship date, forced need, obedience: outside the round ---")

    def spent_round():
        """Round 1 spent: four turns taken, every cooldown over."""
        reset()
        for _ in range(4):
            step()
        for c in (S1, S2, S3, S4):
            ie._note(c)["next_after"] = 0
            ie._note(c).pop("_cooling_seen", None)
        del EXEC_LOG[:]
        n0 = len(fake.calls)
        return n0

    # E1: a courtship date that has come due
    n0 = spent_round()
    arc = {"id": "arc_round_probe", "courter": S1, "courtee": S2}
    rom.date_due = lambda *a, **k: arc
    pump_once()
    settle()
    cc = [e for e in EXEC_LOG if e[3] == "courting"]
    check("E1 a courtship date that has come due fires with the round SPENT "
          "(seek_person at the courtee, why courting)",
          len(cc) == 1 and cc[0][0] == S1 and cc[0][1] == "seek_person",
          str(EXEC_LOG))
    check("E2 ...it spent no round turn and started no model job",
          conductor.round_turns() == 4 and len(fake.calls) == n0)
    rom.date_due = lambda *a, **k: None

    # E3: a forced need at its critical band (M1 2026-12-07: Sims LEAGUE_FORCE
    # retired in 3cf9c42f; vampire THIRST_FORCE is the live forced lane).
    n0 = spent_round()
    _orig_thirst, _orig_prey = ie._thirst_of, ie._pick_prey
    ie._thirst_of = lambda conn_, cid, now: (5 if cid == S2 else None)
    ie._pick_prey = lambda conn_, cid, locs, roster, pid_, now, **kw: {
        "cid": S1, "name": "Prey", "in_reach": True, "is_player": False, "willing": False}
    try:
        pump_once()
        settle()
        forced = [e for e in EXEC_LOG if e[1] == "feed"]
        check("E3 a vampire at THIRST_FORCE is forced to feed with the round SPENT (the "
              "forced lane)", len(forced) == 1 and forced[0][0] == S2, str(EXEC_LOG))
        check("E4 ...it spent no round turn and started no model job",
              conductor.round_turns() == 4 and len(fake.calls) == n0)
    finally:
        ie._thirst_of, ie._pick_prey = _orig_thirst, _orig_prey

    # E5: an obedience turn (someone else's standing order)
    n0 = spent_round()
    rec_room = R_FAR if R_FAR != R0 else R0
    oe.give_order(conn, S1, "goto", rec_room, "the probe room", 240, clock(),
                  by_cid=player_id)
    pump_once()
    settle()
    obed = [e for e in EXEC_LOG if e[2]]
    check("E5 a soul keeping someone else's order takes her obedience turn with "
          "the round SPENT (inline, no model)",
          len(obed) == 1 and obed[0][0] == S1, str(EXEC_LOG))
    check("E6 ...it spent no round turn and started no model job",
          conductor.round_turns() == 4 and len(fake.calls) == n0)
    oe._save(conn, {})

    # =======================================================================
    # F. AN INLINE TURN DOES NOT EAT THE PULSE
    # =======================================================================
    print("\n--- F. an inline turn and a model job in ONE pulse ---")
    # F1: obedience + a model job
    reset()
    oe.give_order(conn, S1, "goto", rec_room, "the probe room", 240, clock(),
                  by_cid=player_id)
    fake.gate = threading.Event()
    tick0 = ie._pulse_tick["n"]
    pump_once()
    inflight = ie._llm_inflight.get("cid")
    obed = [e for e in EXEC_LOG if e[2]]
    check("F1 an obedience turn runs inline AND the same pulse starts a model "
          "job (for the first soul with a turn to take)",
          len(obed) == 1 and obed[0][0] == S1 and inflight == S2,
          f"{EXEC_LOG} inflight={inflight}")
    check("F2 ...the pulse metronome ticked ONCE (the pump was not re-run)",
          ie._pulse_tick["n"] == tick0 + 1,
          f"{tick0} -> {ie._pulse_tick['n']}")
    check("F3 ...the obedience soul spent no round turn; the job's soul did",
          not conductor.round_has_acted(S1) and conductor.round_has_acted(S2))
    settle()
    # F4: ONE inline turn per pulse - two order-bound souls, the second waits
    reset()
    for c in (S1, S2):
        oe.give_order(conn, c, "goto", rec_room, "the probe room", 240,
                      clock(), by_cid=player_id)
    fake.gate = threading.Event()
    pump_once()
    inflight = ie._llm_inflight.get("cid")
    obed = [e[0] for e in EXEC_LOG if e[2]]
    check("F4 one inline turn per pulse: of two order-bound souls only the first "
          "is served, and the model job goes to the next free soul",
          obed == [S1] and inflight == S3, f"{obed} inflight={inflight}")
    settle()
    oe._save(conn, {})
    # F5: a courtship date + a model job
    reset()
    rom.date_due = lambda *a, **k: {"id": "arc_round_probe", "courter": S4,
                                    "courtee": S3}
    fake.gate = threading.Event()
    tick0 = ie._pulse_tick["n"]
    pump_once()
    inflight = ie._llm_inflight.get("cid")
    cc = [e for e in EXEC_LOG if e[3] == "courting"]
    check("F5 a courtship date fires inline AND the same pulse starts a model "
          "job", len(cc) == 1 and inflight == S1 and ie._pulse_tick["n"] == tick0 + 1,
          f"{EXEC_LOG} inflight={inflight}")
    settle()
    rom.date_due = lambda *a, **k: None
    # F6: a forced need + a model job (M1 2026-12-07: live vampire THIRST_FORCE lane)
    reset()
    _orig_thirst, _orig_prey = ie._thirst_of, ie._pick_prey
    ie._thirst_of = lambda conn_, cid, now: (5 if cid == S3 else None)
    ie._pick_prey = lambda conn_, cid, locs, roster, pid_, now, **kw: {
        "cid": S2, "name": "Prey", "in_reach": True, "is_player": False, "willing": False}
    try:
        fake.gate = threading.Event()
        tick0 = ie._pulse_tick["n"]
        pump_once()
        inflight = ie._llm_inflight.get("cid")
        forced = [e for e in EXEC_LOG if e[1] == "feed"]
        check("F6 a forced need runs inline AND the same pulse starts a model job",
              len(forced) == 1 and forced[0][0] == S3 and inflight == S1
              and ie._pulse_tick["n"] == tick0 + 1,
              f"{EXEC_LOG} inflight={inflight}")
        settle()
    finally:
        ie._thirst_of, ie._pick_prey = _orig_thirst, _orig_prey
    # F7: with no model there is no job to start: the inline turn IS the pulse
    reset()
    oe.give_order(conn, S1, "goto", rec_room, "the probe room", 240, clock(),
                  by_cid=player_id)
    del EXEC_LOG[:]
    pump_once(ai=False)
    check("F7 with no voice (ai_client None) an obedience turn is the pulse's one "
          "inline turn (no understudy rides behind it)",
          [e[0] for e in EXEC_LOG] == [S1] and EXEC_LOG[0][2], str(EXEC_LOG))
    oe._save(conn, {})
    # F8: her OWN word is an ordinary turn, in the round
    reset()
    oe._save(conn, {S1: {"kind": "goto", "room": rec_room,
                         "room_name": "the probe room",
                         "until": clock() + 120, "by": S1}})
    got = step()
    check("F8 a soul keeping her OWN word gets a real, ordinary turn: it is a "
          "round turn, not obedience",
          got == S1 and conductor.round_has_acted(S1)
          and not any(e[2] for e in EXEC_LOG), f"{got} {EXEC_LOG}")
    oe._save(conn, {})

    # =======================================================================
    # G. A DEFERRED TURN KEEPS ITS TURN
    # =======================================================================
    print("\n--- G. a deferred turn is handed back to the round ---")
    reset()
    _real = _orig["exec"]
    defer = {"on": True}

    def _defer_exec(conn_, fort_, ctx, decision, *a, **kw):
        EXEC_LOG.append((ctx.get("cid"), (decision or {}).get("intent"),
                         bool((decision or {}).get("obedience")),
                         (decision or {}).get("why")))
        if defer["on"] and ctx.get("cid") == S1:
            return "deferred"   # the lord's-own-parley guard (a QUEUED scene is no refund)
        return _real(conn_, fort_, ctx, decision, *a, **kw)

    ie._execute = _defer_exec
    got1 = step()
    check("G0 the stage: S1 takes her turn", got1 == S1
          and conductor.round_has_acted(S1))
    got2 = step()          # this pump applies S1's decision: deferred
    check("G1 her decision came back DEFERRED: the hour was never spent, so the "
          "round gives the turn back, and she is the first to take it again",
          got2 == S1, str(got2))
    defer["on"] = False
    got3 = step()          # applies the (not deferred) decision this time
    check("G2 once it is really spent she is done for the round (the next soul "
          "goes)", got3 == S2, str(got3))
    ie._execute = _spy_exec

    # =======================================================================
    # H. FEET
    # =======================================================================
    print("\n--- H. a spent round with a walker is not quiet ---")
    reset()
    for _ in range(4):
        step()
    pump_once()
    check("H0 the stage: the round is spent and the keep is quiet",
          conductor.is_quiet() and lazy_ms() == 20000)
    ie._note(S3)["goto"] = {"dest": R_FAR, "dest_name": "there", "name": "x",
                            "stalls": 0, "started_min": BASE,
                            "last_step_min": BASE, "last_step_tick": 0,
                            "started_tick": 0}
    pump_once()
    check("H1 a soul still walking on the pulse: the keep is NOT quiet and the "
          "pulse keeps the gait's own beat (not the 20 s crawl, not the 1.5 s "
          "sprint)",
          not conductor.is_quiet() and lazy_ms() == conductor.FEET_MS == 6000,
          f"quiet={conductor.is_quiet()} ms={lazy_ms()}")
    ie._notes[S3].pop("goto", None)
    pump_once()
    check("H2 ...and quiet again the moment she has arrived",
          conductor.is_quiet() and lazy_ms() == 20000)
    ie._live_approaches["probe_ev"] = {"cid": S3,
                                       "deadline": time.monotonic() + 60}
    pump_once()
    check("H3 a staged approach waiting on the pulse keeps the gait's beat too",
          not conductor.is_quiet() and lazy_ms() == conductor.FEET_MS,
          f"quiet={conductor.is_quiet()} ms={lazy_ms()}")
    ie._live_approaches.clear()
    # a soul who still OWES her turn but whose memory of her last talk is still
    # being written (real time) is a few seconds from ready: not quiet
    reset()
    ie._note(S2)["not_before_real"] = time.monotonic() + 30
    _mi0 = main._memories_inflight
    main._memories_inflight = {S2}
    try:
        got = [step() for _ in range(4)]
        pump_once()
        check("H4 a soul whose memory is still being written is passed over (she "
              "keeps her turn) and the keep is NOT quiet while she is a few "
              "seconds from ready",
              got[:3] == [S1, S3, S4] and not conductor.round_has_acted(S2)
              and not conductor.is_quiet(),
              f"{got} quiet={conductor.is_quiet()}")
    finally:
        main._memories_inflight = _mi0
    pump_once()
    check("H5 ...and she takes it the moment her memory lands",
          ie._llm_inflight.get("cid") == S2 or conductor.round_has_acted(S2))
    settle()

    # =======================================================================
    # I. THE ROUND'S BOOKKEEPING (db/conductor.py)
    # =======================================================================
    print("\n--- I. conductor's round bookkeeping ---")
    conductor.reset()
    check("I1 the first poll opens round 1",
          conductor.round_poll(1000) == 1 and conductor.round_opened() == 1000)
    check("I2 a poll inside ROUND_MIN opens nothing",
          conductor.round_poll(1000 + conductor.ROUND_MIN - 1) is None
          and conductor.round_number() == 1)
    check("I3 a poll ROUND_MIN minutes after the OPENING opens round 2",
          conductor.round_poll(1000 + conductor.ROUND_MIN) == 2
          and conductor.round_opened() == 1000 + conductor.ROUND_MIN)
    check("I4 a clock that went BACKWARDS (another world) opens a fresh round",
          conductor.round_poll(5) == 3)
    check("I5 ...minutes-left counts down from the opening",
          conductor.round_minutes_left(5 + 4) == conductor.ROUND_MIN - 4
          and conductor.round_minutes_left(5 + 99) == 0)
    conductor.round_note_turn("x", {("mail", "a")})
    check("I6 a soul who has acted may not act again with nothing new",
          not conductor.round_may_act("x", {("mail", "a")})
          and not conductor.round_may_act("x"))
    check("I7 ...but a new token grants the one extra",
          conductor.round_may_act("x", {("mail", "a"), ("mail", "b")}))
    conductor.round_note_turn("x", {("mail", "a"), ("mail", "b")})
    check("I8 ...and only one: nothing grants a second",
          not conductor.round_may_act("x", {("mail", "c"), ("grievance", "9:z")}))
    check("I9 a refunded turn is given back; a refund for another soul is not",
          conductor.round_refund("y") is False
          and conductor.round_refund("x") is True
          and conductor.round_may_act("x", {("mail", "a"), ("mail", "b")}))
    conductor.round_note_turn("z")
    conductor.round_forget("z")
    check("I10 a soul who is forgotten (death, exile) holds no place in the round",
          not conductor.round_has_acted("z"))
    conductor.round_poll(10 ** 6)
    check("I11 a new round forgets every turn and every extra",
          conductor.round_turns() == 0 and conductor.round_may_act("x"))
    check("I12 the spent line is said once a round",
          conductor.round_note_spent() is True
          and conductor.round_note_spent() is False)
    check("I13 next_pulse_ms: nothing to start but feet afoot is FEET_MS, "
          "quiet outranks it, a job in flight outranks both",
          conductor.next_pulse_ms(False, quiet=False, feet=True)
          == conductor.FEET_MS
          and conductor.next_pulse_ms(False, quiet=True, feet=True)
          == conductor.QUIET_MS
          and conductor.next_pulse_ms(True, since=None, quiet=True, feet=True)
          <= conductor.CEIL_MS)

finally:
    try:
        settle()
    except Exception:
        pass
    try:
        oe._save(conn, {})
    except Exception:
        pass
    ie._paused["on"] = False
    try:
        main.fire_reckoning = _orig["reck"]
        main.generate_single_character_memory = _orig["mem"]
        main.active_parley_members = _orig["parley"]
        ie.priority_queue = _orig["pq"]
        _pe.souls_with_unanswered_mail = _orig["mail"]
        rom.date_due = _orig["date_due"]
        rom.note_present = _orig["note_present"]
        ie._needs_read = _orig["needs_read"]
        ie._execute = _orig["exec"]
        _dl.shut_in = _orig["shut_in"]
        ie._advance_gotos = _orig["gotos"]
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")
    time.sleep(0.3)      # daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
