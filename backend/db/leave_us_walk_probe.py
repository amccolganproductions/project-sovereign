"""Leave-us walk probe - does a soul the lord sends away MID-PARLEY actually walk out?

Player report 2026-11-07 23:28: the lord told his page Bjorn Fletcher to leave;
the client printed "Bjorn withdraws." but Bjorn stayed in the solar and stayed
"within earshot". This probe drives the real chat door with a `leave` command
chip at a non-member (a servant, then the lord's own page, then the
@outsiders sentinel) while the parley is open, records what idle_engine.send_to
returned, then drives several idle pulses with the parley still open and reads
where the soul stands and who /api/room lists.

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe leave_us_walk_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn as pt   # noqa: E402
from db import idle_engine as ie   # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import noble_travel        # noqa: E402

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


conn = main.conn
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]
named = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 12")
(A, A_NAME), (B, B_NAME), (C, C_NAME) = named[0], named[1], named[2]

from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
check("0a the player stands in a room of the keep", bool(room))

from db.household_generator import page_of  # noqa: E402
PAGE = page_of(conn, pid)
print("page:", PAGE, "| A", A, "B", B, "C", C)


def reset(*souls):
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid}
    main.turns_since_last_speech = {}
    main.pending_join_requests = set()
    main.session_history = []
    main.parley_deferred_walks = {}
    main.parley_door_lingerers = set()
    main.parley_lull_streak = 0
    main.door_parley.clear()
    for c in souls:
        move_engine._write_both(c, room)
        ie._notes.pop(c, None)
        try:
            oe.clear_self(conn, c)
        except Exception:
            pass
        try:
            oe.clear(conn, c)
        except Exception:
            pass


def lull(*a, **kw):
    return {"winning_id": None, "highest_bid": -1, "bids": {},
            "bidding_prompt": "", "settled": True}


_send_log = []
_orig_send = ie.send_to


def _spy_send(*a, **kw):
    r = _orig_send(*a, **kw)
    _send_log.append((a[2], kw.get("why"), r))
    return r


ie.send_to = _spy_send


def dismiss(target, pulses=8):
    _send_log.clear()
    orig = pt.select_speaker
    pt.select_speaker = lull
    try:
        out = main.post_chat_turn(main.ChatRequest(
            message="Leave us.",
            tokens=[{"verb": "command", "do": "leave", "target_cid": target}]))
    finally:
        pt.select_speaker = orig
    seq = [main.character_locations.get(target)]
    for _ in range(pulses):
        main._last_pulse["t"] = 0.0
        try:
            main.idle_pulse(main.IdlePulseRequest())
        except Exception as e:
            print("pulse error", e)
        seq.append(main.character_locations.get(target))
    return out, list(_send_log), seq


def room_lists(cid):
    try:
        d = main.get_room_details()
    except Exception as e:
        print("room err", e)
        return None
    # `adjacent_presence` names souls in the NEXT room (she legitimately stands
    # one room off after the walk's first step); the check is the room itself.
    if isinstance(d, dict):
        d = {k: v for k, v in d.items() if k != "adjacent_presence"}
    return cid in repr(d)


def case(label, target):
    reset(target)
    out, sends, seq = dismiss(target)
    mine = [s for s in sends if s[0] == target]
    print(f"[{label}] send_to -> {mine}; locations over pulses {seq}")
    check(f"{label}: parley still open", pid in main.active_parley_members)
    check(f"{label}: send_to was called", bool(mine))
    check(f"{label}: soul left the room within 8 pulses", seq[-1] != room)
    check(f"{label}: not listed by /api/room", room_lists(target) is False)


case("a servant", A)
if PAGE:
    case("b page", PAGE)
else:
    print("no page in this world - case b skipped")

reset(B, C)
out, sends, seq = dismiss("@outsiders")
print("[sentinel] sends", sends, "B/C now", main.character_locations.get(B),
      main.character_locations.get(C))
check("c @outsiders: both walk out within 8 pulses",
      all(main.character_locations.get(x) != room for x in (B, C)))

# The report's actual cause: the developer's Idle Engine window was on PAUSE
# ("PAUSED - the household is held"), and _pump returns before every lane while
# idle_engine._paused is on, so the walk is begun but never stepped. That is the
# pause's documented job (nothing moves while held); it is not a game bug.
reset(A)
ie.set_paused(True)
try:
    out, sends, seq = dismiss(A)
    still_here = main.character_locations.get(A) == room
    print("[paused] send_to", sends, "locations", seq)
finally:
    ie.set_paused(False)
# 11-24: a dismissal now takes its first step AT ONCE (depart_after_parley), so
# even under the pause she is out of the doorway; the walk is still begun.
check("d debug pause: the walk is begun (send_to 'walk')",
      any(s[2] in ("walk", "placed") for s in sends))
for _ in range(8):
    main._last_pulse["t"] = 0.0
    main.idle_pulse(main.IdlePulseRequest())
check("e resumed: the same walk then carries her out",
      main.character_locations.get(A) != room)

# 11-24 (third report, the Duchess's handmaid): /api/parley/warm holds the soul in
# idle_engine._hailed for 240 s, which counts her a parley member and PAUSES her goto;
# a dismissal then left her standing. Warm first, then dismiss - twice.
reset(A)
ie.hold_hailed(A)
out, sends, seq = dismiss(A)
print("[warm then dismiss] sends", sends, "locations", seq)
check("f warm then dismiss: she walks out within 8 pulses", seq[-1] != room)
check("f warm then dismiss: the hail is released", A not in ie._hailed)
reset(A)
ie.hold_hailed(A)
out1, sends1, seq1 = dismiss(A, pulses=0)
out2, sends2, seq2 = dismiss(A)
print("[dismiss twice] first", sends1, "second", sends2, "locations", seq2)
check("g dismiss twice: she is out of the room", seq2[-1] != room)
ie.hold_hailed(B)
ie.release_hailed(None)
check("h release_hailed(None) clears every hail", not ie._hailed)

# 11-24 round 2 (R-P3). (1) GRAVE: dismissing a soul who holds the LORD's hand
# must not drag the lord's own location entry along (depart_after_parley's
# _advance_gotos once ran with player_id None, so the carry guard never matched),
# and the hold ends with the soul's going. (2) a leave_us supersedes ANY goto
# already running to that place, not only a paused one.
from db import drama_engine as _de_r2  # noqa: E402
reset(A)
_now_r2 = _de_r2.now_abs(conn)
ie._held_poses.clear()
ie.begin_pose(conn, "hold_hands", [pid, A], _now_r2, main.character_locations)
check("i0 setup: the lord and A are hand in hand",
      ie.walking_hold_verb(A) == "hold_hands")
out, sends, seq = dismiss(A, pulses=0)
print("[hand in hand dismissed] sends", sends, "A", main.character_locations.get(A),
      "lord", main.character_locations.get(pid))
check("i1 dismissing a hand-holding partner leaves the LORD where he stands",
      main.character_locations.get(pid) == room)
check("i2 ...she goes out", main.character_locations.get(A) != room)
check("i3 ...and the hold with the lord ends", ie.walking_hold_verb(A) is None
      and A not in ie._held_poses and pid not in ie._held_poses)
check("i4 ...the lord's walk with her is gone", not ie.player_walk())

reset(A)
from parley_turn import _exit_destination as _exit_r2  # noqa: E402
_dest_r2, _dn_r2 = _exit_r2(main, conn, A)
if _dest_r2:
    ie.send_to(conn, fort_id, A, "A", _dest_r2, _dn_r2 or "",
               main.character_locations, _now_r2 - 6, why="rota")
    _g0 = (ie._notes.get(A) or {}).get("goto") or {}
    _had = bool(_g0) and _g0.get("paused_min") is None
    _r = ie.send_to(conn, fort_id, A, "A", _dest_r2, _dn_r2 or "",
                    main.character_locations, _now_r2, why="leave_us")
    _g1 = (ie._notes.get(A) or {}).get("goto") or {}
    check("j1 leave_us supersedes an UNPAUSED goto to the same place",
          _had and _r == "walk" and _g1.get("started_min") == _now_r2
          and _g1.get("why") == "leave_us")
else:
    print("no exit destination in this world - case j skipped")

# 11-24 round 3 (R3-P3). (k) a STATIONARY hold with the lord (an embrace) ends
# out loud when she is sent away, too - not only a walking hold.
reset(A)
ie._held_poses.clear()
ie.begin_pose(conn, "embrace", [pid, A], _now_r2, main.character_locations)
check("k0 setup: the lord and A hold a stationary pose",
      ie.pose_of(A) is not None and ie.walking_hold_verb(A) is None)
# parley_turn's own departure gate (an accepted leave/go, errand_exit, go_home)
# reads this: a stationary pose with the lord counts, a stranger's does not.
check("k0b parley_turn._hold_with_lord sees a stationary pose with the lord",
      pt._hold_with_lord(A, pid) and not pt._walking_hold_with_lord(A, pid)
      and not pt._hold_with_lord(A, "nobody"))
out, sends, seq = dismiss(A, pulses=0)
check("k1 sent away from an embrace: she goes out", main.character_locations.get(A) != room)
check("k2 ...and the stationary pose with the lord ends",
      A not in ie._held_poses and pid not in ie._held_poses)
check("k3 ...out loud (the wire says the pose broke)",
      bool((out or {}).get("pose_broken")))

# (l) '@servants' dismissing the ONLY other member of a one-to-one closes the
# talk - no empty-roster parley left open.
from db import lamplighter as _lamp_r3  # noqa: E402
from db.household_generator import role_key_of as _rko_r3  # noqa: E402
_a_roles = rows("MATCH (c:Character {id: $i}) RETURN c.roles", {"i": A})[0][0]
_orig_srv = _lamp_r3.SERVANT_ROLES
_lamp_r3.SERVANT_ROLES = set(_orig_srv) | {_rko_r3(list(_a_roles or []))}
try:
    reset(A)
    main.active_parley_members = {pid, A}
    ie._held_poses.clear()
    out, sends, seq = dismiss("@servants", pulses=0)
finally:
    _lamp_r3.SERVANT_ROLES = _orig_srv
_mode = rows("MATCH (g:GameState) RETURN g.current_mode")[0][0]
check("l1 @servants emptied a one-to-one: the talk is closed", _mode != "parley")
check("l2 ...she is out of the room and the roster is empty",
      main.character_locations.get(A) != room and A not in main.active_parley_members)
check("l3 ...the turn reports the talk ended", bool((out or {}).get("ended")))

# (m) A BARRED WAY OUT: no hold broken, no 'withdraws' (a bystander sent away); a narration line says she finds no way out.
reset(A)
main.active_parley_members = {pid}
ie._held_poses.clear()
ie.begin_pose(conn, "hold_hands", [pid, A], _now_r2, main.character_locations)
_dest_m, _ = _exit_r2(main, conn, A)
if _dest_m:
    ie._barred_cd[A] = (_dest_m, _de_r2.now_abs(conn) + 240)
    out, sends, seq = dismiss(A, pulses=0)
    ie._barred_cd.pop(A, None)
    print("[barred] sends", sends, "A", main.character_locations.get(A),)
    check("m1 barred: she stays in the room", main.character_locations.get(A) == room)
    check("m2 ...her hold with the lord stands", ie.walking_hold_verb(A) == "hold_hands")
    check("m3 ...no withdrawal is claimed",
          A not in ((out or {}).get("dismissed") or [])
          and not any((e or {}).get("cid") == A and (e or {}).get("kind") == "left"
                      for e in ((out or {}).get("roster_events") or [])))
    check("m4 ...and a narration line says she finds no way out",
          "finds no way out" in repr((out or {}).get("deeds")))
else:
    print("no exit destination in this world - case m skipped")

# 11-24 round 4 (R4-P3). (n) An ARM-in-arm partner dismissed: the arm note lives in
# `follow` (abreast, never in _held_poses) and depart_after_parley's _begin_goto
# pops it, so the release must come BEFORE the walk: a release deed, pose_broken,
# the lord's walk cleared, and she walks. (o) A way barred at the first step's
# door: no avoid order, no hold broken, no respite.
from db import handshake as _hs_r4  # noqa: E402
from db import door_locks as _dl_r4  # noqa: E402
_LORD_r4 = {"id": pid, "name": pname or "The Lord", "roles": ["Player"]}


def _arm_with_lord(cid, cname):
    ie._held_poses.clear()
    _hs_r4.settle(conn, "arm", _LORD_r4, {"id": cid, "name": cname, "roles": []},
                  True, _now_r2, locations=main.character_locations,
                  player_id=pid)


reset(A)
main.active_parley_members = {pid}
_arm_with_lord(A, A_NAME)
_dest_n, _ = _exit_r2(main, conn, A)
if _dest_n:
    ie.set_player_walk(pid, _dest_n, A)
    check("n0 setup: A is on the lord's arm (a follow note, no pose) and he walks with her",
          ie.walking_hold_verb(A) == "arm" and A not in ie._held_poses
          and bool(ie.player_walk()))
    out, sends, seq = dismiss(A, pulses=0)
    print("[arm dismissed] sends", sends, "A", main.character_locations.get(A),
          "deeds", (out or {}).get("deeds"))
    check("n1 dismissed from his arm: she goes out", main.character_locations.get(A) != room)
    check("n2 ...the lord stays where he stands", main.character_locations.get(pid) == room)
    check("n3 ...the arm is gone", ie.walking_hold_verb(A) is None)
    check("n4 ...out loud: a release line is in the turn's deeds",
          any((d or {}).get("who") == A for d in ((out or {}).get("deeds") or [])))
    check("n5 ...the wire says the pose broke", bool((out or {}).get("pose_broken")))
    check("n6 ...the lord's walk with her is cleared", not ie.player_walk())
    check("n7 ...and the avoid order stands (she went)",
          bool(oe.active_order(conn, A, _de_r2.now_abs(conn))))

    # (o) the first step's door is barred against her
    reset(A)
    main.active_parley_members = {pid}
    _arm_with_lord(A, A_NAME)
    ie.set_player_walk(pid, _dest_n, A)
    _orig_allows = ie._door_allows
    ie._door_allows = lambda c_, cid, rm, n, loc, **kw: cid != A
    try:
        out, sends, seq = dismiss(A, pulses=0)
    finally:
        ie._door_allows = _orig_allows
    print("[arm, door barred] sends", sends, "A", main.character_locations.get(A))
    check("o1 barred at the first door: she stays", main.character_locations.get(A) == room)
    check("o2 ...her arm with the lord stands and his walk with her",
          ie.walking_hold_verb(A) == "arm" and bool(ie.player_walk()))
    check("o3 ...no avoid order was written for the room she is stuck in",
          not oe.active_order(conn, A, _de_r2.now_abs(conn)))
    check("o4 ...nothing was released and no walk was armed",
          not (out or {}).get("pose_broken")
          and not (ie._notes.get(A) or {}).get("goto"))
    check("o5 ...a narration line says she finds no way out",
          "finds no way out" in repr((out or {}).get("deeds")))
    ie._notes.pop(A, None)
    ie.clear_player_walk()
else:
    print("no exit destination in this world - cases n/o skipped")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
