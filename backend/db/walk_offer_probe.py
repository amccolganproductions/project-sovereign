"""
THE WALK OFFER - plans/walk-together.md, phase P2 (backend half).

THE LAW THIS PINS
-----------------
A walking hold (arm / hand in hand) moves only by consent. Either partner may
PROPOSE walking to a place; nobody moves, the proposer included, until the
partner answers. Accept: both walk there together. Decline: nobody moves, the
hold is kept.

  A. LORD -> NPC     a `walk` token in a hold with the addressed soul arms the
                     reach (verb walk + place); her `reply_to_offer` settles
                     it: accept -> `walk_together`, decline -> a fixed line,
                     hold kept, nobody moved. No hold / same room / hold with
                     someone NOT addressed -> `walk_self`, the server moves
                     no one. `walk` is a BODY MOVE (never stacks with a sit).
  B. NPC -> LORD     her `go` / `lead` in a walking hold with the lord is a
                     walk OFFER (`turn.contact_offer`), never a solo
                     departure / lead chip / goto - even with the lord's
                     outstanding request in hand; a formal sitting never
                     makes one; the lord's take / decline settles it.
  C. ONE SLOT        a walk offer is refused while another offer is pending
                     (her go is dropped); a hold offer is never evicted.
  D. NPC -> NPC      inside the lord's parley the offer waits on the other's
                     turn; accept -> the PROPOSER's goto (walk_together) and
                     the partner carried (arm re-pointed when the proposer
                     was the follower); decline -> hold kept, nobody moves.
  E. THE SCENE       a held pair's background-scene walk is the leader's goto
                     + the carry; they arrive together; an unheld pair keeps
                     its two gotos.
  F. VOCABULARY      `walk` is in no *_WHATS list (they stay equal).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe walk_offer_probe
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
import dialogue_actions as dax  # noqa: E402

from db import contact_engine as ce  # noqa: E402
from db import deed_menu  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import handshake as hs  # noqa: E402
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
chain = ph.fort_room_chain(conn, fort, want=5)
if not chain or len(chain) < 5:
    print("SKIP: no chain of five rooms in this fort.")
    sys.exit(0)
R0, R1, R2, R3, R4 = chain[:5]

roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60     # mid-morning, awake
souls = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != pid and not m.get("is_player")]
fit = [m for m in souls if npc_scene._fit_to_speak(conn, m["cid"])]
if len(fit) < 4:
    print("SKIP: fewer than four enriched souls fit to speak.")
    sys.exit(0)
A, B, C, D = [m["cid"] for m in fit[:4]]
NAME = {m["cid"]: m["name"] for m in fit[:4]}
locations = main.character_locations
LORD = {"id": pid, "name": "The Lord", "roles": ["Player"]}


def body(cid):
    return {"id": cid, "name": NAME.get(cid) or "someone", "roles": []}


_orig = {
    "door": ie._door_allows,
    "parley": ie._parley_members,
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
}
main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None
ie._door_allows = lambda *_a, **_k: True              # deterministic doors

_clock = {"n": NOW}


def tick():
    _clock["n"] += 1
    ie._pulse_tick["n"] += 1
    return _clock["n"]


# ---------------------------------------------------------------------------
# A fake LLM that answers each structured call with a canned turn.
# ---------------------------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, *replies):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye.", beat="", reply=None, leave_room=False):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "speech": speech, "beat": beat,
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": leave_room, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def cast():
    player, npcs = main.fetch_characters(conn)
    by_id = {n["id"]: n for n in npcs}
    out = []
    for cid in (A, B, C, D):
        out.append(by_id.get(cid) or {"id": cid, "name": NAME[cid],
                                      "roles": [], "role_desc": "someone"})
    npcs2 = list(npcs)
    for n in out:
        if n["id"] not in {x["id"] for x in npcs2}:
            npcs2.append(n)
    return player, npcs2, {n["id"]: n for n in npcs2}


def reset(members=(A,)):
    ie._held_poses.clear()
    ie._pair_release_due.clear()
    ie._notes.clear()
    ie.clear_player_walk()   # P5: an accepted walk dies with its talk
    ie.clear_arrived()       # R-P4: ...and so does the remembered arrival
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    for c in (A, B, C, D):
        move_engine._write_both(c, R0)
        locations[c] = R0
    move_engine._write_both(pid, R0)
    locations[pid] = R0
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [("The Lord", "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    main.parley_requested_room = None
    ps.set_formal(False)


def lord_arm(cid):
    return hs.settle(conn, "arm", LORD, body(cid), True, NOW,
                     locations=locations, player_id=pid)


def lord_hand(cid):
    ie.begin_pose(conn, "hold_hands", [pid, cid], NOW, locations)


def arm_npc(offerer, answerer):
    return hs.settle(conn, "arm", body(offerer), body(answerer), True, NOW,
                     locations=locations, player_id=pid)


def turn(fake, winner_cid, reach=None, source="Come."):
    player, npcs, npc_dict = cast()
    winner = npc_dict[winner_cid]
    return parley_turn.resolve_turn(
        main, conn, fake, player, npcs, npc_dict, [player] + npcs, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text=source, trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach)


def run_tokens(tokens, addressee=None):
    player, npcs, _d = cast()
    out = {"addressee": addressee}
    res = main._execute_player_tokens(conn, player, npcs, tokens,
                                      de.now_abs(conn), out=out)
    return res, out


def alias_for(cid):
    player, npcs, npc_dict = cast()
    menu = deed_menu.build_deed_menu(
        conn, npc_dict[cid], [player] + npcs,
        parley_turn._session_for(main, player),
        locations=locations,
        # A talk WITH the lord: the same list the parley lane builds
        # (seek-trail: _destinations_for gained with_player).
        dests=main._destinations_for(conn, cid, with_player=True))
    return menu


reset()
_menu = alias_for(A)
AL = _menu["alias_of"]
cands = [p["id"] for p in (_menu.get("places") or [])
         if p["id"] != R0 and ie._first_step(conn, R0, p["id"]) is not None]
if not cands:
    print("SKIP: the attendant is offered no place she can walk to.")
    sys.exit(0)
P1 = cands[0]
P1_NAME = next(p.get("label") or p.get("name") or "there"
               for p in _menu["places"] if p["id"] == P1)


def A_reach(place=P1, name=P1_NAME, target=A, verb="walk"):
    return {"verb": verb, "target_cid": target, "target_name": NAME[target],
            "actor_cid": pid, "actor_name": "The Lord",
            "place_id": place, "place_name": name}


try:
    # =======================================================================
    print("\n--- F. vocabulary ---")
    # =======================================================================
    check("F1 walk is in NO *_WHATS list; the three stay equal",
          tuple(deed_menu.OFFER_WHATS) == tuple(ce.HANDSHAKE_WHATS)
          and set(dax._OFFER_WHATS) == set(ce.HANDSHAKE_WHATS)
          and "walk" not in ce.HANDSHAKE_WHATS)
    check("F2 the three deed lines exist and name the place",
          all(P1_NAME in ce.deed_line("walk", "A", "B", o, P1_NAME)
              for o in ("offered", "accepted", "declined")))

    # =======================================================================
    print("\n--- A. lord -> NPC ---")
    # =======================================================================
    check("A0 walk is a BODY MOVE; two body moves on one line refuse the 2nd",
          main._is_body_move({"verb": "walk", "place_id": P1})
          and len(main._cap_turn_tokens(
              [{"verb": "sit", "station_id": "x"},
               {"verb": "walk", "place_id": P1}], {"id": pid})[0]) == 1)
    for hold_name, mk in (("arm", lord_arm), ("hands", lord_hand)):
        reset()
        mk(A)
        (beats, em, bact, reach, pc, verdicts, ls), out = run_tokens(
            [{"verb": "walk", "place_id": P1, "target_cid": A}])
        check(f"A1 [{hold_name}] a walk token in a hold with the addressed "
              f"arms the reach",
              (reach or {}).get("verb") == "walk"
              and reach.get("target_cid") == A
              and reach.get("place_id") == P1
              and reach.get("place_name"), str(reach))
        check(f"A1b [{hold_name}] ...pending verdict, nobody moved, no "
              f"walk_self",
              any(v.get("outcome") == "pending" and v.get("verb") == "walk"
                  for v in verdicts)
              and locations.get(pid) == R0 and locations.get(A) == R0
              and not out.get("walk_self"))
        reach["actor_cid"], reach["actor_name"] = pid, "The Lord"
        # ---- accept
        main.active_parley_members = {pid, A}
        t = turn(_Fake(structured(reply="accept", speech="Gladly.")), A,
                 reach=dict(reach))
        wt = t.get("walk_together") or {}
        check(f"A2 [{hold_name}] her accept carries walk_together "
              f"(place, name, with)",
              wt.get("place_id") == P1 and wt.get("with") == [A]
              and wt.get("place_name"), str(wt))
        check(f"A2b [{hold_name}] ...the hold stands and the server moved no "
              f"one",
              ie.walking_hold_partners(A) == [pid]
              and locations.get(A) == R0 and locations.get(pid) == R0)
        check(f"A2c [{hold_name}] ...a done deed line naming the place",
              any(d.get("style") == "done" and P1_NAME in (d.get("text") or "")
                  for d in t.get("deeds") or []),
              str(t.get("deeds")))
        # ---- decline
        reset()
        mk(A)
        main.active_parley_members = {pid, A}
        t = turn(_Fake(structured(reply="decline", speech="Not now.")), A,
                 reach=dict(reach))
        check(f"A3 [{hold_name}] her decline: no walk_together, hold kept, "
              f"nobody moved",
              not t.get("walk_together")
              and ie.walking_hold_partners(A) == [pid]
              and locations.get(A) == R0 and locations.get(pid) == R0)
        check(f"A3b [{hold_name}] ...a declined line (the hold is kept)",
              any(d.get("style") == "declined"
                  for d in t.get("deeds") or []), str(t.get("deeds")))

    # no hold / same room / a point / hold with someone not addressed
    reset()
    (_b, _e, _ba, reach, _pc, verdicts, _ls), out = run_tokens(
        [{"verb": "walk", "place_id": P1, "target_cid": A}])
    check("A4 no hold: walk_self carries the place, no reach, server moves "
          "no one",
          reach is None and (out.get("walk_self") or {}).get("place_id") == P1
          and locations.get(pid) == R0)
    reset()
    lord_arm(A)
    (_b, _e, _ba, reach, _pc, _v, _ls), out = run_tokens(
        [{"verb": "walk", "place_id": R0, "target_cid": A}])
    check("A5 a hold but the SAME room: walk_self, no offer",
          reach is None and (out.get("walk_self") or {}).get("place_id") == R0)
    reset()
    lord_arm(A)
    (_b, _e, _ba, reach, _pc, _v, _ls), out = run_tokens(
        [{"verb": "walk", "point": {"x": 1.0, "y": 2.0}, "target_cid": A}])
    check("A5b a hold and a POINT: walk_self with the point, no offer",
          reach is None and (out.get("walk_self") or {}).get("point")
          == {"x": 1.0, "y": 2.0})
    reset(members=(A, B))
    lord_arm(A)
    (_b, _e, _ba, reach, _pc, _v, _ls), out = run_tokens(
        [{"verb": "walk", "place_id": P1}], addressee=B)
    check("A6 a hold with A but the line is for B: walk_self, no offer",
          reach is None and (out.get("walk_self") or {}).get("place_id") == P1)
    reset(members=(A, B))
    lord_arm(A)
    (_b, _e, _ba, reach, _pc, _v, _ls), out = run_tokens(
        [{"verb": "walk", "place_id": P1}], addressee=A)
    check("A7 ...and the addressee (req.addressee) names her: the offer",
          (reach or {}).get("target_cid") == A and not out.get("walk_self"))

    # =======================================================================
    print("\n--- B. NPC -> lord ---")
    # =======================================================================
    for hold_name, mk in (("arm", lord_arm), ("hands", lord_hand)):
        for how, acts in (
                ("go", [{"verb": "go", "target": AL[P1]}]),
                ("lead", [{"verb": "lead", "target": AL[P1]}])):
            reset()
            mk(A)
            t = turn(_Fake(structured(acts=acts,
                                      speech="Shall we go there?")), A)
            co = t.get("contact_offer") or {}
            check(f"B1 [{hold_name}/{how}] her go on his hold is a walk "
                  f"OFFER (verb walk, place)",
                  co.get("verb") == "walk" and co.get("from_cid") == A
                  and co.get("place_id") == P1 and co.get("place_name"),
                  str(co))
            check(f"B1b [{hold_name}/{how}] ...no leave, no lead chip, no "
                  f"goto, nobody moved, the hold stands",
                  not t.get("leave_room") and not t.get("lead_request")
                  and not t.get("goto")
                  and not (ie._notes.get(A) or {}).get("goto")
                  and A in main.active_parley_members
                  and locations.get(A) == R0
                  and ie.walking_hold_partners(A) == [pid])
    # ...with the lord's outstanding request in hand
    reset()
    lord_arm(A)
    main.parley_requested_room = {"id": P1, "name": P1_NAME}
    t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                              speech="Aye, this way.")), A)
    check("B2 the lord's outstanding request does not turn her go into a "
          "lead chip: still the walk offer",
          (t.get("contact_offer") or {}).get("verb") == "walk"
          and not t.get("lead_request"), str(t.get("contact_offer")))
    reset()
    lord_arm(A)
    main.parley_requested_room = {"id": P1, "name": P1_NAME}
    t = turn(_Fake(structured(acts=[{"verb": "lead", "target": AL[P1]}],
                              speech="Come.")), A)
    check("B2b ...even a lead with the request in hand (the guard wins)",
          (t.get("contact_offer") or {}).get("verb") == "walk"
          and not t.get("lead_request"))
    main.parley_requested_room = None
    # not on his hold: SOLO_BARE_GO unchanged
    reset()
    t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                              speech="I will see to it.")), A)
    check("B3 NOT in a hold: a bare go is still her own walk (no offer)",
          not t.get("contact_offer") and A not in main.active_parley_members)
    # formal sitting
    reset()
    lord_arm(A)
    ps.set_formal(True, chair_id=A, ev_id="evc_probe", ends_abs=0,
                  seated=(A,), room_id=R0)
    t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                              speech="Shall we adjourn?")), A)
    ps.set_formal(False)
    check("B4 a formal sitting never makes a walk offer from a go",
          not t.get("contact_offer") and locations.get(A) == R0
          and A in main.active_parley_members)
    # the lord's take / decline
    for hold_name, mk in (("arm", lord_arm), ("hands", lord_hand)):
        reset()
        mk(A)
        main._pending_reach["offer"] = {
            "verb": "walk", "from_cid": A, "from_name": NAME[A],
            "place_id": P1, "place_name": P1_NAME}
        (_b, _e, _ba, _r, _pc, verdicts, _ls), out = run_tokens(
            [{"verb": "take", "target_cid": A}])
        wt = out.get("walk_together") or {}
        check(f"B5 [{hold_name}] his take: walk_together in THAT response",
              wt.get("place_id") == P1 and wt.get("with") == [A], str(wt))
        check(f"B5b [{hold_name}] ...accepted verdict, hold stands, nobody "
              f"moved, the offer spent",
              any(v.get("outcome") == "accepted" and v.get("verb") == "walk"
                  for v in verdicts)
              and ie.walking_hold_partners(A) == [pid]
              and locations.get(pid) == R0
              and main._pending_reach["offer"] is None)
        reset()
        mk(A)
        main._pending_reach["offer"] = {
            "verb": "walk", "from_cid": A, "from_name": NAME[A],
            "place_id": P1, "place_name": P1_NAME}
        (_b, _e, _ba, _r, _pc, verdicts, _ls), out = run_tokens(
            [{"verb": "decline", "target_cid": A}])
        check(f"B6 [{hold_name}] his decline: no walk_together, a refused "
              f"verdict, the hold kept, nobody moved",
              not out.get("walk_together")
              and any(v.get("outcome") == "refused" for v in verdicts)
              and ie.walking_hold_partners(A) == [pid]
              and locations.get(pid) == R0 and locations.get(A) == R0)
    # lapse line for an unanswered walk offer
    reset()
    lord_arm(A)
    main._pending_reach["offer"] = {
        "verb": "walk", "from_cid": A, "from_name": NAME[A],
        "place_id": P1, "place_name": P1_NAME}
    player, npcs, _d = cast()
    beat, verdict = main._lapse_pending_reach(player, npcs)
    check("B7 an unanswered walk offer lapses with a walk line; hold kept",
          P1_NAME in (beat or "") and ie.walking_hold_partners(A) == [pid],
          str(beat))

    # =======================================================================
    print("\n--- C. one pending slot ---")
    # =======================================================================
    reset()
    lord_arm(A)
    pend = {"verb": "hug", "from_cid": A, "from_name": NAME[A]}
    main._pending_reach["offer"] = dict(pend)
    t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                              speech="Shall we?")), A)
    check("C1 a walk offer is REFUSED while another offer is pending "
          "(the hug is not evicted; her go dropped, nobody moved)",
          not t.get("contact_offer")
          and main._pending_reach["offer"] == pend
          and locations.get(A) == R0 and A in main.active_parley_members
          and not (ie._notes.get(A) or {}).get("goto"))
    reset()
    lord_arm(A)
    t = turn(_Fake(structured(
        acts=[{"verb": "go", "target": AL[P1]}], speech="Shall we?")), A)
    check("C2 with the slot free, the same go raises the offer",
          (t.get("contact_offer") or {}).get("verb") == "walk")

    # =======================================================================
    print("\n--- D. NPC -> NPC inside the lord's parley ---")
    # =======================================================================
    for who, (first, second) in (("leader proposes", (A, B)),
                                 ("follower proposes", (B, A))):
        # `first` offered the arm (so `second` follows `first`); A proposes.
        reset(members=(A, B))
        arm_npc(first, second)
        t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                                  speech="Shall we walk there?")), A)
        sess = parley_turn._session_for(main, cast()[0])
        off = hs._offers(sess).get(B) or {}
        check(f"D1 [{who}] her go waits on B's own turn as a walk offer "
              f"(place carried), nobody moves, no contact_offer for the lord",
              off.get("verb") == "walk" and off.get("place_id") == P1
              and not t.get("contact_offer")
              and locations.get(A) == R0 and locations.get(B) == R0
              and not (ie._notes.get(A) or {}).get("goto"), str(off))
        # B declines
        t2 = turn(_Fake(structured(reply="decline", speech="Not yet.")), B)
        check(f"D2 [{who}] B declines: nobody moves, hold kept, a declined "
              f"line",
              not (ie._notes.get(A) or {}).get("goto")
              and not (ie._notes.get(B) or {}).get("goto")
              and locations.get(A) == R0 and locations.get(B) == R0
              and ie.walking_hold_partners(A) == [B]
              and any(d.get("style") == "declined"
                      for d in t2.get("deeds") or []))
        # again, and B accepts
        reset(members=(A, B))
        arm_npc(first, second)
        turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                              speech="Shall we walk there?")), A)
        t3 = turn(_Fake(structured(reply="accept", speech="Gladly.")), B)
        gA = (ie._notes.get(A) or {}).get("goto") or {}
        check(f"D3 [{who}] B accepts: the PROPOSER's goto (walk_together) "
              f"to the place; B has none",
              gA.get("purpose") == "walk_together" and gA.get("dest") == P1
              and not (ie._notes.get(B) or {}).get("goto"), str(gA))
        fB = (ie._notes.get(B) or {}).get("follow") or {}
        check(f"D3b [{who}] ...B's note names A (the walker leads), abreast",
              fB.get("t_cid") == A and fB.get("abreast"), str(fB))
        check(f"D3c [{who}] ...a done line names the place",
              any(d.get("style") == "done" and P1_NAME in (d.get("text") or "")
                  for d in t3.get("deeds") or []))
        ie._parley_members = lambda: {A, B}
        roster2 = de._load_roster(conn, fort)
        together = True
        for _ in range(16):
            n = tick()
            ie._advance_gotos(conn, fort, locations, roster2, pid, [], n)
            ie._advance_follows(conn, fort, locations, roster2, pid, [], n)
            together = together and locations.get(A) == locations.get(B)
            if locations.get(A) == P1:
                break
        ie._parley_members = _orig["parley"]
        check(f"D4 [{who}] they walked it together, in a parley, and arrived "
              f"held",
              together and locations.get(A) == P1 == locations.get(B)
              and ie.walking_hold_partners(A) == [B],
              f"A={locations.get(A)} B={locations.get(B)}")
    # hand in hand NPC<->NPC: the carry reads _held_poses
    reset(members=(A, B))
    ie.begin_pose(conn, "hold_hands", [A, B], NOW, locations)
    turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P1]}],
                          speech="Come.")), A)
    turn(_Fake(structured(reply="accept", speech="Aye.")), B)
    ie._parley_members = lambda: {A, B}
    roster2 = de._load_roster(conn, fort)
    for _ in range(16):
        n = tick()
        ie._advance_gotos(conn, fort, locations, roster2, pid, [], n)
        if locations.get(A) == P1:
            break
    ie._parley_members = _orig["parley"]
    check("D5 hand in hand NPC<->NPC: proposer's goto carries her; both "
          "arrive, still held",
          locations.get(A) == P1 == locations.get(B)
          and ie.walking_hold_verb(A) == "hold_hands")

    # =======================================================================
    print("\n--- E. the background scene ---")
    # =======================================================================
    SA = {"cid": A, "name": NAME[A]}
    SB = {"cid": B, "name": NAME[B]}

    def new_scene():
        ps.release_background()
        npc_scene._scene = None
        reset(members=())
        main.active_parley_members = set()
        locations[pid] = "probe_lord_elsewhere"
        ok = npc_scene.open_scene(conn, fort, SA, SB, R0, NOW, opening=None,
                                  reason="probe", tone=None,
                                  locations=locations, max_turns=15)
        assert ok, "the probe's scene did not open"
        return npc_scene.live()

    for who, (first, second) in (("leader proposes", (A, B)),
                                 ("follower proposes", (B, A))):
        sc = new_scene()
        arm_npc(first, second)
        prop = {"by": A, "to": P1, "name": P1_NAME, "turn": 0}
        res = npc_scene._begin_walk(conn, fort, sc, prop, locations, pid,
                                    _clock["n"])
        gA = (ie._notes.get(A) or {}).get("goto") or {}
        check(f"E1 [{who}] a held pair's scene walk is ONE goto (the "
              f"proposer's, scene_walk) - the partner has none",
              res == "scene:walk" and gA.get("purpose") == "scene_walk"
              and not (ie._notes.get(B) or {}).get("goto"), str(res))
        fB = (ie._notes.get(B) or {}).get("follow") or {}
        check(f"E1b [{who}] ...her hold names the walker",
              fB.get("t_cid") == A, str(fB))
        arrived = False
        together = True
        roster2 = de._load_roster(conn, fort)
        for _ in range(24):
            n = tick()
            ie._advance_gotos(conn, fort, locations, roster2, pid, [], n)
            ie._advance_follows(conn, fort, locations, roster2, pid, [], n)
            together = together and locations.get(A) == locations.get(B)
            if npc_scene.live() is not None and (npc_scene.live() or {}).get(
                    "walk"):
                npc_scene._walk_tick(conn, npc_scene.live(), locations, pid, n)
            if (npc_scene.live() or {}).get("walk") is None:
                arrived = True
                break
        check(f"E2 [{who}] the tick accepted the carried follower (no goto "
              f"of her own) and they ARRIVED together",
              arrived and together and locations.get(A) == P1
              == locations.get(B)
              and (npc_scene.live() or {}).get("room") == P1,
              f"A={locations.get(A)} B={locations.get(B)} "
              f"live={bool(npc_scene.live())}")
        check(f"E3 [{who}] the hold survives the walk",
              ie.walking_hold_partners(A) == [B])
        npc_scene.close("probe done")
    # an unheld pair keeps its two gotos
    sc = new_scene()
    prop = {"by": A, "to": P1, "name": P1_NAME, "turn": 0}
    res = npc_scene._begin_walk(conn, fort, sc, prop, locations, pid,
                                    _clock["n"])
    check("E4 an UNHELD pair: two gotos as ever",
          res == "scene:walk"
          and (ie._notes.get(A) or {}).get("goto", {}).get("purpose")
          == "scene_walk"
          and (ie._notes.get(B) or {}).get("goto", {}).get("purpose")
          == "scene_walk")
    npc_scene.close("probe done")
    npc_scene._scene = None
    ps.release_background()

    # =======================================================================
    print("\n--- G. bugs-1124 P4: a walk she is already part of ---")
    # =======================================================================
    P2 = next((c for c in cands[1:] if c != P1), None)
    if P2 is None:
        print("SKIP G: only one reachable place.")
    else:
        reset()
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations, NOW)
        ws = ie.walk_state_of(A)
        check("G1 walk_state_of reads the live lead (lane, dest, escort)",
              ws and ws["lane"] == "lead" and ws["dest"] == P1
              and ws["escort"] and ws["partner"] == pid, str(ws))
        t = turn(_Fake(structured(acts=[{"verb": "lead", "target": AL[P2]}],
                                  speech="Come, this way.")), A)
        check("G2 lead active -> an UNPROMPTED lead to another room is refused "
              "(no lead chip, no goto)",
              not t.get("lead_request") and not t.get("goto"), str(t.get("goto")))
        check("G2b ...and her live lead still goes to the first room",
              ((ie.lead_info(A) or {}).get("dest")) == P1)
        main.parley_requested_room = {"id": P2, "name": P2}
        try:
            t = turn(_Fake(structured(acts=[{"verb": "lead", "target": AL[P2]}],
                                      speech="As you wish.")), A)
        finally:
            main.parley_requested_room = None
        check("G3 the lord's own request for another room SUPERSEDES: the lead "
              "chip for the new room is raised",
              bool(t.get("lead_request"))
              and (t.get("goto") or {}).get("room_id") == P2, str(t.get("goto")))
        reset()
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations, NOW)
        l = ie._note(A).pop("lead")
        ie._note(A)["lead_arrived"] = l
        check("G4 lead_arrived is a lane, a leader, spoken for, not league-picked",
              (ie.walk_state_of(A) or {}).get("lane") == "lead_arrived"
              and A in ie.active_leaders() and A in ie.spoken_for_cids())
        reset()
        check("G5 no lane -> None; a goto reads as goto, not escort",
              ie.walk_state_of(A) is None)
        ie._note(A)["goto"] = {"dest": P1, "dest_name": P1_NAME}
        check("G5b goto lane", (ie.walk_state_of(A) or {}).get("lane") == "goto"
              and not ie.walk_state_of(A)["escort"])
        import dialogue_dynamic_prompts as _ddp
        _g6 = _ddp.walk_line(ie.walk_state_of(A), "x")
        check("G6 a goto lane names its place in her walk line",
              bool(_g6) and P1_NAME in _g6)
        check("G6b a rider on the road gets no walk line",
              _ddp.walk_line(ie.walk_state_of(A), "x", on_road=True) == "")
        check("G6c no line with a hole where the place should be",
              _ddp.walk_line({"lane": "goto", "dest_name": ""}, "x") == "")

    # =======================================================================
    print("\n--- H. bugs-1124 review round 2, R-P4 ---")
    # =======================================================================
    def verbs_of(cid):
        return {((a.get("properties") or {}).get("verb") or {}).get("const")
                for a in deed_menu.act_variants(alias_for(cid))}

    if P2 is None:
        print("SKIP H: only one reachable place.")
    else:
        # H1 an unprompted go mid-walk must not fall through into a solo exit
        reset()
        ie._lord["cid"] = pid
        lord_hand(A)
        ie.set_player_walk(pid, P1, A)
        # The act menu no longer OFFERS 'go' mid-walk (H2c), so the gate is the
        # second line of defence: switch the narrowing off to prove it alone.
        _egw = ie.escort_walk_holds
        ie.escort_walk_holds = lambda cid, conn=None: False
        try:
            t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P2]}],
                                      speech="Let us away.",
                                      leave_room=True)), A)
        finally:
            ie.escort_walk_holds = _egw
        check("H1 unprompted go + leave_room mid-walk: dropped, no solo exit, "
              "the hold stands, she stays in the talk",
              not t.get("leave_room") and not t.get("lead_request")
              and not t.get("goto") and locations.get(A) == R0
              and pid in ie.walking_hold_partners(A)
              and A in main.active_parley_members,
              f"loc={locations.get(A)} t.leave={t.get('leave_room')}")
        # H2 arrival is remembered for the talk; a second walk is refused
        reset()
        ie._lord["cid"] = pid
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations, NOW)
        locations[A] = P1
        locations[pid] = P1
        ie._end_lead(conn, A, NOW, outcome="brought the lord there")
        ws = ie.walk_state_of(A)
        check("H2a once she has brought him there the talk remembers it: lane "
              "lead_arrived, dest named, escort",
              ws and ws["lane"] == "lead_arrived" and ws["dest"] == P1
              and ws["escort"] and ws["is_player"], str(ws))
        t = turn(_Fake(structured(acts=[{"verb": "lead", "target": AL[P2]}],
                                  speech="Now to the next.")), A)
        check("H2b a SECOND walk right after arriving is refused (no chip, no "
              "goto)", not t.get("lead_request") and not t.get("goto"),
              str(t.get("goto")))
        check("H2c 'lead' is not even OFFERED just after arriving (data, not a "
              "prose ban); her solo 'go' is (R3-P4 2)",
              "lead" not in verbs_of(A) and "go" in verbs_of(A)
              and alias_for(A).get("escort_walk"))
        main.parley_requested_room = {"id": P2, "name": P2}
        try:
            check("H2d ...his own request for another room lifts it",
                  not ie.escort_walk_holds(A))
            t = turn(_Fake(structured(acts=[{"verb": "lead", "target": AL[P2]}],
                                      speech="As you wish.")), A)
        finally:
            main.parley_requested_room = None
        check("H2e ...and the lead chip for the new room is raised, marked as "
              "answering his request",
              bool(t.get("lead_request"))
              and (t.get("lead_request") or {}).get("answers_request") is True
              and (t.get("goto") or {}).get("room_id") == P2, str(t.get("goto")))
        ie.release_room_waiters(conn, "probe", locations)
        check("H2f the talk closing clears the remembered arrival",
              ie.walk_state_of(A) is None)
        # H3 a new lead by ANOTHER soul ends the first (one walk with the lord)
        reset(members=(A, B))
        ie._lord["cid"] = pid
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations, NOW)
        ie.set_player_walk(pid, P1, C)
        ie._begin_lead(conn, fort, B, NAME[B], P2, P2, pid, locations, NOW)
        check("H3 B leading the lord supersedes A's lead and his walk record",
              not (ie._notes.get(A) or {}).get("lead")
              and (ie._notes.get(B) or {}).get("lead")
              and ie.player_walk() is None)
        # H4 the summoned lane only once she ACCEPTED and walks
        from db import errand_engine as ee
        reset()
        ie._lord["cid"] = pid
        rec = {"id": "probe_err", "kind": "fetch", "fort": fort, "actor": B,
               "actor_name": NAME[B], "principal": pid,
               "principal_name": "The Lord", "target": A,
               "target_name": NAME[A], "stage": "summon"}
        ee._errands[rec["id"]] = rec
        ie._note(A)["summons"] = {"errand_id": rec["id"], "page_cid": B,
                                  "principal_cid": pid,
                                  "principal_name": "The Lord", "line": "x",
                                  "asked_min": NOW}
        check("H4a a PENDING summons note is no walk (she has not said yes)",
              ie.walk_state_of(A) is None)
        ie._note(A).pop("summons", None)
        ie._note(A)["follow"] = {"t_cid": B, "reason": "summons",
                                 "is_player": False}
        locations[A] = R1          # on her way: not yet in the principal's room
        ws = ie.walk_state_of(A)
        check("H4b accepted and walking behind the page: lane summoned, the "
              "errand's principal, is_player = the lord",
              ws and ws["lane"] == "summoned" and ws["partner"] == pid
              and ws["is_player"] and not ws["escort"], str(ws))
        rec["principal"] = C                       # summoned by another soul
        ws = ie.walk_state_of(A)
        check("H4c summoned by another soul: is_player False",
              ws and ws["lane"] == "summoned" and ws["partner"] == C
              and not ws["is_player"], str(ws))
        rec["principal"] = pid
        locations[A] = R0          # in his room before the errand's pump ends it
        ws = ie.walk_state_of(A)
        check("H4d already in the principal's room: not 'on her way' (lane "
              "summons_arrived, no escort)",
              ws and ws["lane"] == "summons_arrived" and ws["partner"] == pid
              and not ws["escort"], str(ws))
        ee._errands.pop(rec["id"], None)
        ie._note(A).pop("follow", None)
        ie.mark_arrived(A, R0, "", pid, now_min=NOW, why="summons")
        ws = ie.walk_state_of(A)
        check("H4e her summons arrival remembered for the talk: lane "
              "summons_arrived, never lead_arrived",
              ws and ws["lane"] == "summons_arrived" and not ws["escort"], str(ws))
        # afk-1129 rev1: brought before a lord standing alone (no talk yet),
        # the arrival holds until she or he leaves the room
        _mem_h4 = set(main.active_parley_members)
        main.active_parley_members = {pid}
        ws = ie.walk_state_of(A)
        check("H4f a summons arrival outlives her not being in a talk yet",
              ws and ws["lane"] == "summons_arrived", str(ws))
        locations[pid] = R1
        ws = ie.walk_state_of(A)
        check("H4g ...and lapses once the lord leaves the room",
              not ws or ws.get("lane") != "summons_arrived", str(ws))
        locations[pid] = R0
        main.active_parley_members = _mem_h4
        ie.clear_arrived(A)
        # H5 a bare hand-in-hand reads as a walk; NPC<->NPC pairs too
        reset()
        ie._lord["cid"] = pid
        lord_hand(A)
        ws = ie.walk_state_of(A)
        check("H5a a bare hand-in-hand with the lord: walk_together, escort, "
              "no place named", ws and ws["lane"] == "walk_together"
              and ws["escort"] and ws["is_player"] and not ws["dest"], str(ws))
        reset(members=(B, C))
        ie.begin_pose(conn, "hold_hands", [B, C], NOW, locations)
        check("H5b NPC<->NPC begin_walk_together: the proposer's goto reads as "
              "walk_together to the place, not escort",
              ie.begin_walk_together(conn, B, NAME[B], C, NAME[C], P1,
                                     P1_NAME, locations, NOW) == "goto:begin"
              and (ie.walk_state_of(B) or {}).get("lane") == "walk_together"
              and ie.walk_state_of(B)["partner"] == C
              and ie.walk_state_of(B)["dest"] == P1
              and not ie.walk_state_of(B)["escort"]
              and (ie.walk_state_of(C) or {}).get("lane") == "walk_together"
              and ie.walk_state_of(C)["partner"] == B)
    # =======================================================================
    print("\n--- I. bugs-1124 round 3, R3-P4 ---")
    # =======================================================================
    def arrive(cid=A, now=None):
        """She leads the lord to P1 and arrives (the remembered arrival)."""
        reset()
        ie._lord["cid"] = pid
        ie._begin_lead(conn, fort, cid, NAME[cid], P1, P1_NAME, pid,
                       locations, NOW)
        locations[cid] = P1
        locations[pid] = P1
        ie._end_lead(conn, cid, now or NOW, outcome="brought the lord there")

    def prompt_of(fake):
        return " ".join(str(m.get("content")) for c in fake.calls
                        for m in (c.get("messages") or []))

    if P2 is None:
        print("SKIP I: only one reachable place.")
    else:
        # I1 arrival, THEN a hold: the hold is her walk now (not lead_arrived)
        arrive()
        lord_hand(A)
        ws = ie.walk_state_of(A)
        check("I1a arrived, then he took her hand: the hold clears the arrival "
              "and reads walk_together (no place)",
              A not in ie._arrived and ws and ws["lane"] == "walk_together"
              and not ws["dest"] and ws["is_player"], str(ws))
        # The walk's OWN hold standing as they arrive (a walk-together's
        # arrival) reads ARRIVED; only a hold taken AFTER it (I1a) outranks it
        # (r3 reviews reconciled: mark_arrived snapshots what she held).
        ie.mark_arrived(A, P1, P1_NAME, pid, now_min=NOW)
        ws = ie.walk_state_of(A)
        check("I1b arrived WITH the hold she walked in: lane lead_arrived",
              ws and ws["lane"] == "lead_arrived" and ws["dest"] == P1, str(ws))
        ie.clear_arrived(A)
        check("I1c a bare hold (no arrival) is no walk to a place: "
              "escort_walk_holds False", not ie.escort_walk_holds(A))
        arrive()
        ie._note(A)["follow"] = {"t_cid": pid, "is_player": True,
                                 "reason": None, "abreast": False}
        ws = ie.walk_state_of(A)
        check("I1d arrived, then she fell in behind him: lane follow",
              ws and ws["lane"] == "follow", str(ws))
        # I2 the arrival lapses after a short span
        arrive()
        ie._clock["min"] = NOW + 5
        check("I2a the arrival lives within its span",
              (ie.walk_state_of(A) or {}).get("lane") == "lead_arrived")
        ie._clock["min"] = NOW + ie.ARRIVED_LAPSE_MIN + 1
        check("I2b ...and lapses after 30 game minutes",
              ie.walk_state_of(A) is None and not ie.escort_walk_holds(A))
        # She stands in P1 now: her menu's aliases are P1's, not R0's (the
        # aliases are dealt over the sorted place set, which a move changes —
        # the stale R0 alias named another room once the testbed changed).
        _al_p1 = alias_for(A)["alias_of"]
        _to_i2 = P2 if P2 in _al_p1 else next(
            (r for r in _al_p1 if r not in (P1, R0)), None)
        t = turn(_Fake(structured(acts=[{"verb": "lead",
                                          "target": _al_p1.get(_to_i2)}],
                                  speech="Now to the next.")), A)
        check("I2c ...she may propose a walk again then",
              _to_i2 is not None and bool(t.get("lead_request")) and
              (t.get("goto") or {}).get("room_id") == _to_i2, str(t.get("goto")))
        ie._clock["min"] = 0
        # I3 her own solo go / own walk after arriving is allowed
        arrive()
        t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P2]}],
                                  speech="I must be going.")), A)
        check("I3a a SOLO go after arriving is allowed (a goto, no lead chip)",
              not t.get("lead_request")
              and ((t.get("goto") or {}).get("room_id") == P2
                   or bool(t.get("leave_room"))), str(t))
        check("I3b ...and her own walk lapses the remembered arrival",
              (ie.walk_state_of(A) or {}).get("lane") != "lead_arrived")
        reset()
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations,
                       NOW)
        t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P2]}],
                                  speech="I must be going.")), A)
        check("I3c a SOLO go mid-lead is her own feet (no lead chip), while an "
              "unprompted LEAD to the same room stays refused (G2)",
              not t.get("lead_request")
              and ((t.get("goto") or {}).get("room_id") == P2
                   or bool(t.get("leave_room"))), str(t))
        # I4 WHERE YOUR FEET list stays (the [pN] aliases) while she escorts
        for label, setup in (
                ("arrived", lambda: arrive()),
                ("leading", lambda: (reset(), ie._begin_lead(
                    conn, fort, A, NAME[A], P1, P1_NAME, pid, locations,
                    NOW)))):
            setup()
            fk = _Fake(structured(speech="Mm."))
            turn(fk, A)
            pr = prompt_of(fk)
            check(f"I4 [{label}] WHERE YOUR FEET CAN TAKE YOU is printed with "
                  f"[pN] ids", "WHERE YOUR FEET CAN TAKE YOU" in pr
                  and " [p" in pr)
        arrive()
        check("I4c ...with 'command' still carrying a place (aliases printed)",
              any(a.get("properties", {}).get("place")
                  for a in deed_menu.act_variants(dict(alias_for(A), command_targets=[B]))
                  if ((a.get("properties") or {}).get("verb") or {})
                  .get("const") == "command"))
        # I5 'unfollow' only with a follow tail
        reset()
        check("I5a no tail: 'unfollow' is not offered",
              "unfollow" not in verbs_of(A))
        ie._note(A)["follow"] = {"t_cid": pid, "is_player": True,
                                 "reason": None, "abreast": False}
        check("I5b a tail: 'unfollow' is offered", "unfollow" in verbs_of(A))
        # I6 leading_dest of the lord's walk is HER partner's, no bystander's
        reset()
        lord_hand(A)
        ie.set_player_walk(pid, P1, A)
        check("I6 a bystander is not stopped from going to that room",
              alias_for(A).get("leading_dest") == P1
              and alias_for(B).get("leading_dest") is None)
        # I7 the lord's cid before the first pump: the turn's own entry point
        # stamps it in memory (no mid-turn Kuzu read on the shared connection)
        reset()
        lord_hand(A)
        ie._lord["cid"] = None
        turn(_Fake(structured(acts=[], speech="Yes.")), A)
        ws = ie.walk_state_of(A)
        check("I7 _lord['cid'] None before a turn: the turn stamps it, and a "
              "bare hold with the lord reads is_player / escort",
              ws and ws["is_player"] and ws["escort"], str(ws))
        ie._lord["cid"] = pid
        # I8 an NPC-NPC follow is no escort
        reset(members=(B, C))
        ie._note(B)["follow"] = {"t_cid": C, "is_player": False,
                                 "reason": None, "abreast": False}
        ws = ie.walk_state_of(B)
        check("I8 an NPC following an NPC: lane follow, escort False",
              ws and ws["lane"] == "follow" and not ws["escort"], str(ws))
        # I9 (#26): plain lead + unoffered act / bare leave_room must not depart solo
        reset()
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations, NOW)
        t = turn(_Fake(structured(acts=[{"verb": "lead.target = p2"}],
                                  speech="Come with me.", leave_room=True)), A)
        check("I9a plain lead + dropped catch-all act + leave_room: does not depart solo",
              not t.get("leave_room") and ie.leading_target(A)
              and A in main.active_parley_members and locations.get(A) == R0, str(t))
        t = turn(_Fake(structured(acts=[], speech="This way.", leave_room=True)), A)
        check("I9b plain lead + bare leave_room: does not depart solo",
              not t.get("leave_room") and ie.leading_target(A)
              and A in main.active_parley_members, str(t))
        arrive()
        t = turn(_Fake(structured(acts=[], speech="Farewell.", leave_room=True)), A)
        check("I9c NEGATIVE: lead_arrived + bare leave_room still departs",
              bool(t.get("leave_room")) or A not in main.active_parley_members, str(t))
        reset()
        ie._begin_lead(conn, fort, A, NAME[A], P1, P1_NAME, pid, locations, NOW)
        t = turn(_Fake(structured(acts=[{"verb": "go", "target": AL[P2]}],
                                  speech="I must go alone.", leave_room=True)), A)
        check("I9d NEGATIVE: plain lead + solo go + leave_room still departs",
              bool(t.get("leave_room")) or A not in main.active_parley_members, str(t))
        # I9e/I9f (#26): prior-turn active follow + bare leave_room=True vs unfollow
        reset()
        t1 = turn(_Fake(structured(acts=[{"verb": "follow"}],
                                   speech="I will follow you, my lord.",
                                   leave_room=False)), A)
        check("I9e-1 follow Turn 1 arms player follow",
              ie.following_target(A) == pid and A in main.active_parley_members,
              f"following={ie.following_target(A)} t1={t1}")
        t2 = turn(_Fake(structured(acts=[], speech="Right behind you.",
                                   leave_room=True)), A)
        check("I9e-2 follow Turn 2 bare leave_room=True stays in parley and keeps following",
              not t2.get("leave_room") and ie.following_target(A) == pid
              and A in main.active_parley_members and locations.get(A) == R0,
              f"following={ie.following_target(A)} leave={t2.get('leave_room')}")
        t3 = turn(_Fake(structured(acts=[{"verb": "unfollow"}],
                                   speech="I shall leave you here.",
                                   leave_room=True)), A)
        check("I9f NEGATIVE: explicit unfollow + leave_room=True departs and drops follow",
              (bool(t3.get("leave_room")) or A not in main.active_parley_members)
              and ie.following_target(A) is None,
              f"following={ie.following_target(A)} leave={t3.get('leave_room')}")
finally:
    ie._door_allows = _orig["door"]
    ie._parley_members = _orig["parley"]
    main.fire_reckoning = _orig["reck"]
    main.generate_single_character_memory = _orig["mem"]
    try:
        ps.set_formal(False)
        ie._held_poses.clear()
        ie._pair_release_due.clear()
        ie._notes.clear()
        main.active_parley_members.clear()
        main._pending_reach["offer"] = None
    except Exception:
        pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
