"""
CHIP AUDIT 2026-10-12 - server holds (builder S1).

Pins: 1 one door for a new hold (both stores) and a let-go that ends both;
2/3/4 the NPC's out-loud let-go (parley_turn._let_go_of_lord, handshake.
release_pair) and the wiring of the follow / leave branches; 9 an arm whose
follow never began is not done; 11 the lord's two-partner cap on a TAKE;
12 lying beside / together on the bare floor; plus 8/10/14 where cheap.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe chip_audit_probe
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



def settle(verb, off, ans, accept=True, **kw):
    return hs.settle(conn, verb, off, ans, accept, NOW, locations=locations,
                     player_id=pid, **kw)


try:
    # =======================================================================
    print("\n--- 1. one door for a new hold ---")
    # =======================================================================
    reset()
    r = settle("arm", LORD, body(A))
    check("1a the arm begins", r.get("done") and ie.walking_hold_verb(A) == "arm")
    r = settle("embrace", LORD, body(A))
    check("1b an embrace over the arm ENDS the arm note (no second store)",
          r.get("done") and ie.pose_of(A)["verb"] == "embrace"
          and not (ie._notes.get(A) or {}).get("follow"),
          f"note={(ie._notes.get(A) or {}).get('follow')}")
    r = settle("arm", LORD, body(A))
    check("1c an arm over the embrace ENDS the pose entry",
          r.get("done") and A not in ie._held_poses
          and ie.walking_hold_verb(A) == "arm")
    # a third soul's hold is not touched
    reset()
    settle("arm", LORD, body(B))
    settle("embrace", LORD, body(A))
    check("1d the lord's arm with B survives an embrace with A",
          ie.walking_hold_partners(B) == [pid]
          and ie._held_poses.get(A, {}).get("verb") == "embrace")
    # the let-go ends BOTH stores for the pair
    reset()
    settle("arm", LORD, body(A))
    ie._held_poses[A] = ie._new_hold_entry("embrace", [pid], NOW, R0)
    ie._held_poses[pid] = ie._new_hold_entry("embrace", [A], NOW, R0)
    rel = hs.release(conn, pid, NOW, player_id=pid)
    check("1e a let-go with both stores alive ends BOTH",
          rel is not None and A not in ie._held_poses
          and not (ie._notes.get(A) or {}).get("follow"),
          f"rel={rel} note={(ie._notes.get(A) or {}).get('follow')}")
    # intimacy is kept across a new pose between the same pair
    reset()
    ie.begin_pose(conn, "embrace", [pid, A], NOW, locations)
    ie.set_pose_nature(pid, "intimate")
    settle("kiss", LORD, body(A))
    check("1f intimacy is kept across a new hold between the pair",
          (ie.pose_of(A) or {}).get("nature") == "intimate")

    # =======================================================================
    print("\n--- 2/3/4. the NPC lets go out loud ---")
    # =======================================================================
    import parley_turn as pt
    reset()
    settle("arm", LORD, body(A))
    deed, broken = pt._let_go_of_lord(conn, body(A), LORD, NOW, "probe",
                                      "probe")
    check("2a an arm let go: a released deed line and a pose_broken block",
          deed is not None and "arm" in (deed.get("text") or "").lower()
          and broken and broken.get("verb") == "arm"
          and ie.walking_hold_partners(A) == [], f"deed={deed}")
    reset()
    ie.begin_pose(conn, "hold_hands", [pid, A], NOW, locations)
    deed, broken = pt._let_go_of_lord(conn, body(A), LORD, NOW, "probe",
                                      "probe")
    check("2b a hand hold let go: the HAND hold really ends (was left standing)",
          deed is not None and A not in ie._held_poses and broken
          and broken.get("verb") == "hold_hands")
    reset()
    deed, broken = pt._let_go_of_lord(conn, body(A), LORD, NOW, "probe",
                                      "probe")
    check("2c nothing held: no line, no block", deed is None and broken is None)
    # only the lord's pair: her hold with an NPC is not touched
    reset()
    settle("arm", body(B), body(A))     # NPC pair: A follows B
    deed, broken = pt._let_go_of_lord(conn, body(A), LORD, NOW, "probe",
                                      "probe")
    check("2d her NPC-pair arm is untouched by a let-go of the LORD",
          deed is None and ie.walking_hold_partners(A) == [B])
    src_pt = open(pt.__file__, encoding="utf-8").read()
    # bugs-1124 R3-P3 (1f3431e1) made EVERY departure let go: the old
    # npc_order / errand_exit exclusions went, a fetch_prompt alone still
    # defers (its errand branch releases), and the guard is a hold with him.
    import re as _re_3a
    check("3a the bare-leave branch lets go before depart (wired: any hold "
          "with the lord, a fetch prompt excepted)",
          _re_3a.search(r"if leave_room and player and not fetch_prompt \\\s*"
                        r"and _hold_with_lord\(winning_id, \(player or \{\}\)"
                        r"\.get\(\"id\"\)\):\s*try:\s*from db import "
                        r"drama_engine as _de_lv\s*_lg_deed, _lg_broken = "
                        r"_let_go_of_lord\(", src_pt) is not None)
    check("4a the follow bracket skips a walking hold with another soul",
          "_wh_npc and not _wh_lord" in src_pt)

    # =======================================================================
    print("\n--- 9. an arm whose follow never began is not done ---")
    # =======================================================================
    reset()
    _orig_bf = ie._begin_follow
    ie._begin_follow = lambda *a, **k: "follow:away"
    try:
        r = settle("arm", LORD, body(A))
    finally:
        ie._begin_follow = _orig_bf
    check("9a no hold: done False and the 'willing' failed line",
          not r.get("done") and r.get("pose_engaged") is None
          and "nothing comes of it" in (r.get("line") or ""),
          f"{r.get('done')} {r.get('line')}")

    # =======================================================================
    print("\n--- 10. a settle that throws is 'failed', not 'declined' ---")
    # =======================================================================
    reset()
    _orig_bp = ie.begin_pose

    def _boom(*a, **k):
        raise RuntimeError("probe")
    ie.begin_pose = _boom
    try:
        r = settle("embrace", LORD, body(A))
    finally:
        ie.begin_pose = _orig_bp
    check("10a an accepted deed whose settle broke reads 'failed'",
          not r.get("done") and "nothing comes of it" in (r.get("line") or ""),
          f"{r.get('line')}")

    # =======================================================================
    print("\n--- 11. the cap on a TAKE ---")
    # =======================================================================
    reset()
    settle("arm", LORD, body(A))
    settle("arm", LORD, body(B))
    r = settle("arm", body(C), LORD)       # C offers the lord an arm; he takes
    check("11a a third arm taken is refused in settle (lord's cap)",
          not r.get("done") and "no arm free" in (r.get("line") or "")
          and ie.walking_hold_partners(C) == [],
          f"{r.get('done')} {r.get('line')}")
    r = settle("hold_hands", LORD, body(C))
    check("11b ...a hand likewise (the lord is the offerer: his hands are full)",
          not r.get("done") and "free" in (r.get("line") or ""),
          f"{r.get('line')}")
    r = settle("arm", LORD, body(A))
    check("11c (control) re-taking an arm from an existing partner passes",
          r.get("done"), f"{r.get('line')}")

    # =======================================================================
    print("\n--- 12. lying on the bare floor ---")
    # =======================================================================
    from db import pose_book
    reset()
    ok_hold = pose_book.hold_floor(conn, A, R0, "lie", NOW, ground="floor")
    check("12a (setup) a floor lie is booked", ok_hold
          and pose_book.is_floor_hold(pose_book.get(conn, A, NOW)))
    plan = hs.bed_plan(conn, A, B, NOW, locations)     # A is the answerer
    check("12b bed_plan accepts an anchor lying on the floor (a FLOOR plan)",
          plan.get("ok") and plan.get("floor") and plan.get("asset") is None
          and plan.get("mover") == B and plan.get("anchor") == A, f"{plan}")
    r = settle("lie_beside", body(B), body(A))
    rec_b = pose_book.get(conn, B, NOW)
    check("12c lie_beside onto a floor-lier: done, the mover lies on the floor",
          r.get("done") and rec_b and rec_b.get("verb") == "lie"
          and pose_book.is_floor_hold(rec_b),
          f"done={r.get('done')} line={r.get('line')} rec={rec_b}")
    check("12d ...and the accepted line names the MOVER first",
          r.get("done") and NAME[B] in (r.get("line") or "")
          and (r.get("line") or "").index(NAME[B])
          < (r.get("line") or "").index(NAME[A]), f"{r.get('line')}")
    # nobody lies down: no_bed, and the refusal line differs from 'full'
    reset()
    for _c in (A, B):
        pose_book.release(conn, _c)
    plan = hs.bed_plan(conn, A, B, NOW, locations)
    # bf1107c M1 (user 11-07): nobody lying anywhere is no longer a refusal -
    # a pair who stand together lie down on the floor (both bodies placed).
    # The no_bed line is still the table's for the refusal kinds that remain.
    check("12e nobody lying anywhere: a plan for both - a free bed when there is one, else the floor - not no_bed",
          plan.get("ok") and (plan.get("floor") or plan.get("asset")) and plan.get("also"),
          f"{plan}")
    check("12f ...the no_bed line stays in the table",
          "neither of them is lying down" in
          hs._ce().deed_line("lie_beside", NAME[A], NAME[B], "no_bed"))
    # pair plan falls back to the floor when no bed is free
    reset()
    for _c in (A, B):
        pose_book.release(conn, _c)
    import act_engine as _ae
    _orig_aff = _ae.affordances_for
    _ae.affordances_for = lambda c_, room: {"assets": [], "doors": []}
    try:
        pp = hs.pair_bed_plan(conn, A, B, NOW, locations)
    finally:
        _ae.affordances_for = _orig_aff
    check("12g pair_bed_plan with no bed in the room: both lie on the floor",
          pp.get("ok") and len(pp.get("moves") or []) == 2
          and all(mv.get("floor") for mv in pp["moves"]), f"{pp}")

    # =======================================================================
    print("\n--- 8. a fetch drops the arm note too ---")
    # =======================================================================
    reset()
    settle("arm", LORD, body(A))
    tgt = {"cid": B, "name": NAME[B], "is_player": False}
    ie._begin_search(conn, fort, A, NAME[A], tgt, {"opening": None},
                     locations, roster, pid, None, NOW)
    s_note = (ie._notes.get(A) or {})
    check("8a the hunt supplants the arm: no follow note, one gait",
          not s_note.get("follow") and ie.walking_hold_partners(A) == [])
    check("8b ...and the search names the arm released",
          (s_note.get("search") or {}).get("released_arm") == pid
          or not s_note.get("search"),
          f"search={s_note.get('search')}")

    # =======================================================================
    print("\n--- 14. a refused walk goto reads no_way ---")
    # =======================================================================
    reset()
    settle("arm", body(B), body(A))
    _orig_bw = ie.begin_walk_together
    ie.begin_walk_together = lambda *a, **k: "goto:refused"
    try:
        r = hs.settle(conn, "walk", body(B), body(A), True, NOW,
                      locations=locations, player_id=pid,
                      place={"place_id": R1, "place_name": "the hall"})
    finally:
        ie.begin_walk_together = _orig_bw
    check("14a the hold stands, the way would not open: no_way line",
          not r.get("done") and "no way through" in (r.get("line") or ""),
          f"{r.get('line')}")
    # =======================================================================
    print("\n--- 15. chip-audit leftovers: follow from an embrace, a third "
          "soul, sit with two holds ---")
    # =======================================================================
    from db import bind_gate as bg
    from db import pose_book as pb15
    reset()
    ie.begin_pose(conn, "embrace", [pid, A], NOW, locations, by_cid=pid)
    deed, broken = pt._let_go_of_lord(conn, body(A), LORD, NOW, "probe",
                                      "[follow] from a embrace")
    pb15.hold_floor(conn, A, R0, "stand", NOW, src="bracket")
    rec_a = pb15.get(conn, A, NOW)
    check("15a an NPC [follow] from an embrace: the embrace ends out loud "
          "and she is booked standing",
          deed is not None and A not in ie._held_poses
          and pid not in ie._held_poses and broken
          and broken.get("verb") == "embrace"
          and (rec_a or {}).get("verb") in ("stand", None), f"{deed} {rec_a}")
    check("15a2 ...and the follow bracket wires exactly that (source)",
          "_sh_lord" in src_pt and "[follow] from a" in src_pt)
    reset()
    settle("arm", LORD, body(A))
    r_ok = bg.moved(conn, LORD, "walk", player_id=pid, target_cid=A)
    check("15b approaching the PARTNER of a walking hold is no change",
          r_ok is None and ie.walking_hold_partners(pid) == [A])
    r_bad = bg.moved(conn, LORD, "walk", player_id=pid, target_cid=B)
    check("15b2 approaching a THIRD soul ends the hold with a released line",
          r_bad is not None and ie.walking_hold_partners(pid) == []
          and any("walk no longer" in (d.get("text") or "")
                  for d in (r_bad.get("deeds") or [])), f"{r_bad}")
    reset()
    ie.begin_pose(conn, "hold_hands", [pid, A], NOW, locations, by_cid=pid)
    settle("arm", LORD, body(B))
    p15 = bg.plan(conn, pid, "sit", None, NOW)
    out15 = bg.after(conn, LORD, p15, {"ok": True}, now_min=NOW,
                     player_id=pid) if p15 else None
    check("15c sitting with one hand and one arm held ends the arm walker too",
          out15 is not None and B not in ie.walking_holds_of(pid)
          and ie.walking_hold_partners(B) == [],
          f"plan={p15} out={bool(out15)} holds={ie.walking_holds_of(pid)}")

    # =======================================================================
    print("\n--- 16. approach_by: who offered the hold ---")
    # =======================================================================
    reset()
    r = settle("kiss", LORD, body(A))
    check("16a lord -> NPC: approach_by is the lord on the entry, pose_of "
          "and the wire block",
          ie._held_poses[A].get("approach_by") == pid
          and ie._held_poses[pid].get("approach_by") == pid
          and ie.pose_of(A)["approach_by"] == pid
          and (r.get("pose_engaged") or {}).get("approach_by") == pid,
          f"{r.get('pose_engaged')}")
    reset()
    settle("embrace", body(A), LORD)
    check("16b NPC -> lord (she offers, he takes): approach_by is HER",
          ie.pose_of(pid)["approach_by"] == A)
    reset()
    settle("dance", body(A), body(B))
    check("16c NPC -> NPC: approach_by is the offerer",
          ie.pose_of(B)["approach_by"] == A
          and ie.pose_of(A)["approach_by"] == A)
    snap = ie.snapshot_holds(conn, NOW)
    check("16d snapshot carries approach_by",
          snap and snap[0].get("approach_by") == A, f"{snap}")
    ie.set_pose_variant(A, "waist", by=A, moved=B)
    check("16e a variant change never clears approach_by",
          ie.pose_of(A)["approach_by"] == A and ie.pose_of(B)["approach_by"] == A)
    snap = ie.snapshot_holds(conn, NOW)
    ie._held_poses.clear()
    got = ie.restore_holds(conn, snap, now_min=NOW, locations=locations,
                           scene={A, B}, alive={A, B})
    check("16f restore brings approach_by back (even with a variant)",
          bool(got) and ie.pose_of(B).get("approach_by") == A
          and ie.pose_of(A).get("approach_by") == A, f"{got}")
    bad = [dict(h, approach_by=C) for h in ie.snapshot_holds(conn, NOW)]
    ie._held_poses.clear()
    check("16g a restored approach_by outside the pair is a flaw",
          ie._hold_restore_flaw(conn, bad[0], NOW, locations, {A, B},
                                {A, B}) is not None)
    old = [dict(h) for h in snap]
    for h in old:
        h.pop("approach_by", None)
    got = ie.restore_holds(conn, old, now_min=NOW, locations=locations,
                           scene={A, B}, alive={A, B})
    check("16h old data (no key) restores with approach_by None",
          bool(got) and ie.pose_of(A).get("approach_by") is None)

    # =======================================================================
    print("\n--- 17. lie_together: no bed, the pose stays (user 11-05) ---")
    # =======================================================================
    reset()
    ie.begin_pose(conn, "embrace", [pid, A], NOW, locations, by_cid=pid)
    ie.set_pose_nature(pid, "intimate")
    _v17 = ie.pose_of(pid).get("variant")
    # bf1107c M1: intercourse is a man-and-woman deed; this check is about
    # the BED, not the pair's sex, so the sex gate is held open here.
    _orig_os17 = hs.opposite_sex
    hs.opposite_sex = lambda *a, **k: True
    try:
        r17 = settle("lie_together", LORD, body(A), intimacy_mode="fade")
    finally:
        hs.opposite_sex = _orig_os17
    pe = r17.get("pose_engaged") or {}
    check("17a no bed needed: the standing embrace stays, now a coupling; "
          "approach_by untouched",
          r17.get("done") and pe.get("nature") == "coupling"
          and ie.pose_of(pid)["nature"] == "coupling"
          and ie.pose_of(pid).get("variant") == _v17 and _v17 != "lying"
          and not pe.get("bed") and pe.get("approach_by") == pid,
          f"{pe} {r17.get('line')}")

    # =======================================================================
    print("\n--- 18. the lord walking TO her must not break the hold ---")
    # =======================================================================
    import player_api as _papi
    reset()
    settle("kiss", LORD, body(A))
    check("18a a 6 m approach billed at once: inside the grace (2.2 m/s => "
          f"~3 s; the grace is {_papi.WALK_OFF_GRACE_S:.0f} s), no walk-off",
          _papi._walk_off(pid, "The Lord", 6.0) is None
          and A in ie._held_poses)
    for c_ in (A, pid):
        ie._held_poses[c_]["changed_real"] -= 3.0
    check("18b ...still inside the grace 3 s on (the 6 m walk's own time)",
          _papi._walk_off(pid, "The Lord", 6.0) is None
          and A in ie._held_poses)
    check("18c the grace outlasts the slowest approach it was sized for "
          "(6 m at 1.4 m/s = 4.3 s)", _papi.WALK_OFF_GRACE_S >= 6.0)
    for c_ in (A, pid):
        ie._held_poses[c_]["changed_real"] -= 60.0
    wo = _papi._walk_off(pid, "The Lord", 6.0)
    check("18d a walk-off AFTER the grace still ends the hold (guard kept)",
          wo is not None and A not in ie._held_poses, f"{wo}")

    # =======================================================================
    print("\n--- 19. the wire: facing, approach_cid, walking_partners ---")
    # =======================================================================
    src_main = open(main.__file__, encoding="utf-8").read()
    check("19a all three main.py turn payloads carry facing + approach_cid",
          src_main.count('"approach_cid": turn.get("approach_cid")') == 3
          and src_main.count('"facing": turn.get("facing")') >= 3)
    check("19b parley_turn builds approach_cid beside move_to; the lord is "
          "never the target",
          '"approach_cid": (_approach_tid if move_to == "approach"' in src_pt
          and '!= (player or {}).get("id")' in src_pt)
    from db import presence_payload as _pp19
    src_pp = open(_pp19.__file__, encoding="utf-8").read()
    check("19c the lord's roster block carries walking_partners and the "
          "pair carries approach_by",
          "build_player_block(" in src_main
          and '"walking_partners": list(' in src_pp
          and '"approach_by": _pw.get("approach_by")' in src_pp)
    reset()
    settle("arm", LORD, body(A))
    settle("hold_hands", LORD, body(B))
    check("19d walking_hold_partners(lord) = arm AND hand",
          sorted(ie.walking_hold_partners(pid)) == sorted([A, B]))

    # =======================================================================
    print("\n--- 20. a fetch off the lord's arm files the released line ---")
    # =======================================================================
    from db import errand_engine as ee20
    reset()
    settle("arm", LORD, body(A))
    rec20 = ee20._mint(conn, fort, "fetch", A, NAME[A], pid, "The Lord",
                       B, NAME[B], None, NOW)
    rec20["released_arm"] = pid
    dd = ee20.released_arm_deed(conn, rec20)
    check("20a released_arm_deed: the existing arm 'released' line",
          dd is not None and "walk no longer arm in arm" in dd["text"]
          and dd["who"] == A, f"{dd}")
    check("20b no arm let go: no deed",
          ee20.released_arm_deed(conn, {"actor": A}) is None)
    reset()
    settle("arm", LORD, body(A))
    rec20b = ee20.start_fetch(conn, fort, A, NAME[A], pid, "The Lord", B,
                              NAME[B], locations, roster, pid, [], NOW)
    check("20c start_fetch records which arm it let go",
          rec20b.get("released_arm") == pid
          and ee20.released_arm_deed(conn, rec20b) is not None,
          f"{rec20b.get('released_arm')}")
finally:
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
