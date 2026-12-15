"""
Heard-only probe (2026-10-11, the user: "they should only be shown what they
heard"). The lord's room transcript (main.session_history) records, on each
line as it is said, who was in earshot; each speaker's prompt reads only the
lines that soul heard.

  T1  db/when: RoomTranscript freezes the provider's audience on each line;
      heard_only filters by it; a line with no audience reads as heard by all.
  T2  the audience survives a pickle (the talk snapshot) and `carry`.
  T3  main: session_history IS a RoomTranscript and _room_audience is the
      registered provider - the room, the lord and the talk's members; a
      WHISPER reaches the lord and the members only.
  T4  a soul who walks in mid-talk does not read what was said before he
      came; what is said after, he does.
  T5  every prompt site that lays a speaker's view of the transcript goes
      through heard_only (no raw `session_history[-N:]` handed to the
      generator; parley_turn's hist_tail filters).

Runs on a COPY of the world (run_probes.py).
"""
import os
import pickle
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail else ""))


from db import when as W  # noqa: E402

# --- T1 / T2: the module on its own -----------------------------------------
_room = {"aud": {"a", "b"}}
W.set_audience(lambda voice: {"a"} if voice == "whisper" else set(_room["aud"]))
t = W.RoomTranscript()
t.append(("A", "first words"))
_room["aud"] = {"a", "b", "c"}
t.append(("B", "second words"))
t.append(("A", W.said("for b alone", voice="whisper")))
t.extend([("Old", "a carried line with no audience")])
check("T1 a line freezes its audience as it is said",
      W.heard_of(t[0][1]) == frozenset({"a", "b"})
      and W.heard_of(t[1][1]) == frozenset({"a", "b", "c"}),
      f"{W.heard_of(t[0][1])} {W.heard_of(t[1][1])}")
check("T1 a whisper reaches only the provider's whisper audience",
      W.heard_of(t[2][1]) == frozenset({"a"}), str(W.heard_of(t[2][1])))
# bug 20261120-223122 (user 11-21): one who stood in the room for a whisper
# but was not party to it gets the VEIL (and the turn's deeds), never the words.
check("T1 heard_only: c (came late) reads only what was said after he came",
      [x[1] for x in W.heard_only(t, "c")]
      == ["second words", W.LOW_VEIL, "a carried line with no audience"],
      str([x[1] for x in W.heard_only(t, "c")]))
check("T1 heard_only: b hears the room and sees the whisper veiled",
      [x[1] for x in W.heard_only(t, "b")]
      == ["first words", "second words", W.LOW_VEIL, "a carried line with no audience"],
      str([x[1] for x in W.heard_only(t, "b")]))
check("T1 a whisper is stamped with the room that saw it said",
      W.in_room_of(t[2][1]) == frozenset({"a", "b", "c"}), str(W.in_room_of(t[2][1])))
check("T1 one not in the room for a whisper sees nothing of it",
      W.seen_as(t[2][1], "zz") is None and W.seen_as(t[2][1], "a") == "for b alone")
_wd = W.said("coin for you", voice="whisper")
_wd.deeds = ("*Isabella hands 5 silver to Joan.*",)
t.append(("A", _wd))
_v = W.heard_only(t, "b")[-1][1]
check("T1 the veil keeps the whispered turn's deeds, never its words",
      str(_v) == W.LOW_VEIL + " *Isabella hands 5 silver to Joan.*"
      and "coin" not in str(_v) and W.voice_of(_v) is None, str(_v))
check("T1 the veiled item is cached (the arbiter groups bidders by id)",
      W.heard_only(t, "b")[-1] is W.heard_only(t, "c")[-1])
_rw = pickle.loads(pickle.dumps(t[-1][1]))
check("T2 in_room and deeds survive a pickle and carry",
      W.in_room_of(_rw) == frozenset({"a", "b", "c"})
      and W.deeds_of(_rw) == ("*Isabella hands 5 silver to Joan.*",)
      and W.deeds_of(W.carry(t[-1][1], "masked")) == W.deeds_of(_rw))
t.pop()
check("T1 a carried line (extend) keeps no audience and reads as heard",
      W.heard_of(t[3][1]) is None and W.heard_by(t[3][1], "zz"))
check("T1 the stamp and voice survive the audience",
      W.voice_of(t[2][1]) == "whisper")
rt = pickle.loads(pickle.dumps(list(t)))
check("T2 the audience survives a pickle (the talk snapshot)",
      W.heard_of(rt[1][1]) == frozenset({"a", "b", "c"}))
check("T2 carry keeps the audience",
      W.heard_of(W.carry(t[1][1], "reworded")) == frozenset({"a", "b", "c"}))
t[-1] = ("A", "collapsed beat")
check("T2 an item assignment is a line said now (audience frozen)",
      W.heard_of(t[-1][1]) == frozenset({"a", "b", "c"}))
W.set_audience(None)
u = W.RoomTranscript()
u.append(("A", "no provider"))
check("T1 with no provider no audience is recorded (heard by all)",
      W.heard_of(u[0][1]) is None)

# --- T3 / T4: main ------------------------------------------------------------
import main  # noqa: E402  - boots the world copy as uvicorn would

check("T3 session_history is a RoomTranscript",
      isinstance(main.session_history, W.RoomTranscript),
      type(main.session_history).__name__)
check("T3 main registered _room_audience as the provider",
      W._AUDIENCE["fn"] is main._room_audience)

pid = main.move_engine.player_id()
others = [c for c, r in main.character_locations.items() if c != pid and r]
# The lord's live entry is written by move_engine on his first /api/room; a
# booted probe has none yet, so he is stood in the first soul's room.
room = main.character_locations.get(pid) or (
    main.character_locations[others[0]] if others else None)
check("T3 the lord is placed and there are souls to stage", bool(pid and room
      and len(others) >= 3), f"pid={pid} room={room} n={len(others)}")
check("T3 an unplaced lord records no audience (every line heard by all)",
      main.character_locations.get(pid) is not None
      or main._room_audience() is None)
if pid and room and len(others) >= 3:
    near, member, late = others[0], others[1], others[2]
    saved = {c: main.character_locations.get(c)
             for c in (near, member, late, pid)}
    main.character_locations[pid] = room
    away = next((r for r in set(main.character_locations.values())
                 if r and r != room), "elsewhere")
    try:
        main.character_locations[near] = room
        main.character_locations[member] = away      # a talk through a door
        main.character_locations[late] = away
        main.active_parley_members = {pid, member}
        aud = main._room_audience()
        check("T3 the room, the lord and the talk's members hear",
              {pid, near, member} <= aud and late not in aud, str(len(aud)))
        check("T3 a whisper reaches the lord and the members only",
              main._room_audience("whisper") == {pid, member})
        main.session_history.clear()
        main.session_history.append(("Lord", "Before you came."))
        main.character_locations[late] = room           # he walks in
        main.session_history.append(("Lord", "Now that you are here."))
        seen = [x[1] for x in W.heard_only(main.session_history, late)]
        check("T4 the soul who walked in reads only what was said after",
              seen == ["Now that you are here."], str(seen))
        main.session_history.append(("Lateman", "I was still on the stair."))
        check("T4 a soul's OWN line counts as heard even before it is in the room",
              len(W.heard_only([("Lateman", W.Said("x", heard={"q"}))], "zz", "Lateman")) == 1)
        main.session_history.pop()
        check("T4 the soul who was there reads both lines",
              len(W.heard_only(main.session_history, near)) == 2)
    finally:
        for c, r in saved.items():
            if r is None:
                main.character_locations.pop(c, None)
            else:
                main.character_locations[c] = r
        main.active_parley_members = set()
        main.session_history.clear()

# --- T5: every prompt site filters --------------------------------------------
here = os.path.join(os.path.dirname(__file__), "..")
src_main = open(os.path.join(here, "main.py"), encoding="utf-8").read()
src_pt = open(os.path.join(here, "parley_turn.py"), encoding="utf-8").read()
raw = re.findall(r"run_dialogue_generation\(\s*ai_client,\s*\w+,\s*session_history\[",
                 src_main)
check("T5 no generator call is handed a raw session_history slice",
      not raw, str(raw))
check("T5 parley_turn's speaker view goes through heard_only",
      "hist_tail = _when_h.heard_only(sess.history, winner[\"id\"]," in src_pt)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
