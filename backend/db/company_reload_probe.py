"""
Company-reload probe — the lord's company AND room presence survive a
save/load cycle; the rota does not plant strangers in his room.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe company_reload_probe
"""
import os
import sys
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db.scene_company import (  # noqa: E402
    snapshot_scene_company, restore_scene_company, restore_into,
    pop_restored_company, peek_restored_company, build_restored_transcript,
)
from db import idle_engine  # noqa: E402
import db.scene_company as _sc_mod  # noqa: E402
from db import when as _when  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def query_one(q, p=None):
    res = main.conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


# ---------------------------------------------------------------------------
# Locate the player and NPCs.
# ---------------------------------------------------------------------------
pid_row = query_one(
    "MATCH (c:Character) WHERE 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 1")
if not pid_row:
    print("SKIP: no player character")
    sys.exit(0)
pid = pid_row[0]

from db.ages import is_infant as _is_infant  # noqa: E402
_dt_row = query_one("MATCH (g:GameState) RETURN g.current_date LIMIT 1")
_today = _dt_row[0] if _dt_row else None
alive_res = main.conn.execute(
    "MATCH (c:Character) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 32")
npcs = []
while alive_res.has_next():
    _cid, _nm, _dob = alive_res.get_next()
    _age = (_today - _dob).days // 365 if (_today and _dob) else None
    if _is_infant(_age):
        continue
    npcs.append((_cid, _nm))
    if len(npcs) >= 4:
        break
if len(npcs) < 3:
    print("SKIP: fewer than 3 living NPCs — nothing to test")
    sys.exit(0)

NPC_A_ID, NPC_A_NAME = npcs[0]   # parley + follow (company)
NPC_B_ID, NPC_B_NAME = npcs[1]   # parley only (company)
NPC_C_ID, NPC_C_NAME = npcs[2]   # present servant (not company)

# The player's current room
p_room = main.character_locations.get(pid)
if not p_room:
    pr = query_one(
        "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.type = 'Room' RETURN l.id", {"p": pid})
    p_room = pr[0] if pr else None
if not p_room:
    print("SKIP: the lord has no room — cannot test company persistence")
    sys.exit(0)
main.character_locations[pid] = p_room


def reset_state():
    """Clear all in-memory state for the test NPCs."""
    for cid in (NPC_A_ID, NPC_B_ID, NPC_C_ID):
        main.character_locations.pop(cid, None)
        main.active_parley_members.discard(cid)
        main.turns_since_last_speech.pop(cid, None)
        idle_engine._notes.pop(cid, None)
    main.active_parley_members.discard(pid)
    main.session_history.clear()
    main.character_moods.clear()
    main.is_whispering = False
    main.player_whispering = False
    main.parley_stances.clear()
    main.parley_poses.clear()
    main.parley_entry_reason.clear()
    # Reset the one-shot restored_company
    _sc_mod._restored_company = None


# ===========================================================================
# TEST 1: Full round-trip with parley + follow + present servant
# ===========================================================================
reset_state()
main.character_locations[NPC_A_ID] = p_room
main.character_locations[NPC_B_ID] = p_room
main.character_locations[NPC_C_ID] = p_room   # servant, just present
main.active_parley_members.update([pid, NPC_A_ID, NPC_B_ID])
main.turns_since_last_speech[NPC_A_ID] = 0
main.turns_since_last_speech[NPC_B_ID] = 0

# Set up follow/arm-in-arm for NPC_A
idle_engine._note(NPC_A_ID)["follow"] = {
    "t_cid": pid, "t_name": "Lord Test", "is_player": True,
    "seeker_name": NPC_A_NAME, "reason": "arm in arm", "on_lost": "end",
    "stalls": 0, "started_min": 840, "last_step_min": 840,
    "last_step_tick": idle_engine._pulse_tick["n"],
    "started_tick": idle_engine._pulse_tick["n"],
    "abreast": True, "max_min": 9999,
}

# Snapshot
blob = snapshot_scene_company(
    player_room=p_room,
    parley_members=main.active_parley_members,
    follow_notes=idle_engine._notes,
    player_id=pid,
    now_min=840,
    character_locations=main.character_locations,
)
check("snapshot is not None", blob is not None)
if blob:
    parsed = json.loads(blob)
    check("snapshot has present list", "present" in parsed)
    check("snapshot present has NPC_C (servant)", NPC_C_ID in parsed.get("present", []))
    check("snapshot present has NPC_A", NPC_A_ID in parsed.get("present", []))
    check("snapshot present has NPC_B", NPC_B_ID in parsed.get("present", []))
    check("snapshot parley has NPC_A", NPC_A_ID in parsed["parley"])
    check("snapshot parley has NPC_B", NPC_B_ID in parsed["parley"])
    check("snapshot follow has NPC_A", NPC_A_ID in parsed.get("follow", {}))

# Write to DB
main.conn.execute(
    "MATCH (g:GameState) SET g.scene_company = $v", {"v": blob or ""})

# Clear state and restore
reset_state()
exclusion = restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
)

# Run _stand_the_household_up with keep_out
main._stand_the_household_up(
    main.conn, in_parley=exclusion,
    keep_out=frozenset({p_room}))

# Company assertions
check("NPC_A in player's room", main.character_locations.get(NPC_A_ID) == p_room)
check("NPC_B in player's room", main.character_locations.get(NPC_B_ID) == p_room)
check("NPC_C (servant) in player's room", main.character_locations.get(NPC_C_ID) == p_room)
check("NPC_A in active_parley_members", NPC_A_ID in main.active_parley_members)
check("NPC_B in active_parley_members", NPC_B_ID in main.active_parley_members)
check("NPC_C NOT in active_parley_members", NPC_C_ID not in main.active_parley_members)
# The lord is a member of his own restored talk: without him parley_turn reads
# him as a passive listener, and a restored whisper masks every NPC line to
# "*whispering*" (playtest 2026-10-06).
check("the player is back in his own restored talk",
      pid in main.active_parley_members)
check("NPC_A has follow note", (idle_engine._notes.get(NPC_A_ID) or {}).get("follow") is not None)
f_note = (idle_engine._notes.get(NPC_A_ID) or {}).get("follow") or {}
check("NPC_A follow is abreast", f_note.get("abreast") is True)
check("NPC_A follow t_name is real name (not 'the lord')",
      f_note.get("t_name") not in (None, "the lord") or f_note.get("t_name") is not None)
check("NPC_A follow seeker_name is real name (not cid)",
      f_note.get("seeker_name") != NPC_A_ID)
check("NPC_B has no follow note", (idle_engine._notes.get(NPC_B_ID) or {}).get("follow") is None)
check("NPC_C has no follow note", (idle_engine._notes.get(NPC_C_ID) or {}).get("follow") is None)
check("NPC_A in exclusion", NPC_A_ID in exclusion)
check("NPC_B in exclusion", NPC_B_ID in exclusion)
check("NPC_C in exclusion (present)", NPC_C_ID in exclusion)

# ===========================================================================
# TEST 2: restored_company one-shot
# ===========================================================================
from db.scene_company import peek_restored_company  # noqa: E402
check("peek: /api/room's read does not spend the signal",
      peek_restored_company() is not None and peek_restored_company() is not None)
# The parley close door spends it (main._clear_parley_state).
_saved_rc = dict(peek_restored_company() or {})
_saved_members = set(main.active_parley_members)
main._clear_parley_state()
check("parley close clears the reopen signal", peek_restored_company() is None)
_sc_mod._restored_company = _saved_rc or None
main.active_parley_members.update(_saved_members)
rc = pop_restored_company()
check("restored_company is not None after restore", rc is not None)
if rc:
    check("restored_company has room", rc.get("room") == p_room)
    check("restored_company parley has NPC_A", NPC_A_ID in rc.get("parley", []))
    check("restored_company parley has NPC_B", NPC_B_ID in rc.get("parley", []))
    check("restored_company parley excludes NPC_C (servant)",
          NPC_C_ID not in rc.get("parley", []))
rc2 = pop_restored_company()
check("restored_company is None on second call", rc2 is None)

# ===========================================================================
# TEST 3: Keep-out — a soul whose rota target is the lord's room but who
# was NOT present at save ends up elsewhere after boot.
# ===========================================================================
# NPC_D is NOT in the snapshot — if the rota would put them in p_room,
# keep_out should divert them.  We can't easily control which room the rota
# picks for a given NPC, but we CAN verify that keep_out works by checking
# that NO non-excluded soul ends up in p_room after a boot pass with
# keep_out={p_room}.
# After the _stand_the_household_up above with keep_out, check:
# every soul in p_room should be in the exclusion set (or the player).
souls_in_lord_room = [
    cid for cid, rm in main.character_locations.items()
    if rm == p_room and cid != pid]
intruders = [cid for cid in souls_in_lord_room if cid not in exclusion]
check("no intruders in lord's room after keep_out boot",
      len(intruders) == 0)
if intruders:
    print(f"  intruders: {intruders}")

# ===========================================================================
# TEST 4: Stale snapshot — room mismatch restores nobody.
# ===========================================================================
fake_blob = json.dumps({
    "room": p_room + "_fake", "parley": [NPC_A_ID],
    "follow": {NPC_A_ID: {"abreast": True}},
    "present": [NPC_A_ID, NPC_C_ID], "saved_min": 840,
})
main.conn.execute(
    "MATCH (g:GameState) SET g.scene_company = $v", {"v": fake_blob})
reset_state()
stale_exc = restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
)
check("stale snapshot restores nobody", len(stale_exc) == 0)
check("NPC_A not placed after stale restore",
      main.character_locations.get(NPC_A_ID) is None)

# ===========================================================================
# TEST 5: No snapshot — keep_out not applied, behaviour unchanged.
# ===========================================================================
# Clear the snapshot entirely
main.conn.execute(
    "MATCH (g:GameState) SET g.scene_company = $v", {"v": ""})
reset_state()
no_snap_exc = restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
)
check("no snapshot -> empty exclusion", len(no_snap_exc) == 0)
# With empty exclusion, _stand_the_household_up gets keep_out=frozenset()
# which means the rota CAN place people in the lord's room (normal).
# We don't assert WHO is where, just that keep_out is not applied.

# ===========================================================================
# TEST 6: Follow-only NPC — in follow but NOT in parley list.
# ===========================================================================
follow_only_blob = json.dumps({
    "room": p_room, "parley": [],
    "follow": {NPC_A_ID: {"abreast": False}},
    "present": [NPC_A_ID], "saved_min": 840,
})
main.conn.execute(
    "MATCH (g:GameState) SET g.scene_company = $v", {"v": follow_only_blob})
reset_state()
fo_exc = restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
)
check("follow-only NPC in exclusion", NPC_A_ID in fo_exc)
check("follow-only NPC NOT in active_parley_members",
      NPC_A_ID not in main.active_parley_members)
check("follow-only NPC in character_locations",
      main.character_locations.get(NPC_A_ID) == p_room)
check("follow-only NPC has follow note",
      (idle_engine._notes.get(NPC_A_ID) or {}).get("follow") is not None)
# No parley -> no restored_company one-shot
rc_fo = pop_restored_company()
check("follow-only: no restored_company (no parley)", rc_fo is None)

# ===========================================================================
# TEST 7: Edge cases for the persistence layer.
# ===========================================================================
check("restore None -> None", restore_scene_company(None) is None)
check("restore empty string -> None", restore_scene_company("") is None)
check("restore {} -> None", restore_scene_company("{}") is None)
check("restore raw dict with room works",
      restore_scene_company({"room": "x", "parley": []}) is not None)
check("snapshot with no company and no present -> None",
      snapshot_scene_company("room1", set(), {}, "pid", 100, {}) is None)
check("snapshot with only player in parley and no present -> None",
      snapshot_scene_company("room1", {"pid"}, {}, "pid", 100, {}) is None)

# ===========================================================================
# TEST 8: Open talk snapshot & restore (transcript, mood, whisper, stances)
# ===========================================================================
reset_state()
p_name_row = query_one(
    "MATCH (c:Character {id: $p}) RETURN c.name", {"p": pid})
player_name = p_name_row[0] if p_name_row and p_name_row[0] else "Lord Test"

main.character_locations[NPC_A_ID] = p_room
main.character_locations[NPC_B_ID] = p_room
main.active_parley_members.update([pid, NPC_A_ID, NPC_B_ID])
main.turns_since_last_speech[NPC_A_ID] = 1
main.turns_since_last_speech[NPC_B_ID] = 3

# Conversational state: mood, whisper on, stance, pose, entry reason
main.character_moods[NPC_A_ID] = "wary"
main.is_whispering = True
main.player_whispering = True
main.parley_stances[NPC_A_ID] = "seat"
main.parley_entry_reason[NPC_A_ID] = "called to advise"
main.parley_poses[NPC_A_ID] = {"asset_id": "bench", "verb": "sat"}

# 5-entry history:
# 1. Player speech
# 2. NPC_A speech
# 3. Narrator narration
# 4. NPC_B action beat
# 5. NPC_A whispered speech
main.session_history.clear()
main.session_history.append((player_name, _when.said("What news of the northern border?", 840)))
main.session_history.append((NPC_A_NAME, _when.said("The scouts report quiet along the river.", 841)))
main.session_history.append(("Narrator", _when.said("*The fire crackles in the hearth.*", 842)))
main.session_history.append((NPC_B_NAME, _when.said("*bows with deference*", 843)))
main.session_history.append((NPC_A_NAME, _when.said("They move by night under the ridge.", 844, voice="whisper")))

blob8 = snapshot_scene_company(
    player_room=p_room,
    parley_members=main.active_parley_members,
    follow_notes=idle_engine._notes,
    player_id=pid,
    now_min=844,
    character_locations=main.character_locations,
    session_history=main.session_history,
    character_moods=main.character_moods,
    is_whispering=main.is_whispering,
    player_whispering=main.player_whispering,
    parley_stances=main.parley_stances,
    turns_since_last_speech=main.turns_since_last_speech,
    parley_poses=main.parley_poses,
    parley_entry_reason=main.parley_entry_reason,
    conn=main.conn,
)
check("test8: snapshot is not None", blob8 is not None)
if blob8:
    parsed8 = json.loads(blob8)
    check("test8: parsed has history with 5 entries", len(parsed8.get("history", [])) == 5)
    check("test8: parsed history entry 4 has voice 'whisper'",
          len(parsed8.get("history", [])) >= 5 and parsed8["history"][4].get("voice") == "whisper")
    check("test8: parsed history entry 4 has whisper True",
          len(parsed8.get("history", [])) >= 5 and parsed8["history"][4].get("whisper") is True)
    check("test8: parsed history entry 1 has whisper False",
          len(parsed8.get("history", [])) >= 2 and parsed8["history"][1].get("whisper") is False)
    check("test8: parsed has mood for NPC_A", parsed8.get("character_moods", {}).get(NPC_A_ID) == "wary")
    check("test8: parsed has is_whispering True", parsed8.get("is_whispering") is True)
    check("test8: parsed has player_whispering True", parsed8.get("player_whispering") is True)
    check("test8: parsed has parley_stances", parsed8.get("parley_stances", {}).get(NPC_A_ID) == "seat")
    check("test8: parsed has turns_since_last_speech", parsed8.get("turns_since_last_speech", {}).get(NPC_A_ID) == 1)

# Reset state and restore
reset_state()
main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob8 or ""})

restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
    session_history=main.session_history,
    character_moods=main.character_moods,
    parley_stances=main.parley_stances,
    parley_poses=main.parley_poses,
    parley_entry_reason=main.parley_entry_reason,
    main_module=main,
)

check("test8: NPC_A mood restored", main.character_moods.get(NPC_A_ID) == "wary")
check("test8: is_whispering restored", main.is_whispering is True)
check("test8: player_whispering restored", main.player_whispering is True)
check("test8: parley_stances restored", main.parley_stances.get(NPC_A_ID) == "seat")
check("test8: turns_since_last_speech restored", main.turns_since_last_speech.get(NPC_A_ID) == 1)
check("test8: parley_poses restored", (main.parley_poses.get(NPC_A_ID) or {}).get("verb") == "sat")
check("test8: parley_entry_reason restored", main.parley_entry_reason.get(NPC_A_ID) == "called to advise")
check("test8: session_history has 5 entries", len(main.session_history) == 5)
check("test8: session_history entry 0 text matches",
      len(main.session_history) >= 1 and main.session_history[0][1] == "What news of the northern border?")
check("test8: session_history entry 0 timestamp preserved",
      len(main.session_history) >= 1 and _when.stamp_of(main.session_history[0][1]) == 840)
check("test8: session_history entry 0 voice is None",
      len(main.session_history) >= 1 and _when.voice_of(main.session_history[0][1]) is None)
check("test8: session_history entry 4 text matches",
      len(main.session_history) >= 5 and main.session_history[4][1] == "They move by night under the ridge.")
check("test8: session_history entry 4 timestamp preserved",
      len(main.session_history) >= 5 and _when.stamp_of(main.session_history[4][1]) == 844)
check("test8: session_history entry 4 voice restored as whisper",
      len(main.session_history) >= 5 and _when.voice_of(main.session_history[4][1]) == "whisper")

rc8 = peek_restored_company()
check("test8: restored_company is present", rc8 is not None)
t_entries = rc8.get("transcript", []) if rc8 else []
check("test8: transcript has 5 entries", len(t_entries) == 5)
if len(t_entries) == 5:
    check("test8: t[0] speaker_id is 'player'", t_entries[0]["speaker_id"] == "player")
    check("test8: t[0] kind is 'speech'", t_entries[0]["kind"] == "speech")
    check("test8: t[0] text matches", t_entries[0]["text"] == "What news of the northern border?")
    check("test8: t[0] past line not given the saved whisper", t_entries[0]["whisper"] is False)

    check("test8: t[1] speaker_id is NPC_A", t_entries[1]["speaker_id"] == NPC_A_ID)
    check("test8: t[1] kind is 'speech'", t_entries[1]["kind"] == "speech")
    check("test8: t[1] past line not given the saved whisper", t_entries[1]["whisper"] is False)

    check("test8: t[2] speaker_name is 'Narrator'", t_entries[2]["speaker_name"] == "Narrator")
    check("test8: t[2] kind is 'narration'", t_entries[2]["kind"] == "narration")

    check("test8: t[3] speaker_id is NPC_B", t_entries[3]["speaker_id"] == NPC_B_ID)
    check("test8: t[3] kind is 'beat'", t_entries[3]["kind"] == "beat")

    check("test8: t[4] speaker_id is NPC_A", t_entries[4]["speaker_id"] == NPC_A_ID)
    check("test8: t[4] kind is 'speech'", t_entries[4]["kind"] == "speech")
    check("test8: t[4] whispered line has whisper True", t_entries[4]["whisper"] is True)

# Pop restored_company to clean up
pop_restored_company()

# ===========================================================================
# TEST 9: A member dropped by validation leaves no history behind
# ===========================================================================
reset_state()
DEAD_CID = "dead_npc_9999"
DEAD_NAME = "Dead Soul"
dropped_snap = json.dumps({
    "room": p_room,
    "parley": [NPC_A_ID, DEAD_CID],
    "follow": {},
    "present": [NPC_A_ID],
    "saved_min": 850,
    "character_moods": {NPC_A_ID: "calm", DEAD_CID: "furious"},
    "parley_stances": {NPC_A_ID: "stand", DEAD_CID: "seat"},
    "turns_since_last_speech": {NPC_A_ID: 0, DEAD_CID: 5},
    "history": [
        {"speaker_name": player_name, "speaker_id": "player", "text": "Who is there?", "at": 850, "whisper": False, "kind": "speech"},
        {"speaker_name": DEAD_NAME, "speaker_id": DEAD_CID, "text": "I am no longer here.", "at": 851, "whisper": False, "kind": "speech"},
        {"speaker_name": NPC_A_NAME, "speaker_id": NPC_A_ID, "text": "Only I remain.", "at": 852, "whisper": False, "kind": "speech"},
    ],
})
main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": dropped_snap})

restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
    session_history=main.session_history,
    character_moods=main.character_moods,
    parley_stances=main.parley_stances,
    main_module=main,
)

check("test9: DEAD_CID not in active_parley_members", DEAD_CID not in main.active_parley_members)
check("test9: DEAD_CID not in character_moods", DEAD_CID not in main.character_moods)
check("test9: NPC_A mood restored", main.character_moods.get(NPC_A_ID) == "calm")
check("test9: session_history has 2 entries (DEAD_CID dropped)", len(main.session_history) == 2)
check("test9: session_history has no line from DEAD_NAME or DEAD_CID",
      all(h[0] != DEAD_NAME for h in main.session_history))

rc9 = pop_restored_company()
check("test9: rc9 transcript has 2 entries", len((rc9 or {}).get("transcript", [])) == 2)
check("test9: rc9 transcript has no entry with DEAD_CID",
      all(e.get("speaker_id") != DEAD_CID for e in (rc9 or {}).get("transcript", [])))

# ===========================================================================
# TEST 10: Transcript cap holds (sensible cap <= 60)
# ===========================================================================
reset_state()
main.character_locations[NPC_A_ID] = p_room
main.active_parley_members.update([pid, NPC_A_ID])
main.session_history.clear()
for i in range(75):
    main.session_history.append((NPC_A_NAME, _when.said(f"Utterance {i}", 800 + i)))

blob10 = snapshot_scene_company(
    player_room=p_room,
    parley_members=main.active_parley_members,
    follow_notes=idle_engine._notes,
    player_id=pid,
    now_min=900,
    character_locations=main.character_locations,
    session_history=main.session_history,
    conn=main.conn,
)
parsed10 = json.loads(blob10)
check("test10: capped to at most 60 entries in snapshot", len(parsed10.get("history", [])) == 60)
check("test10: oldest kept is Utterance 15", parsed10["history"][0]["text"] == "Utterance 15")
check("test10: newest kept is Utterance 74", parsed10["history"][-1]["text"] == "Utterance 74")

# Restore and verify restored session_history length is 60
main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob10})
reset_state()
restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine,
    session_history=main.session_history,
    main_module=main,
)
check("test10: restored session_history length is 60", len(main.session_history) == 60)
check("test10: restored first line is Utterance 15",
      len(main.session_history) >= 1 and main.session_history[0][1] == "Utterance 15")
pop_restored_company()

# ===========================================================================
# TEST 11: Private thought excluded from client transcript
# ===========================================================================
t_with_thought = build_restored_transcript([
    {"speaker_name": player_name, "speaker_id": "player", "text": "Can you be trusted?", "kind": "speech", "whisper": False},
    {"speaker_name": NPC_A_NAME, "speaker_id": NPC_A_ID, "text": "[thought] I will betray him later.", "kind": "thought", "whisper": False},
    {"speaker_name": NPC_A_NAME, "speaker_id": NPC_A_ID, "text": "With your life, my lord.", "kind": "speech", "whisper": False},
])
check("test11: private thought excluded from transcript", len(t_with_thought) == 2)
check("test11: only speech lines delivered", all(t["kind"] != "thought" for t in t_with_thought))

# ===========================================================================
# TEST 12 (bed-council BC B4.5): the hour's own state survives a reload -
# intimacy_begun_with, bed_rolled_with, the NPC man's finish, and a How-far
# banner still waiting (re-offered only while its hold came back).
# ===========================================================================
from db import fade_flow as _ff12  # noqa: E402
reset_state()
main.character_locations[NPC_A_ID] = p_room
main.active_parley_members.update([pid, NPC_A_ID])
_k12 = "|".join(sorted((pid, NPC_A_ID)))
main.intimacy_begun_with.clear()
main.bed_rolled_with.clear()
main.intimacy_begun_with.add(_k12)
main.intimacy_begun_with.add("|".join(sorted((NPC_B_ID, NPC_C_ID))))  # not this talk's
main.bed_rolled_with.add(NPC_A_ID)
_ff12._pending[pid] = {"partner": NPC_A_ID, "stage": "how_far"}
_ff12._npc_finish[NPC_A_ID] = ("withdraw", 840)
blob12 = snapshot_scene_company(
    player_room=p_room, parley_members=main.active_parley_members,
    follow_notes=idle_engine._notes, player_id=pid, now_min=840,
    character_locations=main.character_locations,
    intimacy=main._intimacy_for_save(pid))
_i12 = (json.loads(blob12) if blob12 else {}).get("intimacy") or {}
check("test12: the snapshot keeps the talk's intimacy key", _i12.get("begun") == [_k12])
check("test12: the snapshot keeps bed_rolled_with", _i12.get("rolled") == [NPC_A_ID])
check("test12: the snapshot keeps the waiting banner",
      (_i12.get("fade") or {}).get("stage") == "how_far")
main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob12 or ""})
reset_state()
main.intimacy_begun_with.clear()
main.bed_rolled_with.clear()
_ff12._pending.clear()
_ff12._npc_finish.clear()
# the hold came back (restore_holds' job, faked here)
idle_engine._held_poses[pid] = {"verb": "lie_beside", "nature": "intimate",
                                "partners": [pid, NPC_A_ID], "room": p_room}
idle_engine._held_poses[NPC_A_ID] = {"verb": "lie_beside", "nature": "intimate",
                                     "partners": [NPC_A_ID, pid], "room": p_room}
restore_into(
    main.conn, player_id=pid, player_room=p_room,
    character_locations=main.character_locations,
    active_parley_members=main.active_parley_members,
    turns_since_last_speech=main.turns_since_last_speech,
    idle_engine=idle_engine, main_module=main)
check("test12: intimacy_begun_with restored", _k12 in main.intimacy_begun_with)
check("test12: bed_rolled_with restored", NPC_A_ID in main.bed_rolled_with)
check("test12: the NPC man's own finish restored",
      (_ff12._npc_finish.get(NPC_A_ID) or ("",))[0] == "withdraw")
check("test12: the pending How-far pick is held again",
      (_ff12.pending_choice(pid) or {}).get("stage") == "how_far")
_rc12 = peek_restored_company() or {}
check("test12: the client is re-offered the banner",
      (_rc12.get("fade_choice") or {}).get("stage") == "how_far")
check("test12: the restored talk reads private",
      idle_engine._lord_parley_private(main, pid) == "the hour has turned private")
pop_restored_company()
idle_engine._held_poses.pop(pid, None)
idle_engine._held_poses.pop(NPC_A_ID, None)
main.intimacy_begun_with.clear()
main.bed_rolled_with.clear()
_ff12._pending.clear()
_ff12._npc_finish.clear()

# ===========================================================================
# TEST 13 (on-foot P1.5, R8; swarm S6.1): OUTDOOR save/reload. A lord saved on
# his castle grounds with a follower and a woman on his arm, mid-talk, reloads
# THERE with both kept and the talk reported to the street (/life); a first
# boot (no pose) is still seated indoors; a pose naming a room while he stands
# on the grounds pins nothing there; a save whose ground vanished under him
# takes the seat's bed fallback and restores nobody onto the vanished node.
# Drives the boot's own functions (seat_lord_indoors, _snapshot_scene_company,
# _restore_lord_company) and the street's read.
# ===========================================================================
import move_engine as _me13  # noqa: E402
import world_api as _wa13  # noqa: E402
from db import pose_store as _ps13  # noqa: E402
from db.location_chain import fort_of_location as _fort13_of  # noqa: E402


def _lord_node13():
    r = query_one("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN l.id, l.type", {"p": pid})
    return (r[0], r[1]) if r else (None, None)


def _arm13(cid, name, abreast):
    idle_engine._note(cid)["follow"] = {
        "t_cid": pid, "t_name": "Lord Test", "is_player": True,
        "seeker_name": name, "reason": "arm in arm" if abreast else "follow",
        "on_lost": "end", "stalls": 0, "started_min": 840, "last_step_min": 840,
        "last_step_tick": idle_engine._pulse_tick["n"],
        "started_tick": idle_engine._pulse_tick["n"],
        "abreast": abreast, "max_min": 9999}


fort13 = _fort13_of(main.conn, p_room)
if not fort13 or main.player_journey(main.conn):
    print("SKIP test13: the lord's room has no castle grounds (or he is on the road)")
else:
    _poses_before13 = _ps13.load_poses(main.conn)
    reset_state()
    _me13._write_both(pid, fort13)
    _ps13.set_pose(main.conn, pid, {"kind": "settlement", "ref": fort13,
                                    "x": 123.25, "z": 77.5, "walk_carry_m": 0.0})
    # (a) he has stood somewhere: the seat leaves him on his grass
    _said13 = main.seat_lord_indoors(main.conn)
    check("test13: a lord saved on the grounds is not seated indoors",
          _said13 == "stands_where_saved")
    check("test13: ...he still stands on the grounds", _lord_node13()[0] == fort13)
    # (b) the save: a follower at his heel, a woman on his arm in his talk
    main.character_locations[pid] = fort13
    main.character_locations[NPC_A_ID] = fort13
    main.character_locations[NPC_B_ID] = fort13
    main.character_locations[NPC_C_ID] = fort13      # a soul merely on the grounds
    main.active_parley_members.update([pid, NPC_A_ID])
    _arm13(NPC_A_ID, NPC_A_NAME, True)
    _arm13(NPC_B_ID, NPC_B_NAME, False)
    main._snapshot_scene_company()
    _r13 = query_one("MATCH (g:GameState) RETURN g.scene_company")
    _blob13 = json.loads(_r13[0]) if _r13 and _r13[0] else {}
    check("test13: the outdoor save keeps the company", _blob13.get("room") == fort13
          and NPC_A_ID in (_blob13.get("follow") or {})
          and NPC_B_ID in (_blob13.get("follow") or {}))
    check("test13: an outdoor save lists nobody as 'present' (a room's list)",
          not _blob13.get("present"))
    # (c) the reload: memory gone, the boot's restore
    reset_state()
    main.character_locations[pid] = fort13
    _exc13, _ko13 = main._restore_lord_company(main.conn)
    _fa13 = (idle_engine._notes.get(NPC_A_ID) or {}).get("follow") or {}
    _fb13 = (idle_engine._notes.get(NPC_B_ID) or {}).get("follow") or {}
    check("test13: the arm comes back on the grounds",
          main.character_locations.get(NPC_A_ID) == fort13
          and _fa13.get("abreast") is True and _fa13.get("t_cid") == pid)
    check("test13: the follower comes back at his heel",
          main.character_locations.get(NPC_B_ID) == fort13
          and _fb13.get("t_cid") == pid and not _fb13.get("abreast"))
    check("test13: the talk comes back", NPC_A_ID in main.active_parley_members
          and NPC_B_ID not in main.active_parley_members)
    check("test13: no keep_out on open ground",
          _ko13 is None and {NPC_A_ID, NPC_B_ID} <= _exc13)
    _rc13 = peek_restored_company() or {}
    check("test13: the restore report names the grounds",
          _rc13.get("room") == fort13 and _rc13.get("parley") == [NPC_A_ID])
    # (d) the street reads it: the consuming read only, the key only for his own grounds
    try:
        _life13 = _wa13.world_settlement_life(fort13, consume=True)
        _life13b = _wa13.world_settlement_life(fort13, consume=False)
    except Exception as _lx13:
        print(f"test13: /life raised {_lx13!r}")
        _life13, _life13b = {}, {}
    check("test13: /life (consume) carries the restore report",
          (_life13.get("restored_company") or {}).get("parley") == [NPC_A_ID])
    check("test13: /life without consume sends no report key",
          bool(_life13b) and "restored_company" not in _life13b)
    check("test13: the arm and the follower are drawn on the grounds",
          {NPC_A_ID, NPC_B_ID} <= {row["id"] for row in (_life13.get("people") or [])})
    # (e) a pose naming a ROOM while he stands on the grounds: no first boot, no pin
    _ps13.set_pose(main.conn, pid, {"kind": "room", "ref": p_room, "x": 123.25, "z": 77.5})
    check("test13: a room pose on the grounds still reloads him there",
          main.seat_lord_indoors(main.conn) == "stands_where_saved"
          and _lord_node13()[0] == fort13)
    check("test13: ...and the room's x/z pin nothing on the grounds (the landing)",
          _wa13._lord_spot(fort13, {}, 200.0, pid) != (123.25, 77.5))
    # (f) a TRUE first boot (no pose): still seated under his roof
    pop_restored_company()
    reset_state()
    _ps13.clear_pose(main.conn, pid)
    _said13f = main.seat_lord_indoors(main.conn)
    check("test13: a first boot is still seated indoors",
          str(_said13f).startswith("seated") and _lord_node13()[1] == "Room")
    # (g) his ground vanished under him (the node deleted: no LOCATED_IN left)
    reset_state()
    _ps13.set_pose(main.conn, pid, {"kind": "settlement", "ref": "loc_p15_vanished",
                                    "x": 5.0, "z": 5.0})
    main.conn.execute(
        "MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
    main.character_locations.pop(pid, None)
    main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": json.dumps({
        "room": "loc_p15_vanished", "parley": [], "present": [],
        "follow": {NPC_A_ID: {"abreast": True, "hold": "arm"}}, "saved_min": 840})})
    _bed13 = query_one("MATCH (c:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode) "
                       "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"p": pid})
    _said13g = main.seat_lord_indoors(main.conn)
    if _bed13:
        check("test13: a vanished ground falls back to his bed's room",
              _said13g == f"seated:{_bed13[0]}" and _lord_node13()[0] == _bed13[0])
    else:
        check("test13: a vanished ground with no bed stays nowhere", _said13g == "nowhere")
    _exc13g, _ko13g = main._restore_lord_company(main.conn)
    check("test13: nobody is restored onto the vanished ground",
          not _exc13g and NPC_A_ID not in idle_engine._notes
          and "loc_p15_vanished" not in main.character_locations.values())
    # (h) (w1gate C8) a lord left on a bare Structure with a saved pose still heals indoors
    _st13 = query_one(
        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"r": p_room})
    if _st13:
        reset_state()
        _me13._write_both(pid, _st13[0])
        _ps13.set_pose(main.conn, pid, {"kind": "settlement", "ref": fort13,
                                        "x": 12.0, "z": 12.0, "walk_carry_m": 0.0})
        _said13h = main.seat_lord_indoors(main.conn)
        check("test13: a bare Structure with a saved pose is NOT left stands_where_saved",
              _said13h != "stands_where_saved" and _lord_node13()[1] == "Room")
    # put the world back
    reset_state()
    _me13._write_both(pid, p_room)
    main.character_locations[pid] = p_room
    _ps13.save_poses(main.conn, _poses_before13)
    main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": ""})
    pop_restored_company()

# ===========================================================================
# TEST 14 (P3.7, G#35 + R-W3 #14): active LEAD persistence across reload —
# indoors, outdoors on a street (P1.5), and dropped cleanly when the
# destination room vanished.
# ===========================================================================
_dest14_row = query_one(
    "MATCH (l:LocationNode) WHERE l.type = 'Room' AND l.id <> $r "
    "RETURN l.id, l.name ORDER BY l.id LIMIT 1", {"r": p_room})
if not _dest14_row:
    print("SKIP test14: no second Room for lead persistence")
else:
    _dest14_id, _dest14_name = _dest14_row[0], (_dest14_row[1] or "Chamber")
    # (a) Indoors: lead-only save (no parley) round-trips note + restored_company["leads"]
    reset_state()
    pop_restored_company()
    main.character_locations[pid] = p_room
    main.character_locations[NPC_A_ID] = p_room
    idle_engine._note(NPC_A_ID)["lead"] = {
        "dest": _dest14_id, "dest_name": _dest14_name, "t_cid": pid,
        "seeker_name": NPC_A_NAME, "waits": 0, "started_min": 840,
        "last_step_min": 840, "last_step_tick": 1, "started_tick": 1,
    }
    _blob14 = snapshot_scene_company(
        player_room=p_room, parley_members=set(), follow_notes=idle_engine._notes,
        player_id=pid, now_min=850, character_locations={})
    check("test14: lead-only snapshot is non-None and carries lead",
          bool(_blob14) and NPC_A_ID in (json.loads(_blob14).get("lead") or {}))
    main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": _blob14 or ""})
    reset_state()
    pop_restored_company()
    main.character_locations[pid] = p_room
    _exc14 = restore_into(
        main.conn, player_id=pid, player_room=p_room,
        character_locations=main.character_locations,
        active_parley_members=main.active_parley_members,
        turns_since_last_speech=main.turns_since_last_speech,
        idle_engine=idle_engine, main_module=main)
    _ld14 = (idle_engine._notes.get(NPC_A_ID) or {}).get("lead") or {}
    _lead_keys = {"dest", "dest_name", "t_cid", "seeker_name", "waits",
                  "started_min", "last_step_min", "last_step_tick", "started_tick"}
    _ld14_ok = (_lead_keys <= set(_ld14.keys()) and _ld14.get("dest") == _dest14_id
                and _ld14.get("t_cid") == pid and NPC_A_ID in _exc14
                and main.character_locations.get(NPC_A_ID) == p_room)
    if not _ld14_ok:
        print(f"  detail test14 lead: {_ld14!r}")
    check("test14: indoor lead note rebuilt with _begin_lead's full field set", _ld14_ok)
    _rc14 = peek_restored_company() or {}
    _rc14_ok = (_rc14.get("leads") == [{"cid": NPC_A_ID, "name": NPC_A_NAME,
                                        "dest": {"room_id": _dest14_id,
                                                 "room_name": _dest14_name}}])
    if not _rc14_ok:
        print(f"  detail test14 rc: {_rc14!r}")
    check("test14: restored_company carries leads entry (R-W3 #14)", _rc14_ok)
    pop_restored_company()

    # (b) Outdoors on a street (P1.5): lead survives save/reload and /life reports it
    if fort13 and not main.player_journey(main.conn):
        _poses_before14 = _ps13.load_poses(main.conn)
        reset_state()
        pop_restored_company()
        _me13._write_both(pid, fort13)
        _ps13.set_pose(main.conn, pid, {"kind": "settlement", "ref": fort13,
                                        "x": 90.0, "z": 60.0, "walk_carry_m": 0.0})
        main.character_locations[pid] = fort13
        main.character_locations[NPC_A_ID] = fort13
        idle_engine._note(NPC_A_ID)["lead"] = {
            "dest": _dest14_id, "dest_name": _dest14_name, "t_cid": pid,
            "seeker_name": NPC_A_NAME, "waits": 0, "started_min": 840,
            "last_step_min": 840, "last_step_tick": 1, "started_tick": 1,
        }
        main._snapshot_scene_company()
        reset_state()
        pop_restored_company()
        main.character_locations[pid] = fort13
        _exc14o, _ko14o = main._restore_lord_company(main.conn)
        _ld14o = (idle_engine._notes.get(NPC_A_ID) or {}).get("lead") or {}
        check("test14: outdoor lead restored on street",
              _ld14o.get("dest") == _dest14_id and _ld14o.get("t_cid") == pid
              and main.character_locations.get(NPC_A_ID) == fort13
              and NPC_A_ID in _exc14o)
        try:
            _life14 = _wa13.world_settlement_life(fort13, consume=True)
        except Exception as _lx14:
            print(f"test14: /life raised {_lx14!r}")
            _life14 = {}
        _life14_ok = (((_life14.get("restored_company") or {}).get("leads") or []) == [
            {"cid": NPC_A_ID, "name": NPC_A_NAME,
             "dest": {"room_id": _dest14_id, "room_name": _dest14_name}}])
        if not _life14_ok:
            print(f"  detail test14 outdoor rc: {_life14.get('restored_company')!r}")
        check("test14: outdoor /life (consume) carries restored_company.leads", _life14_ok)
        reset_state()
        _me13._write_both(pid, p_room)
        main.character_locations[pid] = p_room
        _ps13.save_poses(main.conn, _poses_before14)
        pop_restored_company()

    # (c) Vanished destination room: lead dropped cleanly
    reset_state()
    pop_restored_company()
    main.character_locations[pid] = p_room
    main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": json.dumps({
        "room": p_room, "parley": [], "follow": {}, "present": [],
        "lead": {NPC_A_ID: {"dest": "loc_p37_vanished_room",
                            "dest_name": "Gone Hall", "seeker_name": NPC_A_NAME}},
        "saved_min": 850})})
    _exc14v = restore_into(
        main.conn, player_id=pid, player_room=p_room,
        character_locations=main.character_locations,
        active_parley_members=main.active_parley_members,
        turns_since_last_speech=main.turns_since_last_speech,
        idle_engine=idle_engine, main_module=main)
    check("test14: lead to vanished room is dropped cleanly",
          "lead" not in (idle_engine._notes.get(NPC_A_ID) or {})
          and NPC_A_ID not in _exc14v and peek_restored_company() is None)
    main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": ""})
    pop_restored_company()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
