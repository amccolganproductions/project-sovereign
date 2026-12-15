"""
WALKING HOLDS WALK - plans/walk-together.md, phase P1 (backend half).

THE LAW THIS PINS
-----------------
Two holds walk with the pair: arm-in-arm (an abreast follow note) and hand in
hand (a `_held_poses` entry). Every other hold stays stationary. P1 makes the
engine treat them as ONE thing - idle_engine.WALKING_HOLDS and
walking_holds_of / walking_hold_partners / walking_hold_verb - and makes them
survive what used to tear them:

  A. THE PREDICATE   both halves of either hold answer it; the roster says `hold`.
  B. HAND CROSSES    the lord's travel carries his hand partner over a door
                     (as it carries tails); a barred door ends the hold.
  C. _advance_poses  a walking hold whose pair stands in ONE room is re-stamped,
                     not broken; a parting still breaks it; a stationary hold
                     keeps today's break.
  D. NPC<->NPC ARM   the ANSWERER follows the OFFERER, abreast, reason "hold";
                     it survives a parley pulse; the leader may let go.
  E. THE CARRY       the leader's goto carries her in the SAME step ("both
                     halves agree": a stale/lagging note is not carried), a
                     door barred against either stops BOTH; walk_together is
                     exempt from the parley pause.
  F. NO EXPIRY (D5)  an arm walk does not lapse at its 240 min; a plain tail does.
  G. THE LEAGUE      both halves of a walking hold are spoken for.
  H. LAW 7           a parley close ends arm AND hands; a scene close ends the
                     pair's holds at once, or when the hour abed is up.
  I. PERSISTENCE     an NPC<->NPC arm in the open talk round-trips a save.
  J. BIND TABLE      hold_hands walk/leave are solo (tender), still end when
                     intimate; the stationary holds keep `ends`.
  M. THE PARTY MOVE  (bugs-1124 P2) THROUGH move_engine.move_player, schedule
                     pass and all: hand in hand and arm in arm cross a door,
                     the lord's own private door, and a stair, still held and
                     still talking; a pulse landing right after the lord's
                     write sees them together; a barred door still parts
                     them; place_player(carry=) carries too; a non-parley
                     tail passes his own private door (never a BAR); the
                     walk-together record rides a save with its hold.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe walking_hold_probe
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import bind_rules as br  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import handshake as hs  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import scene_company as sc_mod  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402
import parley_session as ps  # noqa: E402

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
if len(fit) < 6:
    print("SKIP: fewer than six enriched souls fit to speak.")
    sys.exit(0)
M = {m["cid"]: m for m in fit[:6]}
A, B, C, D, E, F = [m["cid"] for m in fit[:6]]
NAME = {c: M[c]["name"] for c in M}
locations = main.character_locations


def body(cid):
    return {"id": cid, "name": NAME.get(cid) or "someone", "roles": []}


LORD = {"id": pid, "name": "The Lord", "roles": ["Player"]}

_orig = {
    "door": ie._door_allows,
    "room_row": dl._room_row,
    "parley": ie._parley_members,
    "riders": ie._journey_riders,
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
}


def restore():
    ie._door_allows = _orig["door"]
    dl._room_row = _orig["room_row"]
    ie._parley_members = _orig["parley"]
    ie._journey_riders = _orig["riders"]
    main.fire_reckoning = _orig["reck"]
    main.generate_single_character_memory = _orig["mem"]


main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None

_clock = {"n": NOW}


def tick():
    _clock["n"] += 1
    ie._pulse_tick["n"] += 1
    return _clock["n"]


def reset(placed=None):
    """Clear every hold, note and member; place `placed` {cid: room}."""
    ie._held_poses.clear()
    ie._pair_release_due.clear()
    ie._notes.clear()
    main.active_parley_members.clear()
    for c in M:
        locations[c] = R0
    locations[pid] = R0
    for c, r in (placed or {}).items():
        locations[c] = r


def arm_npc(offerer, answerer):
    return hs.settle(conn, "arm", body(offerer), body(answerer), True, NOW,
                     locations=locations, player_id=pid)


try:
    # =======================================================================
    print("\n--- A. the predicate ---")
    # =======================================================================
    check("A0 WALKING_HOLDS is exactly arm + hold_hands",
          tuple(ie.WALKING_HOLDS) == ("arm", "hold_hands"))
    reset()
    ie.begin_pose(conn, "hold_hands", [pid, A], NOW, locations)
    check("A1 hand in hand: BOTH halves answer, with the verb",
          ie.walking_hold_partners(A) == [pid]
          and ie.walking_hold_partners(pid) == [A]
          and ie.walking_hold_verb(A) == "hold_hands")
    ie.end_pose(conn, A, NOW, reason="probe")
    ie.begin_pose(conn, "embrace", [pid, A], NOW, locations)
    check("A2 a stationary hold (embrace) is NOT a walking hold",
          ie.walking_hold_partners(A) == [] and ie.walking_hold_verb(A) is None)
    ie.end_pose(conn, A, NOW, reason="probe")
    r = hs.settle(conn, "arm", LORD, body(A), True, NOW,
                  locations=locations, player_id=pid)
    check("A3 the lord's arm: follower AND leader (the lord) answer",
          r.get("done") and ie.walking_hold_partners(A) == [pid]
          and ie.walking_hold_partners(pid) == [A]
          and ie.walking_hold_verb(pid) == "arm")
    rp = main.get_room_details()
    row = next((n for n in (rp.get("npcs") or []) if n.get("id") == A), None)
    check("A4 the roster carries `hold` = 'arm' for her",
          bool(row) and row.get("hold") == "arm")
    ie._end_follow(conn, A, NOW, note="probe")
    ie.begin_pose(conn, "hold_hands", [pid, A], NOW, locations)
    rp = main.get_room_details()
    row = next((n for n in (rp.get("npcs") or []) if n.get("id") == A), None)
    check("A5 ...and 'hold_hands' for a hand held; null when free",
          bool(row) and row.get("hold") == "hold_hands"
          and all(n.get("hold") is None for n in (rp.get("npcs") or [])
                  if n.get("id") != A))
    # the two-arm cap counts hands: lord holds A's hand and takes B's arm -> full
    # HARNESS (northwatchmoor, 2026-10-27): get_room_details() above runs the
    # room's resolver, which can walk a seated soul (B) back to his hall seat;
    # an arm is only taken from someone in the lord's room, so B is put back.
    locations[B] = locations[pid]
    hs.settle(conn, "arm", LORD, body(B), True, NOW,
              locations=locations, player_id=pid)
    check("A6 the lord's two walking partners (one hand, one arm) are counted "
          "by the cap's new count (2)",
          len(ie.walking_hold_partners(pid)) == 2)

    # =======================================================================
    print("\n--- K. the two-partner cap, hand side (P4) ---")
    # =======================================================================
    # (the lord now holds A's hand and B's arm: full)
    npcs_k = [body(c) for c in (A, B, C)]
    out_k = {}
    res_k = main._execute_player_tokens(
        conn, LORD, npcs_k,
        [{"verb": "offer", "what": "hold_hands", "target_cid": C}], NOW,
        out=out_k)
    ver_k = res_k[5] or []
    check("K1 a THIRD walking partner's hand is refused (full: hand + arm)",
          res_k[3] is None and any(
              v.get("outcome") == "impossible" and v.get("verb") == "hold_hands"
              for v in ver_k), f"reach={res_k[3]} verdicts={ver_k}")
    check("K2 ...with the no-hand-free line, not the arm's",
          any("hand free" in (v.get("line") or "") for v in ver_k))
    # an already-held partner is no third: the cap never blocks her
    out_k2 = {}
    res_k2 = main._execute_player_tokens(
        conn, LORD, npcs_k,
        [{"verb": "offer", "what": "hold_hands", "target_cid": A}], NOW,
        out=out_k2)
    check("K3 the cap names a THIRD soul only (A is already a partner)",
          not any("hand free" in (v.get("line") or "")
                  for v in (res_k2[5] or [])))
    # below the cap the offer is armed as ever
    ie._end_follow(conn, B, NOW, note="probe")
    out_k3 = {}
    res_k3 = main._execute_player_tokens(
        conn, LORD, npcs_k,
        [{"verb": "offer", "what": "hold_hands", "target_cid": C}], NOW,
        out=out_k3)
    check("K4 (control) with one partner free the hand offer arms a reach",
          res_k3[3] is not None and res_k3[3].get("verb") == "hold_hands",
          f"reach={res_k3[3]} verdicts={res_k3[5]}")


    # =======================================================================
    print("\n--- B. the hand crosses a door with the lord ---")
    # =======================================================================
    reset()
    ie.begin_pose(conn, "hold_hands", [pid, C], NOW, locations)
    main.active_parley_members.update([pid, C])
    dl._room_row = lambda *_a, **_k: None          # the lord owns no room here
    locations[pid] = R1                            # he has stepped through
    kept = main._move_parley_hook(R0, R1, "Room", [])
    check("B1 the hook carries her (a talk walks on)", kept is True)
    check("B2 ...she stands in his new room", locations.get(C) == R1)
    check("B3 ...still hand in hand", ie.walking_hold_verb(C) == "hold_hands"
          and ie.walking_hold_partners(pid) == [C])
    ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    check("B4 ...and the pulse keeps the hold (room re-stamped)",
          ie.walking_hold_verb(C) == "hold_hands"
          and ie._held_poses[C]["room"] == R1)
    # a bolt against her: she is left behind and the hold ends
    reset()
    ie.begin_pose(conn, "hold_hands", [pid, C], NOW, locations)
    main.active_parley_members.update([pid, C, D])
    locations[D] = R1                               # keeps the talk alive
    ie._door_allows = lambda c_, cid, room, n, loc: not (cid == C)
    locations[pid] = R1
    main._move_parley_hook(R0, R1, "Room", [])
    ie._door_allows = _orig["door"]
    check("B5 a door barred against her leaves her behind", locations.get(C) == R0)
    check("B6 ...and ends the hold (no hold across a wall)",
          ie.walking_hold_verb(C) is None and ie.walking_hold_verb(pid) is None)

    # =======================================================================
    print("\n--- C. _advance_poses ---")
    # =======================================================================
    reset()
    ie.begin_pose(conn, "hold_hands", [A, B], NOW, locations)
    locations[A] = R1
    locations[B] = R1
    ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    check("C1 hand in hand, both in one NEW room: kept, room re-stamped",
          ie.walking_hold_verb(A) == "hold_hands"
          and ie._held_poses[A]["room"] == R1 == ie._held_poses[B]["room"])
    locations[B] = R2
    ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    check("C2 ...a parting breaks it", ie.walking_hold_verb(A) is None)
    reset()
    ie.begin_pose(conn, "embrace", [A, B], NOW, locations)
    locations[A] = R1
    locations[B] = R1
    ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    check("C3 a STATIONARY hold keeps today's break even moved together",
          ie.pose_of(A) is None)
    reset()
    ie.begin_pose(conn, "hold_hands", [A, B], NOW, locations)
    locations[A] = R1
    locations[B] = R1
    ie._journey_riders = lambda: {A}
    ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    ie._journey_riders = _orig["riders"]
    check("C4 a journey still breaks a walking hold",
          ie.walking_hold_verb(A) is None)

    # =======================================================================
    print("\n--- D. NPC<->NPC arm ---")
    # =======================================================================
    reset()
    r = arm_npc(A, B)
    fB = (ie._notes.get(B) or {}).get("follow") or {}
    check("D1 the ANSWERER follows the OFFERER, abreast, reason 'hold'",
          r.get("done") is True and fB.get("t_cid") == A
          and fB.get("abreast") is True and fB.get("is_player") is False
          and fB.get("reason") == "hold"
          and not (ie._notes.get(A) or {}).get("follow"))
    check("D2 both halves answer the predicate",
          ie.walking_hold_partners(A) == [B]
          and ie.walking_hold_partners(B) == [A]
          and ie.walking_hold_verb(A) == "arm")
    ie._parley_members = lambda: {B}
    ie._advance_follows(conn, fort, locations, roster, pid, [], tick())
    check("D3 the note SURVIVES a pulse with her in a parley (reason hold)",
          bool((ie._notes.get(B) or {}).get("follow")))
    # control: the same pass still ends an ordinary NPC tail in a parley
    ie._begin_follow(conn, fort, D, NAME[D], {"cid": E, "name": NAME[E]},
                     locations, roster, pid, [], NOW, reason="probe",
                     on_lost="seek")
    check("D3a (control) an ordinary NPC tail armed", bool(
        (ie._notes.get(D) or {}).get("follow")))
    ie._parley_members = lambda: {D}
    ie._advance_follows(conn, fort, locations, roster, pid, [], tick())
    check("D3b (control) ...and the parley check still ends it",
          not (ie._notes.get(D) or {}).get("follow"))
    ie._parley_members = _orig["parley"]
    hs.release(conn, A, NOW, player_id=pid)
    check("D4 the LEADER can let go (today only the follower or the lord)",
          ie.walking_hold_partners(A) == [] and ie.walking_hold_partners(B) == [])
    arm_npc(A, B)
    hs.release(conn, B, NOW, player_id=pid)
    check("D5 ...and the follower still can", ie.walking_hold_partners(A) == [])

    # =======================================================================
    print("\n--- E. the carry ---")
    # =======================================================================
    ie._door_allows = lambda *_a, **_k: True       # deterministic doors

    def goto(cid, dest=R3, purpose=None):
        ie._begin_goto(conn, fort, cid, NAME[cid], dest, "the far room",
                       locations, NOW)
        g = (ie._notes.get(cid) or {}).get("goto")
        if g is not None and purpose:
            g["purpose"] = purpose
        return g

    def pulse():
        n = tick()
        ie._advance_gotos(conn, fort, locations, roster, pid, [], n)
        ie._advance_follows(conn, fort, locations, roster, pid, [], n)

    reset()
    arm_npc(A, B)
    g = goto(A)
    check("E0 the leader's goto armed", g is not None)
    together = True
    for _ in range(14):
        pulse()
        together = together and locations.get(A) == locations.get(B)
        if locations.get(A) == R3:
            break
    check("E1 the leader's goto carries her: together every step, arrived",
          together and locations.get(A) == R3 == locations.get(B),
          f"A={locations.get(A)} B={locations.get(B)}")
    check("E1b ...and her arm note is still alive (not lost on the road)",
          ie.walking_hold_verb(B) == "arm")

    reset()
    arm_npc(A, B)
    ie._notes[B]["follow"]["t_cid"] = C            # her note names ANOTHER
    goto(A)
    ie._advance_gotos(conn, fort, locations, roster, pid, [], tick())
    check("E2 BOTH HALVES MUST AGREE: a note naming someone else is not carried",
          locations.get(A) != R0 and locations.get(B) == R0)

    reset()
    arm_npc(A, B)
    locations[B] = R1                              # she lags one room behind
    goto(A, R3)
    ie._advance_gotos(conn, fort, locations, roster, pid, [], tick())
    check("E3 a lagging partner (not in his from-room) is not teleported",
          locations.get(B) == R1)

    reset()
    arm_npc(A, B)
    goto(A)
    step = ie._first_step(conn, R0, R3)
    ie._door_allows = lambda c_, cid, room, n, loc: not (cid == B and room == step)
    ie._advance_gotos(conn, fort, locations, roster, pid, [], tick())
    check("E4 a door barred against HER stops BOTH (the pair is not split)",
          locations.get(A) == R0 and locations.get(B) == R0
          and (ie._notes.get(A, {}).get("goto") or {}).get("stalls", 0) >= 1,
          f"A={locations.get(A)} B={locations.get(B)} step={step} "
          f"G={ie._notes.get(A, {}).get('goto')}")
    ie._door_allows = lambda *_a, **_k: True

    reset()
    arm_npc(A, B)
    goto(A)
    main.active_parley_members.update([pid, A, B])
    ie._parley_members = lambda: {A, B}
    pulse()
    check("E5 a parley member's ordinary goto is still parked",
          locations.get(A) == R0 and locations.get(B) == R0)
    (ie._notes[A]["goto"])["purpose"] = "walk_together"
    pulse()
    check("E5b ...but purpose walk_together is exempt, and carries her",
          locations.get(A) != R0 and locations.get(A) == locations.get(B))
    ie._parley_members = _orig["parley"]

    # hand in hand: a goto leader carries his hand partner too
    reset()
    ie.begin_pose(conn, "hold_hands", [A, B], NOW, locations)
    goto(A)
    for _ in range(14):
        pulse()
        ie._advance_poses(conn, fort, locations, roster, pid, [], _clock["n"])
        if locations.get(A) == R3:
            break
    check("E6 hand in hand is carried by the leader's goto and still held",
          locations.get(A) == R3 == locations.get(B)
          and ie.walking_hold_verb(A) == "hold_hands")
    ie._door_allows = _orig["door"]

    # =======================================================================
    print("\n--- F. a walking hold has no timer expiry (D5) ---")
    # =======================================================================
    reset()
    arm_npc(A, B)
    f = ie._notes[B]["follow"]
    f["started_min"] = NOW - 2000
    f["started_tick"] = ie._pulse_tick["n"] - 100000
    ie._advance_follows(conn, fort, locations, roster, pid, [], tick())
    check("F1 the arm note's max_min (240) does not drop her mid-walk",
          bool((ie._notes.get(B) or {}).get("follow")))
    ie._begin_follow(conn, fort, D, NAME[D], {"cid": E, "name": NAME[E]},
                     locations, roster, pid, [], NOW, reason="probe",
                     on_lost="seek", max_min=240)
    f = ie._notes[D]["follow"]
    f["started_min"] = NOW - 2000
    f["started_tick"] = ie._pulse_tick["n"] - 100000
    ie._advance_follows(conn, fort, locations, roster, pid, [], tick())
    check("F2 (control) a plain tail of the same age still lapses",
          not (ie._notes.get(D) or {}).get("follow"))

    # =======================================================================
    print("\n--- G. the league ---")
    # =======================================================================
    league = [(1.0, M[A], "w"), (1.0, M[B], "w")]

    def pick():
        return ie._league_pick(conn, league, set(), NOW, time.monotonic(),
                               set())

    reset()
    free = pick()
    check("G0 (control) with no hold the league deals one of them a turn",
          free[0] is not None, f"{free}")
    arm_npc(A, B)
    check("G1 an arm walk: BOTH halves (leader too) are spoken for",
          pick() == (None, None), f"{pick()}")
    reset()
    ie.begin_pose(conn, "hold_hands", [A, B], NOW, locations)
    check("G2 hand in hand: both are spoken for", pick() == (None, None))

    # =======================================================================
    print("\n--- H. LAW 7: a talk that ends releases every hold ---")
    # =======================================================================
    reset()
    main.active_parley_members.update([pid, A, B, D, C])
    hs.settle(conn, "arm", LORD, body(A), True, NOW,
              locations=locations, player_id=pid)
    ie.begin_pose(conn, "hold_hands", [pid, C], NOW, locations)
    arm_npc(B, D)
    for c in (E, F):
        locations[c] = R3
    arm_npc(E, F)                          # a pair elsewhere, in no talk of his
    check("H0 the stage: lord's arm + hand + an NPC<->NPC arm + a far arm",
          len(ie.walking_hold_partners(pid)) == 2
          and ie.walking_hold_partners(B) == [D]
          and ie.walking_hold_partners(E) == [F])
    main._clear_parley_state()
    check("H1 the parley close ends the lord's ARM (it used to survive)",
          ie.walking_hold_partners(A) == [])
    check("H2 ...and the lord's hand", ie.walking_hold_partners(C) == []
          and ie.walking_hold_partners(pid) == [])
    check("H3 ...and a member pair's NPC<->NPC arm",
          ie.walking_hold_partners(B) == [])
    check("H4 ...but an arm in another room's talk is not his to end",
          ie.walking_hold_partners(E) == [F])

    SA = {"cid": A, "name": NAME[A]}
    SB = {"cid": B, "name": NAME[B]}

    def new_scene():
        ps.release_background()
        npc_scene._scene = None
        reset({A: R0, B: R0})
        locations[pid] = "probe_lord_elsewhere"
        ok = npc_scene.open_scene(conn, fort, SA, SB, R0, NOW, opening=None,
                                  reason="probe", tone=None,
                                  locations=locations, max_turns=15)
        assert ok, "the probe's scene did not open"
        return npc_scene.live()

    sc = new_scene()
    arm_npc(A, B)
    npc_scene.close("probe: arm at once")
    check("H6 a scene close ends the pair's ARM at once",
          ie.walking_hold_partners(A) == [] and ie.walking_hold_partners(B) == [])
    sc = new_scene()
    ie.begin_pose(conn, "hold_hands", [A, B], NOW, locations)
    npc_scene.close("probe: hands at once")
    check("H7 ...and their hand in hand", ie.pose_of(A) is None)
    sc = new_scene()
    ie.begin_pose(conn, "embrace", [A, B], NOW, locations)
    sc["sess"].bed_rolled_with.add(B)
    npc_scene.close("probe: left abed")
    check("H8 a pair left ABED keeps the hold through the close",
          ie.pose_of(A) is not None)
    ie._advance_poses(conn, fort, locations, roster, pid, [], NOW + 59)
    check("H9 ...still held a minute before the hour is up",
          ie.pose_of(A) is not None)
    ie._advance_poses(conn, fort, locations, roster, pid, [], NOW + 61)
    check("H10 ...and released by the pulse when the hour is up",
          ie.pose_of(A) is None and not ie._pair_release_due)
    npc_scene._scene = None
    ps.release_background()

    # =======================================================================
    print("\n--- I. persistence ---")
    # =======================================================================
    reset({A: R0, B: R0, D: R0, C: R0})
    main.active_parley_members.update([pid, A, B, D])
    hs.settle(conn, "arm", LORD, body(A), True, NOW,
              locations=locations, player_id=pid)
    arm_npc(B, D)
    blob = sc_mod.snapshot_scene_company(
        player_room=R0, parley_members=main.active_parley_members,
        follow_notes=ie._notes, player_id=pid, now_min=NOW,
        character_locations=locations)
    parsed = json.loads(blob) if blob else {}
    fol = parsed.get("follow") or {}
    check("I1 the lord's arm is saved with its hold kind",
          (fol.get(A) or {}).get("abreast") is True
          and (fol.get(A) or {}).get("hold") == "arm")
    check("I2 an NPC<->NPC arm inside the talk is saved, naming its leader",
          (fol.get(D) or {}).get("t_cid") == B
          and (fol.get(D) or {}).get("hold") == "arm")
    blob_out = sc_mod.snapshot_scene_company(
        player_room=R0, parley_members={pid, A, D},
        follow_notes=ie._notes, player_id=pid, now_min=NOW,
        character_locations=locations)
    check("I3 an NPC<->NPC arm whose leader is NOT in the talk is not saved",
          D not in (json.loads(blob_out).get("follow") or {}))
    conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob})
    reset({A: R0, B: R0, D: R0})
    sc_mod.restore_into(
        conn, player_id=pid, player_room=R0, character_locations=locations,
        active_parley_members=main.active_parley_members,
        turns_since_last_speech=main.turns_since_last_speech,
        idle_engine=ie)
    fA = (ie._notes.get(A) or {}).get("follow") or {}
    fD = (ie._notes.get(D) or {}).get("follow") or {}
    check("I4 restore: the lord's arm comes back (his, abreast)",
          fA.get("is_player") is True and fA.get("abreast") is True
          and fA.get("t_cid") == pid)
    check("I5 restore: the NPC<->NPC arm comes back (hers, abreast, hold)",
          fD.get("t_cid") == B and fD.get("is_player") is False
          and fD.get("abreast") is True and fD.get("reason") == "hold",
          f"{fD}")
    conn.execute("MATCH (g:GameState) SET g.scene_company = ''")

    # =======================================================================
    print("\n--- J. the bind table ---")
    # =======================================================================
    check("J1 hold_hands walk/leave are solo (tender): the hold walks",
          br.rule("hold_hands", "walk")["effect"] == "solo"
          and br.rule("hold_hands", "leave")["effect"] == "solo")
    check("J2 ...but an intimate layer on hands still ends on a walk",
          br.rule("hold_hands", "walk", nature="intimate")["effect"] == "ends"
          and br.rule("hold_hands", "leave", nature="coupling")["effect"]
          == "ends")
    check("J3 the stationary holds keep their rows (walk/leave end them)",
          all(br.rule(v, c)["effect"] == "ends"
              for v in ("embrace", "kiss", "dance", "lie_beside")
              for c in ("walk", "leave")))
    check("J4 a strike ends hand in hand as ever",
          br.rule("hold_hands", "strike")["effect"] == "ends")

    # =======================================================================
    print("\n--- M. THE PARTY MOVE, through move_engine.move_player ---")
    # =======================================================================
    # The 11-24 report: the lord's write ran the schedule pass -> pump ->
    # _advance_poses BEFORE the hook carried Joan, the pass saw two rooms and
    # broke the hold ("location changed"), and the hook then left her
    # ("walked-off"). B tested the hook alone and never saw it.
    import move_engine as me
    _wb = me._write_both
    _dv = dl.door_verdict
    _rr = dl._room_row

    def walk(dest):
        """The lord's real walk: door law skipped (stubbed where a case needs
        it), the schedule pass ON - the pass that used to part them."""
        ev = []
        return me.move_player(dest, lock="none", validate_reach=False,
                              events=ev), ev

    def stage_hands(cid, room=R0):
        reset({cid: room})
        locations[pid] = room
        ie.begin_pose(conn, "hold_hands", [pid, cid], NOW, locations)
        main.active_parley_members.update([pid, cid])

    ie._door_allows = lambda *_a, **_k: True
    stage_hands(C)
    res, _ev = walk(R1)
    check("M1 hand in hand through a door (move_player, pass on): she crosses",
          locations.get(pid) == R1 and locations.get(C) == R1,
          f"lord={locations.get(pid)} C={locations.get(C)}")
    check("M1b ...still hand in hand, the stamp on the new room",
          ie.walking_hold_verb(C) == "hold_hands"
          and ie._held_poses.get(C, {}).get("room") == R1)
    check("M1c ...and the talk walks on (no walked-off)",
          res.get("parley_kept") is True and C in main.active_parley_members)
    ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    check("M1d ...and the next pulse keeps it", ie.walking_hold_verb(C) == "hold_hands")

    # A PULSE RACING THE MOVE: a pump that lands the instant the lord's edge is
    # written (a concurrent /api/idle/pulse) must find her beside him.
    def _wb_race(cid, node_id, old=me._UNSET):
        _wb(cid, node_id, old=old)
        if cid == pid:
            ie._advance_poses(conn, fort, locations, roster, pid, [], tick())
    stage_hands(C)
    me._write_both = _wb_race
    try:
        res, _ev = walk(R1)
    finally:
        me._write_both = _wb
    check("M2 a pulse racing the lord's write sees them together: still held",
          locations.get(C) == R1 and ie.walking_hold_verb(C) == "hold_hands"
          and res.get("parley_kept") is True)

    # ARM IN ARM (the lord's arm: an abreast tail)
    reset({A: R0})
    locations[pid] = R0
    main.active_parley_members.update([pid, A])
    hs.settle(conn, "arm", LORD, body(A), True, NOW,
              locations=locations, player_id=pid)
    res, _ev = walk(R1)
    check("M3 arm in arm through a door: she crosses, still on his arm",
          locations.get(A) == R1 and ie.walking_hold_verb(A) == "arm"
          and res.get("parley_kept") is True)

    def _verdict(kind, who_cid=D, room=R1):
        """door_verdict refusing `who_cid` at `room` with `kind`."""
        def _v(c_, who, room_id, now, locations=None, from_room=None):
            if who.get("id") == who_cid and room_id == room:
                return False, "refused", True, kind
            return _dv(c_, who, room_id, now, locations=locations,
                       from_room=from_room)
        return _v

    # HIS OWN PRIVATE DOOR: the door law refuses her, the lord owns the room
    ie._door_allows = lambda c_, cid, room, n, loc: cid != C
    dl.door_verdict = _verdict(dl.PRIVACY, C)

    def _rr_owned(c_, room_id):
        if room_id == R1:
            return {"blob": {"owner_cids": [pid]}, "name": "the probe's solar",
                    "type": "Room"}
        return _rr(c_, room_id)
    dl._room_row = _rr_owned
    stage_hands(C)
    res, _ev = walk(R1)
    check("M4 his OWN private room: she passes on his say-so, still held",
          locations.get(C) == R1 and ie.walking_hold_verb(C) == "hold_hands")
    dl._room_row = _rr
    dl.door_verdict = _dv
    # ...and a door barred against her in a room he does not own parts them
    stage_hands(C)
    main.active_parley_members.add(D)
    locations[D] = R1                     # keeps the talk alive past the door
    res, _ev = walk(R1)
    check("M5 a door barred against her (not his room) leaves her behind",
          locations.get(C) == R0 and ie.walking_hold_verb(C) is None
          and ie.walking_hold_verb(pid) is None)
    ie._door_allows = lambda *_a, **_k: True

    # A STAIR: two rooms on different storeys, one door apart
    stair = None
    for _r in chain + [x[0] for x in ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  -[:CONTAINS]->(r:LocationNode)
            WHERE b.type = 'Structure' AND r.type = 'Room'
            RETURN r.id ORDER BY r.id""", {"f": fort})]:
        from db import sneak_state as _ss
        _up = next((a for a in _ss._adjacent_rooms(conn, _r)
                    if me._crosses_floor(_r, a)), None)
        if _up:
            stair = (_r, _up)
            break
    if stair:
        stage_hands(C, stair[0])
        res, _ev = walk(stair[1])
        check("M6 hand in hand up a stair: she climbs with him, still held",
              locations.get(C) == stair[1]
              and ie.walking_hold_verb(C) == "hold_hands"
              and res.get("parley_kept") is True)
    else:
        print("SKIP M6: no stair leg in this fort")

    # place_player(carry=) - the instant hop (player_api) and the dev teleport
    stage_hands(C)
    ev = []
    me.place_player(R2, reason="probe", carry=ev)
    check("M7 place_player(carry=): the hand partner crosses with him, held",
          locations.get(pid) == R2 and locations.get(C) == R2
          and ie.walking_hold_verb(C) == "hold_hands")
    main.dev_teleport(R3, carry=1)
    check("M7b ...and so does the dev teleport when asked (?carry=1)",
          locations.get(pid) == R3 and locations.get(C) == R3
          and ie.walking_hold_verb(C) == "hold_hands")

    # A NON-PARLEY TAIL at his own private door (the follow lane's _lord_owns)
    reset({D: R0})
    locations[pid] = R0
    ie._begin_follow(conn, fort, D, NAME[D],
                     {"is_player": True, "cid": pid, "name": "The Lord"},
                     locations, roster, pid, [], NOW, reason="probe")
    locations[pid] = R1                    # he is inside, she a door behind
    ie._door_allows = lambda c_, cid, room, n, loc: cid != D
    dl._room_row = _rr_owned

    dl.door_verdict = _verdict(dl.PRIVACY)
    ie._advance_follows(conn, fort, locations, roster, pid, [], tick())
    check("M8 a non-parley tail passes HIS private door while he is inside",
          bool((ie._notes.get(D) or {}).get("follow"))
          and locations.get(D) == R1, f"D={locations.get(D)}")
    locations[D] = R0
    dl.door_verdict = _verdict(dl.BAR)
    ie._advance_follows(conn, fort, locations, roster, pid, [], tick())
    check("M9 ...but a thrown BAR still stops her (his say-so is manners only)",
          locations.get(D) == R0)
    dl.door_verdict = _dv
    dl._room_row = _rr
    ie._door_allows = _orig["door"]

    # ROUND 2 (R-P2): the lord's say-so lifts a PRIVACY / NIGHT_BAR refusal
    # ONLY - on his own room, by walk and by placement alike.
    dl._room_row = _rr_owned
    for _kind, _tag in ((dl.BAR, "a thrown BAR"), (dl.SITTING, "a council SITTING"),
                        (dl.LOCK, "an iron LOCK")):
        ie._door_allows = lambda c_, cid, room, n, loc, **_k: cid != C
        dl.door_verdict = _verdict(_kind, C)
        stage_hands(C)
        main.active_parley_members.add(D)
        locations[D] = R1
        res, _ev = walk(R1)
        check(f"M12 his OWN room under {_tag}: the hand partner stays out",
              locations.get(pid) == R1 and locations.get(C) == R0
              and ie.walking_hold_verb(C) is None,
              f"lord={locations.get(pid)} C={locations.get(C)}")
    dl.door_verdict = _verdict(dl.BAR, C)
    stage_hands(C)
    main.active_parley_members.add(D)
    locations[D] = R2
    me.place_player(R1, reason="probe", carry=[])
    check("M12b ...and place_player(carry=) leaves her out of a BAR'd own room",
          locations.get(pid) == R1 and locations.get(C) == R0)
    dl.door_verdict = _verdict(dl.NIGHT_BAR, C)
    stage_hands(C)
    me.place_player(R1, reason="probe", carry=[])
    check("M12c ...but a NIGHT_BAR on his own room still yields to him",
          locations.get(pid) == R1 and locations.get(C) == R1)
    dl.door_verdict = _dv
    dl._room_row = _rr

    # A MULTI-ROOM MOVE judges its FINAL door from walked_path[-2]
    _seen = {}
    _judge = main._judge_party

    def _spy(old, new, following_lead=None, from_room=None, **_k):
        _seen["from"] = from_room
        _seen["first"] = _k.get("first_to")
        _seen["path"] = _k.get("path")
        return _judge(old, new, following_lead, from_room=from_room, **_k)
    me._party_resolve = _spy
    ie._door_allows = lambda *_a, **_k: True
    dl.door_verdict = lambda c_, who, room_id, now, locations=None, from_room=None: (
        True, None, False, None) if who.get("id") == pid else _dv(
        c_, who, room_id, now, locations=locations, from_room=from_room)
    stage_hands(C)
    _path = me.room_path(R0, R2)
    me.move_player(R2, lock="check", validate_reach=False, events=[])
    check("M13 a two-room move hands the party judge walked_path[-2]",
          len(_path) == 2 and _seen.get("from") == _path[-2] == R1,
          f"path={_path} from={_seen.get('from')}")
    check("M13b ...and walked_path[0], the FIRST door, for leaving a locked room",
          _seen.get("first") == _path[0] == R1, f"first={_seen.get('first')}")
    check("M13c ...and the whole walked_path, every door between (AFK-1129)",
          _seen.get("path") == _path, f"path={_seen.get('path')}")
    dl.door_verdict = _dv
    me._party_resolve = _judge
    # the lord's key to the LAST door carries her through it: asked of R1->R2
    # (it was asked of R0->R2, a door that is not there, and she was left)
    _le, _hk = dl.lock_engaged, dl.holds_key_at
    dl.lock_engaged = lambda c_, a_, b_, **_k: (a_, b_) == (R1, R2)
    dl.holds_key_at = lambda c_, cid, a_, b_, **_k: cid == pid
    ie._door_allows = lambda c_, cid, room, n, loc, **_k: cid != C
    stage_hands(C)
    _p_no = main._judge_party(R0, R2)
    _p_yes = main._judge_party(R0, R2, from_room=R1)
    dl.lock_engaged, dl.holds_key_at = _le, _hk
    check("M14 the key to the final locked door carries her (from_room R1)",
          C in _p_yes["carried"] and C not in _p_no["carried"],
          f"yes={_p_yes['carried']} no={_p_no['carried']}")
    ie._door_allows = lambda *_a, **_k: True

    # ROUND 3 (R3-P2): a multi-room click out of a SINGLE-EXIT locked room
    # (R0 -> R1 -> R2), the lord's key on R0 <-> R1 only: the shut-in is judged
    # at the FIRST door, so the hand partner who shares the room comes along.
    _si = dl.shut_in
    dl.lock_engaged = lambda c_, a_, b_, **_k: {a_, b_} == {R0, R1}
    dl.holds_key_at = lambda c_, cid, a_, b_, **_k: cid == pid
    dl.shut_in = lambda c_, cid, room, now, loc=None, *_a, **_k: room == R0
    stage_hands(C)
    _p_first = main._judge_party(R0, R2, from_room=R1, first_to=R1)
    _p_nofirst = main._judge_party(R0, R2, from_room=R1)
    check("M16 out of a locked single-exit room, two rooms on: the key at the "
          "FIRST door carries the hand partner",
          C in _p_first["carried"] and C not in _p_nofirst["carried"],
          f"first={_p_first['carried']} nofirst={_p_nofirst['carried']}")
    dl.shut_in = _si
    # the lord's key lifts an iron LOCK only: a BAR, a SITTING or another's
    # PRIVACY still stops her at the final door, key in his hand or not
    dl.lock_engaged = lambda c_, a_, b_, **_k: (a_, b_) == (R1, R2)
    ie._door_allows = lambda c_, cid, room, n, loc, **_k: cid != C
    for _kind, _want in ((dl.LOCK, True), (dl.BAR, False), (dl.SITTING, False),
                         (dl.PRIVACY, False)):
        dl.door_verdict = _verdict(_kind, C, R2)
        stage_hands(C)
        _pk = main._judge_party(R0, R2, from_room=R1, first_to=R1)
        check(f"M17 his key at the last door under {_kind}: she "
              f"{'passes' if _want else 'is stopped'}",
              (C in _pk["carried"]) == _want, f"carried={_pk['carried']}")
    dl.door_verdict = _dv
    dl.lock_engaged, dl.holds_key_at = _le, _hk
    ie._door_allows = lambda *_a, **_k: True

    # AFK-1129 WP-MOVE: the doors BETWEEN of a 3+ room walk are asked of her too
    # (a SITTING / bar on the middle room R1 stopped the lord's company nowhere)
    ie._door_allows = lambda c_, cid, room, n, loc, **_k: not (cid == C and room == R1)
    stage_hands(C)
    _p_mid = main._judge_party(R0, R2, from_room=R1, first_to=R1, path=[R1, R2])
    _p_nomid = main._judge_party(R0, R2, from_room=R1, first_to=R1)
    check("M18 barred at the MIDDLE door of a two-room walk: she is left, "
          "not carried through it",
          C not in _p_mid["carried"] and C in _p_mid["barred"]
          and C in _p_nomid["carried"],
          f"mid={_p_mid['carried']} nomid={_p_nomid['carried']}")
    ie._door_allows = lambda *_a, **_k: True
    stage_hands(C)
    _p_open = main._judge_party(R0, R2, from_room=R1, first_to=R1, path=[R1, R2])
    check("M18b ...and with every door open she crosses all of them",
          C in _p_open["carried"], f"carried={_p_open['carried']}")

    # A LEADER THE LORD WALKED AWAY FROM keeps her lead ended even if the pass
    # stepped her into his new room (the race below)
    reset({E: R0})
    ie._begin_lead(conn, fort, E, NAME[E], R4, "far room", pid, locations, NOW)
    me._write_both = lambda cid, node_id, old=me._UNSET: (
        _wb(cid, node_id, old=old),
        locations.__setitem__(E, R1) if cid == pid else None)
    main.active_parley_members.update([pid, E])
    try:
        walk(R1)
    finally:
        me._write_both = _wb
    check("M15 a leader he left behind has her lead ended though she reached his room",
          not (ie._notes.get(E) or {}).get("lead"),
          f"note={ie._notes.get(E)}")
    ie._door_allows = _orig["door"]

    # RELOAD MID-WALK: the walk-together record rides the save with its hold
    stage_hands(C)
    ie.set_player_walk(pid, R3, C)
    blob = sc_mod.snapshot_scene_company(
        player_room=R0, parley_members=main.active_parley_members,
        follow_notes=ie._notes, player_id=pid, now_min=NOW,
        character_locations=locations, holds=ie.snapshot_holds(conn, NOW),
        player_walk=ie.player_walk())
    check("M10 the save carries the walk-together with its hand-hold",
          (json.loads(blob or "{}").get("player_walk") or {}).get("place_id") == R3)
    conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob})
    reset({C: R0})
    ie.clear_player_walk()
    sc_mod.restore_into(
        conn, player_id=pid, player_room=R0, character_locations=locations,
        active_parley_members=main.active_parley_members,
        turns_since_last_speech=main.turns_since_last_speech,
        idle_engine=ie)
    check("M11 ...and the load brings it back (hold and walk)",
          ie.walking_hold_verb(C) == "hold_hands"
          and (ie.player_walk() or {}).get("place_id") == R3,
          f"hold={ie.walking_hold_verb(C)} walk={ie.player_walk()}")
    conn.execute("MATCH (g:GameState) SET g.scene_company = ''")
    ie.clear_player_walk()

    # M16 (on-foot P1.2b, R15): place-aware walk reachability across thresholds
    _ks_res = conn.execute(
        "MATCH (s:LocationNode {type: 'Structure'})-[:CONTAINS]->"
        "(r:LocationNode {id: $r}) RETURN s.id ORDER BY s.id LIMIT 1",
        {"r": R0})
    _ks = _ks_res.get_next()[0] if _ks_res.has_next() else None
    if _ks and fort:
        check("M16a walk_reachable allows stepping out of keep room onto fort grounds",
              me.walk_reachable(R0, fort, cid=pid, locations=locations), f"{R0} -> {fort}")
        check("M16b walk_reachable allows entering keep Structure from fort grounds",
              me.walk_reachable(fort, _ks, cid=pid, locations=locations), f"{fort} -> {_ks}")
        check("M16c walk_reachable refuses a non-existent destination",
              not me.walk_reachable(fort, "loc_nowhere_p12b", cid=pid, locations=locations))
finally:
    try:
        import move_engine as _me_f
        _me_f._write_both = _wb
        dl.door_verdict = _dv
    except NameError:
        pass
    restore()
    try:
        ie._held_poses.clear()
        ie._pair_release_due.clear()
        ie._notes.clear()
        main.active_parley_members.clear()
    except Exception:
        pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
