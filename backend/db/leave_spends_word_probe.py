"""
Leave-spends-word probe — THE LORD'S STANDING WORD IS SPENT WHEN SHE TAKES HER
LEAVE OF HIM (2026-11-15, bug 20261115-001423).

Leofflaed Wright was talking with the lord in his solar under an earlier
standing `goto` order from him. She ended the talk herself ("I'm off",
`leave_room: true`, `new_purpose: true`, `resolve: {place: Long Gallery,
minutes: 15}`). Her resolve was refused as `under_orders`, she walked out on
`leave_room`, and the lord's unspent standing order pulled her straight back
into the solar.

Pins:
  1. Lord's `goto` order + she leaves the lord's talk WITH `resolve` ->
     the lord's order is cleared before her resolve runs, her resolve is
     written (never refused as `under_orders`), the `[chat]` log line prints,
     she walks to her resolved room, and the castle pass does not pull her
     back into his room.
  2. Lord's `goto` order + she leaves the lord's talk WITHOUT `resolve` (and
     also via a structured solo `go` departure where `leave_room` becomes true
     at `"takes leave for"`) -> the lord's `goto` order is cleared so no
     pull-back can happen.
  3. Orders NOT cleared: a council order (`by == ""`), another noble's order
     (`by == B`), an `origin == "sent_out"` order, an `'avoid'` order given by
     the lord, and a lord's `'goto'` order to ANOTHER room (`room != here`)
     all stay in force when she leaves.
  4. Same-turn order acceptance (`order_response == "accept"`): an order the
     lord gives in this same turn is NOT cleared by the same turn's leave.
  5. Player's eye: leaving an NPC<->NPC talk where the lord is not a party,
     the lord himself taking leave of the talk (`/api/parley/leave`), and a
     turn whose `leave_room` yielded to an explicit `lead` offer (so she did
     not leave) all leave the lord's standing `goto` order intact.
  6. Synced valet `wait` state: when the lord's bound page / handmaid leaves
     the room her lord's `goto` word holds her in, `valet_engine.clear_wait`
     clears the mirrored `valet_state['wait']` entry so `shadow_overrides`
     does not pull her back (while another soul's leave or a `goto` order to
     another room keeps `wait` intact).
  7. Turn-1 `resolve` (she stays; `parley_deferred_walks` records her walk)
     followed by Turn-2 leave (`leave_room` true): pops her entry from
     `parley_deferred_walks` so `release_door_lingerers` does not walk her a
     second time at close, and preserves the `minutes`/`why` her earlier
     resolve wrote in this talk.

Offline, deterministic: the LLM is a fake returning canned structured JSON.
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe leave_spends_word_probe
"""
import io
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main              # noqa: E402  - boots the world copy as uvicorn would
import move_engine       # noqa: E402
import parley_session    # noqa: E402
import parley_turn       # noqa: E402
import tick_engine       # noqa: E402
from db import council_engine as ce      # noqa: E402
from db import council_session as cs     # noqa: E402
from db import deed_menu                 # noqa: E402
from db import drama_engine as de        # noqa: E402
from db import idle_engine as ie         # noqa: E402
from db import order_engine as oe        # noqa: E402
from db import probe_harness             # noqa: E402
from db import sneak_state               # noqa: E402
from db import valet_engine as ve        # noqa: E402
from db.roster import fort_roster        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    tail = f"  ({detail})" if (not cond and detail) else ""
    print(("PASS " if cond else "FAIL ") + name + tail)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


probe_harness.assert_single_identity()
conn = main.conn
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]

# --- THE STAGE ---------------------------------------------------------------
conn.execute("MATCH (g:GameState) SET g.journeys = ''")
try:
    from db import fresh_fixtures
    fresh_fixtures.materialize_player_fort(conn)
    main.seat_lord_indoors(conn)
except Exception as _sx:
    print(f"  [setup] seat_lord_indoors skipped: {_sx}")

fort = ie.fort_of_room(conn, main.character_locations.get(pid))
if not fort:
    from db import noble_travel
    fort = noble_travel._fort_of(pid)
check("0a the player's fort is resolvable", bool(fort))

ce.ensure_council(conn, pid)
hall = cs.council_room(conn, fort)
check("0b the castle has a council hall", bool(hall))
HALL, HALL_NAME = hall
seated, _excused = cs.attendees(conn, fort, pid)
check("0c two grown household souls are available", len(seated) >= 2)

ring = sorted(r for r in (sneak_state._adjacent_rooms(conn, HALL) or [])
              if r != HALL)
check("0d the hall has an adjacent room to hold the talk in", len(ring) >= 1)
R0 = ring[0]
R0_NAME = (rows("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                {"id": R0})[0][0] or "the solar")

MIDDAY = 12 * 60
conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": MIDDAY})

A = seated[0]["cid"]
A_NAME = seated[0].get("name") or "the first councillor"
B = seated[1]["cid"]
B_NAME = seated[1].get("name") or "the second councillor"


def stand(cid, room):
    srow = rows("MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode "
                "{id: $r}) WHERE s.type = 'Structure' RETURN s.id "
                "ORDER BY s.id", {"r": room})
    anchor = srow[0][0] if srow else room
    move_engine.place_npc(cid, room, anchor_id=anchor)


def clean_soul(cid):
    ie._notes.pop(cid, None)
    try:
        oe.clear(conn, cid)
    except Exception:
        pass
    try:
        ve.end_respite(conn, cid)
    except Exception:
        pass


# Ensure `_role_headcount_guard` does not refuse A's self-order on a single-
# holder post (same arrangement as parley_first_probe B0b).
_a_roles = (rows("MATCH (c:Character {id: $a}) RETURN c.roles",
                 {"a": A})[0][0] or [])
_roster_ids = {m["id"] for m in fort_roster(conn, fort, exclude_player=True)}
_peer = None
_peer_orig_roles = None
if oe._role_headcount_guard(conn, A, de.now_abs(conn)):
    _peer = next(
        (r[0] for r in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")
         if r[0] not in (A, B, pid) and r[0] in _roster_ids),
        None)
    if _peer and _a_roles:
        _peer_orig_roles = list(
            rows("MATCH (c:Character {id: $c}) RETURN c.roles",
                 {"c": _peer})[0][0] or [])
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": _peer, "r": list(_a_roles)})
check("0e the speaker is free of the sole-post headcount guard",
      not oe._role_headcount_guard(conn, A, de.now_abs(conn)))


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [type("Ch", (), {"message": _Msg(content)})()]
        self.usage = None


class _Fake:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


class _Tee:
    def __init__(self, orig, buf):
        self._orig = orig
        self._buf = buf

    def write(self, s):
        self._buf.write(s)
        return self._orig.write(s)

    def flush(self):
        self._orig.flush()


def structured(*, acts=(), speech="I shall take my leave, my lord.", beat="",
               leave_room=False, resolve=None, order_response=None):
    return {
        "thought": "t",
        "acts": list(acts),
        "voice": "normal",
        "speech": speech,
        "beat": beat,
        "feelings": [],
        "mood": None,
        "leave_room": bool(leave_room),
        "new_purpose": bool(resolve),
        "resolve": resolve,
        "order_response": order_response,
        "note_to_self": None,
    }


def stage(members=(A,), *, clear_who=()):
    parley_session.set_formal(False)
    for _c in (A, B, *clear_who):
        clean_soul(_c)
    main._clear_parley_state()
    conn.execute("MATCH (g:GameState) SET g.current_time = $t, "
                 "g.current_mode = 'parley'", {"t": MIDDAY})
    stand(pid, R0)
    for _c in members:
        stand(_c, R0)
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(pname, "That will be all for now.")]
    main.parley_deferred_walks = {}
    main.parley_door_lingerers = set()
    main.parley_stances.clear()
    main.parley_poses.clear()


def cast(extra=()):
    player, npcs = main.fetch_characters(conn, scene_ids={pid, A, B, *extra})
    by_id = {n["id"]: n for n in npcs}
    npc_a = by_id[A]
    npc_b = by_id[B]
    return player, npcs, by_id, [player] + npcs, npc_a, npc_b


def run_lord_turn(reply, *, speaker_cid=A, command=None, tag="chat"):
    player, npcs, by_id, allc, _, _ = cast((speaker_cid,))
    speaker = by_id[speaker_cid]
    buf = io.StringIO()
    orig_out = sys.stdout
    sys.stdout = _Tee(orig_out, buf)
    try:
        turn = parley_turn.resolve_turn(
            main, conn, _Fake(reply), player, npcs, by_id, allc, speaker,
            {"bid": 10, "interrupt": False, "motive": "x"},
            actor=player, source_text="Very well.",
            trade_side_effects=False, full_brackets=True, sniff_acts=False,
            tag=tag, command=command)
    finally:
        sys.stdout = orig_out
    return turn, buf.getvalue()


stage()
player0, _, _, allc0, npc_a0, _ = cast()
menu = deed_menu.build_deed_menu(
    conn, npc_a0, allc0, parley_turn._session_for(main, player0),
    locations=main.character_locations,
    dests=main._destinations_for(conn, A, with_player=True))
AL = menu["alias_of"]
_raw_dests = {d["id"]: d["name"] for d in main._destinations_for(conn, A)
              if d.get("id") and d.get("name")}
cands = [p["id"] for p in (menu.get("places") or [])
         if p["id"] != R0 and p["id"] in _raw_dests
         and ie._first_step(conn, R0, p["id"]) is not None
         and ie._resolve_place_named(conn, A, _raw_dests[p["id"]])[0] == p["id"]]
check("0f a walkable destination resolvable by both `go` and `resolve` exists",
      bool(cands))
P1 = cands[0]
P1_NAME = _raw_dests[P1]

SPENT_LINE = f"[chat] {A_NAME}: the lord's word is spent - she took her leave of him"

# ===========================================================================
# 1. THE LEOFFLAED BUG: lord's goto order + she leaves with resolve & go
# ===========================================================================
print("\n--- 1. lord's goto order + she leaves with resolve ---")
stage()
now1 = de.now_abs(conn)
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, now1, by_cid=pid)
check("1.0 setup: the lord's goto order stands on A",
      (oe.active_order(conn, A, now1) or {}).get("by") == pid
      and (oe.active_order(conn, A, now1) or {}).get("kind") == "goto")

turn1, log1 = run_lord_turn(structured(
    acts=[{"verb": "go", "target": AL[P1]}],
    speech="I am off to the gallery, my lord.",
    leave_room=True,
    resolve={"place": P1_NAME, "minutes": 15,
             "because": "to find Halla and speak with her"},
))
check("1a the spent-word log line is printed on [chat]",
      SPENT_LINE in log1, log1)
check("1b her resolve is NOT refused as under_orders",
      "resolve refused: under_orders" not in log1, log1)
so1 = oe.self_order(conn, A, de.now_abs(conn))
check("1c the lord's order is gone and her 15m resolve for P1 stands intact",
      bool(so1) and so1.get("by") == A and so1.get("room") == P1
      and so1.get("dwell") == 15 and "Halla" in (so1.get("why") or ""),
      str(so1))
g1 = ie._note(A).get("goto") or {}
check("1d she left the talk and is walking to P1 (no deferred-walk leftover)",
      bool(turn1.get("leave_room"))
      and A not in main.active_parley_members
      and A not in main.parley_deferred_walks
      and (g1.get("dest") == P1 or main.character_locations.get(A) == P1),
      str((turn1.get("leave_room"), g1, main.character_locations.get(A))))
# Simulate arrival at P1 and run a castle pass while the lord stays in R0:
# the spent goto order must NOT pull her back into R0.
ie._notes.pop(A, None)
stand(A, P1)
stand(pid, R0)
tick_engine._castle_pass(fort, 12, de.date_of_abs(de.now_abs(conn)),
                         main.character_locations, set(), [], random.Random(11))
check("1e the castle pass does NOT pull her back into the lord's room",
      main.character_locations.get(A) == P1,
      str(main.character_locations.get(A)))

# Also check leave_room=True + resolve WITHOUT a `go` act (_exit_destination
# reads her newly-written self_order).
stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn), by_cid=pid)
turn1b, log1b = run_lord_turn(structured(
    speech="With your leave, my lord.",
    leave_room=True,
    resolve={"place": P1_NAME, "minutes": 20, "because": "a quiet quarter-hour"},
))
so1b = oe.self_order(conn, A, de.now_abs(conn))
g1b = ie._note(A).get("goto") or {}
check("1f leave_room + resolve (no `go` act) spends his word and walks her to P1",
      SPENT_LINE in log1b
      and bool(so1b) and so1b.get("room") == P1 and so1b.get("by") == A
      and (g1b.get("dest") == P1 or main.character_locations.get(A) == P1),
      str((so1b, g1b, main.character_locations.get(A))))

# ===========================================================================
# 2. Leaving WITHOUT a resolve, and solo `go` departure (`leave_room: false`)
# ===========================================================================
print("\n--- 2. leaving without resolve, and solo bare `go` ---")
stage()
now2 = de.now_abs(conn)
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, now2, by_cid=pid)
turn2, log2 = run_lord_turn(structured(
    speech="Good day, my lord.",
    leave_room=True,
    resolve=None,
))
_g2_pass, _ = oe.orders_for_pass(conn, de.now_abs(conn))
check("2a leaving WITHOUT a resolve still clears the lord's goto order",
      SPENT_LINE in log2
      and oe.active_order(conn, A, de.now_abs(conn)) is None
      and A not in _g2_pass,
      str(oe.active_order(conn, A, de.now_abs(conn))))

stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn), by_cid=pid)
turn2b, log2b = run_lord_turn(structured(
    acts=[{"verb": "go", "target": AL[P1]}],
    speech="I shall see to it now, my lord.",
    leave_room=False,
    resolve={"place": P1_NAME, "minutes": 25, "because": "to see to my work"},
))
so2b = oe.self_order(conn, A, de.now_abs(conn))
check("2b a solo bare `go` ('takes leave for ...') also spends the lord's word "
      "before applying her resolve",
      bool(turn2b.get("leave_room"))
      and SPENT_LINE in log2b
      and bool(so2b) and so2b.get("by") == A and so2b.get("room") == P1
      and so2b.get("dwell") == 25,
      str((turn2b.get("leave_room"), so2b)))

# ===========================================================================
# 3. Orders NOT cleared: council, another noble, sent_out, avoid, other room
# ===========================================================================
print("\n--- 3. orders that stay in force ---")
# 3a. Council order (empty `by`) holding her in R0
stage()
now3 = de.now_abs(conn)
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, now3, by_cid="")
turn3a, log3a = run_lord_turn(structured(
    speech="Excuse me, my lord.",
    leave_room=True,
    resolve={"place": P1_NAME, "minutes": 15, "because": "my own errand"},
))
rec3a = oe.active_order(conn, A, de.now_abs(conn))
check("3a a council order (`by == ''`) is NOT cleared when she leaves",
      bool(rec3a) and rec3a.get("by") == "" and rec3a.get("room") == R0
      and SPENT_LINE not in log3a
      and "resolve refused: under_orders" in log3a,
      str(rec3a))

# 3b. Another noble's order (`by == B`) holding her in R0
stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn), by_cid=B)
_, log3b = run_lord_turn(structured(
    speech="Excuse me, my lord.",
    leave_room=True,
    resolve={"place": P1_NAME, "minutes": 15, "because": "my own errand"},
))
rec3b = oe.active_order(conn, A, de.now_abs(conn))
check("3b another soul's order (`by != player`) is NOT cleared",
      bool(rec3b) and rec3b.get("by") == B and rec3b.get("room") == R0
      and SPENT_LINE not in log3b,
      str(rec3b))

# 3c. An order with `origin == 'sent_out'` in R0
stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn),
              by_cid=pid, origin="sent_out")
_, log3c = run_lord_turn(structured(
    speech="I am off.",
    leave_room=True,
))
rec3c = oe.active_order(conn, A, de.now_abs(conn))
check("3c an order with origin 'sent_out' is NOT cleared",
      bool(rec3c) and rec3c.get("origin") == "sent_out"
      and SPENT_LINE not in log3c,
      str(rec3c))

# 3d. An `'avoid'` order given by the lord in R0
stage()
oe.give_order(conn, A, "avoid", R0, R0_NAME, 90, de.now_abs(conn),
              by_cid=pid)
_, log3d = run_lord_turn(structured(
    speech="As you wish, my lord.",
    leave_room=True,
))
rec3d = oe.active_order(conn, A, de.now_abs(conn))
check("3d an 'avoid' order given by the lord is NOT cleared",
      bool(rec3d) and rec3d.get("kind") == "avoid"
      and rec3d.get("by") == pid and rec3d.get("room") == R0
      and SPENT_LINE not in log3d,
      str(rec3d))

# 3e. A lord's `'goto'` order to ANOTHER room (not where she stands)
stage()
oe.give_order(conn, A, "goto", HALL, HALL_NAME, 90, de.now_abs(conn),
              by_cid=pid)
_, log3e = run_lord_turn(structured(
    speech="I am on my way to the hall, my lord.",
    leave_room=True,
))
rec3e = oe.active_order(conn, A, de.now_abs(conn))
check("3e a lord's goto order to ANOTHER room (not where she stands) survives her leaving",
      bool(rec3e) and rec3e.get("kind") == "goto"
      and rec3e.get("by") == pid and rec3e.get("room") == HALL
      and SPENT_LINE not in log3e,
      str(rec3e))

# ===========================================================================
# 4. An order accepted in THIS SAME TURN (`order_response == 'accept'`) stays
# ===========================================================================
print("\n--- 4. same-turn accepted order stays ---")
stage()
cmd4 = {
    "target_cid": A,
    "target_name": A_NAME,
    "proposal": {
        "do": "go",
        "place": P1_NAME,
        "place_id": P1,
        "place_name": P1_NAME,
        "minutes": 45,
    },
}
_, log4a = run_lord_turn(
    structured(speech="At once, my lord.", leave_room=True,
               order_response="accept"),
    command=cmd4)
rec4a = oe.active_order(conn, A, de.now_abs(conn))
check("4a a goto order the lord gives THIS turn (`order_response: accept`) "
      "is NOT cleared by same-turn leave_room",
      bool(rec4a) and rec4a.get("by") == pid and rec4a.get("kind") == "goto"
      and rec4a.get("room") == P1 and SPENT_LINE not in log4a,
      str(rec4a))

# Even when she already held a standing goto order from the lord (`wait here`)
# and answers `order_response: accept` alongside `leave_room: true`, it stays.
stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 60, de.now_abs(conn), by_cid=pid)
cmd4b = {
    "target_cid": A,
    "target_name": A_NAME,
    "proposal": {
        "do": "go",
        "place": R0_NAME,
        "place_id": R0,
        "place_name": R0_NAME,
        "minutes": 60,
    },
}
_, log4b = run_lord_turn(
    structured(speech="I shall wait here, my lord.", leave_room=True,
               order_response="accept"),
    command=cmd4b)
rec4b = oe.active_order(conn, A, de.now_abs(conn))
check("4b 'wait here' accepted this turn is NOT cleared even if leave_room was set",
      bool(rec4b) and rec4b.get("by") == pid and rec4b.get("room") == R0
      and SPENT_LINE not in log4b,
      str(rec4b))

# ===========================================================================
# 5. Player's eye: NPC<->NPC talk, the lord walking out, and non-leaving lead
# ===========================================================================
print("\n--- 5. player's eye boundaries ---")
# 5a. NPC<->NPC background talk (the lord is NOT a party to the talk)
stage(members=(A, B))
main._clear_parley_state()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
stand(pid, HALL)
stand(A, R0)
stand(B, R0)
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn), by_cid=pid)
_, npcs5, by_id5, _, npc_a5, npc_b5 = cast()
npc_sess = parley_session.NpcParley([A, B])
parley_turn.resolve_turn(
    main, conn, _Fake(structured(speech="Good day to you.", leave_room=True)),
    None, [npc_a5, npc_b5], {A: npc_a5, B: npc_b5}, [npc_a5, npc_b5], npc_a5,
    {"bid": 8, "interrupt": False, "motive": "x"},
    actor=npc_b5, source_text="Well met.",
    trade_side_effects=False, full_brackets=False, sess=npc_sess, tag="scene")
rec5a = oe.active_order(conn, A, de.now_abs(conn))
check("5a leaving an NPC<->NPC talk does NOT spend the lord's standing order",
      bool(rec5a) and rec5a.get("by") == pid and rec5a.get("room") == R0,
      str(rec5a))

# 5b. The LORD walks out / takes his leave of the talk (`/api/parley/leave`)
stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn), by_cid=pid)
_orig_reckon = main.fire_reckoning
_orig_close_mem = main.close_scene_memories
main.fire_reckoning = lambda *a, **kw: None
main.close_scene_memories = lambda *a, **kw: None
try:
    main.post_parley_leave()
finally:
    main.fire_reckoning = _orig_reckon
    main.close_scene_memories = _orig_close_mem
rec5b = oe.active_order(conn, A, de.now_abs(conn))
check("5b when the LORD takes leave of the talk, her standing order stays",
      bool(rec5b) and rec5b.get("by") == pid and rec5b.get("room") == R0,
      str(rec5b))

# 5c. Explicit `lead` + `leave_room: true` yields to the lead offer
# (`leave_room` becomes False — she did NOT leave the talk this turn)
stage()
oe.give_order(conn, A, "goto", R0, R0_NAME, 90, de.now_abs(conn), by_cid=pid)
turn5c, log5c = run_lord_turn(structured(
    acts=[{"verb": "lead", "target": AL[P1]}],
    speech="Come with me, my lord.",
    leave_room=True,
))
rec5c = oe.active_order(conn, A, de.now_abs(conn))
check("5c when `leave_room` yields to a `lead` offer (she stays), his word stands",
      not turn5c.get("leave_room")
      and bool(rec5c) and rec5c.get("by") == pid and rec5c.get("room") == R0
      and SPENT_LINE not in log5c,
      str((turn5c.get("leave_room"), rec5c)))

# ===========================================================================
# 6. Synced valet `wait` state on the lord's bound page / handmaid
# ===========================================================================
print("\n--- 6. synced valet `wait` state ---")
from db.household_generator import page_of   # noqa: E402

_today_d = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
ve._PID["cid"] = None
ve._SERVES_CACHE.update(t=0.0, map={})
ve._save(conn, {})
PG = page_of(conn, pid)
_pg_restore = None
if PG:
    _pg_row = rows("MATCH (c:Character {id: $c}) "
                   "RETURN coalesce(c.is_placeholder, false), c.roles, "
                   "coalesce(c.serves_cid, '')", {"c": PG})[0]
    _pg_restore = (PG, bool(_pg_row[0]), list(_pg_row[1] or []), _pg_row[2])
    if _pg_row[0]:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                     {"c": PG})
else:
    _cand_pg = next(
        (r[0] for r in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id")
         if r[0] not in (A, B, pid, _peer)
         and r[1] is not None and (_today_d - r[1]).days >= 16 * 365
         and r[0] in _roster_ids),
        None)
    if not _cand_pg:
        _cand_pg = next(
            (r[0] for r in rows(
                "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                "AND coalesce(c.is_placeholder, false) = false "
                "AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id")
             if r[0] not in (A, B, pid, _peer)
             and r[1] is not None and (_today_d - r[1]).days >= 16 * 365),
            None)
    if _cand_pg:
        _pg_row = rows("MATCH (c:Character {id: $c}) "
                       "RETURN coalesce(c.is_placeholder, false), c.roles, "
                       "coalesce(c.serves_cid, '')", {"c": _cand_pg})[0]
        _pg_restore = (_cand_pg, bool(_pg_row[0]), list(_pg_row[1] or []),
                       _pg_row[2])
        conn.execute("MATCH (c:Character {id: $c}) "
                     "SET c.roles = $r, c.serves_cid = $p",
                     {"c": _cand_pg, "r": ["Page"], "p": pid})
        PG = _cand_pg
if PG:
    stand(PG, R0)
ve._SERVES_CACHE.update(t=0.0, map={})
check("6.0 the lord's bound attendant is resolvable",
      bool(PG) and ve.serves_pairs(conn).get(PG) == pid
      and page_of(conn, pid) == PG)

_pg_peer = None
_pg_peer_orig_roles = None
_pg_roles = (rows("MATCH (c:Character {id: $c}) RETURN c.roles",
                  {"c": PG})[0][0] or [])
if oe._role_headcount_guard(conn, PG, de.now_abs(conn)):
    _pg_peer = next(
        (r[0] for r in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")
         if r[0] not in (A, B, PG, pid, _peer) and r[0] in _roster_ids),
        None)
    if _pg_peer and _pg_roles:
        _pg_peer_orig_roles = list(
            rows("MATCH (c:Character {id: $c}) RETURN c.roles",
                 {"c": _pg_peer})[0][0] or [])
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": _pg_peer, "r": list(_pg_roles)})

PG_NAME = (rows("MATCH (c:Character {id: $c}) RETURN c.name",
                {"c": PG})[0][0] or "the page")
PG_SPENT_LINE = (f"[chat] {PG_NAME}: the lord's word is spent - "
                 f"she took her leave of him")

# 6a. Accepting a lord's standing `goto` order in R0 mirrors into valet_state['wait']
stage(members=(PG,), clear_who=(PG,))
ve._save(conn, {})
cmd6a = {
    "target_cid": PG,
    "target_name": PG_NAME,
    "proposal": {
        "do": "go",
        "place": R0_NAME,
        "place_id": R0,
        "place_name": R0_NAME,
        "minutes": 60,
    },
}
run_lord_turn(
    structured(speech="I shall wait here upon your word, my lord.",
               leave_room=False, order_response="accept"),
    speaker_cid=PG, command=cmd6a)
now6a = de.now_abs(conn)
check("6a accepting the lord's goto order syncs valet_state['wait'] for the page",
      (oe.active_order(conn, PG, now6a) or {}).get("room") == R0
      and (ve._wait_rec(ve._load(conn), now6a) or {}).get("room") == R0
      and ve.page_state_word(conn, PG, now6a) == "waiting")

# 6b. Another soul spending her own `goto` order in R0 does NOT clear the page's `wait`
stage(members=(A,))
oe.give_order(conn, A, "goto", R0, R0_NAME, 60, de.now_abs(conn), by_cid=pid)
run_lord_turn(structured(speech="Good day, my lord.", leave_room=True))
now6b = de.now_abs(conn)
check("6b another soul's spent order in R0 leaves the page's valet `wait` intact",
      oe.active_order(conn, A, now6b) is None
      and (ve._wait_rec(ve._load(conn), now6b) or {}).get("room") == R0)

# 6c/6d. The page takes her leave of the lord from R0 -> `wait` is cleared and
# `_castle_pass` does not pull her back into R0.
parley_session.set_formal(False)
main._clear_parley_state()
conn.execute("MATCH (g:GameState) SET g.current_time = $t, "
             "g.current_mode = 'parley'", {"t": MIDDAY})
stand(pid, R0)
stand(PG, R0)
main.active_parley_members = {pid, PG}
main.turns_since_last_speech = {PG: 0}
main.pending_join_requests = set()
main.session_history = [(pname, "You may go.")]
main.parley_deferred_walks = {}
main.parley_door_lingerers = set()

player_pg, _, by_id_pg, allc_pg, _, _ = cast((PG,))
menu_pg = deed_menu.build_deed_menu(
    conn, by_id_pg[PG], allc_pg, parley_turn._session_for(main, player_pg),
    locations=main.character_locations,
    dests=main._destinations_for(conn, PG, with_player=True))
AL_PG = menu_pg["alias_of"]
_raw_pg = {d["id"]: d["name"] for d in main._destinations_for(conn, PG)
           if d.get("id") and d.get("name")}
cands_pg = [p["id"] for p in (menu_pg.get("places") or [])
            if p["id"] != R0 and p["id"] in _raw_pg
            and ie._first_step(conn, R0, p["id"]) is not None
            and ie._resolve_place_named(conn, PG, _raw_pg[p["id"]])[0] == p["id"]]
check("6.1 the page has a walkable destination", bool(cands_pg))
P1_PG = cands_pg[0]
P1_PG_NAME = _raw_pg[P1_PG]

_, log6c = run_lord_turn(
    structured(acts=[{"verb": "go", "target": AL_PG[P1_PG]}],
               speech="I shall see to the cloaks, my lord.",
               leave_room=True,
               resolve={"place": P1_PG_NAME, "minutes": 15,
                        "because": "to air the cloaks"}),
    speaker_cid=PG)
now6c = de.now_abs(conn)
check("6c spending the lord's goto word on the page clears synced valet_state['wait']",
      PG_SPENT_LINE in log6c
      and ve._wait_rec(ve._load(conn), now6c) is None
      and (oe.self_order(conn, PG, now6c) or {}).get("room") == P1_PG
      and ve.page_state_word(conn, PG, now6c) == "away",
      str((ve._load(conn), oe.self_order(conn, PG, now6c))))

ie._notes.pop(PG, None)
stand(PG, P1_PG)
stand(pid, R0)
tick_engine._castle_pass(fort, 12, de.date_of_abs(de.now_abs(conn)),
                         main.character_locations, set(), [], random.Random(17))
check("6d the castle pass (shadow_overrides) does NOT pull the page back into R0",
      main.character_locations.get(PG) == P1_PG,
      str(main.character_locations.get(PG)))

# 6e. A lord's `goto` order on the page to ANOTHER room (HALL != R0) survives
# her leaving R0, and so does its mirrored `valet_state['wait']`.
stage(members=(PG,), clear_who=(PG,))
ve._save(conn, {})
cmd6e = {
    "target_cid": PG,
    "target_name": PG_NAME,
    "proposal": {
        "do": "go",
        "place": HALL_NAME,
        "place_id": HALL,
        "place_name": HALL_NAME,
        "minutes": 60,
    },
}
run_lord_turn(
    structured(speech="I shall wait in the hall, my lord.",
               leave_room=False, order_response="accept"),
    speaker_cid=PG, command=cmd6e)
_, log6e = run_lord_turn(
    structured(speech="On my way, my lord.", leave_room=True),
    speaker_cid=PG)
now6e = de.now_abs(conn)
check("6e a lord's goto order on the page to ANOTHER room keeps order and valet `wait`",
      (oe.active_order(conn, PG, now6e) or {}).get("room") == HALL
      and (ve._wait_rec(ve._load(conn), now6e) or {}).get("room") == HALL
      and PG_SPENT_LINE not in log6e,
      str((oe.active_order(conn, PG, now6e), ve._load(conn))))
clean_soul(PG)
ve._save(conn, {})

# ===========================================================================
# 7. Turn-1 `resolve` (she stays) followed by Turn-2 leave (`leave_room` true)
# ===========================================================================
print("\n--- 7. turn-1 resolve then turn-2 leave ---")
stage()
t7_1, _ = run_lord_turn(structured(
    speech="I mean to look in on the gallery shortly, my lord.",
    leave_room=False,
    resolve={"place": P1_NAME, "minutes": 15,
             "because": "to check the tapestries"},
))
check("7a turn-1 resolve while staying records parley_deferred_walks[A]",
      not t7_1.get("leave_room")
      and A in main.active_parley_members
      and (main.parley_deferred_walks.get(A) or {}).get("id") == P1,
      str(main.parley_deferred_walks))

t7_2, _ = run_lord_turn(structured(
    acts=[{"verb": "go", "target": AL[P1]}],
    speech="Then I shall go see to them now, my lord.",
    leave_room=True,
    resolve=None,
))
check("7b turn-2 leave pops her stale entry from parley_deferred_walks",
      bool(t7_2.get("leave_room")) and A not in main.parley_deferred_walks,
      str(main.parley_deferred_walks))
so7 = oe.self_order(conn, A, de.now_abs(conn))
check("7c turn-2 solo departure keeps the minutes/why her turn-1 resolve wrote",
      bool(so7) and so7.get("room") == P1 and so7.get("dwell") == 15
      and "tapestries" in (so7.get("why") or ""),
      str(so7))

ie._notes.pop(A, None)
stand(A, P1)
_buf7 = io.StringIO()
_orig7 = sys.stdout
sys.stdout = _Tee(_orig7, _buf7)
try:
    main.release_door_lingerers(tag="probe-close")
finally:
    sys.stdout = _orig7
log7_close = _buf7.getvalue()
check("7d release_door_lingerers at close does NOT walk her a second time",
      "keeps their resolve" not in log7_close
      and ie._note(A).get("goto") is None
      and main.character_locations.get(A) == P1,
      str((log7_close, ie._note(A))))

# 7e. Turn-1 resolve followed by a bare `leave_room: true` (no `go` act)
stage()
run_lord_turn(structured(
    speech="I mean to step out soon, my lord.",
    leave_room=False,
    resolve={"place": P1_NAME, "minutes": 20, "because": "bare-leave aim"},
))
t7e, _ = run_lord_turn(structured(
    speech="Good day, my lord.",
    leave_room=True,
    resolve=None,
))
so7e = oe.self_order(conn, A, de.now_abs(conn))
check("7e turn-1 resolve + bare turn-2 leave pops parley_deferred_walks and keeps span",
      bool(t7e.get("leave_room"))
      and A not in main.parley_deferred_walks
      and bool(so7e) and so7e.get("room") == P1 and so7e.get("dwell") == 20
      and "bare-leave aim" in (so7e.get("why") or ""),
      str((main.parley_deferred_walks, so7e)))

# --- cleanup -------------------------------------------------------------------
if _pg_peer and _pg_peer_orig_roles is not None:
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                 {"c": _pg_peer, "r": _pg_peer_orig_roles})
if _pg_restore is not None:
    _pg_id, _pg_ph, _pg_rl, _pg_sv = _pg_restore
    conn.execute("MATCH (c:Character {id: $c}) "
                 "SET c.is_placeholder = $ph, c.roles = $r, c.serves_cid = $s",
                 {"c": _pg_id, "ph": _pg_ph, "r": _pg_rl, "s": _pg_sv})
    clean_soul(_pg_id)
ve._SERVES_CACHE.update(t=0.0, map={})
if _peer and _peer_orig_roles is not None:
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                 {"c": _peer, "r": _peer_orig_roles})
for _c in (A, B):
    clean_soul(_c)
main._clear_parley_state()
conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo', g.valet_state = ''")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1)
