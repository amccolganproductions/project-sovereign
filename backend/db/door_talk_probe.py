"""
THE PAGE TALKS AT THE DOOR FIRST (bf1107b P4, user 11-07: "page answers, opens
a parley with a person at the door. They talk. Then the page leaves that
conversation, comes to me, and says what they want. Those chips are options.
He leaves my chat, goes back to them and relays the info.").

Pins (the model is stubbed; no LLM):
  A. A page-answered knock with a voice opens an npc_scene at the THRESHOLD:
     the play's stage is 'door_talk', the scene spans the two rooms of the one
     doorway, is private (no joiner), the deed menu is told the door is open
     (sess.across_door), and the lord hears/sees it from EITHER room.
  B. The cast across the doorway is not 'parted' / stale; the scene's room is
     never overwritten; nobody is walked off it.
  C. When the scene closes, what the CALLER actually said becomes the words the
     page carries (seeker_line), and the stage moves to 'relay'.
  D. A page not in the lord's room really WALKS to him before he speaks the
     relay (no line while he is on the road); then the stage is 'await'.
  E. A taken background slot, or no voice (NO_LLM), falls straight to 'relay'
     with the hunt's opening as before.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe door_talk_probe
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

import parley_turn as pt  # noqa: E402
from db import door_engine as dr  # noqa: E402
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
fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
player_id = prow[0][0]
chain = ph.fort_room_chain(conn, fort, want=3)
if not chain or len(chain) < 3:
    print("SKIP: no chain of three rooms in this fort.")
    sys.exit(0)
roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60
souls = []
for m in roster:
    if (not m["is_placeholder"] and m["cid"] != player_id
            and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])):
        souls.append(m)
    if len(souls) == 2:
        break
if len(souls) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
SEEK, PAGE = souls[0]["cid"], souls[1]["cid"]
SEEK_NAME, PAGE_NAME = souls[0]["name"], souls[1]["name"]
LORD_ROOM, DOOR_TO, FAR = chain[0], chain[1], chain[2]

OPENING = "The granary is failing and I must speak to the lord."
SAID = "The reeve has stolen the winter seed."
locations = {}
KNOCK = {"seeker_cid": SEEK, "seeker_name": SEEK_NAME, "fort_id": fort,
         "page_cid": PAGE, "page_name": PAGE_NAME,
         "room_id": LORD_ROOM, "door_to": DOOR_TO}

_orig = {"resolve": pt.resolve_turn, "reck": main.fire_reckoning,
         "mem": main.generate_single_character_memory,
         "door": ie._door_allows, "live": ie._main_live}
_RELAY_CALLS = []


def _fake_resolve(*a, **kw):
    winner = a[7]
    speech = SAID if winner["id"] == SEEK else "Say on; I will tell him."
    sess = kw["sess"]
    sess.history.append((winner["name"], speech))
    for mid in list(getattr(sess, "members", []) or []):
        sess.witnessed.setdefault(mid, []).append((winner["name"], speech))
    return {"speech": speech, "action": "", "actions": [], "leave_room": False}


def _create(**kw):
    msgs = kw.get("messages") or []
    _RELAY_CALLS.append(msgs[1]["content"] if len(msgs) > 1 else "{}")
    msg = types.SimpleNamespace(content='{"line": "He pleads the granary, my lord."}',
                                reasoning_content="")
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


_stub_ai = types.SimpleNamespace(chat=types.SimpleNamespace(
    completions=types.SimpleNamespace(create=_create)))
_fake = types.SimpleNamespace(ai_client=_stub_ai,
                              active_parley_members={player_id},
                              turns_since_last_speech={},
                              pending_join_requests=set())


def fresh():
    ps.release_background()
    npc_scene._scene = None
    dr._plays.clear()
    dr._directed.clear()
    ie._notes.clear()
    locations.clear()
    locations.update({PLAYER: LORD_ROOM, PAGE: LORD_ROOM, SEEK: DOOR_TO})


PLAYER = player_id


def pulse():
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, fort, locations, roster, player_id, [], NOW)
    return npc_scene.advance(conn, fort, locations, roster, player_id, [],
                             object(), NOW)


def play():
    return next(iter(dr._plays.values()), None)


_no_llm = os.environ.pop("SOVEREIGN_NO_LLM", None)
try:
    pt.resolve_turn = _fake_resolve
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    ie._door_allows = lambda *a, **kw: True
    ie._main_live = lambda: _fake

    # --- A. the talk opens at the threshold ---------------------------------
    fresh()
    pid = dr.begin_page_relay(conn, dict(KNOCK), OPENING, locations, player_id,
                              NOW)
    rec, sc = play(), npc_scene.live()
    check("A1 with a voice the play starts at 'door_talk', a scene is live",
          pid and rec and rec["stage"] == "door_talk" and sc is not None
          and sc.get("door_play") == pid, f"{rec and rec['stage']}")
    check("A2 the scene is the caller (mover) and the page across ONE doorway",
          sc and sc["a"]["cid"] == SEEK and sc["b"]["cid"] == PAGE
          and set(sc["threshold"]) == {LORD_ROOM, DOOR_TO}
          and sc["max_turns"] == dr.DOOR_TALK_TURNS)
    check("A3 private: nobody may join; the deed menu is told the door is open",
          npc_scene.is_private(sc) and sc["sess"].across_door == "open"
          and npc_scene.can_join(conn, sc, "someone_else", locations)[0]
          is not None)
    check("A4 the lord hears it from EITHER room",
          npc_scene._player_sees(locations, player_id)
          and not npc_scene._player_sees({player_id: DOOR_TO}, "nobody")
          and npc_scene._player_sees({player_id: DOOR_TO}, player_id)
          and not npc_scene._player_sees({player_id: FAR}, player_id))

    # --- B/C. it runs across two rooms, then the page has the caller's words -
    for _ in range(14):
        pulse()
        if npc_scene.live() is None:
            break
        check_room = npc_scene.live()
        if check_room is not None and check_room["room"] != LORD_ROOM:
            break
    check("B1 it ran to its end across the doorway (not 'parted', room fixed)",
          npc_scene.live() is None and rec["stage"] == "relay",
          f"live={npc_scene.live() is not None} stage={rec['stage']}")
    check("C1 the caller's actual words became the page's report material",
          SAID in (rec.get("seeker_line") or "")
          and OPENING.split(".")[0] in (rec.get("seeker_line") or "")
          and rec.get("door_said") is True, f"{rec.get('seeker_line')}")

    # --- relay: page in the lord's room -> delivered at once ----------------
    del _RELAY_CALLS[:]
    dr.on_pump(conn, fort, locations, roster, player_id, [], NOW + 1)
    check("C2 the relay is delivered to the lord (his open talk); chips wait",
          rec["stage"] == "await" and rec["directed_queued"]
          and any(SAID.rstrip(".") in c for c in _RELAY_CALLS), f"{rec['stage']} {_RELAY_CALLS}")

    # --- D. the page really walks to the lord -------------------------------
    fresh()
    pid2 = dr.begin_page_relay(conn, dict(KNOCK), OPENING, locations,
                               player_id, NOW)
    rec2 = play()
    npc_scene.close("the probe ends it")
    check("D0 closing the talk early still hands the page the hunt's opening",
          rec2["stage"] == "relay" and OPENING in (rec2.get("seeker_line") or ""))
    locations[PAGE] = FAR            # he is not in the lord's room
    del _RELAY_CALLS[:]
    dr.on_pump(conn, fort, locations, roster, player_id, [], NOW + 1)
    check("D1 the page sets out to the lord and says nothing on the road",
          rec2["stage"] == "relay" and ie.goto_dest_of(PAGE) == LORD_ROOM
          and not _RELAY_CALLS, f"{ie.goto_dest_of(PAGE)} {_RELAY_CALLS}")
    for k in range(10):
        ie._pulse_tick["n"] += 1
        ie._advance_gotos(conn, fort, locations, roster, player_id, [], NOW + 2 + k)
        if locations.get(PAGE) == LORD_ROOM and not ie.goto_dest_of(PAGE):
            break
    dr.on_pump(conn, fort, locations, roster, player_id, [], NOW + 20)
    check("D2 arrived, he speaks the relay: stage 'await'",
          locations.get(PAGE) == LORD_ROOM and rec2["stage"] == "await",
          f"{locations.get(PAGE)} {rec2['stage']}")
    # bf1107b r2 (Argon): the leg is forgotten on arrival, and the lord's chip takes
    # the page out of the LIVE parley roster (the chip call hands a throwaway set).
    check("G1 arrived and relayed: the walk leg is forgotten",
          "walk_dest" not in rec2 and "walk_failed" not in rec2, dict(rec2))
    _fake.active_parley_members.add(PAGE)
    _ans = dr.maybe_catch_answer(conn, {"id": player_id, "name": "The Lord"},
                                 f"door:{rec2['id']}", {PAGE},
                                 None, None, None, None, None, verdict="wait")
    check("G2 the lord's chip clears the page from his parley roster",
          PAGE not in _fake.active_parley_members and (_ans or {}).get("ok"),
          (_ans, _fake.active_parley_members))

    # --- G. the lord clicks 'Have <page> answer' with the page IN his parley -
    fresh()
    _fake.active_parley_members.add(PAGE)
    dr.begin_page_relay(conn, dict(KNOCK), OPENING, locations, player_id, NOW)
    check("G3 the page is taken out of the roster as he goes to the door",
          PAGE not in _fake.active_parley_members, _fake.active_parley_members)
    _sc3 = npc_scene.live()
    pulse()
    check("G4 the door talk is not killed on its first pulse as 'the lord called one away'",
          _sc3 is not None and npc_scene.live() is _sc3,
          f"{_sc3} {npc_scene.live()}")

    # --- E. a taken slot, or no voice -> straight to 'relay' ----------------
    fresh()
    blocker = ps.NpcParley(["x", "y"])
    ps.claim_background(blocker)
    dr.begin_page_relay(conn, dict(KNOCK), OPENING, locations, player_id, NOW)
    r3 = play()
    check("E1 the keep's background slot taken -> stage 'relay', no scene",
          r3 and r3["stage"] == "relay" and r3.get("scene") is None
          and npc_scene.live() is None
          and r3["seeker_line"] == OPENING, f"{r3 and r3['stage']}")
    fresh()
    os.environ["SOVEREIGN_NO_LLM"] = "1"
    dr.begin_page_relay(conn, dict(KNOCK), OPENING, locations, player_id, NOW)
    r4 = play()
    check("E2 no voice (NO_LLM) -> stage 'relay', no scene opened",
          r4 and r4["stage"] == "relay" and npc_scene.live() is None)
    os.environ.pop("SOVEREIGN_NO_LLM", None)
finally:
    pt.resolve_turn = _orig["resolve"]
    main.fire_reckoning = _orig["reck"]
    main.generate_single_character_memory = _orig["mem"]
    ie._door_allows = _orig["door"]
    ie._main_live = _orig["live"]
    if _no_llm is not None:
        os.environ["SOVEREIGN_NO_LLM"] = _no_llm
    npc_scene._scene = None
    ps.release_background()
    dr._plays.clear()
    dr._directed.clear()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
