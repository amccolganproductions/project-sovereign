"""
THE SCENE'S WALK - two souls in a background scene can truly walk somewhere
together, and a wordless turn still shows.

THE BUG (10-05 playtest, logs/backend.log): a courtship date between Morag of
Merecombe and Richard Hayward spent ~13 turns trying to walk to the courtyard
("almost there", "the door is just ahead") and NEVER MOVED. The model's `lead` /
`go` acts resolved to real place ids and were dropped on the floor: every
lead/follow/goto lane was built around the PLAYER, and the scene lane's prompt
promised "you will truly walk there" anyway. Separately npc_scene dropped a
deliberately WORDLESS turn (speech empty, a beat) from the ear's transcript, so
the other soul seemed to speak twice running.

THE FIX (db/npc_scene.py, "THE WALK"): a `lead` or a `go` to a reachable place is
a PROPOSAL; the other soul's NEXT turn accepts it (a `follow` act, or a go/lead
to the SAME place) or it lapses; accepted, both souls walk on the idle engine's
own goto lane while the scene sits in a WALKING state (no LLM turns, no 'they
parted'); at the target the talk resumes there, every soul arriving with at least
five turns left. Fixed-text narration is filed beside the lines.

Pins:
  A. PROMPT  - resolve_turn(scene_note=) reaches run_dialogue_generation as
               `turn_note` (and only when given); the real prompt carries the
               verbatim invitation in the USER tail, never the system prompt, and
               changes nothing else.
  B. ACTS    - a structured `lead` through the REAL resolve_turn comes back as a
               `goto` action with the real place id (and `follow` as a follow).
  C. PROPOSAL/ANSWER - lead+follow walks both; lead+silence lapses and nobody
               moves; go+go-same and go+lead-same accept; a different place
               lapses the first and stands as a fresh proposal; a repeat keeps
               it; a lapse without it clears it; unreachable proposes nothing.
  D. THE WALK - both souls move along the real route; the scene does NOT close
               'they parted' while one lags or the turns are spent; no LLM turn
               runs on the road; arrival moves the scene's room, clears the
               state, and the talk goes on THERE with the right soul speaking.
  E. TOP-UP  - arrival leaves every soul at least 5 turns (13/15 -> 5 left, 4/15
               keeps 11, never above the scene's max) - on a talk's FIRST arrival only;
               a second walk works and buys no turns (cap = 1, 10-06).
  F. FAILURE - a soul pulled off the road, a walk that cannot begin, a walk that
               goes nowhere: the scene closes with the reason logged, no soul is
               left walking.
  G. NARRATION - the fixed lines land in lines/line_by (stage-flagged), in the
               monitor and in both souls' witnessed record; not in sess.history.
  H. WORDLESS - an empty-speech turn files its beat as a stage direction (box,
               line_by, monitor), counts for no reckoning; an empty speech AND
               beat stays dropped; a stage direction is never a speech bubble,
               never a door's voice, never an echo of a later line.
  I. UNTOUCHED - the date's own record, a two-hander-only walk, the player's
               parley: nothing here changes them.
  J. GUARDS  - (the live run forced both) a place named like the room they
               stand in is no proposal; only a talk's FIRST arrival buys
               turns (10-06: it was the first three), later walks still work.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe scene_walk_probe
"""
import os
import sys
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import parley_turn as pt  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402
import parley_session as ps  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
player_id = prow[0][0]
chain = ph.fort_room_chain(conn, fort, want=4)
if not chain:
    print("SKIP: no chain of four rooms in this fort to walk.")
    sys.exit(0)

roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60   # mid-morning, awake
cands = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != player_id and not m.get("is_player")]
souls = []
for m in cands:
    if npc_scene._fit_to_speak(conn, m["cid"]):
        souls.append(m)
    if len(souls) == 2:
        break
if len(souls) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
SA = {"cid": souls[0]["cid"], "name": souls[0]["name"]}
SB = {"cid": souls[1]["cid"], "name": souls[1]["name"]}
A, B = SA["cid"], SB["cid"]
R0, R_DEST = chain[0], chain[-1]
DEST_NAME = npc_scene._place_name(conn, R_DEST)
BACK_NAME = npc_scene._place_name(conn, R0)
# MID must NAME a different place than where they stand (or where A proposes): a corner tower's
# storeys all share one name (arch_enclosure, 89ae8005), and _propose_walk refuses a walk to the
# name of the room they are in (3ee72069, pinned by C19) - C10/C11 then failed on the fixture
# whenever chain[0] and chain[1] were two storeys of one tower (boot-flaky; red on worldtick-clock).
_taken = {(BACK_NAME or "").strip().lower(), (DEST_NAME or "").strip().lower()}
MID = next((r for r in chain[1:-1]
            if (npc_scene._place_name(conn, r) or "").strip().lower() not in _taken), chain[1])
MID_NAME = npc_scene._place_name(conn, MID)
for _c in (A, B):
    try:
        main.ensure_has_met(conn, player_id, _c)
    except Exception as _hx:
        print(f"[probe] HAS_MET not minted for {_c}: {_hx}")
print(f"[probe] fort {fort}\n  chain: {len(chain)} rooms, {R0} -> {R_DEST} "
      f"({DEST_NAME})\n  souls: {SA['name']} (mover), {SB['name']}")

# --- stand-ins: the model's turns, the reckoning and the memory writers ------
locations = {}
CALLS = []          # one record per generated turn
SCRIPT = []         # the turns the "model" will produce, popped from the front
_RECK = {"n": 0}
_MEMS = []

_orig = {
    "resolve": pt.resolve_turn,
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "door": ie._door_allows,
    "parley": getattr(main, "active_parley_members", set()),
}


def _fake_resolve(*a, **kw):
    winner = a[7]
    turn = dict(SCRIPT.pop(0)) if SCRIPT else {"speech": "Mm."}
    CALLS.append({"winner": winner["id"], "scene_note": kw.get("scene_note"),
                  "kw": kw})
    speech = turn.get("speech", "")
    action = turn.get("action", "")
    sess = kw["sess"]
    # The real resolve_turn writes the history entry itself (beat first, then
    # the words) and every present soul's witnessed record.
    text = (f"*{action}* " if action else "") + speech
    sess.history.append((winner["name"], text))
    for mid in list(getattr(sess, "members", []) or []):
        sess.witnessed.setdefault(mid, []).append((winner["name"], text))
    return {"speech": speech, "action": action,
            "actions": turn.get("actions", []),
            "leave_room": turn.get("leave_room", False)}


def _restore():
    pt.resolve_turn = _orig["resolve"]
    main.fire_reckoning = _orig["reck"]
    main.generate_single_character_memory = _orig["mem"]
    ie._door_allows = _orig["door"]
    main.active_parley_members = _orig["parley"]


def go_act(place, name=None):
    return [{"verb": "goto", "kind": "goto", "ok": True, "target_id": place,
             "target": name or npc_scene._place_name(conn, place)}]


def lead_act(place, name=None):
    return [{"verb": "lead", "kind": "lead", "ok": True, "value": True}] \
        + go_act(place, name)


def follow_act():
    return [{"verb": "follow", "kind": "follow", "ok": True, "value": True}]


def unfollow_act():
    return [{"verb": "follow", "kind": "follow", "ok": True, "value": False}]


def decision_rows(applied):
    return [r for r in list(ie._decision_log) if r.get("applied") == applied]


def last_close_reason():
    rr = decision_rows("scene:close")
    return (rr[-1].get("doing") or "") if rr else ""


def new_scene(max_turns=15, a=SA, b=SB):
    """A fresh scene in R0 with both souls there and the lord far away."""
    ps.release_background()
    npc_scene._scene = None
    for c in (a["cid"], b["cid"]):
        ie._notes.pop(c, None)
        locations[c] = R0
    locations[player_id] = "probe_lord_elsewhere"
    SCRIPT.clear()
    CALLS.clear()
    ok = npc_scene.open_scene(conn, fort, a, b, R0, NOW, opening=None,
                              reason="probe", tone=None, locations=locations,
                              max_turns=max_turns)
    assert ok, "the probe's scene did not open"
    sc_ = npc_scene.live()
    # A KNOWN PAIR: no masked labels, so the invitation and the narration use
    # the names (a masked pair is pinned on its own below).
    sc_["labels"] = {}
    sc_["sess"].label_maps = {}
    return sc_


def pulse():
    """One idle pulse as the pump runs it: the feet lanes step first, then the
    scene lane takes its turn (or watches its walk)."""
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, fort, locations, roster, player_id, [], NOW)
    return npc_scene.advance(conn, fort, locations, roster, player_id, [],
                             object(), NOW)


def say(speech="", action="", actions=None, **extra):
    SCRIPT.append({"speech": speech, "action": action,
                   "actions": actions or [], **extra})
    return pulse()


def walk_to_the_end(limit=30):
    """Pulse until the walk is over (arrived, or the scene closed)."""
    verdicts = []
    for _ in range(limit):
        verdicts.append(pulse())
        sc_ = npc_scene.live()
        if sc_ is None or not sc_.get("walk"):
            break
    return verdicts


def invitation(asker_name, place):
    """The user's text, spelled out HERE - not read back off the constant."""
    return (f"{asker_name} WOULD HAVE YOU WALK WITH THEM — to {place}. "
            f"To go along, list a 'follow' act this turn; to stay where you "
            f"are, list none, and let your words say so.\n")


try:
    # =======================================================================
    # A. THE PROMPT: the invitation rides the VOLATILE tail
    # =======================================================================
    print("\n--- A. the prompt ---")
    main.character_locations[A] = R0
    main.character_locations[B] = R0
    _p, _all = main.fetch_characters(conn, scene_ids={A, B})
    npc_a = next((c for c in _all if c["id"] == A), None)
    _pair_a = [c for c in _all if c["id"] in (A, B)]
    check("A0 the stage: the mover is in the scene cast", npc_a is not None
          and len(_pair_a) == 2)

    class _Boom:
        """A client that records what it was sent and then fails: the prompt is
        built before the call, and the failure path hands it back."""
        def __init__(self):
            self.sent = []
            self.chat = types.SimpleNamespace(
                completions=types.SimpleNamespace(create=self._create))

        def _create(self, **kw):
            self.sent.append(kw.get("messages"))
            raise RuntimeError("no model in a probe")

    NOTE = invitation(SB["name"], DEST_NAME)
    _hist = [(SB["name"], "Shall we take the air?")]

    def build(note):
        cli = _Boom()
        kw = {"turn_note": note} if note else {}
        out = main.run_dialogue_generation(
            cli, npc_a, _hist, conn, _pair_a, sess=ps.NpcParley([A, B]),
            lane="background", **kw)
        full = out[9] or ""
        sysm, _sep, usr = full.partition(
            "\n\n========== USER MESSAGE ==========\n")
        return sysm, usr, full

    sys_p1, usr_p1, full_p1 = build(None)
    sys_p2, usr_p2, _ = build(None)
    sys_n, usr_n, full_n = build(NOTE)
    if not full_p1:
        print("SKIP: no prompt came back to inspect.")
        _restore()
        sys.exit(0)
    check("A1 the invitation is in the USER message tail",
          NOTE in usr_n and usr_n.count(NOTE) == 1)
    check("A2 ...never in the cached system prompt",
          NOTE not in sys_n and "WOULD HAVE YOU WALK WITH THEM" not in sys_n)
    check("A3 ...and the SYSTEM prompt is byte-identical with and without it",
          sys_n == sys_p1)
    if usr_p1 == usr_p2:
        check("A4 ...and the only change to the user message is the note",
              usr_n.replace(NOTE, "", 1) == usr_p1,
              f"{len(usr_n)} vs {len(usr_p1)}")
    else:
        # The builder is not byte-deterministic here (a per-call draw): the
        # exact-diff pin cannot be made on this world; say so, never pass it.
        check("A4 (the builder varies call to call on this world: the note "
              "is checked by position instead)",
              usr_n.index(NOTE) > usr_n.find("THE CONVERSATION SO FAR"))
    check("A5 with no proposal pending nothing of it reaches the prompt",
          "WOULD HAVE YOU WALK" not in full_p1)

    # resolve_turn hands scene_note through as turn_note - and ONLY when given.
    _gen = []

    def _canned_gen(*a, **kw):
        _gen.append(kw)
        return ("t", "", "Aye.", {}, None, False, False, None, "none",
                "probe prompt", None, {})

    _orig_gen = main.run_dialogue_generation
    _orig_cc = getattr(main, "classify_consummation", None)
    ps.release_background()
    _sess_b = ps.NpcParley([A, B])
    _p2, _all2 = main.fetch_characters(conn, scene_ids={A, B})
    _pair = [c for c in _all2 if c["id"] in (A, B)]
    _nd = {c["id"]: c for c in _pair}
    main.run_dialogue_generation = _canned_gen
    try:
        def real_turn(winner_cid, **kw):
            return pt.resolve_turn(
                main, conn, None, None, _pair, _nd, _pair, _nd[winner_cid],
                {"bid": 10, "interrupt": False, "motive": "Two of them."},
                actor=None, source_text=None, trade_side_effects=False,
                full_brackets=False, sniff_acts=True, sess=_sess_b,
                tag="scene", **kw)

        _gen.clear()
        real_turn(B, scene_note=NOTE)
        check("A6 resolve_turn(scene_note=) reaches the builder as turn_note",
              _gen and _gen[-1].get("turn_note") == NOTE,
              str(_gen[-1].get("turn_note") if _gen else None))
        _gen.clear()
        real_turn(B)
        check("A7 ...and no note is passed when there is none",
              _gen and "turn_note" not in _gen[-1])

        # ===================================================================
        # B. THE ACTS: a real structured `lead` comes back as a goto + a place
        # ===================================================================
        print("\n--- B. the acts, through the real resolve_turn ---")
        _menu = {"alias": {"p1": R_DEST}, "places": [
            {"id": R_DEST, "label": DEST_NAME}],
            "people": [], "members": [], "stations": [], "doors": []}

        def deeds_gen(acts):
            def _g(*a, **kw):
                _gen.append(kw)
                return ("t", "", "Come, then.", {}, None, False, False, None,
                        "none", "probe prompt", None,
                        {"deeds": {"structured": True, "acts": acts,
                                   "menu": _menu}})
            return _g

        main.run_dialogue_generation = deeds_gen(
            [{"verb": "lead", "target": "p1"}])
        t_lead = real_turn(A)
        _prop = npc_scene._proposal_of(t_lead)
        check("B1 a structured `lead` is a `goto` action carrying the REAL "
              "place id (and the label)",
              _prop == {"to": R_DEST, "name": DEST_NAME}, str(_prop))
        main.run_dialogue_generation = deeds_gen([{"verb": "go",
                                                   "target": "p1"}])
        t_go = real_turn(A)
        check("B2 a structured `go` proposes the same place",
              npc_scene._proposal_of(t_go) == _prop)
        main.run_dialogue_generation = deeds_gen([{"verb": "follow"}])
        t_fol = real_turn(B)
        check("B3 a structured `follow` is a follow, and proposes nothing",
              npc_scene._follows(t_fol)
              and npc_scene._proposal_of(t_fol) is None)
        main.run_dialogue_generation = deeds_gen([{"verb": "unfollow"}])
        t_unf = real_turn(B)
        check("B4 an `unfollow` is NOT an acceptance",
              not npc_scene._follows(t_unf))
        check("B5 the real resolve_turn moved nobody (no player, no lane)",
              main.character_locations.get(A) == R0
              and main.character_locations.get(B) == R0
              and not (ie._notes.get(A) or {}).get("goto"))
    finally:
        main.run_dialogue_generation = _orig_gen
        if _orig_cc is not None:
            main.classify_consummation = _orig_cc

    # =======================================================================
    # From here: the scene's own machinery, the model's turns scripted.
    # =======================================================================
    pt.resolve_turn = _fake_resolve
    main.fire_reckoning = lambda **kw: _RECK.__setitem__("n", _RECK["n"] + 1)
    main.generate_single_character_memory = lambda *a, **kw: _MEMS.append(a)
    ie._door_allows = lambda *a, **kw: True    # the door law is not on trial
    from db import door_locks as _dl
    _orig_shut = _dl.shut_in
    _dl.shut_in = lambda *a, **kw: False
    main.active_parley_members = set()

    # =======================================================================
    # C + D + G. LEAD + FOLLOW: the whole walk
    # =======================================================================
    print("\n--- C/D/G. lead + follow: pending, answered, walked, resumed ---")
    sc = new_scene()
    sentinel_date = {"n": 1, "directives": {}, "sentinel": True}
    sc["date"] = sentinel_date
    r1 = say("The courtyard would suit us better. Come.",
             actions=lead_act(R_DEST))
    check("C1 a `lead` is a PENDING proposal - nobody moves",
          r1 == "scene:line" and sc["proposal"] is not None
          and sc["proposal"]["by"] == A and sc["proposal"]["to"] == R_DEST
          and locations[A] == R0 and locations[B] == R0
          and not (ie._notes.get(A) or {}).get("goto")
          and not (ie._notes.get(B) or {}).get("goto"),
          f"r1={r1} prop={sc.get('proposal')}")
    check("C2 ...and the asker is told nothing extra (no invitation on THEIR turn)",
          CALLS[-1]["scene_note"] is None)
    r2 = say("I had not thought to leave the hall.")
    check("C3 B's turn carried the INVITATION, verbatim, in scene_note",
          CALLS[-1]["winner"] == B
          and CALLS[-1]["scene_note"] == invitation(SA["name"], DEST_NAME),
          repr(CALLS[-1]["scene_note"]))
    check("C4 an answer with no `follow` lets it LAPSE - nobody moves",
          sc["proposal"] is None and sc["walk"] is None
          and locations[A] == R0 and locations[B] == R0
          and not (ie._notes.get(A) or {}).get("goto")
          and not (ie._notes.get(B) or {}).get("goto")
          and npc_scene.live() is sc, f"r2={r2}")
    r3 = say("Another hour here, then.")
    check("C5 ...and the lapse leaves no invitation on the next turn",
          CALLS[-1]["winner"] == A and CALLS[-1]["scene_note"] is None
          and r3 == "scene:line")

    # The proposal again, and this time the answer is a `follow`. (A spoke
    # last, so B takes the filler turn and A asks again.)
    say("Mm.")
    say("Come, walk with me to the courtyard.", actions=lead_act(R_DEST))
    check("C6 asked again: a fresh pending proposal",
          sc["proposal"] is not None and sc["proposal"]["by"] == A)
    # B answers with `follow` (and a spoken yes).
    sc["turns"][A], sc["turns"][B] = 3, 3
    r4 = say("As you wish.", action="B rises and falls in beside her.",
             actions=follow_act())
    w = sc.get("walk")
    check("D1 `follow` ACCEPTS: the scene is WALKING, led by the one who asked",
          r4 == "scene:walk" and w is not None and w["leader"] == A
          and w["follower"] == B and w["to"] == R_DEST
          and sc["proposal"] is None, f"r4={r4} walk={w}")
    check("D2 both souls are on the idle engine's goto lane, as a scene walk",
          all(((ie._notes.get(c) or {}).get("goto") or {}).get("purpose")
              == npc_scene.WALK_PURPOSE
              and ((ie._notes.get(c) or {}).get("goto") or {}).get("dest")
              == R_DEST for c in (A, B)))
    check("D3 the walk is narrated: the fixed line, filed as the leader's, "
          "stage-flagged",
          sc["lines"][-1] == f"*{SA['name']} leads {SB['name']} toward "
                             f"{DEST_NAME}.*"
          and sc["line_by"][-1] == A
          and npc_scene._stage_flags(sc, len(sc["lines"]))[-1] is True,
          sc["lines"][-1])
    check("D4 ...and parallel lists stay in lockstep (the box zips them)",
          len(sc["lines"]) == len(sc["line_by"]) == len(sc["line_low"])
          == len(sc["line_heard"]))
    log_rows = [r for r in decision_rows("scene:walk")
                if r.get("doing") == sc["lines"][-1]]
    check("D5 ...and shown in the monitor", bool(log_rows))
    check("D6 ...and kept in BOTH souls' witnessed record, not in the history",
          all(any(t == sc["lines"][-1] for _n_, t in sc["sess"].witnessed
                  .get(c, [])) for c in (A, B))
          and all(sc["lines"][-1] not in str(t)
                  for _n_, t in sc["sess"].history))
    ex = npc_scene.room_exchange(R0)
    check("D7 the room's ear carries the stage flag beside the line",
          ex is not None and ex["stage"][-1] is True
          and ex["lines"][-1] == sc["lines"][-1])
    # RE-POINTED 2026-10-06 (conductor phase 3): this asked npc_scene.due() /
    # parked_on_player() whether the lord's game-minute gate could hold a
    # walking scene. The gate is gone from every scene, walking or not, so what
    # is left to pin is that a walking scene carries none.
    check("D8 the walk owns the floor: nothing parks it on the lord's clock "
          "(no gate on the scene, none in the module to ask)",
          "beat_min" not in sc and not hasattr(npc_scene, "due")
          and not hasattr(npc_scene, "parked_on_player"))
    check("D9 nobody can hear two souls walk through a door",
          npc_scene.audible_room() is None)
    calls_before = len(CALLS)
    SCRIPT.append({"speech": "THIS MUST NEVER BE SPOKEN"})
    v_first = pulse()
    check("D10 on the road: one step each, no LLM turn, the scene lives",
          v_first == "scene:walking" and len(CALLS) == calls_before
          and locations[A] != R0 and locations[B] != R0
          and npc_scene.live() is sc, f"v={v_first}")
    # The follower lags a step behind the leader (the leader a pace ahead): the
    # two stand in DIFFERENT ROOMS, which used to close the scene 'they parted'.
    locations[B] = R0
    # ...and the turns are all spent on the road: not 'said their fill' either.
    sc["turns"][A], sc["turns"][B] = 15, 15
    saw_apart = False
    verdicts = [v_first]
    for _ in range(30):
        if locations[A] != locations[B]:
            saw_apart = True
        verdicts.append(pulse())
        if npc_scene.live() is None or not sc.get("walk"):
            break
    SCRIPT.clear()
    check("D11 the scene did NOT close 'they parted' while one lagged "
          "(nor 'said their fill' with the turns spent)",
          saw_apart and npc_scene.live() is sc,
          f"apart={saw_apart} verdicts={verdicts}")
    check("D12 no LLM turn ran on the whole road",
          len(CALLS) == calls_before)
    check("D13 ARRIVAL: both stand in the target, the room is HERE now, the "
          "state is clear",
          "scene:arrived" in verdicts and sc["walk"] is None
          and sc["room"] == R_DEST and locations[A] == R_DEST
          and locations[B] == R_DEST, f"verdicts={verdicts}")
    check("D14 ...and the goto lanes are released (nobody walks on)",
          not (ie._notes.get(A) or {}).get("goto")
          and not (ie._notes.get(B) or {}).get("goto"))
    check("D15 ...arrival is narrated too",
          sc["lines"][-1] == f"*{SA['name']} and {SB['name']} come into "
                             f"{DEST_NAME}.*" and sc["line_by"][-1] == A
          and decision_rows("scene:walk")[-1].get("doing") == sc["lines"][-1])
    check("D16 ...and the room's ear now serves it from the NEW room only",
          npc_scene.room_exchange(R0) is None
          and npc_scene.room_exchange(R_DEST) is not None)
    check("I1 the date's own record was never touched by the walk",
          sc["date"] is sentinel_date and sentinel_date.get("n") == 1)
    # E. the top-up: both were at 15/15; both now have 5 left.
    check("E1 the budget was topped up on arrival: both at 15/15 now have "
          "EXACTLY 5 left",
          sc["turns"][A] == 10 and sc["turns"][B] == 10,
          f"turns={sc['turns']}")
    SCRIPT.append({"speech": "Here, at last, the air is cool."})
    r5 = pulse()
    check("D17 the TALK RESUMES in the new room - the next soul in the "
          "alternation speaks (B answered last, so A)",
          r5 == "scene:line" and CALLS[-1]["winner"] == A
          and sc["room"] == R_DEST and sc["lines"][-1].startswith("Here"))
    check("D18 ...with no invitation left over from the walk - only the "
          "arrival, told to this soul (the walk is done; 10-05 live run)",
          (CALLS[-1]["scene_note"] or "").startswith("YOU HAVE ARRIVED — ")
          and "WOULD HAVE YOU WALK" not in (CALLS[-1]["scene_note"] or "")
          and sc["arrived_note"] is not None
          and sc["arrived_note"]["owed"] == [B])
    SCRIPT.append({"speech": "It is, and quieter too."})
    pulse()
    check("D18b ...the other soul is told on their own next turn, once",
          CALLS[-1]["winner"] == B
          and (CALLS[-1]["scene_note"] or "").startswith("YOU HAVE ARRIVED — ")
          and sc["arrived_note"] is None)
    SCRIPT.append({"speech": "Let us sit."})
    pulse()
    check("D18c ...and then never again",
          CALLS[-1]["scene_note"] is None)
    sentinel_date_after = sc["date"]
    check("I2 ...and it is the same date at the end", sentinel_date_after
          is sentinel_date)

    # E. the top-up in detail (13/15 and 4/15), and a SECOND walk buys NOTHING
    # (10-06: WALK_TOPUPS_PER_SCENE is 1 - a date circled four rooms for 40+
    # lines when the cap was three).
    print("\n--- E. the top-up ---")
    check("E0 the cap is ONE: only a talk's first arrival tops up",
          npc_scene.WALK_TOPUPS_PER_SCENE == 1,
          f"cap={npc_scene.WALK_TOPUPS_PER_SCENE}")
    # A proposes the way back; B accepts by a go to the SAME place.
    sc["last_speaker"] = B
    say("Back to the hall.", actions=lead_act(R0, BACK_NAME))
    check("E2 a SECOND proposal in the same scene is pending",
          sc["proposal"] is not None and sc["proposal"]["to"] == R0)
    r6 = say("Aye, the hall.", actions=go_act(R0, BACK_NAME))
    check("E3 a `go` to the SAME place accepts (no follow needed)",
          r6 == "scene:walk" and sc["walk"] is not None
          and sc["walk"]["leader"] == A and sc["walk"]["to"] == R0,
          f"r6={r6}")
    sc["turns"][A], sc["turns"][B] = 13, 4
    walk_to_the_end()
    check("E4 the SECOND walk's arrival buys no turns: 13/15 stays 13/15 "
          "(2 left), 4/15 stays 4/15",
          sc["turns"][A] == 13 and sc["turns"][B] == 4
          and sc["max_turns"] - sc["turns"][A] == 2, f"turns={sc['turns']}")
    check("E5 ...but the walk itself WORKED (the room moved, the scene lives)",
          sc["room"] == R0 and sc["walk"] is None and npc_scene.live() is sc)
    check("E5b ...and the scene counted both walks toward its cap",
          sc.get("walks") == 2, f"walks={sc.get('walks')}")
    npc_scene.close("probe done")

    # E6: never above the scene's own max
    sc = new_scene(max_turns=3)
    sc["turns"][A], sc["turns"][B] = 2, 0
    say("Come along.", actions=lead_act(R_DEST))
    say("Well enough.", actions=follow_act())
    sc["turns"][A], sc["turns"][B] = 2, 0
    walk_to_the_end()
    check("E6 never above the scene's own max: a 3-turn scene arrives with "
          "3 left at most, nobody's budget lowered",
          sc["turns"][A] == 0 and sc["turns"][B] == 0
          and sc["max_turns"] == 3, f"turns={sc['turns']}")
    npc_scene.close("probe done")

    # =======================================================================
    # C (continued). The other answers.
    # =======================================================================
    print("\n--- C. go + go-same, a different place, a repeat, unreachable ---")
    sc = new_scene()
    say("I would see the courtyard.", actions=go_act(R_DEST))
    check("C7 a bare `go` is a proposal too",
          sc["proposal"] and sc["proposal"]["to"] == R_DEST)
    r = say("And I.", actions=go_act(R_DEST))
    check("C8 go + go-SAME accepts", r == "scene:walk" and sc["walk"])
    npc_scene.close("probe done")

    sc = new_scene()
    say("To the courtyard.", actions=lead_act(R_DEST))
    r = say("Lead on.", actions=lead_act(R_DEST))
    check("C9 go/lead + `lead` to the same place accepts too",
          r == "scene:walk" and sc["walk"])
    npc_scene.close("probe done")

    sc = new_scene()
    say("The courtyard.", actions=go_act(R_DEST))
    r = say("The chapel is nearer.", actions=go_act(MID, MID_NAME))
    check("C10 a DIFFERENT place does not accept: the first lapses, nobody "
          "moves, and the counter stands as a fresh proposal by the answerer",
          r == "scene:line" and sc["walk"] is None
          and sc["proposal"] and sc["proposal"]["by"] == B
          and sc["proposal"]["to"] == MID
          and locations[A] == R0 and locations[B] == R0, str(sc["proposal"]))
    say("Then the nearer one.", actions=follow_act())
    check("C11 ...and A's `follow` accepts B's counter: B leads",
          sc["walk"] and sc["walk"]["leader"] == B
          and sc["walk"]["to"] == MID, str(sc.get("walk")))
    npc_scene.close("probe done")

    # asked again keeps it; dropped lapses it (the same speaker twice running)
    sc = new_scene()
    spk = SA
    t_go = {"actions": go_act(R_DEST)}
    npc_scene._judge_walk(conn, fort, sc, spk, t_go, locations, player_id, NOW)
    p0 = sc["proposal"]
    npc_scene._judge_walk(conn, fort, sc, spk, t_go, locations, player_id, NOW)
    check("C12 the same speaker asking again while pending KEEPS it as it "
          "was", sc["proposal"] is p0 and p0 is not None)
    npc_scene._judge_walk(conn, fort, sc, spk, {"actions": []}, locations,
                          player_id, NOW)
    check("C13 ...and the asker speaking again without it lets it drop",
          sc["proposal"] is None)
    npc_scene._judge_walk(conn, fort, sc, SA,
                          {"actions": go_act("probe_no_such_room", "Nowhere")},
                          locations, player_id, NOW)
    check("C14 a place with no way there proposes nothing",
          sc["proposal"] is None)
    npc_scene._judge_walk(conn, fort, sc, SA, {"actions": go_act(R0, "Here")},
                          locations, player_id, NOW)
    check("C15 ...nor does a place they already stand in",
          sc["proposal"] is None)
    npc_scene._judge_walk(conn, fort, sc, SA, {"actions": [
        {"verb": "goto", "kind": "goto", "ok": True, "target": "the hall"}]},
        locations, player_id, NOW)
    check("C16 ...nor a bracket-lane goto that names words but no place id",
          sc["proposal"] is None)
    # a third soul in the handoff's session: walks are for TWO.
    sc["sess"].members.add("probe_third_soul")
    npc_scene._judge_walk(conn, fort, sc, SA, t_go, locations, player_id, NOW)
    check("I3 a scene with a third soul in its session proposes no walk",
          sc["proposal"] is None)
    sc["sess"].members.discard("probe_third_soul")
    # THE TWO GUARDS the live run forced (npc_scene.WALK_TOPUPS_PER_SCENE and
    # the same-name rule): a keep with a garderobe on every floor had the same
    # two souls "lead" each other from one "Garderobe" to the next, four walks
    # in forty pulses, every arrival topping the budget up again.
    npc_scene._judge_walk(conn, fort, sc, SA,
                          {"actions": go_act(R_DEST, BACK_NAME)}, locations,
                          player_id, NOW)
    check("C19 a place that carries the SAME NAME as the room they stand in "
          "is nowhere new: no proposal", sc["proposal"] is None)
    npc_scene.close("probe done")

    # ...and past the cap the walk still WORKS but stops buying turns: the
    # budget, not a refusal, ends the wandering.
    sc = new_scene()
    sc["walks"] = npc_scene.WALK_TOPUPS_PER_SCENE        # this is the 2nd walk (past the cap of one)
    say("Come.", actions=lead_act(R_DEST))
    r = say("Aye.", actions=follow_act())
    check("C20 a talk that has already had its top-ups still WALKS (the walk "
          "is never refused)",
          r == "scene:walk" and sc["walk"] is not None
          and sc["walks"] == npc_scene.WALK_TOPUPS_PER_SCENE + 1, f"r={r}")
    sc["turns"][A], sc["turns"][B] = 14, 9
    walk_to_the_end()
    check("C21 ...and its arrival buys NO turns (the budget is left as it "
          "stood)", sc["turns"][A] == 14 and sc["turns"][B] == 9
          and sc["room"] == R_DEST, f"turns={sc['turns']}")
    npc_scene.close("probe done")
    sc = new_scene()
    sc["walks"] = npc_scene.WALK_TOPUPS_PER_SCENE - 1    # the 1st walk - the last one inside the cap
    say("Come.", actions=lead_act(R_DEST))
    say("Aye.", actions=follow_act())
    sc["turns"][A], sc["turns"][B] = 14, 9
    walk_to_the_end()
    check("C22 the last walk inside the cap still tops up (14/15 -> 5 left)",
          sc["turns"][A] == 10 and sc["turns"][B] == 9,
          f"turns={sc['turns']}")
    npc_scene.close("probe done")

    # THE MASKED PAIR: the invitation names the asker as THE ANSWERER's eyes
    # know them; the box's narration names both as the LORD's eyes do.
    sc = new_scene()
    _lm = npc_scene._label_maps(conn, SA, SB)
    _label = (_lm.get(B) or {}).get(SA["name"])
    sc["labels"] = {B: {SA["name"]: "a tall stranger in blue"}}
    sc["sess"].label_maps = sc["labels"]
    say("Come.", actions=lead_act(R_DEST))
    say("Hm.")
    # (the scene re-asks the ledger each turn while any side reads the other
    # as a coat and a bearing - so the label is whatever the ledger says; a
    # pair who know each other's names is simply named)
    check("C17 a stranger asker is named by what the answerer's eyes know",
          CALLS[-1]["scene_note"] == invitation(_label or SA["name"],
                                                DEST_NAME),
          repr(CALLS[-1]["scene_note"]))
    check("C18 ...and is never the true name when the eyes do not know it",
          _label is None or SA["name"] not in CALLS[-1]["scene_note"],
          repr(CALLS[-1]["scene_note"]))
    npc_scene.close("probe done")
    _unmet = None
    for m_ in roster:
        c_ = m_["cid"]
        if c_ in (A, B, player_id) or m_["is_placeholder"]:
            continue
        if not rows("MATCH (a:Character {id: $a})-[r:HAS_MET]-(b:Character "
                    "{id: $b}) RETURN r", {"a": c_, "b": player_id}):
            _unmet = m_
            break
    if _unmet:
        check("G1 the lord's copy of the narration never names a soul he has "
              "not met",
              npc_scene._lord_name(conn, _unmet, player_id)
              != _unmet["name"],
              npc_scene._lord_name(conn, _unmet, player_id))
    else:
        check("G1 (every soul on this roster has met the lord: nothing to "
              "mask)", True)

    # =======================================================================
    # F. FAILURE: closes with the reason logged, nobody left walking
    # =======================================================================
    print("\n--- F. failure ---")
    sc = new_scene()
    say("Come.", actions=lead_act(R_DEST))
    say("Yes.", actions=follow_act())
    pulse()
    ie._notes[B].pop("goto", None)          # pulled off the road
    r = pulse()
    check("F1 a soul pulled off the road CLOSES the scene, reason logged",
          r == "scene:walk-failed" and npc_scene.live() is None
          and "stopped on the way" in last_close_reason()
          and SB["name"] in last_close_reason().split("failed -")[-1],
          last_close_reason())
    check("F2 ...and nobody is left walking",
          not (ie._notes.get(A) or {}).get("goto")
          and not (ie._notes.get(B) or {}).get("goto"))

    sc = new_scene()
    say("Come.", actions=lead_act(R_DEST))
    ie._notes[B] = {"search": {"target": "somebody"}}   # an errand holds B
    r = say("Yes.", actions=follow_act())
    check("F3 a walk that cannot BEGIN closes the scene, reason logged, and "
          "does not strand the leader on the road",
          r == "scene:walk-failed" and npc_scene.live() is None
          and "could not begin" in last_close_reason()
          and not (ie._notes.get(A) or {}).get("goto"), last_close_reason())
    ie._notes.pop(B, None)

    sc = new_scene()
    say("Come.", actions=lead_act(R_DEST))
    say("Yes.", actions=follow_act())
    sc["walk"]["ticks"] = npc_scene.WALK_MAX_TICKS      # one more is too many
    for c in (A, B):                                    # nobody can move
        locations[c] = R0
        g = ie._notes[c]["goto"]
        g["last_step_tick"] = 10 ** 9
        g["last_step_min"] = 10 ** 9
    r = pulse()
    check("F4 a walk that goes nowhere is stopped by its own tick budget",
          r == "scene:walk-failed" and npc_scene.live() is None
          and "went nowhere" in last_close_reason(), last_close_reason())
    check("F5 ...and releases both lanes",
          not (ie._notes.get(A) or {}).get("goto")
          and not (ie._notes.get(B) or {}).get("goto"))

    sc = new_scene()
    say("Come.", actions=lead_act(R_DEST))
    say("Yes.", actions=follow_act())
    pulse()
    npc_scene.close("the lord stepped into their talk")
    check("F6 a scene closed mid-walk (the lord stepped in) cancels both "
          "walks - no soul walks on to an empty room",
          not (ie._notes.get(A) or {}).get("goto")
          and not (ie._notes.get(B) or {}).get("goto")
          and npc_scene.live() is None)

    # =======================================================================
    # H. WORDLESS TURNS and STAGE DIRECTIONS
    # =======================================================================
    print("\n--- H. wordless turns, stage directions ---")
    sc = new_scene()
    say("Good morrow.")
    real0 = sc["real_lines"]
    n0 = len(sc["lines"])
    say("", action="Richard keeps pace a step behind, eyes on the floor.",
        actions=follow_act())
    check("H1 a wordless turn files its beat as a stage direction",
          len(sc["lines"]) == n0 + 1
          and sc["lines"][-1] == "*Richard keeps pace a step behind, eyes on "
                                 "the floor.*"
          and sc["line_by"][-1] == B
          and npc_scene._stage_flags(sc, len(sc["lines"]))[-1] is True,
          str(sc["lines"][-2:]))
    check("H2 ...so the alternation SHOWS (A, then B - not A twice)",
          sc["line_by"][-2:] == [A, B])
    check("H3 ...it counts toward NO reckoning (real_lines is speech)",
          sc["real_lines"] == real0)
    check("H4 ...and rides the monitor",
          any(r.get("doing") == sc["lines"][-1]
              for r in decision_rows("scene:beat")))
    check("H5 ...with every parallel list in lockstep",
          len(sc["lines"]) == len(sc["line_by"]) == len(sc["line_low"])
          == len(sc["line_heard"]))
    n1 = len(sc["lines"])
    t_before = dict(sc["turns"])
    say("", action="")
    check("H6 empty speech AND empty beat stays dropped (the turn still "
          "counts)",
          len(sc["lines"]) == n1 and sc["turns"] != t_before)
    n2 = len(sc["lines"])
    say("", action='She says "hush" with a finger to her lips, *quietly*.')
    check("H7 a beat with quotes/asterisks is filed as a clean stage "
          "direction",
          len(sc["lines"]) == n2 + 1
          and npc_scene._stage_flags(sc, len(sc["lines"]))[-1]
          and '"' not in sc["lines"][-1]
          and sc["lines"][-1].count("*") == 2, sc["lines"][-1])
    # the echo guard compares against what was SAID, never a stage direction
    npc_scene.close("probe done")
    sc2 = new_scene()
    say("We shall take the air in the courtyard together.")
    say("", action="B nods, and they come into the courtyard together.")
    n3 = len(sc2["lines"])
    say("They come into the courtyard together.")
    check("H8 a speech that merely repeats what a stage direction narrates "
          "is not an echo of it (the guard reads what was SAID)",
          len(sc2["lines"]) == n3 + 1
          and sc2["lines"][-1].startswith("They come"),
          str(sc2["lines"][-2:]))
    npc_scene.close("probe done")

    # a stage direction is never a speech bubble, never a door's voice
    sc = new_scene()
    locations[player_id] = R0
    main.active_parley_members = {player_id, "probe_parley_npc"}
    npc_scene.pop_scene_talk(player_id, locations)   # drain anything earlier
    say("A fine day for it.")
    say("", action="B inclines their head.")
    # (pop_parley_talk became pop_scene_talk, conductor phase 3: every line the
    # lord hears rides the pulse as a bubble, his parley open or not. The
    # parley is kept here on purpose - it is the case that has no Join.)
    talk = npc_scene.pop_scene_talk(player_id, locations)
    texts = [ln["text"] for ln in (talk or {}).get("lines", [])]
    check("H9 a spoken line rides the pulse as a bubble - a stage direction "
          "never does (and under his own parley it carries no Join)",
          texts == ["A fine day for it."] and talk["joinable"] is False,
          str(talk))
    say("", action="A looks out of the window.")
    check("H10 ...and a beat alone leaves nothing to carry",
          npc_scene.pop_scene_talk(player_id, locations) is None)
    main.active_parley_members = set()
    locations[player_id] = "probe_lord_elsewhere"
    check("H11 a door hears the words, not the stage directions",
          de.overhear_lines(R0, NOW, max_lines=2) == ["A fine day for it."],
          str(de.overhear_lines(R0, NOW, max_lines=2)))
    entry = de.exchange_for_entry(conn, fort, R0, NOW)
    check("H12 walking in on it, he is told the SPOKEN words",
          entry is not None
          and all(not ln.startswith("*") for ln in entry["lines"]),
          str(entry))
    # a scene whose only lines are stage directions is not audible
    sc["lines"], sc["line_by"], sc["line_low"] = [], [], []
    sc["line_heard"], sc["line_stage"] = [], []
    npc_scene._file_stage_line(sc, A, "*A waits.*", False, True)
    check("H13 a scene that has only filed stage directions makes no murmur",
          npc_scene.audible_room() is None)
    sc["lines"].append("Well met.")
    sc["line_by"].append(B)
    sc["line_low"].append(False)
    check("H14 ...once a soul speaks it does", npc_scene.audible_room() == R0)
    npc_scene.close("probe done")

    # OLD SCENES: a scene dict without the new keys still reads
    npc_scene._scene = {"room": "room_old", "fort": fort,
                        "a": {"cid": A, "name": SA["name"]},
                        "b": {"cid": B, "name": SB["name"]},
                        "lines": ["Hail.", "Well met."],
                        "line_by": [A, B], "line_low": [False, False]}
    ex_old = npc_scene.room_exchange("room_old")
    check("I4 a scene born without the walk's keys still serves its room",
          ex_old is not None and ex_old["stage"] == [False, False]
          and ex_old["lines"] == ["Hail.", "Well met."])
    npc_scene._scene = None
    ps.release_background()

    # W4.2 (G#20): the way shut, the pair talk on where they stood IN THE HOLD
    # THEY HAD - the intimate hold set down for the walk is taken up again.
    sc = new_scene()
    ie._held_poses.pop(A, None)
    ie._held_poses.pop(B, None)
    sc["walk_hold"] = {"verb": "embrace", "nature": "intimate", "variant": None,
                       "variant_by": None, "moved_by": None, "by": A}
    sc["walk"] = {"leader": A, "follower": B, "to": R_DEST, "name": DEST_NAME,
                  "from": R0, "ticks": 0, "held": False, "started_min": NOW}
    r_wb = npc_scene._walk_barred(conn, sc, locations, player_id, NOW)
    _pw = ie.pose_of(A) or {}
    check("W1 a barred walk keeps its hold: the embrace is back, intimate, and "
          "walk_hold is spent",
          r_wb == "scene:walk-barred" and _pw.get("verb") == "embrace"
          and _pw.get("nature") == "intimate" and B in (_pw.get("partners") or [])
          and sc.get("walk_hold") is None and R_DEST in sc.get("refused_rooms", []),
          f"{r_wb} {_pw}")
    npc_scene.close("probe done")
    ie._held_poses.pop(A, None)
    ie._held_poses.pop(B, None)
finally:
    try:
        _dl.shut_in = _orig_shut
    except Exception:
        pass
    _restore()
    npc_scene._scene = None
    ps.release_background()
    time.sleep(0.3)      # the memory writers' daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
