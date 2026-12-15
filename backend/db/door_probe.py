"""The door epic's probe — the page at the threshold, end to end (D1-D17).

Headless (NO_LLM): every model stage runs its understudy; the play's
choreography, holds, releases, consequences and the storm dedupe fix are
pinned deterministically. Parley state is a fake-main shim.

Run on a world COPY (the active world is locked while the game runs):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 door_probe.py -World <world>
"""
import os
import sys
import time as _time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import door_engine as dr  # noqa: E402
from db import errand_engine as ee  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


import tick_engine  # noqa: E402
locations = {}
tick_engine.configure(conn, None, lambda: locations)
ee._errands.clear()

from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(conn)  # a fresh world's keep is a shell
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort found"
player_id = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                 "RETURN c.id")[0][0]

# Mid-morning: doors open, pages on duty.
now0 = (de.now_abs(conn) // 1440) * 1440 + 10 * 60
conn.execute("MATCH (g:GameState) SET g.current_time = $t",
             {"t": int(now0 % 1440)})
now_min = de.now_abs(conn)

roster = de._load_roster(conn, fort)
from db.household_generator import page_of  # noqa: E402
page = page_of(conn, player_id)
assert page, "the player keeps no page in this world"
prow = rows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": page})
page_name = prow[0][0]

seeker_m = next((m for m in roster
                 if not m["is_placeholder"] and m["cid"] not in (page,)
                 and m["cid"] != player_id), None)
assert seeker_m, "no enriched seeker on the roster"
SK, SK_NAME = seeker_m["cid"], seeker_m["name"]
# The lord must have MET him, or D4/D5 assert the wrong thing. This probe was
# authored against a save world where that acquaintance happened to exist
# (`9734901`); on a clean world there is no HAS_MET for ordinary staff, so
# _seeker_shown_name masks the name into "a figure in..." and the assertions
# about the page naming his caller fail for a reason that is not the door.
#
# Written on the PROBE'S OWN CONNECTION. household_generator._mark_acquainted
# would be the obvious call, but it imports `main`, which opens a second
# connection to a database this probe already holds — "Could not set lock on
# file" — and its own except swallows that, so the edge silently never appears.
try:
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:HAS_MET]->(b)", {"a": SK, "b": player_id})
except Exception as _mx:
    print(f"[probe] HAS_MET seed skipped: {_mx}")

lord_room = ie._schedule_room(conn, fort, seeker_m["cid"], seeker_m, now_min)
assert lord_room, "no schedule room"
from db import sneak_state  # noqa: E402
adj = [r for r in sneak_state._adjacent_rooms(conn, lord_room)]
assert adj, "the lord's room has no adjacent room (no door?)"
passage = adj[0]

locations.clear()
locations[player_id] = lord_room
locations[page] = lord_room
locations[SK] = passage

ie._notes.clear()
ie._live_approaches.clear()
dr._plays.clear()
dr._directed.clear()


def seeker_ctx():
    return {"cid": SK, "name": SK_NAME, "fort_id": fort}


def stage(dec_extra=None, cordial=True, now=None):
    evs = []
    dec = {"opening": "About the granary, my lord."}
    dec.update(dec_extra or {})
    _now = now if now is not None else now_min
    # (bug inbox 10-21 eve) _stage_arrival no longer calls the page's door play:
    # a bar is answered by `_begin_knock` and an open room by the caller's own
    # interrupt-or-wait ask. The play is still the engine for a barred room
    # that a page answers, so D1-D19 drive it directly, as the wiring did.
    res = dr.try_intercept(conn, seeker_ctx(), dec, locations, player_id, evs,
                           lord_room, cordial, _now)
    if res:
        return res, evs
    res = ie._stage_arrival(conn, seeker_ctx(), dec, locations, player_id,
                            evs, lord_room, cordial=cordial, now_min=_now)
    return res, evs


def heard(evs):
    """What reached the lord: feed lines plus the speech bubbles queued on
    npc_scene (bug inbox 10-21 eve: door lines are SPEECH, not Chronicle
    text). Drains the bubble queue."""
    from db import npc_scene as _ns
    out = list(evs) + [l["text"] for l in _ns._talk["lines"]]
    del _ns._talk["lines"][:]
    return out


def live_play():
    return dr.active_play(fort)


# --- D1: no page at the door -> the linger queue, unchanged ----------------
# Genuinely elsewhere: a room flanking NEITHER side of the door (the
# passage now counts as keeping it — the wait-without post, D18).
locations[page] = "probe_far_room"
ie._live_approaches["ev_dummy"] = {"cid": "x",
                                   "deadline": _time.monotonic() + 999}
res, evs = stage()
check("D1 with the page elsewhere, the queue takes the seeker",
      res == "seek:waits" and live_play() is None
      and any("lingers nearby" in e for e in evs), f"got {res}, evs={evs[:1]}")
dr._plays.clear()
ie._notes.pop(SK, None)
locations[SK] = passage  # the linger walked them in; back to the threshold

# --- D2: the intercept takes; the seeker holds at the threshold ------------
locations[page] = lord_room
res, evs = stage()
rec = live_play()
check("D2 the page meets the seeker at the door",
      res == "seek:door" and rec is not None and rec["stage"] == "ask"
      and any(page_name in e for e in evs) and heard(evs) == list(evs),
      f"got {res}, evs={evs[:2]}")
check("D2 ...the page is engaged; the errand board knows",
      ee.page_engaged(page))
check("D17 ...and the seeker has NOT entered the lord's room",
      locations.get(SK) == passage and rec["threshold_room"] == passage)
check("D12 ...their league turn is held for the play",
      (ie._notes.get(SK) or {}).get("next_after", 0) >= now_min + 300)

# --- D13: the keep's one background-conversation slot is untouched ---------
from parley_session import NpcParley, claim_background, release_background  # noqa: E402
_sess_pin = NpcParley(["pin_a", "pin_b"])
_claimed = claim_background(_sess_pin)
if _claimed:
    release_background(_sess_pin)
check("D13 a scene elsewhere is never blocked by the door play", _claimed)

# --- D14: a second seeker during a live play falls to the queue ------------
took = dr.try_intercept(conn, {"cid": "someone_else", "name": "Someone Else",
                               "fort_id": fort},
                        {"opening": "A word."}, locations, player_id, [],
                        lord_room, True, now_min)
check("D14 one play at a time — the second seeker is not taken", took is None)

# --- D3: not urgent -> "I shall return" and an honest deferral -------------
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)  # arms ask
evs = []
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": False,
                    "line": "Another hour, then."},
                   SK, locations, player_id, evs, now_min)
n = ie._notes.get(SK) or {}
check("D3 a patient seeker defers — spoken, released, retry armed",
      rec["outcome"] == "deferred" and "door" not in n
      and n.get("next_after", 0) > now_min
      and passage in dr.murmur_rooms()      # across the door: murmur, no words
      and not any("Another hour" in e for e in heard(evs))
      and any("withdraws" in e for e in evs), f"evs={evs}")

# --- D4: pressing -> the relay stages the page's approach (lord free) ------
dr._plays.clear()
ie._notes.pop(SK, None)
res, evs = stage()
rec = live_play()
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": True,
                    "line": "It cannot keep — I must see him now."},
                   SK, locations, player_id, [], now_min)
ie._live_approaches.pop("ev_dummy", None)  # the lord's earlier audience ends
evs2 = []
dr.on_pump(conn, fort, locations, roster, player_id, evs2, now_min)
beat = rows("MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
            "AND e.subject_id = $p AND e.state = 'scheduled' "
            "RETURN e.id, e.detail ORDER BY e.abs_minute DESC LIMIT 1",
            {"p": page})
import json as _json  # noqa: E402
_det = _json.loads(beat[0][1]) if beat else {}
check("D4 the page carries the word — his own approach, flagged as relay",
      rec["stage"] == "await" and beat
      and (_det.get("flags") or {}).get("door_relay") == rec["id"]
      and (_det.get("opening") or "") == "",
      f"stage={rec['stage']}, det={_det.get('flags')}")

# --- D5: lord mid-parley -> the directed line, single-consume --------------
dr._plays.clear()
ie._notes.pop(SK, None)
ie._live_approaches.clear()
_fake = types.SimpleNamespace(
    active_parley_members={player_id, "some_courtier"},
    turns_since_last_speech={}, pending_join_requests=set())
_old_main_live = ie._main_live
ie._main_live = lambda: _fake

res, _ = stage()
rec = live_play()
check("D5 a mid-parley lord still gets the door play opened",
      res == "seek:door" and rec is not None, f"got {res}")
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": True,
                    "line": "Now, I said."},
                   SK, locations, player_id, [], now_min)
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
check("D5 ...the relay waits as a directed line",
      rec["stage"] == "await" and dr.directed_waiting())
_dl = dr.pop_directed_line()
check("D5 ...consumed exactly once, with the seeker named",
      _dl is not None and dr.pop_directed_line() is None
      and (_dl or {}).get("line") == "",
      f"line={(_dl or {}).get('line')}")

# --- D16: words about something else are not an answer ---------------------
_fake.active_parley_members.add(page)
sess = [(page_name, _dl["line"]), ("A Courtier", "The tithe, my lord—")]
sess.append(("The Lord", "As I was saying of the harvest, go on."))
out = dr.maybe_catch_answer(conn, {"id": player_id, "name": "The Lord"},
                            "As I was saying of the harvest, go on.",
                            _fake.active_parley_members, sess, {},
                            locations, None,
                            lambda c, m: ("1066-06-01", 610))
check("D16 talk of other things leaves the page waiting",
      out is None and page in _fake.active_parley_members
      and rec["stage"] == "await")

# --- D7: "come back after supper" -> wait, the phrasing carried ------------
sess = [(page_name, _dl["line"])]
sess.append(("The Lord", "Tell her to come back after supper."))
out = dr.maybe_catch_answer(conn, {"id": player_id, "name": "The Lord"},
                            "Tell her to come back after supper.",
                            _fake.active_parley_members, sess, {},
                            locations, None,
                            lambda c, m: ("1066-06-01", 611), verdict="wait")
check("D7 the lord's own phrasing becomes the answer",
      out is not None and rec["verdict"] == "wait"
      and out["turn"]["speech"] == ""
      and out["turn"]["winner_id"] == page
      and out["roster_events"][0]["kind"] == "left"
      and page not in _fake.active_parley_members,
      f"verdict={rec['verdict']}, msg={rec['message']}")
evs3 = []
dr.on_pump(conn, fort, locations, roster, player_id, evs3, now_min)
check("D7 ...and the page speaks it at the threshold",
      rec["stage"] == "reacting"
      and heard(evs3) == list(evs3), f"evs={evs3}")

# --- D10: the seeker chooses to wait ---------------------------------------
evs4 = []
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "react",
                    "play_id": rec["id"], "react": "wait",
                    "line": "Then I shall wait."},
                   SK, locations, player_id, evs4, now_min)
n = ie._notes.get(SK) or {}
check("D10 a waiting seeker settles by the door, retry per the lord's word",
      rec["outcome"] == "waits"
      and any("settles in to wait" in e for e in evs4)
      and n.get("next_after", 0) >= now_min + 15
      and "door" not in n, f"evs={evs4}, next={n.get('next_after')}")

# --- D6: "let her in" -> admit, and only NOW the door opens ----------------
dr._plays.clear()
ie._notes.pop(SK, None)
locations[SK] = passage
res, _ = stage()
rec = live_play()
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": True, "line": "Now."},
                   SK, locations, player_id, [], now_min)
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
_dl = dr.pop_directed_line()
sess = [(page_name, (_dl or {}).get("line") or "word")]
sess.append(("The Lord", "Let her in, then."))
out = dr.maybe_catch_answer(conn, {"id": player_id, "name": "The Lord"},
                            "Let her in, then.",
                            {player_id, page}, sess, {}, locations, None,
                            lambda c, m: ("1066-06-01", 612), verdict="admit")
ie._main_live = _old_main_live  # the audience ends; the lord stands free
evs5 = []
dr.on_pump(conn, fort, locations, roster, player_id, evs5, now_min)
adm = rows("MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
           "AND e.subject_id = $s AND e.state = 'scheduled' "
           "RETURN e.detail ORDER BY e.abs_minute DESC LIMIT 1", {"s": SK})
_adet = _json.loads(adm[0][0]) if adm else {}
check("D6 'let her in' admits — the seeker walks through the door at last",
      out is not None and rec["verdict"] == "admit"
      and rec["outcome"] == "admitted"
      and (_adet.get("flags") or {}).get("door_admitted")
      # PLAN_opener (11-30): no written line rides the beat; her first word is her turn
      and "opening" not in _adet
      and locations.get(SK) == lord_room
      and heard(evs5) == list(evs5),
      f"out={bool(out)}, flags={_adet.get('flags')}, evs={evs5[:2]}")
mem = rows("MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
           "WHERE m.subjective_summary CONTAINS 'admitted' RETURN m.id "
           "LIMIT 1", {"id": SK})
check("D6 ...and they remember being admitted", bool(mem))

# --- D9: turned away and leaving — the slight lands ------------------------
dr._plays.clear()
ie._notes.pop(SK, None)
locations[SK] = passage
# A rolled world can seat a seeker who already hates the lord (floor -100), where
# "poorer" cannot show: give the seeker an even regard to lose.
conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
             "SET r.score = 0", {"a": SK, "b": player_id})
op_before = ie._rel_score(conn, SK, player_id, "OPINION_OF")
res, _ = stage()
rec = live_play()
rec["verdict"] = "refuse"
rec["message"] = "The lord will not see you."
rec["stage"] = "reacting"
rec["asked_min"] = now_min
evs6 = []
# A later minute: act-memory ids are minute-keyed, and D6 wrote one at now.
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "react",
                    "play_id": rec["id"], "react": "leave",
                    "line": "So be it."},
                   SK, locations, player_id, evs6, now_min + 31)
op_after = ie._rel_score(conn, SK, player_id, "OPINION_OF")
mem2 = rows("MATCH (x:Decision {cid: $id, kind: 'left_the_door'}) "
            "RETURN x.id LIMIT 1", {"id": SK})   # a DECISION now, kept as data
check("D9 a refused seeker leaves poorer in regard, and the ledger holds it",
      rec["outcome"] == "left" and op_after <= op_before - 6 and bool(mem2)
      and any("turns and goes" in e for e in evs6),
      f"opinion {op_before}->{op_after}")

# --- D8: the storm lands even after a same-day hostile beat ----------------
ie._notes.pop(SK, None)
res_h, _ = stage(cordial=False)  # an ordinary hostile arrival today
res_s, _ = stage({"flags": {"storm": True},
                  "opening": "I WILL be heard!"}, cordial=False)
storm = rows("MATCH (e:EventNode) WHERE e.template_key = "
             "'confrontation_beat' AND e.subject_id = $s "
             "AND e.id STARTS WITH 'evw_storm' RETURN e.id", {"s": SK})
check("D8 a storm bursts through DESPITE the day's earlier hostile beat",
      res_h == "confront_person" and res_s == "confront_person"
      and bool(storm), f"h={res_h}, s={res_s}, storm={len(storm)}")

# --- D11: the lord's silence is an answer ----------------------------------
# A later minute again: the page's relay beat is minute-keyed, and D4 staged
# one for him at now.
now11 = now_min + 61
dr._plays.clear()
ie._notes.pop(SK, None)
ie._live_approaches["ev_dummy2"] = {"cid": "x",
                                    "deadline": _time.monotonic() + 999}
locations[SK] = passage
res, _ = stage(now=now11)
rec = live_play()
dr.on_pump(conn, fort, locations, roster, player_id, [], now11)
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": True, "line": "Now."},
                   SK, locations, player_id, [], now11)
ie._live_approaches.pop("ev_dummy2", None)
dr.on_pump(conn, fort, locations, roster, player_id, [], now11)
rec["await_deadline_real"] = _time.monotonic() - 1
evs7 = []
dr.on_pump(conn, fort, locations, roster, player_id, evs7, now11)
dr.on_pump(conn, fort, locations, roster, player_id, evs7, now11)  # return leg
check("D11 an unanswered relay withdraws — and the seeker is told",
      rec["verdict"] == "wait" and rec["stage"] == "reacting"
      and any("withdraws unanswered" in e for e in evs7) and heard(evs7) == list(evs7),
      f"stage={rec['stage']}, evs={evs7}")
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "react",
                    "play_id": rec["id"], "react": "leave", "line": None},
                   SK, locations, player_id, [], now11)

# --- D15: the door lane answers under NO_LLM (the full pump) ---------------
dr._plays.clear()
ie._notes.pop(SK, None)
ie._live_approaches["ev_dummy3"] = {"cid": "x",
                                    "deadline": _time.monotonic() + 999}
locations[SK] = passage
res, _ = stage()
rec = live_play()
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)  # arms note
ie._note(SK)["urge"] = 5   # the understudy will press, deterministically
ie.pump(conn, fort, locations, roster, player_id, [], None)
row = next((r for r in list(ie._decision_log)[::-1]
            if r.get("cid") == SK and str(r.get("applied", ""))
            .startswith("door:")), None)
check("D15 the NO_LLM lane resolves the ask synchronously",
      rec["stage"] in ("relay", "await") and row is not None,
      f"stage={rec['stage']}, row={row and row.get('applied')}")

# --- D18/D19: the posted doorman, and the stood-down page ------------------
from db import valet_engine as ve  # noqa: E402
_blob0 = ve._load(conn)
dr._plays.clear()
ie._notes.pop(SK, None)
ie._live_approaches["ev_dummy4"] = {"cid": "x",
                                    "deadline": _time.monotonic() + 999}
_blob = dict(_blob0)
_blob["wait"] = {"room": passage, "where": "without", "until": now_min + 600}
ve._save(conn, _blob)
locations[page] = passage      # standing at the door's far side, on post
locations[SK] = passage
took = dr.try_intercept(conn, seeker_ctx(), {"opening": "A word."},
                        locations, player_id, [], lord_room, True, now_min)
check("D18 a page waiting WITHOUT the door still keeps it",
      took == "seek:door", f"got {took}")
dr._plays.clear()
ie._notes.pop(SK, None)
_blob = dict(_blob0)
_blob.pop("wait", None)
_blob["dismissed_until"] = now_min + 600
ve._save(conn, _blob)
locations[page] = lord_room
took = dr.try_intercept(conn, seeker_ctx(), {"opening": "A word."},
                        locations, player_id, [], lord_room, True, now_min)
check("D19 a dismissed page keeps no door", took is None, f"got {took}")
ve._save(conn, _blob0)

# --- R1-R7: the OPEN ROOM (bug inbox 10-21 eve: "What door is he knocking on?
# I'm in the courtyard.") --------------------------------------------------
# The lord is mid-parley in a room with no bar. _stage_arrival must not run the
# page's play or knock: the caller is ASKED (interrupt or wait) and acts on it.
dr._plays.clear()
ie._notes.pop(SK, None)
ie._notes.clear()
ie._live_approaches.clear()
dr._directed.clear()
ie._room_waiters.clear()
locations[page] = lord_room
locations[SK] = passage
_fake2 = types.SimpleNamespace(
    active_parley_members={player_id, "some_courtier"},
    turns_since_last_speech={}, pending_join_requests=set())
ie._main_live = lambda: _fake2
evs = []
res = ie._stage_arrival(conn, seeker_ctx(), {"opening": "About the granary."},
                        locations, player_id, evs, lord_room, cordial=True,
                        now_min=now_min)
rec = live_play()
check("R1 a lord in talk in an open room: no knock, no page - the caller is asked",
      res == "seek:door" and rec is not None and rec.get("open_room")
      and not any("knock" in e.lower() or "audience" in e for e in evs),
      f"got {res}, evs={evs}")
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)  # arms ask
_dn = (ie._notes.get(SK) or {}).get("door_ask") or {}
check("R2 the ask carries the lord's sex and honorific as payload facts",
      _dn.get("open_room") is True and _dn.get("lord_sex") in ("male", "female")
      and _dn.get("lord_honorific") in ("my lord", "my lady"), f"{_dn}")

# WAIT: she holds in the room, spoken for, asked nothing more until he is done.
evs = []
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": False,
                    "line": "I shall wait."},
                   SK, locations, player_id, evs, now_min)
check("R3 WAIT holds her in the lord's room, in spoken_for_cids",
      SK in ie._room_waiters and locations.get(SK) == lord_room
      and SK in ie.spoken_for_cids() and "door" not in (ie._notes.get(SK) or {}),
      f"waiters={list(ie._room_waiters)}")
ie.tick_room_waiters(conn, locations, player_id, [], now_min + 5, fort_id=fort)
check("R4 ...and she keeps waiting while the talk goes on",
      SK in ie._room_waiters and not dr.directed_waiting())

# The talk ends: she comes straight up with her opening line.
_fake2.active_parley_members.clear()
evs = []
ie.tick_room_waiters(conn, locations, player_id, evs, now_min + 6, fort_id=fort)
check("R5 his talk ends: she approaches, no longer waiting",
      SK not in ie._room_waiters and any("approaches you" in e for e in evs),
      f"evs={evs}")

# An hour passes while he is still talking: she is asked again.
ie._live_approaches.clear()
ie._notes.clear()
dr._plays.clear()
_fake2.active_parley_members.update({player_id, "some_courtier"})
ie.room_wait(conn, seeker_ctx(), {"opening": "About the granary."}, locations,
             lord_room, now_min, asked=1)
ie.tick_room_waiters(conn, locations, player_id, [], now_min + 61, fort_id=fort)
rec2 = live_play()
check("R6 an hour on, still in talk: she is asked again",
      SK not in ie._room_waiters and rec2 is not None
      and rec2.get("open_room") and rec2.get("asked_count") == 1,
      f"rec={rec2 and rec2.get('asked_count')}")

# He walks off (leaves the room): the wait is void and her urge is re-armed.
dr._plays.clear()
ie._notes.clear()
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations,
             lord_room, now_min, asked=1)
locations[player_id] = passage
ie.tick_room_waiters(conn, locations, player_id, [], now_min + 2, fort_id=fort)
check("R7 the lord leaves the room: she stands down and seeks him afresh",
      SK not in ie._room_waiters and (ie._notes.get(SK) or {}).get("urge") == 4)
locations[player_id] = lord_room

# INTERRUPT: she walks up on the directed-line door with her own words.
dr._plays.clear()
ie._notes.clear()
ie._live_approaches.clear()
ie._room_waiters.clear()
res = ie._stage_arrival(conn, seeker_ctx(), {"opening": "Now, my lord."},
                        locations, player_id, [], lord_room, cordial=True,
                        now_min=now_min)
rec3 = live_play()
dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec3["id"], "press": True, "line": "Now."},
                   SK, locations, player_id, [], now_min)
_dl2 = dr.pop_directed_line()
# PLAN_opener N2 (11-30): she enters speaking her own first TURN - no line is carried
check("R8 INTERRUPT: she enters the talk on the directed line, as a generated turn",
      _dl2 is not None and _dl2.get("kind") == "knock"
      and _dl2.get("generate") is True and not _dl2.get("line"), f"{_dl2}")

# The relayed page line: no doubled punctuation, a capital to begin.
_r = {"seeker_shown": "a figure in a grey cloak", "seeker_line":
      "The granary is empty.", "id": "x"}
_rl = dr._relay_line(conn, _r)
check("R9 the relay line: a capital to begin, and no doubled stop",
      _rl == "", _rl)

# --- R10-R16: the fix round after the diff review (bug inbox 10-21 eve) ------
def _fresh_open_room():
    dr._plays.clear()
    ie._notes.clear()
    ie._live_approaches.clear()
    dr._directed.clear()
    ie._room_waiters.clear()
    locations[SK] = passage
    locations[player_id] = lord_room
    _fake2.active_parley_members.clear()
    _fake2.active_parley_members.update({player_id, "some_courtier"})


def _ask_in_open_room():
    _evs = []
    ie._stage_arrival(conn, seeker_ctx(), {"opening": ""}, locations,
                      player_id, _evs, lord_room, cordial=True, now_min=now_min)
    _rec = live_play()
    dr.on_pump(conn, fort, locations, roster, player_id, [], now_min)
    return _rec


# R10: a WAIT speaks no bubble - her line is kept as the opening for the moment
# his talk ends.
_fresh_open_room()
rec = _ask_in_open_room()
_spoken = []
_orig_speak = dr._speak
dr._speak = lambda *a, **k: _spoken.append((a, k))
try:
    dr.on_door_decided(conn, fort,
                       {"intent": "door_react", "stage": "urgency",
                        "play_id": rec["id"], "press": False,
                        "line": "I shall speak when you are free."},
                       SK, locations, player_id, [], now_min)
finally:
    dr._speak = _orig_speak
_w = ie._room_waiters.get(SK) or {}
# PLAN_opener (11-30): the wait's line is not kept as words for later - when his talk
# ends her first word is her own turn
check("R10 a WAIT speaks no bubble, and keeps no line for later",
      not _spoken and bool(_w)
      and not (_w.get("decision") or {}).get("opening"), f"spoken={_spoken}, w={_w}")
_waits = [dr._understudy_decision(conn, {"seeker": SK, "id": f"x{i}"},
                                  "urgency")
          for i in range(40)]
_waits = [d for d in _waits if not d.get("press")]
check("R10b the understudy's wait carries no canned line",
      bool(_waits) and all(not d.get("line") for d in _waits),
      f"{_waits[:1]}")

# R11: an INTERRUPT with no words at all still comes in - her first word is her own
# turn now (PLAN_opener N2), never a thwart into a long backoff.
_fresh_open_room()
rec = _ask_in_open_room()
dr.on_door_decided(conn, fort,
                   {"intent": "door_react", "stage": "urgency",
                    "play_id": rec["id"], "press": True, "line": ""},
                   SK, locations, player_id, [], now_min)
check("R11 an empty-line interrupt comes in speaking its own turn, not a thwart",
      SK not in ie._room_waiters and dr.directed_waiting()
      and not (ie._notes.get(SK) or {}).get("thwarts"),
      f"waiters={list(ie._room_waiters)}, note={ie._notes.get(SK)}")
dr._directed.clear()

# R12: release_room_waiters from INSIDE a close (members still set): the hour-up
# re-ask must not fire and nothing stages against the live parley; "end-scene"
# stands her down; the next pulse (parley cleared) brings her up with events.
_fresh_open_room()
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations, lord_room,
             now_min - 90, asked=1)
ie.release_room_waiters(conn, "leave", locations)
check("R12 a close mid-talk neither re-asks nor stages: she stays queued",
      SK in ie._room_waiters and not dr._plays and not ie._live_approaches,
      f"plays={len(dr._plays)}")
_fake2.active_parley_members.clear()
_evs = []
ie.tick_room_waiters(conn, locations, player_id, _evs, now_min + 7, fort_id=fort)
check("R12b ...and the pulse after the clear brings her up, surfaced",
      SK not in ie._room_waiters and any("approaches you" in e for e in _evs)
      and bool(ie._live_approaches), f"evs={_evs}")
_fresh_open_room()
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations, lord_room,
             now_min, asked=1)
ie.release_room_waiters(conn, "end-scene", locations)
check("R12c the lord slept: the wait is void and her urge re-armed",
      SK not in ie._room_waiters and (ie._notes.get(SK) or {}).get("urge") == 4)

# R13: admitted to his circle (cancel_pending), exiled/dead (forget), claimed by
# an errand (search) and gone to bed are all dropped; a waiter keeps the pulse
# beat (_lanes_afoot).
_fresh_open_room()
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations, lord_room,
             now_min, asked=1)
check("R13 a room waiter keeps the pulse off the quiet beat",
      ie._lanes_afoot(fort) is True)
ie.cancel_pending(SK, "she was drawn into the lord's talk")
check("R13a admission (cancel_pending) drops the waiter", SK not in ie._room_waiters)
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations, lord_room,
             now_min, asked=1)
ie.forget(SK)
check("R13b death/exile (forget) drops the waiter", SK not in ie._room_waiters)
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations, lord_room,
             now_min, asked=1)
ie._note(SK)["search"] = {"t_cid": "x"}
ie.tick_room_waiters(conn, locations, player_id, [], now_min + 1, fort_id=fort)
check("R13c a waiter claimed by another errand is dropped",
      SK not in ie._room_waiters)
ie._notes.clear()
ie.room_wait(conn, seeker_ctx(), {"opening": "A word."}, locations, lord_room,
             now_min, asked=1)
_night = (now_min // 1440) * 1440 + 180          # 03:00
ie.tick_room_waiters(conn, locations, player_id, [], _night, fort_id=fort,
                     roster=[{"cid": SK, "name": "S", "role_key": None}])
check("R13d a waiter whose bedtime has come is dropped, not staged at 2 AM",
      SK not in ie._room_waiters and not ie._live_approaches)

ie._main_live = _old_main_live

# --- A4: no canned voice + door matter chips (Arrivals A4) -----------------
check("A4a referee prompt, LLM parser and understudy are removed",
      not hasattr(dr, "DOOR_VERDICT_STATIC")
      and not hasattr(dr, "_verdict_llm")
      and not hasattr(dr, "_verdict_understudy"))
check("A4b under NO_LLM, _relay_line emits no canned line on any leg",
      all(dr._relay_line(conn, {"page": page, "page_name": page_name,
                                "seeker_shown": SK_NAME, "verdict": "refuse"},
                         k) == ""
          for k in ("hold", "relay", "return", "unanswered")))

_a4_calls, _a4_replies = [], []


def _a4_create(**kw):
    msgs = kw.get("messages") or []
    _a4_calls.append((msgs[0]["content"] if msgs else "",
                      msgs[1]["content"] if len(msgs) > 1 else "{}"))
    reply = (_a4_replies.pop(0) if _a4_replies
             else '{"line": "a quiet word, my lord."}')
    msg = types.SimpleNamespace(content=reply, reasoning_content="")
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


_stub_ai = types.SimpleNamespace(
    chat=types.SimpleNamespace(
        completions=types.SimpleNamespace(create=_a4_create)))
_fake_a4 = types.SimpleNamespace(
    ai_client=_stub_ai,
    active_parley_members={player_id, "some_courtier"},
    turns_since_last_speech={}, pending_join_requests=set())
now_a4 = now_min + 121
dr._plays.clear()
ie._notes.clear()
ie._live_approaches.clear()
dr._directed.clear()
ie._room_waiters.clear()
locations[player_id] = lord_room
locations[page] = lord_room
locations[SK] = passage
_prev_nollm = os.environ.pop("SOVEREIGN_NO_LLM", None)
ie._main_live = lambda: _fake_a4
try:
    _a4_replies.append(
        '{"line": "*bows* my lord holds audience; can your errand wait?"}')
    _res_a4, _evs_a4 = stage(now=now_a4)
    _rec_a4 = live_play()
    _h_a4 = heard(_evs_a4)
    check("A4c hold line is model-written (narration stripped, cap, no null facts)",
          _res_a4 == "seek:door" and _rec_a4 is not None
          and any("At the door" in e for e in _evs_a4)
          and any("My lord holds audience; can your errand wait?" == e
                  for e in _h_a4)
          and "null" not in _a4_calls[-1][1]
          and "None" not in _a4_calls[-1][1],
          f"heard={_h_a4}, calls={_a4_calls[-1:]}")

    _a4_replies.append(
        '{"line": "a caller presses at the door about the granary — what shall I tell them?"}')
    dr.on_pump(conn, fort, locations, roster, player_id, [], now_a4)
    dr.on_door_decided(conn, fort,
                       {"intent": "door_react", "stage": "urgency",
                        "play_id": _rec_a4["id"], "press": True,
                        "line": "The granary cannot wait."},
                       SK, locations, player_id, [], now_a4)
    dr.on_pump(conn, fort, locations, roster, player_id, [], now_a4)
    _dl_a4 = dr.pop_directed_line()
    check("A4d relay line is model-written with caller and errand facts",
          (_dl_a4 or {}).get("line")
          == "A caller presses at the door about the granary — what shall I tell them?"
          and _json.loads(_a4_calls[-1][1]).get("what_they_want")
          == "The granary cannot wait"
          and "null" not in _a4_calls[-1][1],
          f"dl={_dl_a4}")

    _fake_a4.active_parley_members.add(page)
    _ms_absent = dr.door_matters(conn, player_id, [])
    _ms = dr.door_matters(conn, player_id, [page])
    check("A4e door_matters offers Admit / Wait / Refuse chips while awaiting",
          _ms_absent == [] and len(_ms) == 1
          and _ms[0]["id"] == f"door:{_rec_a4['id']}"
          and _ms[0]["cid"] == page
          and [(v["id"], v["label"]) for v in _ms[0]["verbs"]]
          == [("admit", "Admit them"),
              ("wait", "Have them wait"),
              ("refuse", "Send them away")],
          f"matters={_ms}")

    _n_calls = len(_a4_calls)
    _sess_a4 = [(page_name, _dl_a4["line"]),
                ("The Lord", "Send them away at once!")]
    _prose_out = dr.maybe_catch_answer(
        conn, {"id": player_id, "name": "The Lord"},
        "Send them away at once!", _fake_a4.active_parley_members,
        _sess_a4, {}, locations, _stub_ai, lambda c, m: ("1066-06-01", 620))
    check("A4f typed prose never sets a verdict or calls a referee",
          _prose_out is None and _rec_a4["stage"] == "await"
          and _rec_a4["verdict"] is None and len(_a4_calls) == _n_calls)

    _bad_chip = dr.maybe_catch_answer(
        conn, {"id": player_id, "name": "The Lord"}, "door:wrong_id",
        {page}, None, None, None, None, None, verdict="refuse")
    _arm_chip = dr.maybe_catch_answer(
        conn, {"id": player_id, "name": "The Lord"}, f"door:{_rec_a4['id']}",
        {page}, None, None, None, None, None, verdict="refuse")
    dr.on_pump(conn, fort, locations, roster, player_id, [], now_a4)
    _settle_chip = dr.maybe_catch_answer(
        conn, {"id": player_id, "name": "The Lord"}, "",
        _fake_a4.active_parley_members, _sess_a4, {}, locations, _stub_ai,
        lambda c, m: ("1066-06-01", 621))
    _a4_replies.append('{"line": "my lord cannot receive you now."}')
    _evs_ret = []
    dr.on_pump(conn, fort, locations, roster, player_id, _evs_ret, now_a4)
    _h_ret = heard(_evs_ret)
    dr.on_door_decided(conn, fort,
                       {"intent": "door_react", "stage": "react",
                        "play_id": _rec_a4["id"], "react": "leave",
                        "line": "I go."},
                       SK, locations, player_id, [], now_a4 + 35)
    check("A4g refuse chip settles two-phase, voices return line, completes play",
          not (_bad_chip or {}).get("ok")
          and (_arm_chip or {}).get("ok") is True
          and _settle_chip is not None
          and _settle_chip["turn"]["speech"] == ""
          and page not in _fake_a4.active_parley_members
          and "My lord cannot receive you now." in _h_ret
          and _json.loads(_a4_calls[-1][1]).get("answer") == "refuse"
          and _rec_a4["stage"] == "done" and _rec_a4["outcome"] == "left",
          f"arm={_arm_chip}, settle={bool(_settle_chip)}, h={_h_ret}")

    _a4_replies.extend([
        '{"line": "step inside; he will hear you now."}',
        '{"line": "I could not draw him from his talk; try another hour."}',
        "not valid json",
    ])
    _adm_ln = dr._relay_line(
        conn, {"page": page, "page_name": page_name, "page_word": "page",
               "seeker_shown": SK_NAME, "verdict": "admit"}, "return")
    _adm_ans = _json.loads(_a4_calls[-1][1]).get("answer")
    _un_ln = dr._relay_line(
        conn, {"page": page, "page_name": page_name, "page_word": "page",
               "seeker_shown": SK_NAME, "verdict": "wait"}, "unanswered")
    _un_ans = _json.loads(_a4_calls[-1][1]).get("answer")
    _fail_ln = dr._relay_line(
        conn, {"page": page, "page_name": page_name,
               "seeker_shown": SK_NAME}, "hold")
    check("A4h return admit/unanswered lines model-written; model failure falls silent",
          _adm_ln == "Step inside; he will hear you now."
          and _adm_ans == "admit"
          and _un_ln == "I could not draw him from his talk; try another hour."
          and _un_ans == "unanswered"
          and _fail_ln == "",
          f"adm={_adm_ln!r}, un={_un_ln!r}, fail={_fail_ln!r}")
finally:
    if _prev_nollm is not None:
        os.environ["SOVEREIGN_NO_LLM"] = _prev_nollm
    ie._main_live = _old_main_live

# --- housekeeping: released world, no strays -------------------------------
dr._plays.clear()
ie._notes.pop(SK, None)
ie._live_approaches.clear()
dr._directed.clear()
ie._room_waiters.clear()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
