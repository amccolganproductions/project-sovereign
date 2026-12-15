"""
NPC pair holds & page relay probe (Wave 4 — W4.3 checks (k) and (k2); W4.2 adds
its hold/close/walk sections here).

  W4.3 (k)  A page relay whose walk was refused by a LOCK queues its directed
            line with room=None, and the page is not in the lord's room after
            the interject.
  W4.3 (k2) Solo branch: the lord free in his solar, the page's walk refused by
            a locked door two rooms back. After _step_relay the page is NOT in
            the solar and the play stays in 'relay'. After DOOR_DEADLINE_MIN
            on_pump lapses it. CONTROL: the page one door off, the door locked
            between them: _stage_arrival judges the real door -> seek:knocked_bar.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe npc_pair_hold_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                           # noqa: E402
from db import door_engine as deng    # noqa: E402
from db import door_locks as dl       # noqa: E402
from db import door_state as ds       # noqa: E402
from db import drama_engine as de     # noqa: E402
from db import idle_engine as ie      # noqa: E402
from db import sneak_state as ss      # noqa: E402
from db import valet_engine as ve     # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
LOC = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def now():
    return de.now_abs(conn)


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]

# Find the lord's keep, fort, and solar (or any room with a 2-hop path to it).
fort = keep = solar = None
for (anchor,) in rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id ORDER BY l.id", {"p": pid}):
    for sid, stype in rows("MATCH (s:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $l}) "
                           "RETURN s.id, s.type ORDER BY s.id", {"l": anchor}):
        if stype == "Structure":
            up = rows("MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) "
                      "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id", {"s": sid})
            if up:
                keep, fort = sid, up[0][0]
assert keep and fort, "no keep around the lord in this world"

rooms = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": keep})]
for r in rooms:
    if ss._room_facts(conn, r)[1] == "solar":
        solar = r
        break
if not solar:
    solar = rooms[0]

# Pick R1 (1 door from solar) and R0 (2 doors from solar: _first_step(R0, solar) == R1).
R0 = R1 = None
dist = {solar: 0}
parent = {solar: None}
q = [solar]
while q:
    cur = q.pop(0)
    for adj in ss._adjacent_rooms(conn, cur):
        if adj in rooms and adj not in dist:
            dist[adj] = dist[cur] + 1
            parent[adj] = cur
            q.append(adj)
for cand, d in sorted(dist.items(), key=lambda kv: (kv[1], kv[0])):
    if d == 2 and parent.get(cand) and ie._first_step(conn, cand, solar) == parent[cand]:
        R0, R1 = cand, parent[cand]
        break
assert R0 and R1, "no 2-hop room chain to solar in this keep"

from db import household_generator as _hg   # noqa: E402
pg = _hg.ensure_page(conn, fort, pid)
check("setup: lord's page and 2-hop chain found", bool(pg and R0 and R1 and solar))

# Pick a spare NPC for the lord's open parley in (k).
other = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
             "AND coalesce(c.is_placeholder, false) = false "
             "AND NOT 'Player' IN c.roles AND c.id <> $pg "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"pg": pg})[0][0]

# Save original lock flags on edges touching R0 and (R1, solar) so we restore cleanly.
_saved_locks = []


# A LOCK ON THE DOOR, stubbed - never written: an undirected SET on a CONNECTS_TO edge trips Kuzu's
# csr_node_group KU_UNREACHABLE (the same trap as the undirected DELETE - Kuzu law), and a lock is the
# edge's static `locked` flag that door_locks.has_lock reads. The probe's doors are added to a set the
# patched has_lock answers from; everything else asks the real one.
_probe_locks = set()
_real_has_lock = dl.has_lock
dl.has_lock = lambda conn_, a_, b_: (
    (min(a_, b_), max(a_, b_)) in _probe_locks if a_ and b_ and a_ != b_ and
    (min(a_, b_), max(a_, b_)) in _probe_locks else _real_has_lock(conn_, a_, b_))


def _set_edge_lock(a, b, flag):
    key = (min(a, b), max(a, b))
    if flag:
        _probe_locks.add(key)
    else:
        _probe_locks.discard(key)
    dl.reset_memos()


_real_relay_line = deng._relay_line
deng._relay_line = lambda conn_, rec_, kind="relay": "Someone waits at your door."

def _drive_relay_walk(rec, evs, t0):
    """Drive _step_relay + advance_movement_lanes as live play does, until the
    page's walk settles (stage leaves 'relay' or walk_failed is stamped)."""
    t = t0
    roster = [{"cid": pg, "name": "the page"}]
    deng._step_relay(conn, rec, LOC, pid, evs, t)
    for _ in range(ie.GOTO_STALL_MAX + 2):
        if rec["stage"] != "relay" or rec.get("walk_failed"):
            break
        t += 1
        ie.advance_movement_lanes(conn, fort, LOC, roster, pid, [], t)
        deng._step_relay(conn, rec, LOC, pid, evs, t)
    return t


try:
    # Ensure solar is unbarred and not private so attendant_held_out is None.
    ds.clear_into(conn, solar)
    ds.clear(conn, solar, R1)
    ie._held_poses.clear()
    ie._notes.clear()
    main.intimacy_begun_with.clear()
    deng._plays.clear()
    deng._directed.clear()

    # Lock every door out of R0 so the page's walk from R0 is refused by a LOCK.
    for adj in ss._adjacent_rooms(conn, R0):
        _set_edge_lock(R0, adj, True)
    check("setup: R0 -> R1 is refused by a LOCK for the page",
          dl.door_verdict(conn, {"id": pg}, R1, now(), locations=LOC,
                          from_room=R0)[3] == dl.LOCK)

    # --- (k) B8 (C10) parley branch: 2+ doors back waits; 1 door off delivers
    # from outside with room=None without admitting page to active_parley_members ---
    LOC[pid] = solar
    LOC[other] = solar
    LOC[pg] = R0
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, other])
    _t_k = now()
    _rec_k = {
        "id": "probe-w43-k", "page": pg, "page_name": "the page",
        "lord_room": solar, "threshold_room": R1, "fort": fort,
        "seeker": other, "seeker_name": "someone", "seeker_shown": "someone",
        "directed_queued": False, "stage": "relay", "outcome": None,
        "created_min": _t_k, "created_tick": ie._pulse_tick["n"],
    }
    deng._plays[_rec_k["id"]] = _rec_k
    _t_k_end = _drive_relay_walk(_rec_k, [], _t_k)
    deng._step_relay(conn, _rec_k, LOC, pid, [], _t_k_end + 1)
    _queued_2 = [d for d in deng._directed if d.get("play_id") == "probe-w43-k"]
    check("(k) B8: parley branch page locked 2+ doors back waits (no interject)",
          not _queued_2 and _rec_k["stage"] == "relay" and bool(_rec_k.get("walk_failed"))
          and pg not in main.active_parley_members,
          f"queued={_queued_2} stage={_rec_k['stage']} mem={main.active_parley_members}")
    deng.on_pump(conn, fort, LOC, [], pid, [], _t_k + deng.DOOR_DEADLINE_MIN + 5)
    check("(k) B8: parley branch 2+ doors back lapses after DOOR_DEADLINE_MIN",
          _rec_k["stage"] == "done" and _rec_k.get("outcome") == "lapsed",
          f"stage={_rec_k['stage']} outcome={_rec_k.get('outcome')}")

    # One door off (R1 -> solar locked): queues directed line with room=None,
    # and post_parley_interject keeps page outside active_parley_members with
    # empty roster_events and empty action.
    _set_edge_lock(R1, solar, True)
    deng._plays.clear()
    deng._directed.clear()
    ie._notes.clear()
    LOC[pid] = solar
    LOC[other] = solar
    LOC[pg] = R1
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, other])
    _rec_k1 = {
        "id": "probe-w43-k1", "page": pg, "page_name": "the page",
        "lord_room": solar, "threshold_room": R1, "fort": fort,
        "seeker": other, "seeker_name": "someone", "seeker_shown": "someone",
        "directed_queued": False, "stage": "relay", "outcome": None,
        "created_min": _t_k, "created_tick": ie._pulse_tick["n"],
    }
    _drive_relay_walk(_rec_k1, [], _t_k)
    _queued = [d for d in deng._directed if d.get("play_id") == "probe-w43-k1"]
    check("(k1) refused one-door relay queues directed line with room=None",
          bool(_queued) and _queued[0].get("room") is None and _rec_k1["stage"] == "await",
          f"queued={_queued} stage={_rec_k1['stage']}")
    _mr_k1 = conn.execute("MATCH (g:GameState) RETURN g.current_mode")
    _orig_mode_k1 = _mr_k1.get_next()[0] if _mr_k1.has_next() else "solo"
    _hist_len_k1 = len(main.session_history)
    try:
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        if not main.session_history:
            main.session_history.append(("someone", "My lord."))
        _res_k1 = main.post_parley_interject(None)
    finally:
        conn.execute("MATCH (g:GameState) SET g.current_mode = $m",
                     {"m": _orig_mode_k1 or "solo"})
        del main.session_history[_hist_len_k1:]
    check("(k1) B8: outside-door interject leaves page in R1, out of parley, no joined/action",
          (_res_k1 or {}).get("spoke") is True
          and LOC.get(pg) == R1 and pg not in main.active_parley_members
          and (_res_k1 or {}).get("roster_events") == []
          and ((_res_k1 or {}).get("turn") or {}).get("action") == "",
          f"loc={LOC.get(pg)} mem={main.active_parley_members} res={_res_k1}")
    _set_edge_lock(R1, solar, False)

    # --- (k2) solo branch: lord free in solar, page locked 2 rooms back ---
    main.active_parley_members.clear()
    deng._directed.clear()
    deng._plays.clear()
    ie._notes.clear()
    ie._live_approaches.clear()
    LOC[pid] = solar
    LOC[pg] = R0
    _t_k2 = now()
    _rec_k2 = {
        "id": "probe-w43-k2", "page": pg, "page_name": "the page",
        "lord_room": solar, "threshold_room": R1, "fort": fort,
        "seeker": other, "seeker_name": "someone", "seeker_shown": "someone",
        "directed_queued": False, "stage": "relay", "outcome": None,
        "created_min": _t_k2, "created_tick": ie._pulse_tick["n"],
    }
    deng._plays[_rec_k2["id"]] = _rec_k2
    _t_k2_end = _drive_relay_walk(_rec_k2, [], _t_k2)
    # One more _step_relay after walk_failed is set proves the solo guard waits.
    deng._step_relay(conn, _rec_k2, LOC, pid, [], _t_k2_end + 1)
    check("(k2) solo branch: page locked 2 rooms back stays out of solar and play stays relay",
          LOC.get(pg) == R0 and _rec_k2["stage"] == "relay" and bool(_rec_k2.get("walk_failed")),
          f"page={LOC.get(pg)} stage={_rec_k2['stage']} walk_failed={_rec_k2.get('walk_failed')}")
    # After DOOR_DEADLINE_MIN it lapses honestly.
    deng.on_pump(conn, fort, LOC, [], pid, [], _t_k2 + deng.DOOR_DEADLINE_MIN + 5)
    check("(k2) after DOOR_DEADLINE_MIN the waiting relay play lapses",
          _rec_k2["stage"] == "done" and _rec_k2.get("outcome") == "lapsed",
          f"stage={_rec_k2['stage']} outcome={_rec_k2.get('outcome')}")

    # CONTROL: page ONE door off (R1), door (R1, solar) locked -> _stage_arrival
    # judges the real door and turns it into seek:knocked_bar (soft knock).
    _set_edge_lock(R1, solar, True)
    deng._plays.clear()
    ie._notes.clear()
    ie._live_approaches.clear()
    LOC[pid] = solar
    LOC[pg] = R1
    _ev_ctrl = []
    _rec_ctrl = {
        "id": "probe-w43-k2-ctrl", "page": pg, "page_name": "the page",
        "lord_room": solar, "threshold_room": R1, "fort": fort,
        "seeker": other, "seeker_name": "someone", "seeker_shown": "someone",
        "directed_queued": False, "stage": "relay", "outcome": None,
        "created_min": _t_k2, "created_tick": ie._pulse_tick["n"],
    }
    _stage_res = []
    _real_stage = ie._stage_arrival

    def _spy_stage(*a, **kw):
        r = _real_stage(*a, **kw)
        _stage_res.append(r)
        return r

    ie._stage_arrival = _spy_stage
    try:
        _drive_relay_walk(_rec_ctrl, _ev_ctrl, _t_k2)
    finally:
        ie._stage_arrival = _real_stage
    check("(k2) CONTROL: page one door off reaches _stage_arrival -> seek:knocked_bar",
          _stage_res == ["seek:knocked_bar"] and LOC.get(pg) == R1
          and any("soft knock" in e.lower() for e in _ev_ctrl),
          f"res={_stage_res} page={LOC.get(pg)} ev={_ev_ctrl}")
finally:
    deng._relay_line = _real_relay_line
    dl.has_lock = _real_has_lock
    _probe_locks.clear()
    dl.reset_memos()
    main.active_parley_members.clear()
    deng._plays.clear()
    deng._directed.clear()
    ie._notes.clear()
    ie._held_poses.clear()

# =============================================================================
# W4.2 - the end of a talk releases every member's holds; an interrupted talk
# is released at once (its coupling still rolls ONCE, user U2); the hour abed
# is kept (venue_hold private, next_after t0+60); a walk keeps its hold.
# =============================================================================
import contextlib as _ctx  # noqa: E402
import datetime as _dt     # noqa: E402
import glob as _glob       # noqa: E402
import io as _io           # noqa: E402
import json as _json       # noqa: E402
import random as _random   # noqa: E402
import re as _re           # noqa: E402

import move_engine          # noqa: E402
import parley_session as ps  # noqa: E402
import parley_turn          # noqa: E402
import tick_engine          # noqa: E402
from db import dressing, handshake, lifecycle_engine  # noqa: E402
from db import npc_scene, outfit_store, pose_book, verb_law, wardrobe  # noqa: E402
from db import probe_harness as ph  # noqa: E402

ph.set_clock(conn, 11 * 60)                     # mid-morning: the rota has all awake
roster = de._load_roster(conn, fort)
fit = [m for m in roster if not m.get("is_placeholder") and m["cid"] not in (pid, pg)
       and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])]
check("W0. five household souls fit to speak", len(fit) >= 5, str(len(fit)))
# A and B are two the 11:00 castle pass would move out of ROOM - so (a)'s
# "the pass leaves them be" is the venue hold's doing, not their rota's.
_fit_ids = [m["cid"] for m in fit]
ROOM, _movers = None, []
for _cand in [r for r in rooms if r != solar][:12]:
    _locs = dict(LOC)
    for _c in _fit_ids:
        _locs[_c] = _cand
    with _ctx.redirect_stdout(_io.StringIO()):
        tick_engine._castle_pass(fort, 11, de.date_of_abs(now()).isoformat(),
                                 _locs, set(), [], _random.Random(7))
    _movers = [c for c in _fit_ids if _locs.get(c) != _cand]
    if len(_movers) >= 2:
        ROOM = _cand
        break
check("W0b. a keep room the 11:00 castle pass moves two souls out of",
      bool(ROOM), str(_movers))
_order = _movers[:2] + [c for c in _fit_ids if c not in _movers[:2]]
A, B, C, D, E = _order[:5]
NM = {m["cid"]: m["name"] for m in fit}
_yr = de.game_clock(conn)[0].year
for _c, _g in ((A, "Male"), (B, "Female"), (C, "Female"), (D, "Male"), (E, "Female")):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gender = $g, c.dob = $d",
                 {"id": _c, "g": _g, "d": _dt.date(_yr - 30, 1, 1)})

_rolls = []
_real_conceive = handshake.conceive
handshake.conceive = lambda *a, **k: (_rolls.append(k.get("factor", 1.0)), None)[1]
_real_asleep_vl = verb_law._asleep
verb_law._asleep = lambda conn_, cid_, now_: False
_real_is_asleep = ie._is_asleep
ie._is_asleep = lambda member, hour, day_key: False
_real_mem, _real_reck = main.generate_single_character_memory, main.fire_reckoning
main.generate_single_character_memory = lambda *a, **kw: None
main.fire_reckoning = lambda **kw: None


def worn_of(cid):
    rec = outfit_store.load_outfit(conn, cid) or {}
    return {s: i for s, i in (rec.get("worn") or {}).items() if i}


def strip(*cids):
    ok = True
    for c in cids:
        if not worn_of(c):
            outfit_store.ensure_dressed(conn, c)
            wardrobe.ensure(conn, c)
            if not worn_of(c):
                dressing.redress(conn, c, locations=LOC)
        dressing.undress(conn, c, locations=LOC)
        ok = ok and not worn_of(c)
    return ok


def reset_w():
    ie._held_poses.clear()
    ie._notes.clear()
    ie._pair_release_due.clear()
    npc_scene._scene = None
    npc_scene._job = None
    ps.release_background()
    main.active_parley_members.clear()
    _rolls.clear()
    for c in (A, B, C, D, E):
        pose_book.release(conn, c)


def place(room, *cids):
    for c in cids:
        move_engine._write_both(c, room)
        LOC[c] = room


def empty_room(room, but=()):
    """Nobody else stands in `room` (the dict the scene reads): move them out."""
    spare = next(r for r in rooms if r != room)
    for c in [c for c, r in LOC.items() if r == room and c not in but]:
        LOC[c] = spare


def scene(cids, room, tone="proposition", t0=None, **kw):
    t0 = now() if t0 is None else t0
    sess = ps.NpcParley(list(cids))
    sc = {"tone": tone, "a": {"cid": cids[0], "name": NM[cids[0]]},
          "b": {"cid": cids[1], "name": NM[cids[1]]},
          "joiners": [{"cid": c, "name": NM[c]} for c in cids[2:]],
          "sess": sess, "fort": fort, "room": room, "turns": {}, "max_turns": 8,
          "opened_min": t0, "last_now_min": t0, "real_lines": 0, "walks": 0,
          "consent_settled": True, "lines": [], "line_low": [], "line_stage": [],
          "line_heard": [], "line_ears": [], "key": f"{cids[0]}|{cids[1]}"}
    sc.update(kw)
    npc_scene._scene = sc
    return sc


def couple(a, b, nature="coupling"):
    ie.begin_pose(conn, "embrace", [a, b], now(), LOC)
    ie.set_pose_nature(a, nature)


def held_between(x, y):
    return (y in ((ie.pose_of(x) or {}).get("partners") or [])
            or y in ie.walking_holds_of(x) or x in ie.walking_holds_of(y))


def close_quiet(reason):
    with _ctx.redirect_stdout(_io.StringIO()) as buf:
        try:
            npc_scene.close(reason)
        except Exception as exc:
            print(f"close raised: {exc!r}")
    out = buf.getvalue()
    if "close raised" in out:
        print(out[-1500:])
    return out


try:
    ROOM = ROOM or rooms[0]
    OTHER = next(r for r in rooms if r not in (ROOM, solar))

    # ---- (a) a proposition that coupled, "said their fill": the hour abed ----
    reset_w()
    place(ROOM, A, B)
    check("Wa0. A and B are bare (setup)", strip(A, B))
    t0 = now()
    sc = scene([A, B], ROOM, "proposition", t0)
    couple(A, B)
    sc["sess"].bed_rolled_with.add(B)
    close_quiet("said their fill")
    _vh = {c: (ie._notes.get(c) or {}).get("venue_hold") for c in (A, B)}
    check("(a) both get venue_hold on the room + next_after = t0+60",
          all(_vh[c] and _vh[c].get("room") == ROOM and _vh[c].get("private")
              and int(ie._notes[c].get("next_after") or 0) >= t0 + 60 for c in (A, B)),
          f"{_vh} {[ie._notes.get(c, {}).get('next_after') for c in (A, B)]} t0={t0}")
    check("(e) NEGATIVE: 'said their fill' mid-coupling still rolls once, a finish",
          _rolls == [1.0], str(_rolls))
    _locs = dict(LOC)
    with _ctx.redirect_stdout(_io.StringIO()):
        tick_engine._castle_pass(fort, 11, de.date_of_abs(now()).isoformat(),
                                 _locs, set(), [], _random.Random(7))
    check("(a) a daytime castle pass does not move them during the hour",
          _locs.get(A) == ROOM and _locs.get(B) == ROOM, f"{_locs.get(A)} {_locs.get(B)}")
    check("(a) still bare during the hour", not worn_of(A) and not worn_of(B))
    with _ctx.redirect_stdout(_io.StringIO()):
        ie._advance_poses(conn, fort, LOC, roster, pid, [], t0 + 60)
    check("(a) at t0+60 the pulse pays the hour: released and dressed",
          not ie._pair_release_due and bool(worn_of(A)) and bool(worn_of(B)),
          f"due={ie._pair_release_due} worn={bool(worn_of(A))},{bool(worn_of(B))}")

    # ---- (b) the same for a date (G#1's skipped case) ------------------------
    reset_w()
    place(ROOM, A, B)
    strip(A, B)
    t0 = now()
    sc = scene([A, B], ROOM, "date", t0, date={"arc_id": "probe-w42-none"})
    couple(A, B)
    sc["sess"].bed_rolled_with.add(B)
    close_quiet("said their fill")
    check("(b) a DATE abed keeps its hour too: venue_hold + next_after t0+60",
          all(((ie._notes.get(c) or {}).get("venue_hold") or {}).get("room") == ROOM
              and int(ie._notes[c].get("next_after") or 0) >= t0 + 60 for c in (A, B))
          and bool(ie._pair_release_due), str({c: ie._notes.get(c) for c in (A, B)}))
    with _ctx.redirect_stdout(_io.StringIO()):
        ie._advance_poses(conn, fort, LOC, roster, pid, [], t0 + 60)
    check("(b) ...and they are dressed when it is up", bool(worn_of(A)) and bool(worn_of(B)))

    # ---- (c) the lord steps in / joins mid-coupling ---------------------------
    for _why in ("the lord stepped into their talk", "the lord joined them"):
        reset_w()
        place(ROOM, A, B, C)
        strip(A, B)
        sc = scene([A, B, C], ROOM, "proposition")
        couple(A, B)
        ie._note(C)["follow"] = {"abreast": True, "t_cid": A}   # C on A's arm
        close_quiet(_why)
        check(f"(c) {_why!r}: exactly ONE conception roll (U2)", len(_rolls) == 1, str(_rolls))
        check(f"(c) {_why!r}: no hour abed is set, no hold left between the coupled pair",
              not ie._pair_release_due and not held_between(A, B)
              and not (ie._notes.get(A) or {}).get("venue_hold"),
              f"due={ie._pair_release_due} pose={ie.pose_of(A)}")
        check(f"(c) {_why!r}: a third member's tender hold with one of them stands for his parley",
              ie.walking_holds_of(C).get(A) == "arm", str(ie.walking_holds_of(C)))

    # ---- (c2) the hour abed is marked private, coupled or same-sex -----------
    reset_w()
    place(ROOM, A, B)
    sc = scene([A, B], ROOM, "proposition")
    couple(A, B)
    sc["sess"].bed_rolled_with.add(B)
    close_quiet("said their fill")
    check("(c2) opposite-sex coupled pair: no _held_poses entry, venue_hold private on both",
          A not in ie._held_poses and B not in ie._held_poses
          and all(((ie._notes.get(c) or {}).get("venue_hold") or {}).get("private")
                  for c in (A, B)))
    reset_w()
    place(ROOM, B, C)
    sc = scene([B, C], ROOM, "proposition")
    couple(B, C, nature="intimate")
    sc["sess"].bed_rolled_with.add(C)
    close_quiet("said their fill")
    check("(c2) same-sex pair: the intimate hold stands for the hour, venue_hold private on both",
          (ie.pose_of(B) or {}).get("nature") == "intimate"
          and all(((ie._notes.get(c) or {}).get("venue_hold") or {}).get("private")
                  for c in (B, C)) and not _rolls, f"{ie.pose_of(B)} rolls={_rolls}")

    # ---- (d) "they parted" mid-coupling: one roll, released and dressed at once ----
    reset_w()
    place(ROOM, A, B)
    strip(A, B)
    sc = scene([A, B], ROOM, "proposition")
    couple(A, B)
    sc["sess"].bed_rolled_with.add(B)
    close_quiet("they parted")
    check("(d) 'they parted' mid-coupling: ONE roll (U2)", len(_rolls) == 1, str(_rolls))
    check("(d) ...no hour abed, no hold, and both dressed at once",
          not ie._pair_release_due and not held_between(A, B)
          and not (ie._notes.get(A) or {}).get("venue_hold")
          and bool(worn_of(A)) and bool(worn_of(B)))

    # ---- (f)/(g) a background leave_room out of a hold -----------------------
    _p, _npcs = main.fetch_characters(conn, scene_ids={A, B, C})
    NPC = {n["id"]: n for n in _npcs}

    class _Msg:
        def __init__(self, c):
            self.content = c
            self.reasoning_content = ""

    class _Resp:
        def __init__(self, c):
            self.choices = [type("Ch", (), {"message": _Msg(c)})()]

    class _Fake:
        def __init__(self):
            body = {"thought": "t", "acts": [], "speech": "I must go.", "beat": "",
                    "feelings": [], "mood": None, "voice": "normal", "leave_room": True,
                    "order": None, "resolve": None, "order_response": None,
                    "note_to_self": None, "stated_facts": {}, "change_clothing": None}
            self.chat = type("C", (), {})()
            self.chat.completions = type("X", (), {
                "create": lambda _s, **kw: _Resp(_json.dumps(body))})()

    def leave_turn(speaker, other):
        cast = [NPC[speaker], NPC[other]]
        with _ctx.redirect_stdout(_io.StringIO()) as buf:
            t = parley_turn.resolve_turn(
                main, conn, _Fake(), None, cast, {c["id"]: c for c in cast}, cast,
                NPC[speaker], {"bid": 10, "interrupt": False, "motive": "x"},
                actor=None, source_text=None, trade_side_effects=False,
                full_brackets=False, sess=ps.NpcParley([speaker, other]),
                tag="probe", scene_acts=True)
        return t, buf.getvalue()

    if A in NPC and B in NPC:
        reset_w()
        place(ROOM, A, B)
        ie._note(B)["follow"] = {"abreast": True, "t_cid": A}   # B on A's arm
        t_f, log_f = leave_turn(A, B)
        with _ctx.redirect_stdout(_io.StringIO()):
            ie._advance_gotos(conn, fort, LOC, roster, pid, [], now() + 1)
        check("(f) a background leave_room out of an arm: the leave was read",
              bool(t_f.get("leave_room")), str({k: t_f.get(k) for k in ("leave_room",)}))
        check("(f) ...no hold names the leaver, and her partner is still in the old room",
              not held_between(A, B) and LOC.get(B) == ROOM,
              f"holds={ie.walking_holds_of(B)} B at {LOC.get(B)}")
        check("(f) ...the let-go is out loud (a 'lets go of' line)",
              "lets go of" in log_f, log_f[-600:])

        reset_w()
        place(ROOM, A, B)
        couple(A, B)
        t_g, log_g = leave_turn(B, A)            # the WOMAN walks out of the coupling
        check("(g) leave_room mid-coupling goes through release_pair: ONE withdraw roll",
              _rolls == [lifecycle_engine.WITHDRAW_CONCEPTION_FACTOR]
              and not held_between(A, B), f"rolls={_rolls} pose={ie.pose_of(A)} "
              + " | ".join(l for l in log_g.splitlines()
                           if any(k in l for k in ("pose", "let", "coupl", "bind", "hold"))))
        check("(g) NEGATIVE: never a full finish", 1.0 not in _rolls, str(_rolls))
    else:
        check("(f)/(g) the pair has sheets for a turn", False, str(list(NPC)))

    # ---- (h) three members: close() releases every member; _depart releases hers ----
    reset_w()
    place(ROOM, A, B, C)
    sc = scene([A, B, C], ROOM, "chat")
    ie.begin_pose(conn, "hold_hands", [A, C], now(), LOC)
    close_quiet("said their fill")
    check("(h) close() of a three-soul talk leaves no hold naming any member",
          not any(ie.pose_of(c) or ie.walking_holds_of(c) for c in (A, B, C)),
          str({c: ie.pose_of(c) for c in (A, B, C)}))
    reset_w()
    place(ROOM, A, B, C)
    sc = scene([A, B, C], ROOM, "chat")
    ie.begin_pose(conn, "hold_hands", [A, C], now(), LOC)
    with _ctx.redirect_stdout(_io.StringIO()):
        _left = npc_scene._depart(conn, sc, C, "taken away to the cells")
    check("(h) _depart(joiner) releases her hold, the talk goes on",
          _left and ie.pose_of(C) is None and ie.pose_of(A) is None,
          f"left={_left} {ie.pose_of(C)}")

    # ---- (i) close_for_exit pays the hour abed though the scene already closed ----
    reset_w()
    place(ROOM, A, B)
    place(OTHER, C, D)
    strip(A, B, C, D)
    couple(A, B, nature="intimate")
    _snap = ie.snapshot_holds(conn, now())
    ie.release_pair_holds_at([A, B], now() + 60)
    ie.release_pair_holds_at([C, D], now() + 60)
    main.active_parley_members.update([C, D])
    with _ctx.redirect_stdout(_io.StringIO()):
        r_i = npc_scene.close_for_exit()
    check("(i) close_for_exit with no live scene still returns 'no scene'",
          r_i == "no scene", str(r_i))
    check("(i) ...the background pair's hour is paid (released, dressed) - NEGATIVE: "
          "though snapshot_holds listed its hold",
          any(set(h.get("partners") or ()) == {A, B} for h in _snap)
          and frozenset((A, B)) not in ie._pair_release_due
          and not held_between(A, B) and bool(worn_of(A)) and bool(worn_of(B)),
          f"snap={len(_snap)} due={list(ie._pair_release_due)}")
    check("(i) ...a pair both in the lord's parley is not paid",
          frozenset((C, D)) in ie._pair_release_due and not worn_of(C))
    with _ctx.redirect_stdout(_io.StringIO()):
        r_i2 = npc_scene.close_for_exit()
    check("(i) quitting twice pays nothing twice", r_i2 == "no scene"
          and frozenset((C, D)) in ie._pair_release_due)

    # ---- (i2) a named save mid-hour, then loaded ------------------------------
    reset_w()
    place(ROOM, A, B)
    place(OTHER, C, D, E)
    strip(A, B, C, E, pid)
    sc = scene([A, B], ROOM, "proposition")
    couple(A, B)
    sc["sess"].bed_rolled_with.add(B)
    close_quiet("said their fill")
    ie._pair_release_due.clear()                 # what a load loses
    ie._notes.clear()
    ie._held_poses.clear()
    ie.begin_pose(conn, "embrace", [C, D], now(), LOC)   # a restored hold
    verb_law._asleep = lambda conn_, cid_, now_: cid_ == E
    try:
        with _ctx.redirect_stdout(_io.StringIO()):
            n_i2 = dressing.settle_bare_on_load(conn, skip=set(), locations=LOC)
    finally:
        verb_law._asleep = lambda conn_, cid_, now_: False
    check("(i2) a named-save load dresses the stranded pair",
          bool(worn_of(A)) and bool(worn_of(B)) and n_i2 >= 2, f"n={n_i2}")
    check("(i2) NEGATIVES: the player, a soul in a restored hold, a sleeper stay bare",
          not worn_of(pid) and not worn_of(C) and not worn_of(E),
          f"pid={bool(worn_of(pid))} C={bool(worn_of(C))} E={bool(worn_of(E))}")
    dressing.redress(conn, pid, locations=LOC)

    # ---- (j)/(k) the walk keeps its hold -------------------------------------
    def walk_sc(to, variant=None, at=ROOM):
        reset_w()
        place(at, A, B)
        sc = scene([A, B], at, "proposition")
        sc["walk"] = {"leader": A, "follower": B, "to": to, "name": "Elsewhere",
                      "from": ROOM, "ticks": 0, "held": False, "started_min": now()}
        sc["walk_hold"] = {"verb": "embrace", "nature": "intimate", "variant": variant,
                           "variant_by": B, "moved_by": A, "by": A}
        sc["turns"] = {A: 0, B: 0}
        return sc

    empty_room(ROOM, but=(A, B))
    sc = walk_sc(OTHER)
    with _ctx.redirect_stdout(_io.StringIO()):
        npc_scene._walk_barred(conn, sc, LOC, pid, now())
    _pj = ie.pose_of(A) or {}
    check("(j) a walk barred at the first door: the intimate hold is back on the pair",
          _pj.get("verb") == "embrace" and _pj.get("nature") == "intimate"
          and B in (_pj.get("partners") or []) and sc.get("walk_hold") is None, str(_pj))

    def arrive(variant=None, servant=False):
        empty_room(OTHER, but=(A, B))
        sc = walk_sc(OTHER, variant, at=OTHER)
        if servant:
            place(OTHER, D)
        with _ctx.redirect_stdout(_io.StringIO()):
            try:
                npc_scene._arrive(conn, sc, LOC, pid, now())
            except Exception as exc:
                print(f"(arrive raised after the restore: {exc!r})")
        return sc, ie.pose_of(A) or {}

    sc_k, p_k = arrive(servant=True)
    check("(k) arrival with an awake servant in the room: no hold restored, walk_hold None",
          not p_k and sc_k.get("walk_hold") is None, str(p_k))
    for _v in ("from_behind", "side"):
        sc_k, p_k = arrive(_v)
        check(f"(k) arrival in an empty room: restored, the {_v} variant kept",
              p_k.get("nature") == "intimate" and p_k.get("variant") == _v
              and sc_k.get("walk_hold") is None, str(p_k))
    sc_k, p_k = arrive("lying")
    check("(k) NEGATIVE: a lying variant arrives as a plain embrace",
          p_k.get("verb") == "embrace" and p_k.get("variant") is None, str(p_k))
finally:
    handshake.conceive = _real_conceive
    verb_law._asleep = _real_asleep_vl
    ie._is_asleep = _real_is_asleep
    main.generate_single_character_memory, main.fire_reckoning = _real_mem, _real_reck
    ie._held_poses.clear()
    ie._notes.clear()
    ie._pair_release_due.clear()
    npc_scene._scene = None
    main.active_parley_members.clear()

# ---- (l) every close reason is classified ------------------------------------
_bk = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_alias = r"(?:npc_scene|ns|nsc|_ns\w*)\."
_found, _bad = [], []
for _f in sorted(_glob.glob(os.path.join(_bk, "*.py"))
                 + _glob.glob(os.path.join(_bk, "db", "*.py"))):
    if _f.endswith("_probe.py"):
        continue
    with open(_f, encoding="utf-8", errors="replace") as _fh:
        _src = _fh.read()
    _pat = (r"(?<![\w.])close\(\s*(f?)\"([^\"]*)\"" if _f.endswith("npc_scene.py")
            else _alias + r"close\(\s*(f?)\"([^\"]*)\"")
    for _m in _re.finditer(_pat, _src):
        _lit = _m.group(2).split("{")[0] if _m.group(1) else _m.group(2)
        _found.append((os.path.basename(_f), _lit))
        if not (_lit in npc_scene.INTERRUPTED_CLOSES or _lit in npc_scene.OWN_END_CLOSES
                or (_m.group(1) and _lit.startswith(npc_scene.OWN_END_PREFIXES))):
            _bad.append((os.path.basename(_f), _lit))
check("(l) the scan finds at least the 30 close() call sites", len(_found) >= 30,
      str(len(_found)))
check("(l) every close reason is in INTERRUPTED_CLOSES, OWN_END_CLOSES or a prefix",
      not _bad, str(_bad))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("FAILED:", f)
sys.exit(1 if FAILED else 0)
