"""
Headless follow-mechanic probe (travel epic M4) — the tail, end to end.

Asserts what no screenshot can:
  1. VOCABULARY   — intent registered, aliases normalize, understudy can
                    choose it, _execute routes it.
  2. THE TAIL     — begin on a warm trail; same-room holds; a one-door step
                    follows the mark; active_followers reports it.
  3. THE BREAKS   — cold start becomes a hunt; a mark who teleports away
                    (schedule) breaks the trail into a hunt (or ends, per
                    on_lost); parley/override pulls the follower off; a
                    rider or dead mark ends it; patience runs out on the
                    duration cap; shut doors stall then break.
  4. THE FEET     — placement exemption: the castle pass must not teleport
                    a mid-tail follower (and must again once the tail ends).
  5. THE PUMP     — pump() advances tails from a plain clock move.

Runs on a COPY of the world (never the live file — outer-snapshot lesson):
    backend\\.venv\\Scripts\\python.exe backend\\db\\follow_probe.py
Optionally SOVEREIGN_PROBE_SRC_DB points at a different world.kuzu.
"""
import os
import random
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_harness as ph  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = ph.resolve_src_db(BACKEND)
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "follow_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fresh_world(tag):
    """A pristine copy per scenario — pollution cannot bake forward."""
    return ph.fresh_world(WORK_DIR, SRC_DB, tag)


def open_world(path):
    return ph.open_world(path)


def close_world(db, conn):
    """Release the single-writer lock properly — del + GC is not enough."""
    return ph.close_world(db, conn)


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def wire(conn):
    """Configure the modules the tail touches, the way main.py does."""
    return ph.wire(conn)


def world_ids(conn):
    return ph.world_ids(conn)


def set_clock(conn, minutes):
    return ph.set_clock(conn, minutes)


def fort_room_chain(conn, fort_id, want=4):
    """A chain of rooms R0-R1-R2-... one CONNECTS_TO hop apart (BFS from a
    room with neighbours), for controlled hop-distance placements."""
    return ph.fort_room_chain(conn, fort_id, want=want)


def enriched_pair(conn, fort_id, roster):
    """Two enriched, distinct fort residents (the castle pass will try to
    place them, which is exactly what the exemption test needs)."""
    resident_ids = {r[0] for r in rows(conn, """
        MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
              <-[:LOCATED_IN]-(c:Character)
        WHERE b.type = 'Structure'
        RETURN c.id""", {"fid": fort_id})}
    cands = [m for m in roster
             if not m.get("is_placeholder") and m["cid"] in resident_ids
             and not m.get("is_player")]
    cands.sort(key=lambda m: m["cid"])
    if len(cands) < 2:
        raise SystemExit("probe needs two enriched fort residents")
    return cands[0], cands[1]


def plan_note_of(conn, cid):
    """The soul's AIM — what they mean to do, in their own words."""
    r = rows(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
             {"id": f"mem_plan_{cid}"})
    return (r[0][0] or "") if r else ""


def status_note_of(conn, cid):
    """Where their current errand STANDS — "I lost the trail", "he did not
    follow". A different node from the aim since the aim/status split:
    sixteen status writers used to land in mem_plan_ and clobber whatever the
    soul actually wanted, so the prompt read a fizzled errand back to the
    player as her private aim. Every note this probe checks is a STATUS note —
    it was still reading the aim node, which is why six pins failed while the
    engine was writing them correctly all along."""
    r = rows(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
             {"id": f"mem_state_{cid}"})
    return (r[0][0] or "") if r else ""


def main():
    print(f"source world: {SRC_DB}")
    db, conn = open_world(fresh_world("tail"))
    try:
        locations = wire(conn)
        from db import drama_engine as de
        from db import idle_engine as ie
        import tick_engine

        pid, fort = world_ids(conn)
        roster = de._load_roster(conn, fort)
        a_m, b_m = enriched_pair(conn, fort, roster)
        A, B = a_m["cid"], b_m["cid"]
        chain = fort_room_chain(conn, fort, want=4)
        check("substrate: a 4-room chain exists in the fort", bool(chain))
        if not chain:
            raise SystemExit("no usable room chain — wrong world?")
        R0, R1, R2, R3 = chain[0], chain[1], chain[2], chain[3]

        set_clock(conn, 600)  # midday — no night bars on the doors
        now = de.now_abs(conn)
        events = []

        # --- 1. VOCABULARY -------------------------------------------------
        check("vocab: follow_person registered", "follow_person" in ie.INTENTS)
        check("vocab: 'follow' alias normalizes",
              ie.normalize_intent("follow") == "follow_person")
        check("vocab: 'shadow_person' alias normalizes",
              ie.normalize_intent("shadow_person") == "follow_person")

        # Understudy reachability: a schemer with a co-present grudge target
        # must be able to choose the tail on some hour's dice.
        u_ctx = {"cid": A, "name": a_m["name"], "traits": ["Schemer"],
                 "goals": [], "arc": None,
                 "grudge": {"cid": B, "name": b_m["name"]}, "flame": None,
                 "player_grudge": False, "fear_of_player": 0,
                 "co_present": [{"cid": B, "name": b_m["name"]}],
                 "letter": None, "now_min": 0}
        picked = set()
        for h in range(0, 300):
            u_ctx["now_min"] = h * 60
            picked.add(ie._decide_understudy(u_ctx)["intent"])
        check("vocab: understudy can choose follow_person",
              "follow_person" in picked)

        # --- 2. THE TAIL ---------------------------------------------------
        ie._notes.clear()
        locations.clear()
        locations[pid] = R3          # player far off — no feed lines needed
        locations[A] = R0
        locations[B] = R0
        applied = ie._begin_follow(conn, fort, A, a_m["name"],
                                   {"cid": B, "name": b_m["name"]},
                                   locations, roster, pid, events, now)
        check("tail: begins on a warm trail", applied == "follow:begin")
        check("tail: active_followers reports the tail",
              A in ie.active_followers())
        check("tail: searchers set untouched", A not in ie.active_searchers())

        now += 1
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        check("tail: same room holds (no step, tail alive)",
              locations[A] == R0 and ie._notes[A].get("follow") is not None)

        locations[B] = R1            # the mark walks one door ahead
        now += 1
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        check("tail: one-door step follows the mark", locations[A] == R1)
        check("tail: still on the tail after the step",
              bool(ie._notes[A].get("follow")))

        # Same-minute re-advance must be a no-op (paced to game time).
        locations[B] = R2
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        check("tail: same-minute advance is a no-op", locations[A] == R1)

        # --- 3a. TRAIL BREAKS: mark teleports far (schedule move) ----------
        locations[B] = R3 if len(chain) == 4 else chain[-1]
        # R1 -> R3 is two+ hops: the trail is cold.
        now += 1
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        f_gone = not ie._notes[A].get("follow")
        s_made = bool(ie._notes[A].get("search"))
        check("break: cold trail becomes a hunt (follow -> search)",
              f_gone and s_made)
        check("break: the lost note is written",
              "lost" in status_note_of(conn, A).lower())

        # --- 3b. cold START becomes a hunt directly ------------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R3
        applied = ie._begin_follow(conn, fort, A, a_m["name"],
                                   {"cid": B, "name": b_m["name"]},
                                   locations, roster, pid, events, now)
        check("break: cold start routes to seek", applied.startswith("seek"))
        check("break: cold start leaves no follow note",
              not ie._notes.get(A, {}).get("follow"))

        # --- 3c. on_lost='end' ends instead of hunting ----------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now,
                         on_lost="end")
        locations[B] = R3
        now += 1
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        check("break: on_lost='end' ends without a hunt",
              not ie._notes.get(A, {}).get("follow")
              and not ie._notes.get(A, {}).get("search"))
        check("break: the let-it-go note is written",
              "let it go" in status_note_of(conn, A).lower())

        # --- 3d. parley pulls the follower off ------------------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now)
        real_parley = ie._parley_members
        ie._parley_members = lambda: {A}
        try:
            now += 1
            ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        finally:
            ie._parley_members = real_parley
        check("break: a parley ends the tail",
              not ie._notes.get(A, {}).get("follow"))
        check("break: the drawn-away note is written",
              "drawn away" in status_note_of(conn, A).lower())

        # --- 3d2. but talking WITH the mark holds it (walk-and-talk) --------
        # A tail whose mark is the PLAYER survives being in the player's
        # parley — [follow] agreed in conversation must not die on the next
        # clock tick while they stand talking.
        ie._notes.clear()
        locations[A] = R0
        locations[pid] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"is_player": True, "cid": pid, "name": "the lord"},
                         locations, roster, pid, events, now)
        real_parley = ie._parley_members
        ie._parley_members = lambda: {A}
        try:
            now += 1
            ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        finally:
            ie._parley_members = real_parley
        check("hold: a parley WITH the player-mark keeps the tail",
              bool(ie._notes.get(A, {}).get("follow")))
        ie._notes.clear()

        # --- 3e. a mark who rides away ends it ------------------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now)
        real_riders = ie._journey_riders
        ie._journey_riders = lambda: {B}
        try:
            now += 1
            ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        finally:
            ie._journey_riders = real_riders
        check("break: a riding mark ends the tail",
              not ie._notes.get(A, {}).get("follow")
              and not ie._notes.get(A, {}).get("search"))

        # --- 3f. patience: the duration cap ---------------------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now, max_min=2)
        now += 1
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        alive_mid = bool(ie._notes[A].get("follow"))
        now += 2
        ie._advance_follows(conn, fort, locations, roster, pid, events, now)
        check("patience: tail survives inside the cap", alive_mid)
        check("patience: the cap ends the tail",
              not ie._notes.get(A, {}).get("follow"))
        check("patience: the enough-for-now note is written",
              "enough" in status_note_of(conn, A).lower())

        # --- 3g. shut doors: stall, stall, stall — broken --------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R1
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now)
        real_door = ie._door_allows
        ie._door_allows = lambda *a, **k: False
        try:
            stalled_alive = None
            for i in range(ie.FOLLOW_STALL_MAX):
                now += 1
                ie._advance_follows(conn, fort, locations, roster, pid,
                                    events, now)
                if i == 0:
                    stalled_alive = bool(ie._notes[A].get("follow"))
        finally:
            ie._door_allows = real_door
        check("doors: first stall keeps the tail", bool(stalled_alive))
        check("doors: repeated stalls break the trail into a hunt",
              not ie._notes.get(A, {}).get("follow")
              and bool(ie._notes.get(A, {}).get("search")))
        check("doors: the follower never crossed the shut door",
              locations[A] == R0)

        # --- 4. THE FEET: placement exemption --------------------------------
        ie._notes.clear()
        locations.clear()
        locations[pid] = R3
        locations[A] = R0
        locations[B] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now)
        date_row = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
        day_key = str(date_row[0])
        # Park the follower somewhere the schedule would move them from.
        sched = ie._schedule_room(conn, fort, A, a_m, now)
        if sched == R0:
            locations[A] = R1
        before = locations[A]
        tick_engine._castle_pass(fort, 10, day_key, locations, set(), [],
                                 random.Random(7919))
        check("feet: castle pass leaves a mid-tail follower alone",
              locations[A] == before)
        ie._notes[A].pop("follow", None)
        tick_engine._castle_pass(fort, 10, day_key, locations, set(), [],
                                 random.Random(7919))
        # The pair of pins is EXEMPT vs OWNED: mid-tail the pass must leave
        # them exactly where they stand, and once the tail ends it must move
        # them again. That is the invariant — NOT the specific room.
        #
        # This used to assert they land on _schedule_room's answer, and they
        # legitimately may not: the oracle predicts the ROTA's target, while
        # the pass applies ROOM_CAP on top of it and spills the overflow to a
        # bed or the emptiest room. The rota sends half the household to the
        # great hall at midday, so the hall fills and the last through the door
        # is placed elsewhere — correctly. The probe was reading a disagreement
        # between a prediction and a prediction-plus-occupancy as a bug.
        # `before` is chosen above to differ from `sched`, so "they moved" is
        # exactly "the schedule owns them again", whichever room won.
        if sched and locations.get(A) == before:
            print(f"  [feet] A={A[:8]} did not move: sched={sched} "
                  f"stayed={before} notes={sorted(ie._notes.get(A, {}))}")
        check("feet: once the tail ends the schedule owns them again",
              (locations.get(A) != before) if sched else True)

        # --- 5. THE PUMP: a plain clock move advances tails -------------------
        ie._notes.clear()
        locations.clear()
        locations[pid] = R3
        locations[A] = R0
        locations[B] = R0
        set_clock(conn, 610)
        now2 = de.now_abs(conn)
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"cid": B, "name": b_m["name"]},
                         locations, roster, pid, events, now2)
        locations[B] = R1
        set_clock(conn, 612)
        ie.pump(conn, fort, locations, roster, pid, events, None,
                dispatch=False)
        check("pump: the tail steps from a plain clock move",
              locations[A] == R1)

        # --- 6. _execute routes the intent ------------------------------------
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R0
        set_clock(conn, 615)
        ctx = ie._snapshot_context(conn, fort, a_m, roster, locations, pid,
                                   de.now_abs(conn))
        decision = {"intent": "follow_person",
                    "target": {"cid": B, "name": b_m["name"]},
                    "doing": f"{a_m['name']} falls in behind {b_m['name']}.",
                    "again_min": 30}
        applied = ie._execute(conn, fort, ctx, decision, locations, pid, [])
        check("execute: follow_person routes to the tail",
              str(applied).startswith("follow"))
        check("execute: the tail is live afterwards",
              bool(ie._notes.get(A, {}).get("follow")))

        # forget() must clear a live tail (death/exile hygiene).
        ie.forget(A)
        check("hygiene: forget() clears the tail",
              A not in ie.active_followers())

        # --- 7. FORT-BLIND ARMING (walk-and-talk overhaul S1) ----------------
        # The parley bracket arms from ANY venue now: fort resolution walks
        # CONTAINS up (any nesting), and a missing fort must not cost the
        # arm — the old fixed two-hop MATCH plus its `if fort:` guard was
        # the root of "they agreed to follow and never moved".
        check("fort: fort_of_room walks up from a fort room",
              ie.fort_of_room(conn, R0) == fort)
        check("fort: fort_of_room accepts the fort itself",
              ie.fort_of_room(conn, fort) == fort)
        outdoor = rows(conn, "MATCH (l:LocationNode) WHERE l.type = "
                             "'Settlement' RETURN l.id LIMIT 1")
        if outdoor:
            check("fort: fort_of_room is None above a town node",
                  ie.fort_of_room(conn, outdoor[0][0]) is None)
        ie._notes.clear()
        locations.clear()
        locations[pid] = R0
        locations[A] = R0
        applied = ie._begin_follow(conn, None, A, a_m["name"],
                                   {"is_player": True, "cid": pid,
                                    "name": "the lord"},
                                   locations, roster, pid, events, now,
                                   reason="bidden in parley", on_lost="seek")
        check("fort-none: a warm player tail arms without a fort",
              applied == "follow:begin" and A in ie.player_tails())
        locations[pid] = R1
        now += 1
        ie._advance_follows(conn, None, locations, roster, pid, events, now)
        check("fort-none: the tail steps behind the player without a fort",
              locations[A] == R1)
        ie._notes.clear()
        locations[A] = R0
        locations[B] = R3
        applied = ie._begin_follow(conn, None, A, a_m["name"],
                                   {"cid": B, "name": b_m["name"]},
                                   locations, roster, pid, events, now,
                                   on_lost="seek")
        check("fort-none: a cold start still routes to a hunt",
              str(applied).startswith("seek"))
        ie._notes.clear()

        # --- 8. THE LEAD (walk-and-talk S6): walking the lord somewhere ------
        locations.clear()
        locations[pid] = R0
        locations[A] = R0
        applied = ie._begin_lead(conn, fort, A, a_m["name"], R3, "far room",
                                 pid, locations, now)
        check("lead: begins toward a reachable room", applied == "lead:begin")
        check("lead: player_leaders reports it", A in ie.player_leaders())
        check("lead: placement exemption covers leaders",
              A in ie.active_leaders())
        now += 1
        ie._advance_leads(conn, fort, locations, roster, pid, events, now)
        check("lead: steps one room toward the destination",
              locations[A] == R1)
        now += 1
        ie._advance_leads(conn, fort, locations, roster, pid, events, now)
        check("lead: one door ahead of the lagging lord still walks",
              locations[A] == R2)
        waited_room = locations[A]
        for _i in range(ie.LEAD_WAIT_MAX):
            now += 1
            ie._advance_leads(conn, fort, locations, roster, pid, events, now)
        check("lead: two doors ahead, the leader waits — then gives up",
              locations[A] == waited_room
              and not ie._notes.get(A, {}).get("lead"))
        check("lead: the he-did-not-follow note is written",
              "did not follow" in status_note_of(conn, A).lower())

        # The lord keeps up: the walk arrives, and is remembered.
        ie._notes.clear()
        locations[pid] = R0
        locations[A] = R0
        ie._begin_lead(conn, fort, A, a_m["name"], R2, "near room",
                       pid, locations, now)
        now += 1
        locations[pid] = locations[A]      # he keeps to their heels
        ie._advance_leads(conn, fort, locations, roster, pid, events, now)
        now += 1
        locations[pid] = locations[A]
        ie._advance_leads(conn, fort, locations, roster, pid, events, now)
        now += 1
        locations[pid] = locations[A]
        ie._advance_leads(conn, fort, locations, roster, pid, events, now)
        check("lead: the walk arrives at the destination",
              locations[A] == R2 and not ie._notes.get(A, {}).get("lead"))

        # One gait: a lead supplants a tail, and a tail a lead.
        ie._notes.clear()
        locations[pid] = R0
        locations[A] = R0
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"is_player": True, "cid": pid, "name": "the lord"},
                         locations, roster, pid, events, now)
        ie._begin_lead(conn, fort, A, a_m["name"], R2, "near room",
                       pid, locations, now)
        check("gait: a lead supplants the tail",
              A in ie.player_leaders() and A not in ie.player_tails())
        ie._begin_follow(conn, fort, A, a_m["name"],
                         {"is_player": True, "cid": pid, "name": "the lord"},
                         locations, roster, pid, events, now)
        check("gait: a tail supplants the lead",
              A in ie.player_tails() and A not in ie.player_leaders())

        # The castle pass must not yank a mid-lead leader.
        ie._notes.clear()
        locations.clear()
        locations[pid] = R0
        locations[A] = R0
        ie._begin_lead(conn, fort, A, a_m["name"], R3, "far room",
                       pid, locations, now)
        date_row2 = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
        sched2 = ie._schedule_room(conn, fort, A, a_m, now)
        if sched2 == R0:
            locations[A] = R1
        before2 = locations[A]
        tick_engine._castle_pass(fort, 10, str(date_row2[0]), locations,
                                 set(), [], random.Random(7919))
        check("lead: castle pass leaves a mid-lead leader alone",
              locations[A] == before2)
        ie.forget(A)
        check("lead: forget() clears the lead", A not in ie.active_leaders())
    finally:
        close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
