"""
Headless probe for the 2026-09-27 idle hotfix (the 09-26 playtest, where a
parley's turn latency grew 3 s -> 35 s at a visited castle).

  H1  ORDER CHURN  — with the clock FROZEN, a soul bound by someone else's
                     standing order takes ONE obedience turn and is then left
                     alone for her cooldown, instead of being re-picked by the
                     pump on every pulse (Finnguala Cartwright, ~190 times);
                     her cooldown runs out on the GAME clock only, never on
                     frozen pulses (2026-10-06); and
                     she still OBEYS (the castle pass stands her in the room).
  H2  REACH        — idle_engine._reach_for offers a keep room more than one
                     door away (the kitchen she was refused) and still strips
                     the far per-fort landmarks; a held soul is offered
                     nowhere; two rooms named alike are offered once (idle
                     v2), and ctx["reach_rows"] keeps each place's kind so
                     the duty place can be marked.
  H3  YIELD        — parley_session.player_parley_busy() is True while the
                     player's parley is live; enrichment, a close's memory
                     reflections, the hall warm-up and a background scene's
                     turn are HELD then and run once the parley is over —
                     deferred, never dropped.
  H4  BOOT RACE    — an enrichment queued while main.py is still loading
                     waits for main-ready instead of dying on AttributeError,
                     and runs once main is whole.

Runs through the runner, which hands it a pristine world copy:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_hotfix_probe
"""
import io
import os
import sys
import threading
import time
import contextlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

import mainref  # noqa: E402
import parley_session as ps  # noqa: E402
import tick_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import probe_harness  # noqa: E402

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


def wait_for(pred, timeout_s=5.0):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return bool(pred())


@contextlib.contextmanager
def llm_on():
    """Lift SOVEREIGN_NO_LLM for a block (the enrichment doors refuse to queue
    under it). Every LLM door touched inside is stubbed by the caller."""
    had = os.environ.pop("SOVEREIGN_NO_LLM", None)
    try:
        yield
    finally:
        if had is not None:
            os.environ["SOVEREIGN_NO_LLM"] = had


@contextlib.contextmanager
def lord_in_parley(cid):
    main.active_parley_members.add(cid)
    try:
        yield
    finally:
        main.active_parley_members.discard(cid)


probe_harness.assert_single_identity()
conn = main.conn
locations = main.character_locations
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id")[0][0]
from db import noble_travel  # noqa: E402
fort = noble_travel._fort_of(pid)
print(f"player {pid}, his fort {fort}")
check("setup: the player has a fort", bool(fort))
# 11:00 — the household awake (sleep outranks everything under test here).
conn.execute("MATCH (g:GameState) SET g.current_time = 660")
now = de.now_abs(conn)
DAY_KEY = de.date_of_abs(now).isoformat()
roster = de._load_roster(conn, fort) if fort else []
if fort:
    import random as _rnd0
    tick_engine._castle_pass(fort, 11, DAY_KEY, locations, set(), [],
                             _rnd0.Random(1))
try:
    _staged = set(de.live_overrides(conn, fort) or {}) if fort else set()
except Exception:
    _staged = set()


def thin_soul():
    r = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) "
             "= true AND coalesce(c.is_dead, false) = false "
             "RETURN c.id ORDER BY c.id LIMIT 3")
    return [x[0] for x in r]


# ===========================================================================
print("\n--- H1: an order-bound soul is not re-picked on a frozen clock ---")
# ===========================================================================
subject = None
for m in roster:
    if m.get("is_placeholder") or ie.is_infant(m.get("age")):
        continue
    if m["cid"] == pid or m["cid"] in _staged or not locations.get(m["cid"]):
        continue
    if ie._is_asleep(m, 11, DAY_KEY):
        continue
    subject = m
    break
if subject:
    # The league is owed to people the lord has SPOKEN with; make her one.
    if not rows("MATCH (a:Character {id: $a})-[:SPOKE_WITH]-"
                "(b:Character {id: $b}) RETURN a.id",
                {"a": subject["cid"], "b": pid}):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:SPOKE_WITH {minutes: 5}]->(b)",
                     {"a": subject["cid"], "b": pid})
    league = ie.priority_queue(conn, fort, roster, pid, locations, now)
    if subject["cid"] not in {m["cid"] for _s, m, _w in league}:
        print(f"  (league: {[m['name'] for _s, m, _w in league][:12]})")
        subject = None
check(f"H1 setup: a written, awake league soul to order about "
      f"({(subject or {}).get('name')})", subject is not None)

if subject:
    X = subject["cid"]
    here = locations.get(X)
    fort_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE b.type = 'Structure' "
        "AND r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fort})]
    goto_room = next((r for r in fort_rooms if r != here), None)
    room_name = rows("MATCH (l:LocationNode {id: $i}) RETURN l.name",
                     {"i": goto_room})[0][0] if goto_room else "somewhere"
    oe.give_order(conn, X, "goto", goto_room, room_name, 240, now,
                  by_cid=pid)
    rec = oe.active_order(conn, X, now)
    check("H1 the order is someone else's (by the lord)",
          bool(rec) and rec.get("by") == pid)

    # Everyone else is cooling for a long while, so the pump's single turn
    # per pulse can only ever go to her (the churn needs no rivals).
    ie._notes.clear()
    ie._pending_decisions.clear()
    for m in roster:
        if m["cid"] != X:
            ie._note(m["cid"])["next_after"] = now + 100000

    turns = []
    _orig_execute = ie._execute

    def _counting_execute(conn_, fort_id, ctx, decision, *a, **k):
        if ctx.get("cid") == X:
            turns.append((ie._pulse_tick["n"], dict(decision)))
        return _orig_execute(conn_, fort_id, ctx, decision, *a, **k)

    ie._execute = _counting_execute
    try:
        def pulse(n):
            for _ in range(n):
                ie.pump(conn, fort, locations, roster, pid, [], None)

        clock0 = de.now_abs(conn)
        pulse(1)
        check(f"H1 her first pulse is an obedience turn ({len(turns)})",
              len(turns) == 1 and bool(turns[0][1].get("obedience")))
        deadline = int((ie._notes.get(X) or {}).get("next_after") or 0)
        cool = deadline - clock0
        check(f"H1 the turn charged a real cooldown ({cool} min)", cool > 1)
        pulse(12)
        check(f"H1 twelve more pulses on a frozen clock do NOT re-pick her "
              f"(turns={len(turns)})", len(turns) == 1)
        check("H1 the clock really stood still", de.now_abs(conn) == clock0)
        # GAME TIME ONLY (2026-10-06): the obedience turn no longer discharges
        # on the pulse metronome. On a frozen clock (a long talk of the lord's)
        # a cooldown's worth of pulses brings her round NO more: each such turn
        # paid purpose with no game time gone. She is still not furniture for
        # good - her deadline arriving on the clock is what brings her back.
        pulse(max(0, cool - 12) + 6)
        check(f"H1 a cooldown's worth of FROZEN pulses does not re-pick her "
              f"(turns={len(turns)})", len(turns) == 1)
        # The clock reaching her deadline (simulated: the deadline set to now,
        # which is all the pick reads - moving the real clock would shift the
        # hour the later sections were set up for).
        ie._note(X)["next_after"] = de.now_abs(conn)
        pulse(1)
        check(f"H1 once the clock reaches her deadline she keeps the word "
              f"again (turns={len(turns)})",
              len(turns) >= 2 and bool(turns[1][1].get("obedience")))
        # THE PLAYTEST CHURN. Her second turn writes a fresh deadline on a
        # clock that has not moved; she must not be re-picked on every pulse
        # from here on (~190 times, 09-26).
        pulse(12)
        check(f"H1 her second deadline holds too — twelve more frozen pulses "
              f"do NOT re-pick her (turns={len(turns)})", len(turns) == 2)
        # A self-order stays re-thinkable: her OWN word gets a real turn
        # (the understudy, with no LLM here), not the obedience shape.
        oe.clear(conn, X)
        ie._notes.pop(X, None)
        oe._save(conn, {**oe._load(conn), X: {
            "kind": "goto", "room": goto_room, "room_name": room_name,
            "until": now + 120, "by": X}})
        n_before = len(turns)
        pulse(1)
        check("H1 her OWN word still gets a real turn, not obedience",
              len(turns) == n_before + 1
              and not turns[-1][1].get("obedience"))
        oe.clear(conn, X)
    finally:
        ie._execute = _orig_execute

    # And the feet: the castle pass stands her in the ordered room.
    oe.give_order(conn, X, "goto", goto_room, room_name, 240, now,
                  by_cid=pid)
    import random as _rnd
    # (walk-only epic: a soul with a live walk (a `goto` note, which the
    # obedience turns above left on her) owns her own feet and the SETTLE
    # pass skips her by design; the settle placement under test is the one a
    # boot reload does, with no walk in flight)
    ie._notes.pop(X, None)
    tick_engine._castle_pass(fort, (now % 1440) // 60, "probe-day", locations,
                             set(), [], _rnd.Random(1))
    check(f"H1 she still obeys — the castle pass stands her in "
          f"{room_name}", locations.get(X) == goto_room)
    oe.clear(conn, X)
    ie._notes.clear()


# ===========================================================================
print("\n--- H2: reach offers far keep rooms, not the landmarks ---")
# ===========================================================================
reach_subject = None
far_plain, far_landmarks = [], []
for m in roster:
    cid = m["cid"]
    if cid == pid or not locations.get(cid):
        continue
    dests = main._destinations_for(conn, cid)
    fp = [d for d in dests if d.get("kind") == "in this keep"
          and not d.get("landmark")]
    if fp:
        reach_subject = cid
        far_plain = fp
        far_landmarks = [d for d in dests if d.get("landmark")]
        break
check("H2 setup: a soul with a plain room two or more doors off",
      reach_subject is not None)
if reach_subject:
    reach = ie._reach_for(conn, reach_subject) or []
    missing = [d["name"] for d in far_plain if d["name"] not in reach]
    check(f"H2 every far plain room is in her reach "
          f"({len(far_plain)} rooms; missing {missing[:3]})", not missing)
    plain_names = {d["name"] for d in far_plain}
    leaked = [d["name"] for d in far_landmarks
              if d["name"] in reach and d["name"] not in plain_names]
    check(f"H2 the far landmarks are stripped "
          f"({len(far_landmarks)} flagged; leaked {leaked})", not leaked)
    roles = main._GUARANTEED_ROLES
    bad_flag = []
    for d in far_landmarks:
        blob = rows("MATCH (l:LocationNode {id: $i}) RETURN l.blob",
                    {"i": d["id"]})
        import json as _json
        try:
            b = _json.loads((blob[0][0] if blob else None) or "{}")
        except Exception:
            b = {}
        if not ({b.get("room_role"), b.get("plan_key")} & roles):
            bad_flag.append(d["name"])
    check(f"H2 the flag marks landmark rooms only (bad {bad_flag})",
          not bad_flag)
    check("H2 the kind strings are unchanged (other readers use them)",
          all(d.get("kind") in ("adjoining", "in this keep", "duty")
              for d in main._destinations_for(conn, reach_subject)))
    check("H2 a HELD soul is still offered nowhere",
          ie._reach_for(conn, reach_subject,
                        {reach_subject: "somewhere"}) is None)
    # THE REACH LIST, DEDUPED AND KEPT AS ROWS (idle v2, bug 4): the names
    # the resolver matches are the row names, in order, with no repeat; the
    # rows keep each place's kind, so a renderer can mark the duty place.
    _rr_near, _rr_far = ie._reach_rows(conn, reach_subject)
    check("H2 the offered reach is the row names in order, no name twice",
          [r["name"] for r in _rr_near] == reach
          and len({n.casefold() for n in reach}) == len(reach))
    check("H2 a held soul's rows are [] and its far landmarks []",
          ie._reach_rows(conn, reach_subject, {reach_subject: "x"})
          == ([], []))
    _orig_dests = main._destinations_for
    main._destinations_for = lambda _c, _cid: [
        {"id": "r_duty", "name": "Kennels Yard", "kind": "duty"},
        {"id": "r_g1", "name": "Garderobe", "kind": "adjoining"},
        {"id": "r_g2", "name": "garderobe", "kind": "in this keep"},
        {"id": "r_hall", "name": "Great Hall", "kind": "in this keep",
         "landmark": True}]
    try:
        _nm_x, _far_x = ie._reach_split(conn, reach_subject)
        _rows_x, _ = ie._reach_rows(conn, reach_subject)
        _rid_x, _ = ie._resolve_place_named(conn, reach_subject, "Garderobe")
        _mem_x = next((m for m in roster if m["cid"] == reach_subject), None)
        _real_duty_parts = ie._duty_parts
        ie._duty_parts = lambda *_a, **_k: ("Tending the hounds", "kennels")
        try:
            _ctx_x = ie._snapshot_context(conn, fort, _mem_x, roster,
                                          locations, pid, now) \
                if _mem_x else None
            # An OUTDOOR post has no room node: the duty row is the fort's.
            main._destinations_for = lambda _c, _cid: [
                {"id": fort, "name": "The Keep", "kind": "duty"},
                {"id": "r_g1", "name": "Garderobe", "kind": "adjoining"}]
            _ctx_g = ie._snapshot_context(conn, fort, _mem_x, roster,
                                          locations, pid, now) \
                if _mem_x else None
        finally:
            ie._duty_parts = _real_duty_parts
    finally:
        main._destinations_for = _orig_dests
    check("H2 two rooms named alike are offered once, the first kept; the "
          "far landmark stays out of the near list",
          _nm_x == ["Kennels Yard", "Garderobe"]
          and [r["id"] for r in _rows_x] == ["r_duty", "r_g1"]
          and _far_x == ["Great Hall"])
    check("H2 ...and resolve still lands on that first one (it always did)",
          _rid_x == "r_g1")
    check("H2 the duty row keeps its kind in the rows",
          _rows_x[0]["kind"] == "duty" and _rows_x[1]["kind"] == "adjoining")
    _dr_row = ((_ctx_x or {}).get("reach_rows") or [{}])[0]
    check("H2 the snapshot's reach stays bare names; reach_rows marks the "
          "duty place with its role",
          _ctx_x is not None and _ctx_x["reach"] == ["Kennels Yard",
                                                     "Garderobe"]
          and _dr_row.get("kind") == "duty"
          and _dr_row.get("duty_role") == "kennels"
          and not _dr_row.get("grounds")
          and "duty_role" not in _ctx_x["reach_rows"][1])
    _gr_row = ((_ctx_g or {}).get("reach_rows") or [{}])[0]
    check("H2 an outdoor post's duty row (the fort node) is marked kind "
          "duty, with its role, as the grounds",
          _gr_row.get("kind") == "duty"
          and _gr_row.get("duty_role") == "kennels"
          and _gr_row.get("grounds") is True)
    if not far_landmarks:
        print("  (note: no far landmark in this castle — the strip check "
              "above is vacuous here)")


# ===========================================================================
print("\n--- H3: the player's parley holds the background LLM ---")
# ===========================================================================
npc_for_parley = next((m["cid"] for m in roster if m["cid"] != pid), None) \
    or "probe_npc"
check("H3 no parley: the predicate is False", ps.player_parley_busy() is False)
with lord_in_parley(npc_for_parley):
    check("H3 during the player's parley the predicate is True",
          ps.player_parley_busy() is True)
check("H3 after it closes the predicate is False again",
      ps.player_parley_busy() is False)

# (a) enrichment
enriched = []
_orig_gen = main.generate_placeholder_character_on_demand
_orig_knock = getattr(main, "_llama_answers", None)
main.generate_placeholder_character_on_demand = \
    lambda c, cid: enriched.append(cid)
main._llama_answers = lambda: True
thin = thin_soul()
check(f"H3 setup: a thin soul to enrich ({thin[:1]})", bool(thin))
try:
    if thin:
        t0 = thin[0]
        ie._ENRICH_INFLIGHT.discard(t0)
        with llm_on(), lord_in_parley(npc_for_parley):
            q = ie.enqueue_enrichment(conn, t0, why="probe")
            check("H3 enrichment during the parley is accepted (parked)",
                  q is True and ps.deferred_count() >= 1)
            again = ie.enqueue_enrichment(conn, t0, why="probe again")
            check("H3 a second enqueue while parked is a no-op",
                  again is False)
            time.sleep(0.5)
            check("H3 ...and it did NOT run while he talks",
                  t0 not in enriched)
            ps.drain_deferred()
            time.sleep(0.3)
            check("H3 a drain while he still talks runs nothing",
                  t0 not in enriched)
        with llm_on():
            ie.pump(conn, fort, locations, roster, pid, [], None)
            check("H3 the first pump after the parley runs the enrichment",
                  wait_for(lambda: t0 in enriched))
            check("H3 ...and releases the in-flight mark",
                  wait_for(lambda: t0 not in ie._ENRICH_INFLIGHT))
finally:
    main.generate_placeholder_character_on_demand = _orig_gen
    if _orig_knock is not None:
        main._llama_answers = _orig_knock

# (b) a close's memory reflections
reflected = []
_orig_mem = main.generate_single_character_memory
main.generate_single_character_memory = \
    lambda cid, *a, **k: reflected.append(cid)
try:
    witness = next((m["cid"] for m in roster
                    if m["cid"] != pid and not m.get("is_placeholder")), None)
    if witness:
        main.summarized_characters.discard(witness)
        main.witnessed_history[witness] = [
            ("The lord", "A word, if you will."),
            (subject["name"] if subject else "Someone", "Of course."),
            ("The lord", "Good."),
        ]
        with lord_in_parley(witness):
            n = main.close_scene_memories(tag="probe")
            check(f"H3 a close during the parley queues its witnesses ({n})",
                  n >= 1)
            check("H3 ...seeded in-flight synchronously",
                  witness in main._memories_inflight)
            time.sleep(0.4)
            check("H3 ...and the reflection is held while he talks",
                  witness not in reflected)
        ps.drain_deferred()
        check("H3 the reflection runs once the parley is over",
              wait_for(lambda: witness in reflected))
        check("H3 ...and the in-flight mark is cleared in finally",
              wait_for(lambda: witness not in main._memories_inflight))
        main.witnessed_history.pop(witness, None)
    else:
        check("H3 setup: a witness for the close", False)
finally:
    main.generate_single_character_memory = _orig_mem

# (c) the hall warm-up
from db import enrichment_warm as ew  # noqa: E402
warmed = []
_orig_thin, _orig_warm = ew.thin_cast_of, ew.warm_fort
ew.thin_cast_of = lambda c, f, limit=12: ["probe_thin"]
ew.warm_fort = lambda c, f, limit=12, reason="": warmed.append(f) or 1
try:
    with lord_in_parley(npc_for_parley):
        r = ew.warm_fort_async(conn, "probe_fort", reason="probe")
        check("H3 a warm-up during the parley is parked, not dropped",
              r is True and ps.deferred_count() >= 1)
        time.sleep(0.3)
        check("H3 ...and nothing warmed while he talks", not warmed)
    ps.drain_deferred()
    check("H3 the warm-up runs once the parley is over",
          wait_for(lambda: "probe_fort" in warmed))
finally:
    ew.thin_cast_of, ew.warm_fort = _orig_thin, _orig_warm

# (d) a background scene's turn from the pump
from db import npc_scene  # noqa: E402
advanced = []
# (RE-POINTED 2026-10-06, conductor phase 3: this stubbed npc_scene.due and
# parked_on_player to keep the lord's game-minute gate out of the way. The gate
# is gone and so are both functions - nothing is left to stub, and the law
# pinned here, that a background scene keeps its turns while he talks, is
# untouched.)
_saved = (npc_scene.live, npc_scene.advance)
npc_scene.live = lambda: {"a": {"cid": "probe_a"}, "b": {"cid": "probe_b"},
                          "room": "probe_room"}
npc_scene.advance = lambda *a, **k: advanced.append(1)
try:
    # The user's law (2026-09-27): the idle engine exists so that things go
    # on while the lord types and reads. A background two-hander is visible
    # life and keeps its turns during his talk; only invisible work waits.
    with lord_in_parley(npc_for_parley):
        ie.pump(conn, fort, locations, roster, pid, [], None)
        check("H3 a background scene KEEPS its turns while he talks",
              len(advanced) == 1)
    ie.pump(conn, fort, locations, roster, pid, [], None)
    check("H3 ...and after it", len(advanced) == 2)
finally:
    (npc_scene.live, npc_scene.advance) = _saved
check("H3 nothing is left parked", ps.deferred_count() == 0)


# ===========================================================================
print("\n--- H4: an enrichment born during main's load waits for it ---")
# ===========================================================================
check("H4 main marked itself ready at the end of its load",
      mainref.main_ready() is True)
thin = thin_soul()
if thin:
    t4 = thin[-1]
    got = []
    _orig_gen = main.generate_placeholder_character_on_demand
    _orig_knock = getattr(main, "_llama_answers", None)
    main._llama_answers = lambda: True
    # Main is HALF-BUILT: not ready, and the def not reached yet.
    mainref._MAIN_READY.clear()
    del main.generate_placeholder_character_on_demand
    buf = io.StringIO()
    try:
        check("H4 a half-loaded main reads as not ready",
              mainref.main_ready() is False)
        ie._ENRICH_INFLIGHT.discard(t4)
        with llm_on(), contextlib.redirect_stdout(buf):
            q = ie.enqueue_enrichment(conn, t4, why="boot seed")
            time.sleep(0.8)
            waiting = t4 in ie._ENRICH_INFLIGHT and not got
            # main finishes loading: the def exists, then the event is set.
            main.generate_placeholder_character_on_demand = \
                lambda c, cid: got.append(cid)
            mainref.mark_main_ready()
            ran = wait_for(lambda: t4 in got, 10.0)
            freed = wait_for(lambda: t4 not in ie._ENRICH_INFLIGHT)
        out = buf.getvalue()
        print(out.rstrip())
        check("H4 the job was queued", q is True)
        check("H4 it WAITED while main was loading (no instant failure)",
              waiting)
        check("H4 no AttributeError was printed",
              "has no attribute" not in out)
        check("H4 it ran once main was whole", ran)
        check("H4 the in-flight mark was released", freed)
    finally:
        mainref.mark_main_ready()
        main.generate_placeholder_character_on_demand = _orig_gen
        if _orig_knock is not None:
            main._llama_answers = _orig_knock
    check("H4 a probe STUB main counts as ready (never waits)",
          mainref.main_ready() is True)
else:
    check("H4 setup: a thin soul to enrich", False)

# (H5) THE SAFETY VALVE keys on a QUIET talk, not on age alone: this player's
# parleys run an hour, and an age-only valve let the background back into every
# long talk after ten minutes. Parked 20 minutes ago with a turn a minute ago:
# held. With the talk silent for ten minutes: released (a leaked member set).
_ran5 = []
with lord_in_parley(npc_for_parley):
    ps.defer_while_parley(lambda: _ran5.append(1), label="probe valve",
                          key="probe_valve")
    with ps._deferred_lock:
        ps._deferred[:] = [(k, l, f, t, (p - 1200.0) if k == "probe_valve" else p)
                           for (k, l, f, t, p) in ps._deferred]
    ps._last_player_turn[0] = time.monotonic() - 60.0
    ps.drain_deferred()
    check("H5 an old parked job is HELD while the talk is still alive",
          not _ran5)
    ps._last_player_turn[0] = time.monotonic() - 600.0
    ps.drain_deferred()
    check("H5 ...and released once the talk has gone quiet (a leaked member set)",
          _ran5 == [1])
ps.note_player_turn()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
