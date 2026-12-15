"""The door nobody answered: go in uninvited, or listen at it.

User, 2026-10-12: after an unanswered knock the seeker may CHOOSE (offered on
her next idle turn, never the default) to go in uninvited or to listen at the
door, the way the player can. `idle_engine._door_offers` decides the offer (read
twice: the snapshot and _execute); `_execute_door` makes it real - the trespass
is the player's own machinery (sneak_state.trespass_noticed ->
catch_sneaker kind "trespass"), the listening texture is
act_engine.listen_texture. The door law and the dice are pinned so the probe
tests the SEEKER's side deterministically (NO_LLM). Run on a world COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe unanswered_door_probe
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import act_engine  # noqa: E402
from db import challenge  # noqa: E402
from db import door_locks  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import idle_render  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import sneak_state  # noqa: E402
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
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(conn)  # a fresh world's keep is a shell
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort found"

A = B = None
for (rid,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}):
    nb = sorted(sneak_state._adjacent_rooms(conn, rid))
    if nb:
        A, B = rid, nb[0]
        break
assert A, "no two rooms joined by a door in the fort"

NOON = (600000 // 1440) * 1440 + 12 * 60
LORD = "door-lord"      # the player's id here: only a place in `locations`

# Three REAL souls (the caught machinery reads their sheets): the seeker, a
# watcher awake at noon, and a second who is the room's owner-to-be.
cands = [r[0] for r in rows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 60")]
awake = []
for cid in cands:
    m = sneak_state.roster_for_rooms(conn, {cid: A}, {A})
    if m and not sneak_state._observer_state(m[0], 12, "1066-06-15")["asleep"]:
        awake.append(cid)
assert len(awake) >= 3, "need three awake souls"
SEEKER, WATCH, OWNER = awake[0], awake[1], awake[2]
SNAME = rows("MATCH (c:Character {id: $i}) RETURN c.name", {"i": SEEKER})[0][0]
MEMBER = {"cid": SEEKER, "name": SNAME, "age": 30}

# --- the pinned door law ------------------------------------------------------
_real_verdict = door_locks.door_verdict
VERDICT = {"v": (False, "shut", True, door_locks.PRIVACY)}


def _verdict(conn_, player, room_id, now_minute, locations=None, from_room=None):
    if room_id == B and player.get("id") == SEEKER:
        if door_locks._door_grants.get((SEEKER, B), -1) >= now_minute:
            return True, None, False, None
        return VERDICT["v"]
    return _real_verdict(conn_, player, room_id, now_minute,
                         locations=locations, from_room=from_room)


door_locks.door_verdict = _verdict

# --- pinned dice / voice / main ---------------------------------------------
BAND = {"v": "success"}
_real_roll = challenge.roll_challenge
challenge.roll_challenge = lambda *a, **kw: {"band": BAND["v"], "roll": 1,
                                             "mod": 0, "dc": 1}
MAIN = {"v": None}
_real_main = ie._main_live
ie._main_live = lambda: MAIN["v"]
RECOG = {"v": True}
_real_recog = name_knowledge.recognises
name_knowledge.recognises = lambda c, v, t: RECOG["v"]
ie._light_level = lambda c, r, m, t: "lit"


def fresh(kind=door_locks.PRIVACY, at=NOON, target=OWNER, tname="Owner"):
    ie._notes.clear()
    ie._last_seen.clear()
    door_locks._door_grants.clear()
    sneak_state.clear_pending_challenges()
    ie._note(SEEKER)["unanswered_door"] = {
        "room_id": B, "room_name": "Solar", "door_to": A,
        "target_cid": target, "target_name": tname, "kind": kind, "min": at}
    return {SEEKER: A}


def ctx_of():
    return {"cid": SEEKER, "name": SNAME, "age": 30}


def deeds_at(room, kind="trespass"):
    return rows("MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                "WHERE d.kind = $k AND d.place_id = $p "
                "RETURN c.id, r.via, d.victim_id, d.id", {"k": kind, "p": room})


# --- D1: the offers -----------------------------------------------------------
loc = fresh()
o = ie._door_offers(conn, MEMBER, loc, NOON + 5)
check("D1 fresh door at the threshold offers both (PRIVACY)",
      o["choices"] == ["enter_uninvited", "listen_at_door"], f"{o}")
check("D1b offer names the shut room and the target",
      o["room_id"] == B and o["target_name"] == "Owner")
check("D1c 30 minutes old is still on offer",
      "listen_at_door" in ie._door_offers(conn, MEMBER, loc, NOON + 30)["choices"])
check("D1d 31 minutes old is not",
      ie._door_offers(conn, MEMBER, loc, NOON + 31)["choices"] == [])
check("D1e away from the threshold nothing is offered",
      ie._door_offers(conn, MEMBER, {SEEKER: B}, NOON + 5)["choices"] == [])
check("D1f a child is offered nothing",
      ie._door_offers(conn, {"cid": SEEKER, "age": 9}, loc, NOON + 5)
      ["choices"] == [])
for kind in (door_locks.NIGHT_BAR, door_locks.BAR, door_locks.LOCK):
    loc = fresh(kind=kind)
    check(f"D1g {kind}: only listening is offered",
          ie._door_offers(conn, MEMBER, loc, NOON + 5)["choices"]
          == ["listen_at_door"])
loc = fresh()
VERDICT["v"] = (True, None, False, None)
check("D1h a PRIVACY door that no longer refuses her offers no going in",
      ie._door_offers(conn, MEMBER, loc, NOON + 5)["choices"]
      == ["listen_at_door"])
VERDICT["v"] = (False, "shut", True, door_locks.PRIVACY)
ie._notes.clear()
check("D1i no unanswered door -> nothing",
      ie._door_offers(conn, MEMBER, {SEEKER: A}, NOON)["choices"] == [])

# --- D2: the prompt -------------------------------------------------------------
loc = fresh()
cx = {"age": 30, "door_offer": ie._door_offers(conn, MEMBER, loc, NOON + 5)}
tail = "\n".join(idle_render._tail(cx, "", "", ""))
check("D2 the tail words both choices",
      "- enter_uninvited: open the door of the Solar" in tail
      and "- listen_at_door: stand close at the door of the Solar" in tail)
moment = "\n".join(idle_render._moment(cx))
check("D2b the moment carries the knock fact",
      "You knocked at the door of the Solar a little while ago, seeking Owner, "
      "and nobody answered." in moment, moment)
check("D2c the cached static rules carry neither",
      "enter_uninvited" not in ie.IDLE_STATIC_RULES
      and "listen_at_door" not in ie.IDLE_STATIC_RULES)
cx0 = {"age": 30}
check("D2d an ordinary soul's tail and moment carry neither",
      "enter_uninvited" not in "\n".join(idle_render._tail(cx0, "", "", ""))
      and "knocked at the door" not in "\n".join(idle_render._moment(cx0)))
check("D2e both intents are in the enum and in DOOR_INTENTS",
      all(i in ie.INTENTS for i in ie.DOOR_INTENTS)
      and set(ie.DOOR_INTENTS) == {"enter_uninvited", "listen_at_door"})
check("D2f the door intents are ledger kinds (not routine); no canned wanted-but-did-not line",
      not any(i in ie._LEDGER_ROUTINE for i in ie.DOOR_INTENTS)
      and not hasattr(ie, "_demoted_memory"))

# --- D3: enter_uninvited -------------------------------------------------------
# not offered now (no door note) -> brood
ie._notes.clear()
dec = {}
res = ie._execute_door(conn, fort, ctx_of(), dec, "enter_uninvited", {SEEKER: A},
                       LORD, [], NOON)
check("D3 not on offer -> brood", res == "brood")

# with a watcher inside: moved in, a trespass deed, the owner the one wronged
loc = fresh()
loc[WATCH] = B
dec, evs = {}, []
t0 = NOON + 7
res = ie._execute_door(conn, fort, ctx_of(), dec, "enter_uninvited", loc, LORD,
                       evs, t0)
check("D3b she is in the shut room, the note is cleared, a grant stands",
      loc[SEEKER] == B and "unanswered_door" not in ie._note(SEEKER)
      and door_locks._door_grants.get((SEEKER, B), -1) >= t0, f"{res} {loc}")
check("D3c the chronicle line is the fixed narration",
      dec.get("doing") == f"{SNAME} opens the door of the Solar and walks in "
                          f"unbidden.", f"{dec.get('doing')}")
dd = deeds_at(B)
did = [r for r in dd if r[0] == SEEKER and r[1] == "did"]
saw = [r for r in dd if r[0] == WATCH]
check("D3d a trespass deed is recorded: she did it, the watcher knows it",
      bool(did) and bool(saw), f"{dd}")
check("D3e no player journal / pending challenge for an NPC's trespass",
      sneak_state.peek_pending_challenge() is None)

# nobody inside to see -> no deed
loc = fresh()
t1 = NOON + 9
before = len(deeds_at(B))
res = ie._execute_door(conn, fort, ctx_of(), {}, "enter_uninvited", loc, LORD,
                       [], t1)
check("D3f nobody sees her go in: she is in, and no new deed",
      loc[SEEKER] == B and len(deeds_at(B)) == before, f"{deeds_at(B)}")

# the lord inside sees: events line, and the deed is his to know
loc = fresh()
loc[LORD] = B
evs = []
t2 = NOON + 11
res = ie._execute_door(conn, fort, ctx_of(), {}, "enter_uninvited", loc, LORD,
                       evs, t2)
check("D3g the lord sees her come in: a chronicle line reaches him",
      any("walks in unbidden" in e for e in evs), f"{evs}")
check("D3h the deed exists", len(deeds_at(B)) > before, f"{deeds_at(B)}")

# found path: her target is in the room -> the search resolves at once
loc = fresh(target=WATCH, tname="Watch")
loc[WATCH] = B
# L3394: the original seek's terms ride into the found path.
ie._note(SEEKER)["unanswered_door"]["seek"] = {
    "opening": "probe opening", "why": "probe why", "reasoning": None,
    "tone": "probe tone", "hostile": True}
FOUND = []
_real_bs = ie._begin_search
ie._begin_search = lambda c, f, cid, name, tgt, d, l, r, p, e, n, **kw: (
    FOUND.append((cid, tgt, d, kw)) or "seek:found")
try:
    res = ie._execute_door(conn, fort, ctx_of(), {}, "enter_uninvited", loc,
                           LORD, [], NOON + 13)
finally:
    ie._begin_search = _real_bs
check("D3i her target in the room -> the ordinary found path runs",
      res == "seek:found" and FOUND and FOUND[0][1]["cid"] == WATCH, f"{res}")
check("D3j the original seek's opening, tone and hostility carry over (L3394)",
      FOUND and FOUND[0][2].get("opening") == "probe opening"
      and FOUND[0][3].get("tone") == "probe tone"
      and FOUND[0][3].get("hostile") is True, f"{FOUND}")

# --- D4: the player's OWN trespass is unchanged -------------------------------
prow = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
if prow:
    PID, PNAME = prow[0]
    ploc = {PID: B, WATCH: B}
    pev = []
    out = sneak_state.trespass_noticed(
        conn, {"id": PID, "name": PNAME}, B, A, NOON + 20, ploc, pev,
        sneaking=False)
    check("D4 the player walking in openly is seen by the awake watcher",
          out.get("seen") and out.get("observer") == WATCH, f"{out}")
    check("D4b his feed line is the 'you' line and the deed has no victim set "
          "by the NPC rule",
          any("catches you" in e or "you" in e for e in pev)
          and not any("walks in unbidden" in e for e in pev), f"{pev}")
    sneak_state.clear_pending_challenges()
else:
    check("D4 (no player in this world copy: skipped)", True)

# --- D5: listen_at_door ----------------------------------------------------------
plan_notes = {}
_real_wpn = ie._write_plan_note
ie._write_plan_note = lambda c, cid, text, now, kind="status": \
    plan_notes.__setitem__(cid, text)
try:
    # occupied, awake: the texture
    loc = fresh()
    loc[WATCH] = B
    BAND["v"] = "success"
    dec = {}
    res = ie._execute_door(conn, fort, ctx_of(), dec, "listen_at_door", loc,
                           LORD, [], NOON + 30)
    check("D5 the plan note carries the player's fixed texture phrase",
          plan_notes.get(SEEKER, "").startswith("At the door of the Solar I "
          "heard: one body moving about its business"), f"{plan_notes}")
    check("D5b the chronicle line is fixed and the door note is cleared",
          dec.get("doing") == f"{SNAME} stands close at the door of the Solar, "
                              f"listening."
          and "unanswered_door" not in ie._note(SEEKER) and loc[SEEKER] == A)
    # the factored texture is what the player's ear uses
    cue, aw, talking = act_engine.listen_texture(conn, B, NOON + 30, loc)
    check("D5c listen_texture returns the phrase, the awake, and talking",
          cue == "one body moving about its business" and len(aw) == 1
          and talking is False, f"{cue} {aw}")
    cue0, aw0, tk0 = act_engine.listen_texture(conn, B, NOON + 30, {SEEKER: A})
    check("D5d an empty room has no cue", cue0 is None and aw0 == [])

    # the lord's voice, recognised
    MAIN["v"] = types.SimpleNamespace(
        active_parley_members={LORD, "someone"}, player_whispering=False)
    loc = fresh(target=LORD, tname="Lord", at=NOON + 31)
    loc[LORD] = B
    plan_notes.clear()
    RECOG["v"] = True
    sneak_state._suspicion.clear()
    res = ie._execute_door(conn, fort, ctx_of(), {}, "listen_at_door", loc, LORD,
                           [], NOON + 31)
    check("D5e a recognised voice writes a sighting and the voice note",
          ie._recall_sighting(SEEKER, LORD) == (B, NOON + 31)
          and plan_notes.get(SEEKER) == "I heard Lord's voice beyond the door "
                                        "of the Solar.",
          f"{ie._recall_sighting(SEEKER, LORD)} {plan_notes}")
    # an unrecognised voice
    ie._last_seen.clear()
    loc = fresh(target=LORD, tname="Lord", at=NOON + 32)
    loc[LORD] = B
    plan_notes.clear()
    RECOG["v"] = False
    res = ie._execute_door(conn, fort, ctx_of(), {}, "listen_at_door", loc, LORD,
                           [], NOON + 32)
    check("D5f an unrecognised voice writes no sighting",
          ie._recall_sighting(SEEKER, LORD) is None
          and "voice" not in plan_notes.get(SEEKER, ""), f"{plan_notes}")
    # a whispering lord is not heard
    RECOG["v"] = True
    MAIN["v"] = types.SimpleNamespace(
        active_parley_members={LORD, "someone"}, player_whispering=True)
    loc = fresh(target=LORD, tname="Lord", at=NOON + 33)
    loc[LORD] = B
    res = ie._execute_door(conn, fort, ctx_of(), {}, "listen_at_door", loc, LORD,
                           [], NOON + 33)
    check("D5g a whispering lord leaves no sighting",
          ie._recall_sighting(SEEKER, LORD) is None)
    MAIN["v"] = None

    # caught listening: the player's catch machinery, with her as listener
    loc = fresh(at=NOON + 40)
    loc[WATCH] = A      # in HER room: sees her, not the far side
    loc[OWNER] = B
    BAND["v"] = "full_failure"
    evs = []
    res = ie._execute_door(conn, fort, ctx_of(), {}, "listen_at_door", loc,
                           LORD, evs, NOON + 40)
    rec = rows("MATCH (e:EventNode) WHERE e.subject_id = $s "
               "AND e.id STARTS WITH 'evw_ear_' RETURN e.id", {"s": SEEKER})
    check("D5h caught listening mints the 'ear' caught event",
          res == "listen_at_door:caught" and bool(rec), f"{res} {rec}")
finally:
    ie._write_plan_note = _real_wpn
    BAND["v"] = "success"

# --- restore ------------------------------------------------------------------
door_locks.door_verdict = _real_verdict
challenge.roll_challenge = _real_roll
ie._main_live = _real_main
name_knowledge.recognises = _real_recog

# --- D6: the door lane & plays everywhere (on-foot P3.5, G#4 / R-W3 #1) ------
import json  # noqa: E402
import time  # noqa: E402
import tick_engine  # noqa: E402
from db import door_engine as dr  # noqa: E402
from db import drama_engine as de_d6  # noqa: E402
from db import location_chain as lc_d6  # noqa: E402
from db import npc_scene as ns_d6  # noqa: E402

PID_D6 = prow[0][0] if prow else LORD
town_cands = [r[0] for r in rows(
    "MATCH (s:LocationNode {type: 'Settlement'}) RETURN s.id ORDER BY s.id")]
assert town_cands, "need at least one Settlement for D6"
TOWN_D6 = town_cands[0]
OTHER_D6 = next(
    (s for s in town_cands if not lc_d6.with_each_other(conn, s, B)), None)
if not OTHER_D6:
    fort_cands = [r[0] for r in rows(
        "MATCH (f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id")]
    OTHER_D6 = next(
        (f for f in fort_cands if not lc_d6.with_each_other(conn, f, B)), None)
assert OTHER_D6, "need a second place not one_ground with fort for D6"
fort_rooms = [r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
    "RETURN r.id ORDER BY r.id", {"f": fort})]
C_ROOM = next((r for r in fort_rooms if r not in (A, B)), A)
NOW_D6 = int(de_d6.now_abs(conn) or NOON)


def _reset_d6():
    dr._plays.clear()
    dr._directed.clear()
    ie._notes.clear()
    ie._room_waiters.clear()
    ie._pending_decisions.clear()
    ie._town_pending.clear()
    ie._llm_inflight["cid"] = None
    door_locks._door_grants.clear()


_fake_main_d6 = types.SimpleNamespace(
    active_parley_members={PID_D6, OWNER},
    player_whispering=False,
    is_whispering=False,
    _drop_seek_state=lambda *a: None,
    turns_since_last_speech={},
)
_real_ml_d6 = ie._main_live
_real_qb_d6 = tick_engine.queue_background
ie._main_live = lambda: _fake_main_d6
try:
    # D6a: town-street open-room seeker during a parley, ai_client=None
    _reset_d6()
    tloc = {PID_D6: TOWN_D6, OWNER: TOWN_D6, SEEKER: TOWN_D6}
    tag = dr.begin_room_ask(
        conn, {"cid": SEEKER, "name": SNAME, "fort_id": TOWN_D6},
        {"opening": "A word on the square."}, tloc, PID_D6, [], TOWN_D6, NOW_D6)
    dr.on_pump(conn, TOWN_D6, tloc, [], PID_D6, [], NOW_D6)
    rec_a = next(iter(dr._plays.values()))
    real_stage_a = ie._stage_arrival
    ie._stage_arrival = lambda *a, **kw: "seek_player"
    try:
        res_a = ie._pump_town(conn, TOWN_D6, tloc, [], PID_D6, [], None)
    finally:
        ie._stage_arrival = real_stage_a
    check("D6a town-street seeker during parley (ai_client=None) is asked and answered",
          tag == "seek:door" and res_a == "door" and rec_a["stage"] == "done"
          and rec_a["outcome"] in ("interrupted", "waits", "gave_up"),
          f"tag={tag} res={res_a} stage={rec_a['stage']} out={rec_a['outcome']}")

    # D6b (R-W3 #1): same town-street seeker NOT on the settlement roster,
    # with a stub ai_client whose job runs synchronously: lands in _town_pending
    # (never _pending_decisions), carries real Kuzu name (never 'someone'),
    # survives _town_gate as door_react, and executes on the next _pump_town.
    _reset_d6()
    tloc = {PID_D6: TOWN_D6, OWNER: TOWN_D6, SEEKER: TOWN_D6}
    dr.begin_room_ask(
        conn, {"cid": SEEKER, "name": SNAME, "fort_id": TOWN_D6},
        {"opening": "A word, my lord."}, tloc, PID_D6, [], TOWN_D6, NOW_D6)
    dr.on_pump(conn, TOWN_D6, tloc, [], PID_D6, [], NOW_D6)
    rec_b = next(iter(dr._plays.values()))
    llm_payloads = []

    def _stub_create(**kw):
        llm_payloads.append(json.loads(kw["messages"][1]["content"]))
        msg = types.SimpleNamespace(
            content=json.dumps({"press": False, "line": "", "reasoning": "wait"}))
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    stub_ai = types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=_stub_create)))
    tick_engine.queue_background = lambda fn: (fn([]), True)[1]
    try:
        res_b1 = ie._pump_town(conn, TOWN_D6, tloc, [], PID_D6, [], stub_ai)
        in_town_q = len(ie._town_pending)
        in_castle_q = len(ie._pending_decisions)
        queued_ctx, queued_dec = (ie._town_pending[0] if ie._town_pending
                                  else ({}, {}))
        res_b2 = ie._pump_town(conn, TOWN_D6, tloc, [], PID_D6, [], stub_ai)
    finally:
        tick_engine.queue_background = _real_qb_d6
    check("D6b stub ai_client: lands in _town_pending (never _pending_decisions) with real name",
          res_b1 == "door" and in_town_q == 1 and in_castle_q == 0
          and queued_ctx.get("name") == SNAME and queued_ctx.get("name") != "someone"
          and queued_ctx.get("town_bubble") == TOWN_D6
          and llm_payloads and llm_payloads[0].get("you") == SNAME,
          f"res={res_b1} tq={in_town_q} cq={in_castle_q} ctx={queued_ctx.get('name')}")
    check("D6c off-roster seeker survives _town_gate as door_react and executes on next _pump_town",
          not ie._town_pending and not queued_dec.get("town_demoted")
          and queued_dec.get("intent") == "door_react"
          and rec_b["stage"] == "done" and rec_b["outcome"] == "waits"
          and SEEKER in ie._room_waiters,
          f"dec={queued_dec} stage={rec_b['stage']} out={rec_b['outcome']}")

    # D6d: a play past DOOR_DEADLINE_MIN lapses after the lord left the fort
    _reset_d6()
    floc = {PID_D6: OTHER_D6, SEEKER: A}
    dr.begin_room_ask(
        conn, {"cid": SEEKER, "name": SNAME, "fort_id": fort},
        {"opening": "Urgent word."}, floc, PID_D6, [], B, NOW_D6)
    rec_d = next(iter(dr._plays.values()))
    dr.on_pump(conn, OTHER_D6, floc, [], PID_D6, [],
               NOW_D6 + dr.DOOR_DEADLINE_MIN + 5)
    check("D6d play past deadline lapses from another bubble and frees seeker",
          rec_d["stage"] == "done" and rec_d["outcome"] == "lapsed"
          and "door" not in ie._note(SEEKER),
          f"stage={rec_d['stage']} out={rec_d['outcome']}")

    # D6e: lord walked to another room of the same fort -> page answers him
    # there (_step_await speaks to lord_at; _step_return admits & grants lord_at)
    _reset_d6()
    rec_e = {"id": "play_move", "fort": fort,
             "page": WATCH, "page_name": "Page", "page_word": "page",
             "seeker": SEEKER, "seeker_name": SNAME, "seeker_shown": SNAME,
             "lord_room": B, "threshold_room": A, "at_door": True,
             "opening": None, "why": "business", "reasoning": None,
             "word_ids": None, "seeker_line": None, "urgent": False,
             "stage": "await", "verdict": None, "message": None,
             "retry_min": 30, "created_min": NOW_D6,
             "created_tick": ie._pulse_tick["n"],
             "asked_min": None, "asked_tick": None,
             "await_deadline_real": time.monotonic() + 60.0,
             "directed_queued": True, "outcome": None,
             "done_min": None, "done_tick": None}
    dr._plays[rec_e["id"]] = rec_e
    ie._note(SEEKER)["door"] = rec_e["id"]
    dr._directed.append({"play_id": rec_e["id"], "page": WATCH,
                         "line": "A caller waits at the door.",
                         "deadline": time.monotonic() - 1.0})
    spoken_lines = []
    real_show = ns_d6.show_line
    ns_d6.show_line = lambda *a, **kw: spoken_lines.append(a)
    try:
        mloc = {PID_D6: C_ROOM, WATCH: C_ROOM, SEEKER: A}
        dr._step_await(conn, rec_e, mloc, PID_D6, [], NOW_D6)
    finally:
        ns_d6.show_line = real_show
    check("D6e lord moved to another room: _step_await speaks to lord_at",
          len(spoken_lines) == 1 and not rec_e["directed_queued"],
          f"spoken={spoken_lines}")

    rec_e["stage"] = "return"
    rec_e["verdict"] = "admit"
    staged_e = []
    real_stage_e = ie._stage_arrival
    ie._stage_arrival = lambda c, ctx, d, l, p, ev, rm, cordial=False, now_min=None, **kw: (
        staged_e.append(rm) or "seek_player")
    try:
        mloc2 = {PID_D6: C_ROOM, WATCH: B, SEEKER: A}
        dr._step_return(conn, rec_e, mloc2, [], PID_D6, [], NOW_D6)
    finally:
        ie._stage_arrival = real_stage_e
    # (w2+3 review carbon-B04) one step from her door to his new room: a grant and a staging there;
    # further (C_ROOM is any other room of the fort): she WALKS to him (a search aimed at lord_at),
    # so the doors and locks between hold - never a jump across the castle.
    _d6f_search = (ie._note(SEEKER).get("search") or {})
    _d6f_granted = (staged_e == [C_ROOM]
                    and door_locks._door_grants.get((SEEKER, C_ROOM), -1) >= NOW_D6)
    _d6f_walks = (not staged_e and _d6f_search.get("is_player")
                  and _d6f_search.get("direct_room") == C_ROOM)
    check("D6f lord moved to another room: admit reaches lord_at (granted there, or walked to him)",
          rec_e["stage"] == "done" and rec_e["outcome"] == "admitted"
          and (_d6f_granted or _d6f_walks),
          f"staged={staged_e} grants={door_locks._door_grants} search={_d6f_search.get('direct_room')}")

    # D6g: lord walked out of the fort -> _step_return lapses cleanly (never
    # stages into the room he left)
    _reset_d6()
    rec_g = dict(rec_e, id="play_gone", stage="return", verdict="admit",
                 outcome=None, done_min=None, done_tick=None)
    dr._plays[rec_g["id"]] = rec_g
    ie._note(SEEKER)["door"] = rec_g["id"]
    staged_g = []
    real_stage_g = ie._stage_arrival
    ie._stage_arrival = lambda c, ctx, d, l, p, ev, rm, cordial=False, now_min=None, **kw: (
        staged_g.append(rm) or "seek_player")
    try:
        gloc = {PID_D6: OTHER_D6, WATCH: B, SEEKER: A}
        dr._step_return(conn, rec_g, gloc, [], PID_D6, [], NOW_D6)
    finally:
        ie._stage_arrival = real_stage_g
    check("D6g lord left the fort: _step_return lapses cleanly and never stages",
          rec_g["stage"] == "done" and rec_g["outcome"] == "lapsed"
          and not staged_g and "door" not in ie._note(SEEKER),
          f"stage={rec_g['stage']} out={rec_g['outcome']} staged={staged_g}")
finally:
    _reset_d6()
    ie._main_live = _real_ml_d6
    tick_engine.queue_background = _real_qb_d6

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
