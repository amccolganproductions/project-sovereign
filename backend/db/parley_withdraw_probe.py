"""
Parley withdraw probe — one door OUT of the talk (bugsquash 2026-10-04).

THE BUG (playtest 2026-10-03): "I tried to talk to someone in the room, but
the parley said they weren't there." The lord sent Eadric Green out with a
leave-us chip; he was walked to the Great Hall, but the turn's cast had been
read BEFORE the dismissal, so he bid in the same turn's round, won, and was
made a member again while the server had him two rooms away. Every later line
read `[chat-door] ... target=absent`.

Pins:
  1. `_withdraw_from_parley` removes ONE soul and every piece of per-member
     parley state; idle_engine.on_parley_exit runs only for a real member.
  2. A soul dismissed this turn is struck from the turn's cast — the bid round
     never sees him and he is not made a member again.
  3. The chat door's backstop: a member standing in another room is withdrawn
     and reported as a `left` roster event (and in `dismissed`), while a tail
     of the lord and the soul behind a door are exempt.
  4. /api/lead/decline (an un-armed offer with a deferred walk) withdraws her
     through the one door.
  5. /api/lead/stay cancels everything that would walk her out — the deferred
     walk, the door-lingerer departure, the lord's standing room request, a
     goto begun, and her own resolve naming another room — and writes the
     narrator line with the lord's name into the transcript.

Offline, deterministic: the bid round is a spy that stops or answers a lull.
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe parley_withdraw_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402  — boots the world copy as uvicorn would
import move_engine     # noqa: E402
import parley_turn as pt   # noqa: E402
from db import idle_engine as ie   # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import drama_engine as de  # noqa: E402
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


class _StopTurn(Exception):
    pass


# --- the cast ---------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]
named = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 12")]
(A, A_NAME), (B, _B_NAME), (C, _C_NAME) = named[0], named[1], named[2]

from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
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
_other = rows(
    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}), "
    "(s)-[:CONTAINS]->(o:LocationNode) "
    "WHERE o.type = 'Room' AND o.id <> $rid "
    "RETURN o.id, o.name ORDER BY o.id", {"rid": room})
OTHER, OTHER_NAME = _other[0] if _other else (None, None)
check("0b there is another room in the keep", bool(OTHER))


def pin_cast():
    for _c in (A, B, C):
        move_engine._write_both(_c, room)


def reset(members=()):
    pin_cast()
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = []
    main.parley_deferred_walks = {}
    main.parley_door_lingerers = set()
    main.parley_lull_streak = 0
    main.door_parley.clear()
    for _c in (A, B, C):
        ie._notes.pop(_c, None)
        try:
            oe.clear_self(conn, _c)
        except Exception:
            pass


# ===========================================================================
# 1. The one door out
# ===========================================================================
print("\n--- 1. _withdraw_from_parley ---")
reset(members=(A, B))
main.parley_entry_reason[A] = "the lord spoke to you"
main.parley_bystander_note[A] = "watching"
main.parley_named.add(A)
main.turns_since_last_speech[A] = 3
main.parley_stances[A] = "seat"
main.parley_poses[A] = {"verb": "sit"}
main.parley_pending_offers[A] = {"verb": "embrace"}
main.parley_carried_orders[A] = [{"do": "go"}]
main.parley_carried_challenges[A] = [{"ctype": "persuade"}]
main.parley_owed_addressee = {"cid": A, "label": A_NAME}
main.pending_join_requests.add(A)
main.parley_door_lingerers.add(A)
main.parley_deferred_walks = {A: {"id": "nowhere", "name": "nowhere"}}
ie._held_poses[A] = {"verb": "embrace", "nature": "tender", "partners": [A, pid]}
ie._held_poses[pid] = {"verb": "embrace", "nature": "tender", "partners": [pid, A]}
player = {"id": pid, "name": pname}
r1 = main._withdraw_from_parley(A, "probe: sent off", player=player)
check("1c2 her deferred walk and her embrace with the lord end with her (L4165/L4162)",
      A not in main.parley_deferred_walks
      and A not in ie._held_poses and pid not in ie._held_poses)
check("1a a member withdraws (returns True)", r1 is True)
check("1b she is out of the member set; the other member stays",
      A not in main.active_parley_members and B in main.active_parley_members)
check("1c every per-member container lost her",
      A not in main.parley_entry_reason
      and A not in main.parley_bystander_note
      and A not in main.parley_named
      and A not in main.turns_since_last_speech
      and A not in main.parley_stances
      and A not in main.parley_poses
      and A not in main.parley_pending_offers
      and A not in main.parley_carried_orders
      and A not in main.parley_carried_challenges
      and A not in main.pending_join_requests
      and A not in main.parley_door_lingerers)
check("1d her claim on the floor is dropped", main.parley_owed_addressee is None)
_lp = (ie._note(A).get("last_parley") or {})
check("1e on_parley_exit ran for a member (how recorded, no-boomerang set)",
      _lp.get("how") == "probe: sent off"
      and ie._note(A).get("no_seek_lord_until") is not None)
check("1f the talk is NOT closed by one leaving",
      B in main.active_parley_members
      and rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "parley")
ie._notes.pop(C, None)
r1g = main._withdraw_from_parley(C, "probe: bystander", player=player)
check("1g a bystander is no member: False, and no last_parley written",
      r1g is False and not ie._note(C).get("last_parley"))

# ===========================================================================
# 2. The dismissed are gone for this turn too
# ===========================================================================
print("\n--- 2. a dismissed bystander cannot bid in the same turn ---")
_snap = {}
_orig_select = pt.select_speaker


def _stop_at_select(*a, **kw):
    _npcs = a[4] if len(a) > 4 else kw.get("npcs")
    _snap["npc_ids"] = [n["id"] for n in (_npcs or [])]
    _snap["npc_dict"] = set((a[5] if len(a) > 5 else kw.get("npc_dict")) or {})
    _snap["members"] = set(main.active_parley_members)
    _snap["direct"] = kw.get("direct_engage_id")
    raise _StopTurn()


reset(members=(A,))
pt.select_speaker = _stop_at_select
try:
    try:
        main.post_chat_turn(main.ChatRequest(
            message="Leave us.",
            tokens=[{"verb": "command", "do": "leave", "target_cid": C}]))
    except Exception:
        pass   # the spy's stop arrives wrapped as the handler's 500
finally:
    pt.select_speaker = _orig_select
check("2a the turn reached the bid round", "npc_ids" in _snap)
check("2b the dismissed soul is not in the bid round's cast",
      C not in _snap.get("npc_ids", [C]) and C not in _snap.get("npc_dict", {C}))
check("2c ...nor a member, nor the engaged soul",
      C not in _snap.get("members", {C}) and _snap.get("direct") != C)
check("2d the member stays in the cast", A in _snap.get("npc_ids", []))
check("2e the dismissal was enacted (avoid order on the room)",
      (oe.active_order(conn, C, de.now_abs(conn)) or {}).get("kind") == "avoid")
try:
    oe.clear(conn, C)
except Exception:
    pass


# ===========================================================================
# 3. The chat door's backstop
# ===========================================================================
print("\n--- 3. a member in another room is pruned at the chat door ---")
_lull_snap = {}


def _lull_select(*a, **kw):
    _lull_snap["members"] = set(main.active_parley_members)
    return {"winning_id": None, "highest_bid": -1, "bids": {},
            "bidding_prompt": "", "settled": True}


reset(members=(A, B))
main.character_locations[B] = OTHER    # moved by some lane while a member
pt.select_speaker = _lull_select
try:
    p3 = main.post_chat_turn(main.ChatRequest(message="Well?", to_npc=A))
finally:
    pt.select_speaker = _orig_select
check("3a the stale member is withdrawn before the bid round",
      B not in _lull_snap.get("members", {B}) and B not in main.active_parley_members)
check("3b the member who is here stays", A in main.active_parley_members)
_ev3 = [e for e in (p3 or {}).get("roster_events") or []
        if e.get("cid") == B]
check("3c the box is told she left (a masked `left` event)",
      bool(_ev3) and _ev3[0].get("kind") == "left" and _ev3[0].get("name"))
check("3d ...and the room is told to refresh (`dismissed`)",
      B in ((p3 or {}).get("dismissed") or []))
check("3e her withdrawal carries no idle boost (another lane moved her)",
      (ie._note(B).get("last_parley") or {}).get("how")
      == "you were no longer where the talk was"
      and ie._note(B).get("exit_boost_min") is None)

# A tail of the lord, a door behind him, is still one conversation.
reset(members=(A, B))
main.character_locations[B] = OTHER
ie._note(B)["follow"] = {"is_player": True, "t_cid": pid}
pt.select_speaker = _lull_select
try:
    main.post_chat_turn(main.ChatRequest(message="Keep up.", to_npc=A))
finally:
    pt.select_speaker = _orig_select
check("3f a tail of the lord in the next room is NOT pruned",
      B in main.active_parley_members)
ie._notes.pop(B, None)

# The soul behind a door talks from her own room.
reset(members=(B,))
main.character_locations[B] = OTHER
main.door_parley.update({"cid": B, "room": OTHER, "player": pid,
                         "from_room": room, "door_open": False,
                         "answered_knock": True})
pt.select_speaker = _lull_select
try:
    main.post_chat_turn(main.ChatRequest(message="Who is there?", to_npc=B))
finally:
    pt.select_speaker = _orig_select
check("3g the soul behind a door is NOT pruned",
      B in main.active_parley_members)
main.door_parley.clear()

# ===========================================================================
# 4. A declined walk leaves the talk through the one door
# ===========================================================================
print("\n--- 4. /api/lead/decline ---")
reset(members=(A, B))
main.parley_entry_reason[A] = "the lord spoke to you"
main.parley_deferred_walks = {A: {"id": OTHER, "name": OTHER_NAME}}
r4 = main.lead_decline(A)
check("4a an un-armed offer with a deferred walk is declined",
      r4.get("declined") is True)
check("4b she has left the talk, per-member state and all",
      A not in main.active_parley_members
      and A not in main.parley_entry_reason
      and B in main.active_parley_members)
check("4c her own walk owns her feet: no idle boost",
      (ie._note(A).get("last_parley") or {}).get("how")
      == "the lord would not come along"
      and ie._note(A).get("exit_boost_min") is None)

# ===========================================================================
# 5. "Stay" holds past the next turn and past the close
# ===========================================================================
print("\n--- 5. /api/lead/stay ---")
reset(members=(A,))
now5 = de.now_abs(conn)
main.parley_deferred_walks = {A: {"id": OTHER, "name": OTHER_NAME}}
main.parley_door_lingerers.add(A)
main.parley_requested_room = {"id": OTHER, "name": OTHER_NAME}
_so = oe.set_self_order(conn, A, OTHER, OTHER_NAME or "", 30, now5,
                        why="probe", origin="spoke")
_so_written = isinstance(_so, dict)
_g = ie._begin_goto(conn, ie.fort_of_room(conn, room), A, A_NAME, OTHER,
                    OTHER_NAME, main.character_locations, now5)
r5 = main.lead_stay(A)
check("5a stay answers stay:true", r5.get("stay") is True)
check("5b the deferred walk is gone", A not in main.parley_deferred_walks)
check("5c the door-lingerer departure is gone",
      A not in main.parley_door_lingerers)
check("5d the lord's standing room request is withdrawn",
      main.parley_requested_room is None)
if _g == "goto:begin":
    check("5e the walk she had begun is ended", not ie._note(A).get("goto"))
else:
    print(f"  SKIP 5e: goto did not begin ({_g})")
if _so_written:
    check("5f her resolve naming another room is cleared",
          oe.self_order(conn, A, de.now_abs(conn)) is None)
else:
    print(f"  SKIP 5f: the self order was refused ({_so})")
_last = list(main.session_history)[-1] if main.session_history else None
check("5g the narrator line names the lord and her, in the transcript",
      _last is not None and _last[0] == "Narrator"
      and str(_last[1]) == f"*{pname} asks {A_NAME} to stay.*")
check("5h she is still in the talk", A in main.active_parley_members)

# A resolve to stay WHERE SHE STANDS is hers to keep.
reset(members=(A,))
_so_here = oe.set_self_order(conn, A, room, "here", 30, de.now_abs(conn),
                             why="probe", origin="spoke")
main.lead_stay(A)
if isinstance(_so_here, dict):
    check("5i a resolve for the room she stands in is kept",
          (oe.self_order(conn, A, de.now_abs(conn)) or {}).get("room") == room)
else:
    print(f"  SKIP 5i: the self order was refused ({_so_here})")

reset()
main._clear_parley_state()
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1)
