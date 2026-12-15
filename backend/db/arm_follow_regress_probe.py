"""
ARM / FOLLOW REGRESSIONS - bugs-1130 A (commit 994ab046), one check per cause.

The player, 2026-11-30: "Follow and arm-in-arm are broken (which probably means
hold hands is broken too)". Three causes, each pinned here from the real shape
the model sent in his session (bug inbox 20261130-010451 / -010640 / -000204):

  1. PLACE BESIDE THE ONE YOU HOLD (db/bind_gate.place). Wulfrun's yes to the
     lord's offered arm was {reply_to_offer: accept, acts: [stand, approach c0,
     place beside c0]} - and the `place beside` ended the hold she had just
     taken ("[idle] follow ends for <cid>: let go of the arm", 0.46 s after
     "[reach] Wulfrun takes the arm"). Standing beside the one whose arm / hand
     you hold IS the hold. Checked for arm AND hold_hands.
  2. A YES TO FOLLOW WITH leave_room (parley_turn.resolve_turn_steps). "I will
     follow, m'lord" came as {order_response: accept, acts: [follow],
     leave_room: true, resolve: {place: Courtyard, minutes: 30}} to the lord's
     follow_me command - and her own resolve walked her out alone ("exit by
     own word"). She must be FOLLOWING the lord (a follow note naming him),
     not walking off on a goto of her own.
  3. MID-WALK ON THE LORD'S ARM (dialogue_actions.execute_structured). On a
     walk-together to a room not yet reached, Nest answered him with
     [let_go, approach <a third soul>]; the step toward someone else ended the
     walking hold. Those in-room moves - and a let_go listed with them - are
     dropped; a bare [let_go] is still her own answer and ends it.

Deterministic, no LLM (the fake-model pattern of walk_offer_probe.py). Runs on
a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe arm_follow_regress_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import parley_turn  # noqa: E402
import parley_session as ps  # noqa: E402

from db import deed_menu  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn

fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
pid = prow[0][0]
chain = ph.fort_room_chain(conn, fort, want=3)
if not chain or len(chain) < 3:
    print("SKIP: no chain of three rooms in this fort.")
    sys.exit(0)
R0 = chain[0]

roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60     # mid-morning, awake
fit = [m for m in roster if not m["is_placeholder"]
       and m["cid"] != pid and not m.get("is_player")
       and npc_scene._fit_to_speak(conn, m["cid"])]
if len(fit) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
A, B = fit[0]["cid"], fit[1]["cid"]
NAME = {A: fit[0]["name"], B: fit[1]["name"]}
locations = main.character_locations

_orig = {"door": ie._door_allows, "reck": main.fire_reckoning,
         "mem": main.generate_single_character_memory}
main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None
ie._door_allows = lambda *_a, **_k: True              # deterministic doors


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    """A fake LLM answering every structured call with one canned turn."""
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                return _Resp(json.dumps(outer.reply))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye.", reply=None, leave_room=False,
               order_response=None, resolve=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "voice": "normal", "speech": speech,
              "beat": "", "feelings": [], "mood": "calm",
              "leave_room": leave_room, "new_purpose": bool(resolve),
              "resolve": resolve, "order_response": order_response,
              "note_to_self": None})
    return t


def cast():
    player, npcs = main.fetch_characters(conn)
    by_id = {n["id"]: n for n in npcs}
    npcs2 = list(npcs)
    for cid in (A, B):
        if cid not in by_id:
            npcs2.append({"id": cid, "name": NAME[cid], "roles": [],
                          "role_desc": "someone"})
    return player, npcs2, {n["id"]: n for n in npcs2}


def reset(members=(A,)):
    ie._held_poses.clear()
    ie._pair_release_due.clear()
    ie._notes.clear()
    ie.clear_player_walk()
    ie.clear_arrived()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    for c in (A, B, pid):
        move_engine._write_both(c, R0)
        locations[c] = R0
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [("The Lord", "Come with me.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    main.parley_requested_room = None
    ps.set_formal(False)


def run_tokens(tokens):
    player, npcs, _d = cast()
    out = {"addressee": None}
    res = main._execute_player_tokens(conn, player, npcs, tokens,
                                      de.now_abs(conn), out=out)
    return res, out


def turn(fake, winner_cid, reach=None, command=None, source="Come."):
    player, npcs, npc_dict = cast()
    return parley_turn.resolve_turn(
        main, conn, fake, player, npcs, npc_dict, [player] + npcs,
        npc_dict[winner_cid], {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text=source, trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach,
        command=command)


def menu_for(cid):
    player, npcs, npc_dict = cast()
    return deed_menu.build_deed_menu(
        conn, npc_dict[cid], [player] + npcs,
        parley_turn._session_for(main, player), locations=locations,
        dests=main._destinations_for(conn, cid, with_player=True))


def offer_reach(what, cid):
    """The lord's offer chip exactly as the client sends it (client.json of
    20261130-010451: {verb: offer, what: arm, target_cid, label, rose})."""
    (_b, _e, _ba, reach, _pc, _v, _ls), _out = run_tokens(
        [{"verb": "offer", "what": what, "target_cid": cid,
          "label": f"Your {what}", "rose": False}])
    if reach:
        reach.setdefault("actor_cid", pid)
        reach.setdefault("actor_name", "The Lord")
    return reach


reset()
_menu = menu_for(A)
AL = _menu["alias_of"]
_far = [p for p in (_menu.get("places") or [])
        if p["id"] != R0 and ie._first_step(conn, R0, p["id"]) is not None]
if not _far or pid not in AL:
    print("SKIP: no reachable place in her menu, or no alias for the lord.")
    sys.exit(0)
P1 = _far[0]["id"]
P1_NAME = _far[0].get("label") or _far[0].get("name") or "there"

try:
    # =======================================================================
    print("\n--- 1. place beside the one whose arm / hand you hold ---")
    # =======================================================================
    for what in ("arm", "hold_hands"):
        reset()
        reach = offer_reach(what, A)
        check(f"1.0 [{what}] the offer chip arms the reach",
              (reach or {}).get("target_cid") == A, str(reach))
        # Wulfrun's own reply, 01:04:39.325 in the player's log.
        t = turn(_Fake(structured(
            reply="accept",
            acts=[{"verb": "stand"},
                  {"verb": "approach", "target": AL[pid]},
                  {"verb": "place", "do": "beside", "target": AL[pid]}],
            speech="I would like that very much, m'lord.")), A,
            reach=dict(reach or {}))
        check(f"1.1 [{what}] her yes + [stand, approach, place beside] "
              f"leaves her in the {what} hold with the lord",
              ie.walking_hold_partners(A) == [pid]
              and ie.walking_hold_verb(A) == what,
              f"partners={ie.walking_hold_partners(A)} "
              f"verb={ie.walking_hold_verb(A)} pose={ie.pose_of(A)}")
        check(f"1.2 [{what}] ...and she is still in the talk, in his room",
              A in main.active_parley_members and locations.get(A) == R0)
        # The live test's W2 break (Yngvild): her yes was [place front c0].
        reset()
        reach = offer_reach(what, A)
        t = turn(_Fake(structured(
            reply="accept",
            acts=[{"verb": "place", "do": "front", "target": AL[pid]}],
            speech="Gladly, m'lord.")), A, reach=dict(reach or {}))
        check(f"1.3 [{what}] her yes + [place front] keeps the {what} hold",
              ie.walking_hold_partners(A) == [pid]
              and ie.walking_hold_verb(A) == what,
              f"partners={ie.walking_hold_partners(A)} "
              f"verb={ie.walking_hold_verb(A)} pose={ie.pose_of(A)}")

    # =======================================================================
    print("\n--- 2. a yes to follow with leave_room and a resolve ---")
    # =======================================================================
    reset()
    player, npcs, _d = cast()
    _attempt, command, _cv = main._deed_chips(
        conn, player, npcs,
        [{"verb": "command", "do": "follow_me", "target_cid": A,
          "label": f"Follow me - {NAME[A]}"}],
        "This way...", de.now_abs(conn))
    check("2.0 the follow_me chip puts a follow order to her",
          ((command or {}).get("proposal") or {}).get("do") == "follow"
          and command.get("target_cid") == A, str(command))
    # Wulfrun's own reply, 01:06:37.001 in the player's log.
    t = turn(_Fake(structured(
        acts=[{"verb": "follow"}], speech="I will follow, m'lord.",
        leave_room=True, order_response="accept",
        resolve={"place": f"{P1_NAME} [{AL[P1]}]", "minutes": 30,
                 "because": "To speak privately with the Duke"})), A,
        command=command, source="This way...")
    _fn = (ie._notes.get(A) or {}).get("follow") or {}
    check("2.1 she FOLLOWS the lord (a follow note naming him)",
          _fn.get("t_cid") == pid and _fn.get("is_player"),
          f"notes={ie._notes.get(A)}")
    check("2.2 ...no walk of her own (no goto, no leave_room), still in "
          "his room",
          not (ie._notes.get(A) or {}).get("goto")
          and not t.get("leave_room") and locations.get(A) == R0,
          f"goto={(ie._notes.get(A) or {}).get('goto')} "
          f"leave_room={t.get('leave_room')} room={locations.get(A)}")

    # =======================================================================
    print("\n--- 3. mid-walk on the lord's arm ---")
    # =======================================================================
    for acts, label in (
            ([{"verb": "let_go"}, {"verb": "approach", "target": AL[B]}],
             "[let_go, approach B]"),
            ([{"verb": "approach", "target": AL[B]}], "[approach B]")):
        reset(members=(A, B))
        reach = offer_reach("arm", A)
        turn(_Fake(structured(reply="accept", speech="Gladly.")), A,
             reach=dict(reach or {}))
        ie.set_player_walk(pid, P1, A)
        _ws = ie.walk_state_of(A) or {}
        check(f"3.0 {label} staging: on his arm, the walk to {P1_NAME} "
              f"under way",
              ie.walking_hold_partners(A) == [pid]
              and _ws.get("lane") == "walk_together"
              and _ws.get("dest") == P1, str(_ws))
        turn(_Fake(structured(acts=acts, speech="I shall be quick, m'lord.")),
             A)
        check(f"3.1 {label} mid-walk: the walking hold stands",
              ie.walking_hold_partners(A) == [pid],
              f"partners={ie.walking_hold_partners(A)} pose={ie.pose_of(A)}")
    reset(members=(A, B))
    reach = offer_reach("arm", A)
    turn(_Fake(structured(reply="accept", speech="Gladly.")), A,
         reach=dict(reach or {}))
    ie.set_player_walk(pid, P1, A)
    turn(_Fake(structured(acts=[{"verb": "let_go"}],
                          speech="Let me go, m'lord.")), A)
    check("3.2 a bare [let_go] mid-walk is still her answer: the hold ends",
          ie.walking_hold_partners(A) == [],
          f"partners={ie.walking_hold_partners(A)}")

    # =======================================================================
    print("\n--- 4. a yes to a hold is not undone in the same breath ---")
    # =======================================================================
    for what in ("arm", "hold_hands"):
        reset(members=(A, B))
        reach = offer_reach(what, A)
        turn(_Fake(structured(
            reply="accept",
            acts=[{"verb": "approach", "target": AL[B]}, {"verb": "sit"}],
            speech="Gladly, m'lord.")), A, reach=dict(reach or {}))
        check(f"4.1 [{what}] yes + [approach B, sit]: the {what} hold stands",
              ie.walking_hold_partners(A) == [pid]
              and ie.walking_hold_verb(A) == what,
              f"partners={ie.walking_hold_partners(A)} "
              f"verb={ie.walking_hold_verb(A)} pose={ie.pose_of(A)}")
finally:
    ie._door_allows = _orig["door"]
    main.fire_reckoning = _orig["reck"]
    main.generate_single_character_memory = _orig["mem"]
    try:
        ps.set_formal(False)
        ie._held_poses.clear()
        ie._pair_release_due.clear()
        ie._notes.clear()
        ie.clear_player_walk()
        main.active_parley_members.clear()
        main._pending_reach["offer"] = None
    except Exception:
        pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
