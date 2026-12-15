"""
CHIP TOKENS - the lord's chips, server side (chip audit 2026-10-12).

  1. EVERY REFUSAL IS SEEN  a stale Take / the turn law yields a verdict, and
                            _seen_refusal_deeds gives each one a declined deed
                            (never doubling a line that already is a deed).
  2. HELD BY A THIRD SOUL   any verb offered at a soul an NPC holds (the arm
                            leader too) is refused in the hold's voice; an arm
                            offered to her follower no longer steals her.
  3. THE LORD IS FULL       two walking partners: the refusal is the LORD's
                            (no arm / hand free to offer), never her decline.
  5. LET GO WITH TWO HOLDS  one released deed per partner.
  6. UNANSWERED NPC OFFER   neutral line, not the lord's refusal.

Runs on a COPY of the world:
    backend\.venv\Scripts\python.exe backend\db\run_probes.py --probe chip_tokens_probe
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




def run(tokens, npcs):
    out = {}
    res = main._execute_player_tokens(conn, LORD, npcs, tokens, NOW, out=out)
    return res, out


try:
    npcs_all = [body(c) for c in (A, B, C)]

    print("\n--- 1. every refusal is seen ---")
    reset()
    main._pending_reach["offer"] = None
    res, out = run([{"verb": "take"}], npcs_all)
    ver = res[5] or []
    check("1a a stale Take is an impossible verdict",
          any(v.get("outcome") == "impossible" and v.get("verb") == "take"
              for v in ver), str(ver))
    main._seen_refusal_deeds(ver, out["deeds"], LORD)
    check("1b ...and the pass gives it a declined deed",
          any(d.get("style") == "declined" and "nothing offered" in
              (d.get("text") or "") for d in out["deeds"]), str(out["deeds"]))
    n_before = len(out["deeds"])
    main._seen_refusal_deeds(ver, out["deeds"], LORD)
    check("1c ...once only (no double print)", len(out["deeds"]) == n_before)
    kept, cap_v = main._cap_turn_tokens(
        [{"verb": "offer", "what": "hug", "target_cid": A},
         {"verb": "offer", "what": "hug", "target_cid": B}], LORD)
    deeds = []
    main._seen_refusal_deeds(cap_v, deeds, LORD)
    check("1d a turn-law refusal gets a declined deed",
          len(cap_v) == 1 and len(deeds) == 1
          and deeds[0]["style"] == "declined", str(deeds))
    reset()
    res, out = run([{"verb": "offer", "what": "hug", "target_cid": A}], npcs_all)
    res2, out2 = run([{"verb": "offer", "what": "hug", "target_cid": B}],
                     npcs_all)
    # one tuple per call; a second reach WITHIN one call is the silent skip
    res3 = main._execute_player_tokens(
        conn, LORD, npcs_all,
        [{"verb": "offer", "what": "hug", "target_cid": A},
         {"verb": "offer", "what": "hug", "target_cid": B}], NOW,
        out={})
    check("1e a second reach on one line is an impossible verdict, not silent",
          any(v.get("outcome") == "impossible" for v in (res3[5] or [])),
          str(res3[5]))

    print("\n--- 2. held by a third soul ---")
    for what in ("arm", "hug", "hold_hands"):
        reset()
        arm_npc(A, B)                       # A leads, B follows A's arm
        note_before = dict((ie._notes.get(B) or {}).get("follow") or {})
        res, out = run([{"verb": "offer", "what": what, "target_cid": B}],
                       npcs_all)
        ver = res[5] or []
        check(f"2a {what} at her who walks on A's arm is refused, A named",
              res[3] is None and any(
                  v.get("outcome") == "impossible" and NAME[A] in
                  (v.get("line") or "") for v in ver), str(ver))
        check(f"2b {what}: her arm note is NOT re-pointed to the lord",
              (ie._notes.get(B) or {}).get("follow", {}).get("t_cid") == A
              and dict((ie._notes.get(B) or {}).get("follow") or {})
              == note_before)
    reset()
    arm_npc(A, B)
    res, out = run([{"verb": "offer", "what": "hug", "target_cid": A}],
                   npcs_all)
    check("2c the arm LEADER is held too (bound_pose, not pose_of)",
          res[3] is None and any(
              v.get("outcome") == "impossible" and NAME[B] in
              (v.get("line") or "") for v in (res[5] or [])), str(res[5]))

    print("\n--- 3. the lord is full, not her ---")
    reset()
    hs.settle(conn, "arm", LORD, body(A), True, NOW, locations=locations,
              player_id=pid)
    hs.settle(conn, "arm", LORD, body(B), True, NOW, locations=locations,
              player_id=pid)
    check("3a setup: the lord walks with two",
          len(ie.walking_hold_partners(pid)) == 2)
    for what, tail in (("arm", "arm free"), ("hold_hands", "hand free")):
        res, out = run([{"verb": "offer", "what": what, "target_cid": C}],
                       npcs_all)
        ver = res[5] or []
        v0 = next((v for v in ver if v.get("outcome") == "impossible"), {})
        check(f"3b {what} to a third: the LORD has none free",
              res[3] is None and tail in (v0.get("line") or "")
              and not v0.get("refuser_cid"), str(ver))
        check(f"3c {what}: the deed is the lord's, not C's decline",
              any(d.get("who") == pid and d.get("style") == "declined"
                  for d in out["deeds"]), str(out["deeds"]))
    res, out = run([{"verb": "offer", "what": "arm", "target_cid": A}],
                   npcs_all)
    check("3d an arm offered to a soul already his partner is not 'full'",
          not any("arm free" in (v.get("line") or "")
                  for v in (res[5] or [])), str(res[5]))

    print("\n--- 5. let go with two holds names both ---")
    reset()
    hs.settle(conn, "arm", LORD, body(A), True, NOW, locations=locations,
              player_id=pid)
    hs.settle(conn, "arm", LORD, body(B), True, NOW, locations=locations,
              player_id=pid)
    res, out = run([{"verb": "let_go"}], npcs_all)
    texts = " | ".join(d.get("text") or "" for d in out["deeds"])
    check("5a one released deed per partner",
          NAME[A] in texts and NAME[B] in texts
          and len([d for d in out["deeds"] if d.get("style") == "done"]) == 2,
          texts)

    print("\n--- 6. an unanswered NPC offer is neutral ---")
    reset()
    main._pending_reach["offer"] = {"verb": "hug", "from_cid": A,
                                    "from_name": NAME[A]}
    beat, verdict = main._lapse_pending_reach(LORD, npcs_all)
    check("6a the lapse line is the neutral 'unanswered' one",
          "unanswered" in (beat or "") and NAME[A] in (beat or "")
          and "steps back" not in (beat or ""), str(beat))
    check("6b ...the verdict still lapses", (verdict or {}).get("outcome")
          == "lapsed")
    main._pending_reach["offer"] = None
finally:
    restore()
    main._pending_reach["offer"] = None

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
