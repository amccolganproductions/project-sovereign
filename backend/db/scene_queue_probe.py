"""
THE SCENE QUEUE (plans/scene-queue.md, 2026-10-17) - a deferral that DELAYS and
never re-decides, pinned.

The user's rule: "What I would like a deferral to be is to simply delay the
action. When the other conversation ends, this action then proceeds, no asking
the LLM again what it wants to do."

  Q. QUEUEING. A talk, a meet (a stranger), a flirt, a proposition and a
     seek-found chosen while the keep's one scene is BUSY are filed exactly as
     decided (partner, opening, tone, reason) under their own label; a
     non-busy refusal (no voice, mute, too thin) does NOT queue; the
     round gives no refund; nothing the act would have written (memory, bars,
     goal, cooldown, send-out) is written until it opens; a carried resolve is
     PARKED.
  W. WAITING. A waiter gets no league turn (but an order turn still reaches
     her); the castle pass leaves her be by day, and night / an order / an avoid
     order / the story move her AND end the wait.
  D. THE DRAIN. On a free slot it opens the SAME scene with the model's
     decide stubbed to RAISE (no LLM call); the act's memory, bars, goal and
     cooldown are written WHEN IT OPENS; one scene per freed slot, oldest
     first; a target who moved is hunted down by a search that carries the act
     and re-queues with the ORIGINAL clock; expiry by game minutes AND by
     pulses; the player's doors (an order, a scene, a join, the parley, a
     walk) end the wait; a target in the lord's talk is waited on, a seeker in
     it is released.
  P. SAME PULSE. The drain is not a league turn: with a round in progress, the
     next round minutes away, the decide slot busy and the seeker cooling, the
     pump that finds the slot free opens the queued scene before it returns -
     no clock advance.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe scene_queue_probe
"""
import os
import random
import sys
import time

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
# The switch is the QUEUE (True) - play's default since 2026-10-17; pinned here.
ie.DEFER_BUSY_SCENES = True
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
# bf1107 B-LOOP-3: the romantic lanes honour orientation now; this probe is about the scene queue on
# random world souls, so no orientation may decide it (romance_loop_probe has orientation).
conn.execute("MATCH (c:Character) SET c.sexuality = 'Bisexual'")
# ... and the same act at the same person is made once a game DAY now (B-LOOP-2): this probe repeats
# the one flirt / proposition many times in one day, so each _execute starts with a clean ledger.
from db import idle_engine as _ie_fx  # noqa: E402
_ex_fx = _ie_fx._execute


def _ex_fresh(*a, **k):
    try:
        conn.execute("MATCH (x:Decision) WHERE x.kind IN ['flirted', 'sought_intimacy'] DETACH DELETE x")
    except Exception:
        pass
    return _ex_fx(*a, **k)


_ie_fx._execute = _ex_fresh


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
ROOMS = ph.fort_room_chain(conn, fort, want=6)
if not ROOMS or len(ROOMS) < 2:
    print("SKIP: no two connected rooms in this fort.")
    sys.exit(0)
R0, R_FAR = ROOMS[0], ROOMS[-1]

TOD0 = 11 * 60                       # mid-morning: everyone awake
ph.set_clock(conn, TOD0)
BASE = de.now_abs(conn)
DAY_KEY = de.date_of_abs(BASE).isoformat()
roster = de._load_roster(conn, fort)
souls = []
for m in roster:
    if (not m["is_placeholder"] and m["cid"] != player_id
            and not m.get("is_player") and not is_infant(m.get("age"))
            and not ie._is_asleep(m, 11, DAY_KEY)
            and npc_scene._fit_to_speak(conn, m["cid"])):
        souls.append(m)
    if len(souls) == 6:
        break
if len(souls) < 6:
    print("SKIP: fewer than six awake adult enriched souls fit to speak.")
    sys.exit(0)
SA, SB, SC, SD, SE, SF = [{"cid": m["cid"], "name": m["name"]} for m in souls]
A, B, C, D, E, F = (s["cid"] for s in (SA, SB, SC, SD, SE, SF))
ROSTER_BY = {m["cid"]: m for m in roster}
locations = main.character_locations
print(f"[probe] fort {fort}\n  rooms: {R0} / {R_FAR}\n  souls: "
      + ", ".join(s["name"] for s in (SA, SB, SC, SD, SE, SF)))

# --- stand-ins -----------------------------------------------------------------
from db import door_locks as _dl  # noqa: E402
import db.goals as _goals  # noqa: E402

_orig = {
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "parley": getattr(main, "active_parley_members", set()),
    "voice": ie._realm_has_voice,
    "enrich": ie._accost_enrich,
    "fill": ie._needs_fill,
    "decide": getattr(ie, "_decide_llm", None),
    "send_out": ie._send_out_for_pair,
    "record_goal": _goals.record_goal,
    "shut_in": _dl.shut_in,
    "date_open": rom.date_open,
    "pq": ie.priority_queue,
    "slot_busy": ie._slot_busy,
    "apply_scene": ie._apply_scene_job,
    "open_scene": npc_scene.open_scene,
    "live_overrides": de.live_overrides,
    "date_due": rom.date_due,
    "needs_read": ie._needs_read,
}
DECIDE_CALLS = []
FILLS = []
GOALS = []
SENDOUTS = []


def _decide_boom(*a, **kw):
    DECIDE_CALLS.append(1)
    raise RuntimeError("the queue must not ask the model what to do")


def _rec_fill(conn_, cid_, now_min_, why="", **deltas):
    FILLS.append(dict(cid=cid_, why=why, **deltas))
    return _orig["fill"](conn_, cid_, now_min_, why=why, **deltas)


def _rec_goal(conn_, cid_, rec, now_min_):
    GOALS.append((cid_, dict(rec)))
    return _orig["record_goal"](conn_, cid_, rec, now_min_)


def _rec_sendout(*a, **kw):
    SENDOUTS.append(1)
    return []


def clock():
    return de.now_abs(conn)


def at(minutes_after_base):
    ph.set_clock(conn, TOD0 + minutes_after_base)


def free_keep():
    if npc_scene.live() is not None:
        npc_scene.close("probe frees the keep")
    npc_scene._scene = None
    ps.release_background()


def reset():
    free_keep()
    ie._notes.clear()
    del ie._pending_decisions[:]
    ie._llm_inflight["cid"] = None
    ie._paused["on"] = False
    oe._save(conn, {})
    main.active_parley_members = set()
    conductor.reset()
    for c in (A, B, C, D, E, F):
        locations[c] = R0
    locations[E] = locations[F] = R_FAR
    locations[player_id] = "probe_lord_elsewhere"
    ph.set_clock(conn, TOD0)
    del FILLS[:], GOALS[:], SENDOUTS[:], DECIDE_CALLS[:]
    ie._decision_log.clear()


def hold_keep():
    """The keep's one scene is a REAL one between E and F, far from the rest."""
    free_keep()
    locations[E] = locations[F] = R_FAR
    ok = npc_scene.open_scene(conn, fort, SE, SF, R_FAR, clock(),
                              opening="Hold.", reason="probe", tone="talk",
                              locations=locations)
    assert ok and npc_scene.live() is not None, "could not hold the keep"


def execute(decision, who=SA):
    ctx = {"cid": who["cid"], "name": who["name"],
           "room": locations.get(who["cid"]), "co_present": [], "arc": None,
           "grudge": None, "flame": None, "player_grudge": False}
    return ie._execute(conn, fort, ctx, decision, locations, player_id, [])


def pend(cid=A):
    return (ie._notes.get(cid) or {}).get("pending_scene")


def drain(rost=None, locs=None):
    return ie._drain_scene_queue(conn, fort, locs or locations,
                                 rost if rost is not None else roster,
                                 player_id, [], clock())


def mem_for(cid, now=None):
    now = clock() if now is None else now
    mid = f"mem_will_{cid}_{de.date_of_abs(now).toordinal()}_{now % 1440}"
    r = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
             {"id": mid})
    return r[0][0] if r else None


def ledger_at(cid, kind, now=None):
    """The soul's decision-ledger rows (db/decisions.py) of `kind` stamped at `now`, as
    parsed data dicts. 79addba6 moved the found-seek's outcome off a canned first-person
    memory ("I sought out X and found them") into the ledger: kind sought_out,
    data {with, outcome: 'found them'}."""
    import json as _json
    now = clock() if now is None else now
    r = rows("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) "
             "WHERE x.kind = $k AND x.day = $d AND x.minute = $m "
             "RETURN x.data ORDER BY x.id",
             {"c": cid, "k": kind, "d": de.date_of_abs(now).toordinal(),
              "m": now % 1440})
    out = []
    for (raw,) in r:
        try:
            out.append(_json.loads(raw or "{}"))
        except ValueError:
            pass
    return out


def drop_mem(cid, now=None):
    now = clock() if now is None else now
    mid = f"mem_will_{cid}_{de.date_of_abs(now).toordinal()}_{now % 1440}"
    conn.execute("MATCH (m:MemoryNode {id: $id}) DETACH DELETE m", {"id": mid})


def state_note(cid):
    r = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
             {"id": f"mem_state_{cid}"})
    return r[0][0] if r else None


try:
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    _dl.shut_in = lambda *a, **kw: False
    ie._realm_has_voice = lambda: True
    ie._accost_enrich = lambda c_, cid_: True
    ie._needs_fill = _rec_fill
    ie._decide_llm = _decide_boom
    ie._send_out_for_pair = _rec_sendout
    _goals.record_goal = _rec_goal
    rom.date_due = lambda *a, **k: None
    ie._needs_read = lambda *a, **k: None

    # Two GROWN souls each (the minor fence), and the lord too.
    _today = de.game_clock(conn)[0]

    def _dob_ago(n):
        return _today.replace(year=_today.year - n, day=min(_today.day, 28))

    for _c in (A, B, C, D, E, F):
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                     {"id": _c, "d": _dob_ago(30)})
    check("0 the stage: six souls fit to speak, the queue is ON",
          ie.DEFER_BUSY_SCENES is True and len(souls) == 6)

    # =======================================================================
    # Q. QUEUEING
    # =======================================================================
    print("\n--- Q. a busy keep queues the act as decided ---")
    OPEN = "A word, if you have the hour."
    WHY = "a matter that cannot wait"
    KINDS = {
        "talk": ({"intent": "talk", "target": {"cid": B, "name": SB["name"]},
                  "doing": f"{SA['name']} falls into talk.", "opening": OPEN,
                  "reasoning": "company", "again_min": 240},
                 "talk:queued", "talk", "talk", "fell into talk"),
        "meet": ({"intent": "talk",
                  "target": {"cid": B, "name": SB["name"], "stranger": True,
                             "shown": "a tall man in a grey cloak"},
                  "doing": f"{SA['name']} greets a stranger.", "opening": OPEN,
                  "reasoning": "curiosity", "again_min": 240},
                 "talk:queued", "meet", "meet", "approached a stranger"),
        "flirt": ({"intent": "flirt", "target": {"cid": B, "name": SB["name"]},
                   "doing": f"{SA['name']} flirts.", "opening": OPEN,
                   "reasoning": "a want of the body", "again_min": 240},
                  "flirt:queued", "flirt", "flirt", "flirted"),
        "proposition": ({"intent": "seek_intimacy",
                         "target": {"cid": B, "name": SB["name"]},
                         "doing": f"{SA['name']} asks.", "opening": OPEN,
                         "reasoning": "desire", "again_min": 240},
                        "seek_intimacy:queued", "proposition", "proposition",
                        "came asking to lie with them"),
        "found": ({"intent": "seek_person",
                   "target": {"cid": B, "name": SB["name"]},
                   "doing": "x", "opening": OPEN, "why": WHY,
                   "reasoning": "a matter", "again_min": 240},
                  "seek:found-queued", "found", "errand", WHY),
    }
    for kind, (dec, label, rkind, tone, reason) in KINDS.items():
        reset()
        hold_keep()
        drop_mem(A)
        now0 = clock()
        res = execute(dict(dec))
        rec = pend() or {}
        n = ie._notes.get(A) or {}
        check(f"Q1 busy keep: {kind} -> {label}, filed as decided "
              f"(kind {rkind}, partner, opening, tone {tone}, reason)",
              res == label and rec.get("kind") == rkind
              and rec.get("t_cid") == B and rec.get("opening") == OPEN
              and rec.get("tone") == tone and rec.get("reason") == reason
              and rec.get("first_queued_min") == now0
              and rec.get("first_queued_tick") is not None
              and isinstance(rec.get("seq"), int)
              and npc_scene.live() is not None
              and npc_scene.live()["a"]["cid"] == E, f"got {res} rec={rec}")
        check(f"Q2 ...{kind}: nothing the act would write is written yet - no "
              f"act memory, no bars, no goal, no send-out, no cooldown, no "
              f"urge, no pacing stamp",
              mem_for(A) is None and not FILLS and not GOALS and not SENDOUTS
              and n.get("urge", 0) == 0
              and int(n.get("next_after") or 0) <= now0
              and "stranger_talk_min" not in n and "search" not in n,
              f"mem={mem_for(A)} fills={FILLS} goals={GOALS} note={n}")
    check("Q3 no round refund: a queued scene is the soul's decision MADE "
          "(only 'deferred', the lord's-parley guard, is handed back)",
          ie._DEFERRED_APPLIED == ("deferred",)
          and not any(l in ie._DEFERRED_APPLIED
                      for l in ie._QUEUED_APPLIED))

    # Q4. NOT busy -> not queued: the old honest outcomes are unchanged.
    reset()
    ie._realm_has_voice = lambda: False
    res = execute(dict(KINDS["flirt"][0]))
    check("Q4a a flirt in a voiceless realm broods - never queued",
          res == "brood" and pend() is None, f"got {res}")
    ie._realm_has_voice = lambda: True
    reset()
    npc_scene.open_scene = lambda *a, **kw: False     # refuses, slot FREE
    try:
        res_t = execute(dict(KINDS["talk"][0]))
        reset()
        res_f = execute(dict(KINDS["flirt"][0]))
        reset()
        res_p = execute(dict(KINDS["proposition"][0]))
        reset()
        res_s = execute(dict(KINDS["found"][0]))
    finally:
        npc_scene.open_scene = _orig["open_scene"]
    check("Q4b open_scene refusing with the slot FREE (mute / too thin / "
          "fenced) does NOT queue: talk, flirt and proposition brood, a "
          "found quarry is mute",
          (res_t, res_f, res_p, res_s) == ("brood", "brood", "brood",
                                           "seek:found-mute")
          and pend() is None, str((res_t, res_f, res_p, res_s)))

    # Q5. the switch OFF: today's behaviour, the moment is lost.
    reset()
    hold_keep()
    ie.DEFER_BUSY_SCENES = False
    try:
        res_t = execute(dict(KINDS["talk"][0]))
        res_s = execute(dict(KINDS["found"][0]))
    finally:
        ie.DEFER_BUSY_SCENES = True
    check("Q5 switch off (False): the moment is lost - brood / found-busy, "
          "nothing queued",
          res_t == "brood" and res_s == "seek:found-busy" and pend() is None,
          str((res_t, res_s)))

    # Q6. a resolve the decision carried is PARKED, not walked or lost.
    reset()
    hold_keep()
    dec = dict(KINDS["talk"][0])
    dec["resolve"] = {"here": True, "place": "here", "minutes": 30,
                      "because": "to keep my ground"}
    res = execute(dec)
    n = ie._notes.get(A) or {}
    park = n.get("parked_resolve") or {}
    check("Q6 a resolve carried by a queued turn is PARKED (the decision "
          "preserved), no self-given word is set yet, and the record knows",
          res == "talk:queued" and park.get("room_id") == R0
          and (pend() or {}).get("parked") is True
          and oe.self_order(conn, A, clock()) is None, f"park={park}")

    # =======================================================================
    # W. WAITING
    # =======================================================================
    print("\n--- W. a waiter stays put, takes no league turn, and is "
          "outranked by the player ---")
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    mA = ROSTER_BY[A]
    conductor.reset()
    conductor.round_poll(clock())
    got, kind_ = ie._league_pick(conn, [(10.0, mA, "probe")], set(), clock(),
                                 time.monotonic(), set(), allow_inline=True)
    check("W1 a waiter is dealt NO league turn", got is None, str(got))
    ie.cancel_pending(A, "probe control")
    got, kind_ = ie._league_pick(conn, [(10.0, mA, "probe")], set(), clock(),
                                 time.monotonic(), set(), allow_inline=True)
    check("W1b ...control: the same soul without a wait IS dealt one",
          got is not None and got["cid"] == A, str(got))
    # an order turn still reaches her
    reset()
    oe.give_order(conn, A, "goto", R0, "the hall", 120, clock(),
                  by_cid=player_id)
    ie._queue_scene(A, SA["name"], {"kind": "talk", "t_cid": B,
                                    "t_name": SB["name"], "opening": OPEN,
                                    "reason": "fell into talk", "tone": "talk",
                                    "room": R0}, clock())
    conductor.reset()
    conductor.round_poll(clock())
    got, kind_ = ie._league_pick(conn, [(10.0, mA, "probe")], set(), clock(),
                                 time.monotonic(), set(), allow_inline=True)
    check("W2 an ORDER turn still reaches a waiter (the exclusion sits after "
          "the order block)", got is not None and kind_ == "order", str(kind_))

    # W3. the order itself ends the wait; her own word does not.
    reset()
    ie._queue_scene(A, SA["name"], {"kind": "talk", "t_cid": B,
                                    "t_name": SB["name"], "opening": OPEN,
                                    "reason": "fell into talk", "tone": "talk",
                                    "room": R0}, clock())
    oe.give_order(conn, A, "goto", R0, "the hall", 60, clock(), by_cid=A)
    still = pend() is not None
    oe.give_order(conn, A, "goto", R0, "the hall", 60, clock(),
                  by_cid=player_id)
    check("W3 give_order from the lord / council ENDS the wait; the soul's "
          "own hand does not", still and pend() is None)

    # W4-W8. the castle pass.
    day_key = str(rows("MATCH (g:GameState) RETURN g.current_date")[0][0])

    def run_pass(hour):
        tick_engine._castle_pass(fort, hour, day_key, locations, set(), [],
                                 random.Random(7919))

    def find_move(hour):
        """A room (P) the rota moves A OUT of at this hour, and where to."""
        for room in ROOMS:
            reset()
            locations[A] = room
            run_pass(hour)
            if locations.get(A) != room:
                return room, locations[A]
        return None, None

    def waiter_at(room):
        reset()
        locations[A] = room
        ie._queue_scene(A, SA["name"], {"kind": "talk", "t_cid": B,
                                        "t_name": SB["name"], "opening": OPEN,
                                        "reason": "fell into talk",
                                        "tone": "talk", "room": room},
                        clock())

    P, T = find_move(10)
    if P is None:
        print("   (no room in this fort's chain is one the rota moves her "
              "out of by day: W4-W7 not exercised on this world)")
    else:
        waiter_at(P)
        run_pass(10)
        check("W4 the castle pass by DAY leaves a waiter where she stands, "
              "and the wait stands",
              locations.get(A) == P and pend() is not None,
              f"at {locations.get(A)} want {P}")
        # an order moves her and ends the wait
        waiter_at(P)
        other = next((r for r in ROOMS if r not in (P, T)), None)
        if other is None:
            print("   (no third room: W5 order case not exercised)")
        else:
            oe._save(conn, {})
            blob = {A: {"kind": "goto", "room": other, "room_name": "x",
                        "until": clock() + 240, "since": clock(),
                        "by": player_id}}
            oe._save(conn, blob)          # an order that STANDS (written
            # directly: give_order itself would already have ended the wait)
            run_pass(10)
            check("W5 a lord's GOTO order moves a waiter AND ends the wait",
                  locations.get(A) == other and pend() is None,
                  f"at {locations.get(A)} want {other} pend={pend()}")
        # an avoid order on her rota room
        waiter_at(T)
        oe._save(conn, {A: {
            "kind": "avoid", "room": T, "room_name": "x",
            "until": clock() + 240, "since": clock(), "by": player_id}})
        run_pass(10)
        check("W6 an AVOID order on her room moves a waiter AND ends the wait",
              locations.get(A) != T and pend() is None,
              f"at {locations.get(A)} pend={pend()}")
        oe._save(conn, {})
        # the story (drama) moves her
        waiter_at(P)
        story_room = next((r for r in ROOMS if r != P), None)
        de.live_overrides = lambda conn_, fort_: {A: story_room}
        try:
            run_pass(10)
        finally:
            de.live_overrides = _orig["live_overrides"]
        check("W7 the story (a drama override) moves a waiter AND ends the "
              "wait", locations.get(A) == story_room and pend() is None,
              f"at {locations.get(A)} pend={pend()}")
    Pn, Tn = find_move(2)
    if Pn is None:
        print("   (the rota moves her nowhere at night on this world: W8 "
              "not exercised)")
    else:
        waiter_at(Pn)
        run_pass(2)
        check("W8 NIGHT moves a waiter to her bed AND ends the wait",
              locations.get(A) != Pn and pend() is None,
              f"at {locations.get(A)} pend={pend()}")

    # =======================================================================
    # D. THE DRAIN
    # =======================================================================
    print("\n--- D. the drain opens the same scene, no model, one per slot ---")
    for kind, (dec, label, rkind, tone, reason) in KINDS.items():
        reset()
        hold_keep()
        drop_mem(A)
        execute(dict(dec))
        check(f"D0 ({kind}) while the keep is busy the drain opens nothing "
              f"and keeps the wait",
              drain() is None and pend() is not None
              and npc_scene.live()["a"]["cid"] == E)
        free_keep()
        del FILLS[:], GOALS[:], SENDOUTS[:]
        now1 = clock()
        res = drain()
        sc = npc_scene.live()
        n = ie._notes.get(A) or {}
        want_res = {"talk": "talk:scene", "meet": "talk:meet",
                    "flirt": "flirt:scene",
                    "proposition": "seek_intimacy:asked",
                    "found": "seek:found"}[kind]
        check(f"D1 ({kind}) a free slot opens the SAME scene: partner, "
              f"opening, tone, reason - and the model was never asked",
              res == want_res and sc is not None and sc["a"]["cid"] == A
              and sc["b"]["cid"] == B and sc["opening"] == OPEN
              and (sc["tone"] == tone) and sc["reason"] == reason
              and not DECIDE_CALLS and pend() is None,
              f"res={res} sc={sc and (sc['a']['cid'], sc['tone'], sc['opening'])}"
              f" decide={len(DECIDE_CALLS)}")
        # What the act writes, written NOW (it opened), not when it was queued.
        mem = mem_for(A, now1)
        if kind == "found":
            # the outcome is a ledger row now (no canned memory): sought_out,
            # with B, "found them", stamped at the minute the scene OPENED
            mem = ledger_at(A, "sought_out", now1)
            ok_w = (any(d.get("outcome") == "found them"
                        and d.get("with") == SB["name"] for d in mem)
                    and any(g[1]["aim"] == "seek_person"
                            and g[1]["whom_id"] == B for g in GOALS)
                    and n.get("next_after", 0) >= now1 + ie.TURN_COOLDOWN_MIN)
        elif kind == "proposition":
            ok_w = (mem and "lie with them" in str(mem)
                    and any(g[1]["aim"] == "seek_intimacy"
                            and g[1]["whom_id"] == B for g in GOALS)
                    and len(SENDOUTS) == 1
                    and n.get("next_after", 0) >= now1 + ie.TURN_COOLDOWN_MIN)
        elif kind == "flirt":
            # bf1107c (user 11-07): a flirt feeds company and STIRS desire (the
            # love bar falls, via contact_engine.tender_fill) - it no longer fills it.
            ok_w = (mem and any(f["cid"] == A and not f.get("love")
                                and f.get("social") == 10 for f in FILLS)
                    and n.get("next_after", 0) >= now1 + ie.TURN_COOLDOWN_MIN)
        else:
            ok_w = (mem and any(f["cid"] == A and f.get("social") == 20
                                for f in FILLS)
                    and n.get("next_after", 0) >= now1 + ie.TURN_COOLDOWN_MIN
                    and (("stranger_talk_min" in n) == (kind == "meet")))
        check(f"D2 ({kind}) the act's memory, bars, goal / send-out and "
              f"cooldown are written WHEN IT OPENS", bool(ok_w),
              f"mem={mem} fills={FILLS} goals={GOALS} so={SENDOUTS} "
              f"note={n}")
    free_keep()

    # D3. one scene per freed slot, oldest first (FIFO).
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]), who=SA)                      # A -> B first
    locations[C] = locations[D] = R0
    d2 = dict(KINDS["flirt"][0])
    d2["target"] = {"cid": D, "name": SD["name"]}
    execute(d2, who=SC)                                          # C -> D second
    seqs = (pend(A) or {}).get("seq"), (pend(C) or {}).get("seq")
    free_keep()
    r1 = drain()
    sc1 = npc_scene.live()
    check("D3 ONE scene per freed slot, the OLDEST first: A's talk opens, C's "
          "flirt still waits",
          seqs[0] < seqs[1] and r1 == "talk:scene" and sc1["a"]["cid"] == A
          and pend(A) is None and pend(C) is not None, f"{seqs} {r1}")
    r2 = drain()
    check("D3b ...and while A's scene runs the drain does nothing more",
          r2 is None and pend(C) is not None and npc_scene.live()["a"]["cid"] == A)
    free_keep()
    r3 = drain()
    check("D3c ...the next freed slot is C's",
          r3 == "flirt:scene" and npc_scene.live()["a"]["cid"] == C
          and pend(C) is None)

    # D4. the target MOVED: she goes to find them, carrying the act; a busy
    # keep on arrival re-queues with the ORIGINAL clock.
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    q0 = dict(pend())
    free_keep()
    locations[B] = R_FAR if R_FAR != R0 else R0
    if locations[B] == R0:
        print("   (one room only: D4 not exercised)")
    else:
        at(10)
        res = drain()
        n = ie._notes.get(A) or {}
        s = n.get("search") or {}
        orig = s.get("origin_rec") or {}
        check("D4 a target who has moved: no scene, no slot used - she sets "
              "out to find them, the search CARRIES the act (kind, opening, "
              "tone, reason, the original clock), the wait record is gone",
              res is None and npc_scene.live() is None and pend() is None
              and orig.get("kind") == "talk" and orig.get("opening") == OPEN
              and orig.get("tone") == "talk" and orig.get("reason") == q0["reason"]
              and s.get("first_queued_min") == q0["first_queued_min"]
              and s.get("first_queued_tick") == q0["first_queued_tick"]
              and not DECIDE_CALLS, f"search={n.get('search')}")
        # arrives while the keep is busy AGAIN -> re-queued, original clock
        hold_keep()
        locations[B] = locations[A]
        at(20)
        ie._pulse_tick["n"] += 1
        ie._advance_searches(conn, fort, locations, roster, player_id, [],
                             clock())
        rec = pend() or {}
        check("D4b ...found while the keep is busy again: RE-QUEUED with the "
              "ORIGINAL first_queued_min / tick (not a fresh sixty minutes)",
              rec.get("kind") == "talk"
              and rec.get("first_queued_min") == q0["first_queued_min"]
              and rec.get("first_queued_tick") == q0["first_queued_tick"]
              and rec.get("seq", 0) > q0["seq"]
              and "search" not in (ie._notes.get(A) or {}), f"rec={rec}")
        free_keep()
        res = drain()
        check("D4c ...and opens the same talk when the slot frees",
              res == "talk:scene" and npc_scene.live()["opening"] == OPEN)
        # and a search that finds the keep FREE opens the carried act itself
        reset()
        hold_keep()
        execute(dict(KINDS["flirt"][0]))
        free_keep()
        locations[B] = R_FAR
        drain()
        del FILLS[:]
        locations[B] = locations[A]
        ie._pulse_tick["n"] += 1
        ie._advance_searches(conn, fort, locations, roster, player_id, [],
                             clock())
        sc = npc_scene.live()
        check("D4d a hunt that finds her quarry with the keep FREE opens the "
              "carried FLIRT through the flirt's own tail (its bars)",
              sc is not None and sc["tone"] == "flirt" and sc["opening"] == OPEN
              and any(f["cid"] == A and f.get("social") == 10 and not f.get("love") for f in FILLS),
              f"sc={sc and sc['tone']} fills={FILLS}")

    # D5. expiry: game minutes, and pulse ticks on a frozen clock.
    reset()
    hold_keep()
    dec = dict(KINDS["talk"][0])
    dec["resolve"] = {"here": True, "place": "here", "minutes": 30,
                      "because": "to keep my ground"}
    execute(dec)
    free_keep()
    at(60)
    keep = drain()
    check("D5a sixty minutes exactly has not expired (more than sixty has): "
          "the scene opens",
          keep == "talk:scene" and pend() is None)
    reset()
    hold_keep()
    execute(dec)
    free_keep()
    at(61)
    res = drain()
    check("D5b past sixty GAME minutes: dropped, no scene, the honest plan "
          "note, a short backoff, the parked word re-armed",
          res is None and npc_scene.live() is None and pend() is None
          and "never came" in str(state_note(A))
          and "parked_resolve" not in (ie._notes.get(A) or {})
          and int((ie._notes.get(A) or {}).get("next_after") or 0) > clock(),
          f"note={state_note(A)}")
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    free_keep()
    ie._pulse_tick["n"] += 61               # the clock STANDS; pulses count
    res = drain()
    check("D5c past sixty PULSE ticks on a frozen clock: dropped too",
          res is None and npc_scene.live() is None and pend() is None
          and clock() == BASE)

    # D6. the player's doors end the wait.
    def queued_waiter():
        reset()
        free_keep()
        ie._queue_scene(A, SA["name"], {"kind": "talk", "t_cid": B,
                                        "t_name": SB["name"], "opening": OPEN,
                                        "reason": "fell into talk",
                                        "tone": "talk", "room": R0},
                        clock())

    queued_waiter()
    npc_scene.open_scene(conn, fort, SC, SD, R0, clock(), opening="x",
                         reason="probe", tone="talk", locations=locations)
    stay = pend() is not None
    free_keep()
    queued_waiter()
    npc_scene.open_scene(conn, fort, SC, SA, R0, clock(), opening="x",
                         reason="probe", tone="talk", locations=locations)
    check("D6a a scene that claims her (either chair) ends her wait - and one "
          "between strangers to the queue does not", stay and pend() is None)
    free_keep()
    queued_waiter()
    npc_scene.open_scene(conn, fort, SC, SD, R0, clock(), opening="x",
                         reason="probe", tone="talk", locations=locations)
    npc_scene.join(conn, npc_scene.live(), SA, None, clock(), locations)
    check("D6b stepping into a talk (join) ends her wait", pend() is None)
    free_keep()
    queued_waiter()
    ie.on_parley_exit(A, clock())
    check("D6c leaving the lord's talk (on_parley_exit) leaves no wait",
          pend() is None)
    queued_waiter()
    main._admit_to_parley(A, why="probe")
    check("D6d being drawn into the lord's talk (_admit_to_parley) ends the "
          "wait", pend() is None)
    main.active_parley_members.discard(A)
    # the other ~14 direct writers of parley membership are not hooked: the
    # drain treats a waiter in the lord's talk as cancelled.
    queued_waiter()
    main.active_parley_members.add(A)       # a writer that bypasses the door
    res = drain()
    main.active_parley_members.discard(A)
    check("D6e ...and a waiter found in the lord's talk by any OTHER door is "
          "released by the drain: nothing fires after he is done with her",
          res is None and pend() is None and npc_scene.live() is None)
    res = drain()
    check("D6f ...and it does not fire later behind his back", res is None
          and npc_scene.live() is None)
    queued_waiter()
    gt = ie._begin_goto(conn, fort, A, SA["name"], R_FAR, "elsewhere",
                        locations, clock())
    if gt == "goto:begin":
        check("D6g a walk of her own (_begin_goto) ends the wait",
              pend() is None)
    else:
        print(f"   (the goto refused here: {gt} - D6g not exercised)")

    # D7. a target in the lord's own talk is WAITED on (expiry bounds it); a
    # target gone from the realm drops the wait.
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    free_keep()
    main.active_parley_members.add(B)
    res = drain()
    check("D7a the target is in the lord's talk: the waiter waits on, no scene",
          res is None and pend() is not None and npc_scene.live() is None)
    ie._pulse_tick["n"] += 61
    res = drain()
    check("D7b ...and the sixty minutes (pulses) bound that wait",
          res is None and pend() is None)
    main.active_parley_members.discard(B)
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    free_keep()
    locs2 = {k: v for k, v in locations.items() if k != B}
    res = drain(rost=[m for m in roster if m["cid"] != B], locs=locs2)
    check("D7c a target gone from the realm drops the wait with a plan note",
          res is None and pend() is None and npc_scene.live() is None
          and "no longer to be found" in str(state_note(A)),
          f"note={state_note(A)}")

    # D8. a refusal that is NOT the busy slot drops the wait honestly.
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    free_keep()
    npc_scene.open_scene = lambda *a, **kw: False
    try:
        res = drain()
    finally:
        npc_scene.open_scene = _orig["open_scene"]
    check("D8 at the drain a mute / too-thin refusal (slot free) drops the "
          "wait with the honest note and a backoff - never a loop",
          res is None and pend() is None and npc_scene.live() is None
          and "words would not come" in str(state_note(A))
          and int((ie._notes.get(A) or {}).get("next_after") or 0)
          >= clock() + ie.THWART_BACKOFF[1], f"note={state_note(A)}")

    # =======================================================================
    # P. SAME PULSE
    # =======================================================================
    print("\n--- P. the pulse that frees the slot opens the queued scene ---")
    ie.priority_queue = lambda *a, **k: []        # no league turn can start
    ie._slot_busy = lambda: True                  # the decide slot is BUSY

    def pump_once():
        ie.pump(conn, fort, locations, de._load_roster(conn, fort), player_id,
                [], object(), dispatch=True)

    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    ie._note(A)["next_after"] = BASE + 500       # her own cooldown is nowhere near
    new_round = conductor.round_poll(clock())     # a round IS in progress...
    left = conductor.round_minutes_left(clock())
    again = conductor.round_poll(clock())         # ...and the next is minutes off
    free_keep()                                   # the scene's closing job applied
    t_before = clock()
    pump_once()
    sc = npc_scene.live()
    check("P1 a round in progress, the next round minutes away, the decide "
          "slot busy, the seeker cooling: the SAME pump that finds the slot "
          "free opens the queued scene - no clock advance, no model",
          new_round and left > 0 and not again and sc is not None
          and sc["a"]["cid"] == A and sc["b"]["cid"] == B
          and sc["opening"] == OPEN and pend() is None
          and clock() == t_before and conductor.round_number() == 1
          and not DECIDE_CALLS, f"left={left} sc={sc and sc['a']['cid']}")

    # ...and when the slot frees by the pump's OWN apply of the closing job.
    reset()
    hold_keep()
    execute(dict(KINDS["flirt"][0]))
    ie._note(A)["next_after"] = BASE + 500
    conductor.round_poll(clock())

    def _closing_job(*a, **kw):
        npc_scene.close("the closing line was applied")
        return "scene:end"

    ie._apply_scene_job = _closing_job
    try:
        pump_once()
    finally:
        ie._apply_scene_job = _orig["apply_scene"]
    sc = npc_scene.live()
    check("P2 the pump whose own _apply_scene_job closes the talk opens the "
          "waiting flirt before it returns",
          sc is not None and sc["a"]["cid"] == A and sc["tone"] == "flirt"
          and pend() is None and not DECIDE_CALLS)
    # the beat: a waiter keeps the pulse off the QUIET beat
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    check("P3 a waiter keeps the pulse's beat off QUIET_MS (_lanes_afoot)",
          ie._lanes_afoot(fort))

    # =======================================================================
    # R. REVIEW FINDINGS (the adversarial review of the build, 10-17)
    # =======================================================================
    print("\n--- R. review findings pinned ---")

    # R1. NO model call in the pump, ever (bug inbox 20261117-160550): a thin
    # soul's sheet is written in the BACKGROUND and her scene waits in the
    # queue for it; the drain makes no LLM call.
    GEN_CALLS = []

    def _gen_boom(*a, **kw):
        GEN_CALLS.append(1)
        raise RuntimeError("the drain must not generate a character")

    _had_gen = hasattr(main, "generate_placeholder_character_on_demand")
    _orig_gen = getattr(main, "generate_placeholder_character_on_demand", None)
    # (bug inbox 20261117-160550) the gate makes NO model call: a thin soul's
    # sheet goes to the BACKGROUND queue and the pump never waits on it.
    ENQUEUED = []
    _orig_enq = ie.enqueue_enrichment

    def _enq(c_, cid_, **kw):          # stands in for the background queue: in flight
        ENQUEUED.append(cid_)
        ie._ENRICH_INFLIGHT.add(cid_)
        return True
    ie.enqueue_enrichment = _enq
    main.generate_placeholder_character_on_demand = _gen_boom
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = true", {"id": B})
    _nollm = os.environ.pop("SOVEREIGN_NO_LLM", None)   # a realm WITH a voice, for the gate
    ie._SCENE_ENRICH_ASKED.clear()
    try:
        reset()
        hold_keep()
        res_t = execute(dict(KINDS["talk"][0]))            # B thin, keep busy
        pend_t = pend()
        free_keep()
        res_d1 = drain()                                    # B still being written
        pend_d1 = pend()
        # the give-up: asked, no longer in flight, STILL thin -> an honest 'no'
        ie._ENRICH_INFLIGHT.discard(B)
        _vs_fail = ie._scene_voices_state(conn, A, B)
    finally:
        if _nollm is not None:
            os.environ["SOVEREIGN_NO_LLM"] = _nollm
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false", {"id": B})
        ie._ENRICH_INFLIGHT.discard(B)
        ie._SCENE_ENRICH_ASKED.clear()
        ie.enqueue_enrichment = _orig_enq
    check("R1a a THIN partner on a busy keep: the talk is QUEUED for her sheet (not "
          "settled without a voice), her sheet queued in the BACKGROUND, no model call",
          res_t == "talk:queued" and pend_t is not None and B in ENQUEUED and not GEN_CALLS,
          f"res={res_t} pend={bool(pend_t)} enq={ENQUEUED} gen={GEN_CALLS}")
    check("R1a3 ...the drain HOLDS the talk while her sheet is being written (no drop, "
          "no model call)", pend_d1 is not None and not GEN_CALLS, f"drain={res_d1}")
    check("R1a5 a sheet asked for that came back STILL thin is an honest 'no' (no retry "
          "every pulse)", _vs_fail == "no", str(_vs_fail))
    res_d2 = drain()                                        # B written now
    check("R1a4 ...and once she is written, the drain opens it",
          res_d2 == "talk:scene" and not GEN_CALLS, f"{res_d2} gen={GEN_CALLS}")
    reset()
    hold_keep()
    res = execute(dict(KINDS["talk"][0]))
    check("R1b a voiced (written) pair on a busy keep is queued", res == "talk:queued",
          str(res))
    free_keep()
    try:
        res = drain()
    finally:
        if _had_gen:
            main.generate_placeholder_character_on_demand = _orig_gen
        else:
            del main.generate_placeholder_character_on_demand
    check("R1c the drain opens the queued talk with no generation and no "
          "decide call", res == "talk:scene" and not GEN_CALLS
          and not DECIDE_CALLS, f"{res} gen={GEN_CALLS}")
    ie._accost_enrich = lambda c_, cid_: True

    # R2/R4. the castle pass: an override that does not move her does not
    # shed her; a move that does not happen does not end her wait.
    if P is not None:
        waiter_at(P)
        oe._save(conn, {A: {"kind": "goto", "room": P, "room_name": "x",
                            "until": clock() + 240, "since": clock(),
                            "by": player_id}})
        run_pass(10)
        check("R2a a goto order to the room she already stands in does not "
              "move her or end her wait", locations.get(A) == P
              and pend() is not None, f"at {locations.get(A)}")
        other = next((r for r in ROOMS if r != P), None)
        waiter_at(P)
        oe._save(conn, {A: {"kind": "avoid", "room": other, "room_name": "x",
                            "until": clock() + 240, "since": clock(),
                            "by": player_id}})
        run_pass(10)
        check("R2b an avoid order on ANOTHER room leaves her waiting where "
              "she stands", locations.get(A) == P and pend() is not None,
              f"at {locations.get(A)}")
        oe._save(conn, {})
        waiter_at(P)
        de.live_overrides = lambda conn_, fort_: {A: P}
        try:
            run_pass(10)
        finally:
            de.live_overrides = _orig["live_overrides"]
        check("R2c a story override to her own room leaves her waiting",
              locations.get(A) == P and pend() is not None)
        # R4. the move is refused (every door sealed): the wait stands.
        waiter_at(P)
        other = next((r for r in ROOMS if r != P), None)
        oe._save(conn, {A: {"kind": "goto", "room": other, "room_name": "x",
                            "until": clock() + 240, "since": clock(),
                            "by": player_id}})
        _orig_sealed = _dl.sealed_against
        _dl.sealed_against = lambda *a, **k: True
        try:
            run_pass(10)
        finally:
            _dl.sealed_against = _orig_sealed
        check("R4a a move the sealed doors refuse does not end her wait",
              locations.get(A) == P and pend() is not None,
              f"at {locations.get(A)} pend={pend()}")
        oe._save(conn, {})
        # ...and the walking branch: send_to says "held".
        waiter_at(P)
        oe._save(conn, {A: {"kind": "goto", "room": other, "room_name": "x",
                            "until": clock() + 240, "since": clock(),
                            "by": player_id}})
        _orig_send = ie.send_to
        ie.send_to = lambda *a, **k: "held"
        try:
            tick_engine._castle_pass(fort, 10, day_key, locations, set(), [],
                                     random.Random(7919), walk=True)
        finally:
            ie.send_to = _orig_send
        check("R4b send_to 'held' does not end the wait",
              pend() is not None)
        oe._save(conn, {})

    # R5. confront_person: the queued find owes its goal, its bar and its
    # cooldown when the scene OPENS, under the aim it was chosen for.
    reset()
    hold_keep()
    del FILLS[:], GOALS[:]
    res = execute({"intent": "confront_person",
                   "target": {"cid": B, "name": SB["name"]},
                   "doing": "x", "opening": OPEN, "why": WHY,
                   "reasoning": "a wrong to settle", "again_min": 240})
    rec = pend() or {}
    check("R5a a confront queued on a busy keep: queued, aim remembered, "
          "no ease charged yet", res == "seek:found-queued"
          and rec.get("goal_intent") == "confront_person"
          and not any(f.get("why") == "went to have it out" for f in FILLS)
          and not GOALS, f"{res} {rec.get('goal_intent')} {FILLS}")
    free_keep()
    drain()
    check("R5b ...and when it opens the ease is charged once and the goal "
          "is the confront's",
          sum(1 for f in FILLS if f.get("why") == "went to have it out") == 1
          and any(g[1].get("aim") == "confront_person" for g in GOALS),
          f"{FILLS} {[g[1].get('aim') for g in GOALS]}")

    # R6. a re-search that carries a queued act.
    def research_setup(with_resolve=False):
        reset()
        hold_keep()
        dec_ = dict(KINDS["talk"][0])
        if with_resolve:
            dec_["resolve"] = {"here": True, "place": "here", "minutes": 30,
                               "because": "to keep my ground"}
        execute(dec_)
        free_keep()
        locations[B] = R_FAR
        at(10)
        drain()

    if R_FAR != R0:
        research_setup(with_resolve=True)
        s_ = (ie._notes.get(A) or {}).get("search") or {}
        parked_before = "parked_resolve" in (ie._notes.get(A) or {})
        main.active_parley_members = {A}
        ie._advance_searches(conn, fort, locations, roster, player_id, [],
                             clock())
        check("R6a a re-search that carried a queued act, broken off by the "
              "lord's talk, DROPS the parked word (never re-armed over him)",
              s_.get("origin_rec") and parked_before
              and "search" not in (ie._notes.get(A) or {})
              and "parked_resolve" not in (ie._notes.get(A) or {})
              and oe.self_order(conn, A, clock()) is None,
              f"{oe.self_order(conn, A, clock())}")
        main.active_parley_members = set()
        # 6b: the hunt cannot begin -> the word is not leaked
        reset()
        hold_keep()
        dec_ = dict(KINDS["talk"][0])
        dec_["resolve"] = {"here": True, "place": "here", "minutes": 30,
                           "because": "to keep my ground"}
        execute(dec_)
        free_keep()
        locations[B] = R_FAR
        at(10)
        _orig_bs = ie._begin_search
        ie._begin_search = lambda *a, **k: "seek:not_here"
        try:
            drain()
        finally:
            ie._begin_search = _orig_bs
        check("R6b a hunt that cannot begin leaves no wait and no leaked "
              "parked word", pend() is None
              and "parked_resolve" not in (ie._notes.get(A) or {})
              and "search" not in (ie._notes.get(A) or {}))
        # 6c: the carried hunt ends at the 60 minutes
        research_setup()
        check("R6c0 (setup) the moved target put her on a hunt that carries "
              "the act", bool((ie._notes.get(A) or {}).get("search")))
        at(61)
        ie._pulse_tick["n"] += 1
        ie._advance_searches(conn, fort, locations, roster, player_id, [],
                             clock())
        check("R6c a re-search that carried a queued act ends at the sixty "
              "minutes: no hunt, no wait, the honest plan note",
              "search" not in (ie._notes.get(A) or {}) and pend() is None
              and "never came" in str(state_note(A)), f"{state_note(A)}")

    # R7. a scene the drain opens this very pulse still yields to the
    # player's pending summons.
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]))
    free_keep()
    ie._notes.setdefault(F, {})["summons"] = {"principal_cid": player_id}
    YIELDS = []
    _orig_ssl = ie._start_scene_line
    _orig_sf = conductor.scene_first
    ie._start_scene_line = lambda *a, **k: (YIELDS.append(a[8]), "idle")[1]
    conductor.scene_first = lambda: True
    try:
        pump_once()
    finally:
        ie._start_scene_line = _orig_ssl
        conductor.scene_first = _orig_sf
    check("R7 the queue opened a scene on this pulse and the scene start "
          "was told to YIELD to the player's summons",
          npc_scene.live() is not None and YIELDS and all(YIELDS),
          f"yields={YIELDS}")

    # R8. W4.6 (G#3): _drain_scene_queue / _drain_queue_now `only=` filter.
    reset()
    hold_keep()
    execute(dict(KINDS["talk"][0]), who=SA)                      # A -> B first
    locations[C] = locations[D] = R0
    d_r8 = dict(KINDS["flirt"][0])
    d_r8["target"] = {"cid": D, "name": SD["name"]}
    execute(d_r8, who=SC)                                        # C -> D second
    free_keep()
    res_only = ie._drain_scene_queue(
        conn, fort, locations, [m for m in roster if m["cid"] != A],
        player_id, [], clock(), only={C})
    sc_only = npc_scene.live()
    check("R8a only={C} drains C even though A is older, and leaves off-roster A untouched",
          res_only == "flirt:scene" and sc_only is not None
          and sc_only["a"]["cid"] == C and pend(C) is None
          and pend(A) is not None,
          f"res={res_only} sc={sc_only and sc_only['a']['cid']} pendA={bool(pend(A))}")
    free_keep()
    res_empty = ie._drain_queue_now(
        conn, fort, locations, roster, player_id, [], clock(), only=set())
    check("R8b only=set() drains nothing and leaves A's wait standing (never global)",
          res_empty is None and npc_scene.live() is None and pend(A) is not None,
          f"res={res_empty} pendA={bool(pend(A))}")
    res_none = ie._drain_queue_now(
        conn, fort, locations, roster, player_id, [], clock(), only=None)
    sc_none = npc_scene.live()
    check("R8c only=None is unchanged: opens the oldest waiter A",
          res_none == "talk:scene" and sc_none is not None
          and sc_none["a"]["cid"] == A and pend(A) is None,
          f"res={res_none} sc={sc_none and sc_none['a']['cid']}")

    # U. W4.1: the drain's seeker law moved into idle_engine.unfree_why
    # (npc_scene's invite asks it too). The drain's refusals are unchanged:
    # one case per string, each ending the wait with exactly that reason.
    _WHYS = []
    _orig_cp = ie.cancel_pending
    ie.cancel_pending = lambda cid, why, *a, **k: (
        _WHYS.append((cid, why)), _orig_cp(cid, why, *a, **k))[1]
    _orig_dead, _orig_asleep = ie._is_dead, ie._is_asleep
    try:
        def _u_case(label, want, setup, rost=None):
            queued_waiter()
            del _WHYS[:]
            undo = setup()
            try:
                drain(rost=rost)
            finally:
                if undo:
                    undo()
            check(f"U {label}: the drain ends the wait with {want!r}",
                  pend() is None and (A, want) in _WHYS, f"whys={_WHYS}")

        def _lord():
            main.active_parley_members.add(A)
            return lambda: main.active_parley_members.discard(A)

        def _dead():
            ie._is_dead = lambda c_, cid_: cid_ == A or _orig_dead(c_, cid_)
            return lambda: setattr(ie, "_is_dead", _orig_dead)

        def _asleep():
            ie._is_asleep = lambda mm, h, d: mm.get("cid") == A \
                or _orig_asleep(mm, h, d)
            return lambda: setattr(ie, "_is_asleep", _orig_asleep)

        def _feet():
            ie._note(A)["goto"] = {"probe": True}
            return lambda: ie._note(A).pop("goto", None)

        def _nowhere():
            _was = locations.pop(A, None)
            return lambda: locations.__setitem__(A, _was)

        _u_case("in the lord's talk", "she is in the lord's talk", _lord)
        _u_case("off the roster", "she is no longer here", lambda: None,
                rost=[m for m in roster if m["cid"] != A])
        _u_case("dead", "she has died", _dead)
        _u_case("asleep", "she has gone to sleep", _asleep)
        _u_case("a babe in arms", "she is a babe in arms", lambda: None,
                rost=[dict(m, age=0) if m["cid"] == A else m
                      for m in roster])
        _u_case("feet claimed", "something else has claimed her feet",
                _feet)
        _u_case("nowhere", "she stands nowhere", _nowhere)
    finally:
        ie.cancel_pending = _orig_cp
        ie._is_dead, ie._is_asleep = _orig_dead, _orig_asleep
finally:
    for k, v in (("fire_reckoning", _orig["reck"]),
                 ("generate_single_character_memory", _orig["mem"]),
                 ("active_parley_members", _orig["parley"])):
        setattr(main, k, v)
    ie._realm_has_voice = _orig["voice"]
    ie._accost_enrich = _orig["enrich"]
    ie._needs_fill = _orig["fill"]
    if _orig["decide"] is not None:
        ie._decide_llm = _orig["decide"]
    ie._send_out_for_pair = _orig["send_out"]
    _goals.record_goal = _orig["record_goal"]
    _dl.shut_in = _orig["shut_in"]
    ie.priority_queue = _orig["pq"]
    ie._slot_busy = _orig["slot_busy"]
    ie._apply_scene_job = _orig["apply_scene"]
    npc_scene.open_scene = _orig["open_scene"]
    de.live_overrides = _orig["live_overrides"]
    rom.date_due = _orig["date_due"]
    ie._needs_read = _orig["needs_read"]
    try:
        free_keep()
    except Exception as _fx:
        print(f"[probe] free_keep failed: {_fx}")
    npc_scene._scene = None
    ps.release_background()
    time.sleep(0.3)      # the memory writers' daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
