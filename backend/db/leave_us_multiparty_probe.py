"""Multi-party leave-us and carried-order probe (Bug 4 regression, SOVEREIGN_NO_LLM=1)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py"); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
import main, move_engine, parley_session as ps, parley_turn as pt  # noqa: E401,E402
from db import drama_engine as de, fresh_fixtures, idle_engine as ie  # noqa: E402
from db import noble_travel, order_engine as oe, valet_engine as ve   # noqa: E402
from db.household_generator import page_of, role_key_of               # noqa: E402
from db.lamplighter import SERVANT_ROLES                              # noqa: E402

PASSED, FAILED, _gen_calls = [], [], []
def check(name, cond):
    (PASSED if cond else FAILED).append(name); print(("PASS " if cond else "FAIL ") + name)
def rows(q, p=None):
    res, out = main.conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out


conn = main.conn
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
fresh_fixtures.materialize_player_fort(conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")), keep_rows[0][0])
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
other_room = rows("MATCH (s:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
                  "WHERE r.type = 'Room' AND r.id <> $rm RETURN r.id ORDER BY r.id LIMIT 1",
                  {"k": keep_id, "rm": room})[0][0]
PAGE = page_of(conn, pid)
cands = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
             "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
             "RETURN c.id, c.roles ORDER BY c.id LIMIT 40")
non_servants = [r[0] for r in cands if r[0] != PAGE and role_key_of(list(r[1] or [])) not in SERVANT_ROLES]
WIFE, NONSRV, QUARRY = non_servants[0], non_servants[1], non_servants[2]
check("0a keep room, exit, page & 3 non-servants resolved", bool(room and other_room and PAGE and QUARRY))

_orig_gen, _orig_sel = main.run_dialogue_generation, pt.select_speaker


def set_gen(will=None, speech="As you will, my lord.", leave_room=False):
    def _g(ai_client, npc, hist, conn_, all_chars, **kw):
        _gen_calls.append({"cid": npc["id"], "kw": dict(kw),
                           "page_here": main.character_locations.get(PAGE) == room,
                           "page_member": PAGE in main.active_parley_members})
        return ("t", "", speech, {}, None, False, leave_room, None, "none", "probe", None, dict(will or {}))
    main.run_dialogue_generation = _g


def reset_parley(members, away=()):
    _gen_calls.clear(); ps.set_formal(False); main._clear_parley_state(); main._walk_talk["auto_chain"] = 0
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.session_history = []
    for c in members:
        move_engine._write_both(c, room); ie._notes.pop(c, None); ie.release_hailed(c)
        oe.clear(conn, c); oe.clear_self(conn, c)
    for c in away: move_engine._write_both(c, other_room)
    vblob = ve._load(conn); vblob["wait"], vblob["respite"] = {}, {}; ve._save(conn, vblob)
def chat_cmd(msg, addressee, tok):
    return main.post_chat_turn(main.ChatRequest(message=msg, addressee=addressee, tokens=[tok]))
def leave_tok(cid):
    return {"verb": "command", "do": "leave", "target_cid": cid, "minutes": 30}


try:
    # 1. Exact Bug 4: To: Wife + Leave us > Page + prose -> immediate dismiss
    reset_parley([WIFE, PAGE])
    set_gen(speech="We are alone at last, my lord.")
    out1 = chat_cmd("Come sit by the hearth, my love.", WIFE, leave_tok(PAGE))
    check("1a Page immediately dismissed with roster_events(how=dismissed)",
          PAGE in (out1.get("dismissed") or []) and any(
              (e or {}).get("cid") == PAGE and (e or {}).get("how") == "dismissed"
              for e in (out1.get("roster_events") or [])))
    check("1b Wife answers alone (Page left room & talk before Wife's gen)",
          (out1.get("turn") or {}).get("winner_id") == WIFE
          and bool(_gen_calls) and not _gen_calls[-1]["page_here"] and not _gen_calls[-1]["page_member"])
    check("1c Page struck from talk, avoid order set, not carried, out of room",
          PAGE not in main.active_parley_members and PAGE not in main.parley_carried_orders
          and not out1.get("carried_order_pending") and main.character_locations.get(PAGE) != room
          and (oe.active_order(conn, PAGE, de.now_abs(conn)) or {}).get("kind") == "avoid")
    for _ in range(6):
        main._last_pulse["t"] = 0.0
        main.idle_pulse(main.IdlePulseRequest())
    check("1d Page stays out across 6 pulses while Wife stays in talk",
          main.character_locations.get(PAGE) != room and WIFE in main.active_parley_members)

    # 2. Direct To: Page + Leave us > Page (Turn B / S5 invariant)
    reset_parley([WIFE, PAGE])
    set_gen(will={"order_response": "accept"}, speech="As you will, my lord.", leave_room=True)
    out2 = chat_cmd("Leave us for a while.", PAGE, leave_tok(PAGE))
    check("2a direct To: Page NOT silently dismissed; Page answers order_proposal=leave & exits",
          PAGE not in (out2.get("dismissed") or []) and (out2.get("turn") or {}).get("winner_id") == PAGE
          and (_gen_calls[-1]["kw"].get("order_proposal") or {}).get("do") == "leave"
          and main.character_locations.get(PAGE) != room and PAGE not in main.active_parley_members
          and WIFE in main.active_parley_members and not out2.get("ended"))

    # 3. Non-servant member Leave us while addressing Wife (Layers 1+2 + farewell + refuse control)
    reset_parley([WIFE, NONSRV])
    set_gen(speech="A warm word, my lord.")
    out3 = chat_cmd("Sit beside me, my dear.", WIFE, leave_tok(NONSRV))
    check("3a non-servant NOT silently dismissed; carried + owed_addressee + flag set",
          NONSRV not in (out3.get("dismissed") or []) and NONSRV in main.active_parley_members
          and (out3.get("turn") or {}).get("winner_id") == WIFE
          and (main.parley_carried_orders.get(NONSRV) or {}).get("do") == "leave"
          and (main.parley_owed_addressee or {}).get("cid") == NONSRV and out3.get("carried_order_pending") is True)
    orig_ai, main.ai_client = main.ai_client, None
    try:
        wn3 = main.post_parley_who_next()
    finally:
        main.ai_client = orig_ai
    check("3b who_next deterministically returns urgent + carried_order (ai_client=None)",
          wn3.get("asked") is True and wn3.get("urgent") is True
          and wn3.get("carried_order") is True and wn3.get("winner_id") == NONSRV)
    _gen_calls.clear()
    main._walk_talk["auto_chain"] = main.AUTO_CHAIN_MAX
    set_gen(will={"order_response": "accept"}, speech="Very well. [farewell]", leave_room=True)
    ij3 = main.post_parley_interject(main.InterjectRequest(auto=True))
    check("3c interject(auto) bypasses auto_chain & cut_note, delivers order, keeps Wife open on [farewell]",
          ij3.get("spoke") is True and (ij3.get("turn") or {}).get("winner_id") == NONSRV
          and _gen_calls[-1]["kw"].get("system_extra") is None
          and (_gen_calls[-1]["kw"].get("order_proposal") or {}).get("do") == "leave"
          and main._walk_talk["auto_chain"] == main.AUTO_CHAIN_MAX
          and NONSRV not in main.parley_carried_orders and NONSRV not in main.active_parley_members
          and main.character_locations.get(NONSRV) != room and ij3.get("ended") is False and WIFE in main.active_parley_members)
    reset_parley([WIFE, NONSRV])
    set_gen(speech="A warm word.")
    chat_cmd("Sit beside me.", WIFE, leave_tok(NONSRV))
    set_gen(will={"order_response": "refuse"}, speech="I will not go.", leave_room=False)
    ij3r = main.post_parley_interject(main.InterjectRequest(auto=True))
    check("3d non-servant refusing carried leave stays in room and talk",
          ij3r.get("spoke") is True and main.character_locations.get(NONSRV) == room
          and NONSRV in main.active_parley_members and NONSRV not in main.parley_carried_orders)

    # 4. Non-leave command (Fetch) on Page while addressing Wife
    reset_parley([WIFE, PAGE], away=[QUARRY])
    set_gen(speech="As you please, husband.")
    out4 = chat_cmd("Stay with me a moment.", WIFE, {"verb": "command", "do": "fetch", "target_cid": PAGE, "who_cid": QUARRY})
    wn4 = main.post_parley_who_next()
    _gen_calls.clear()
    set_gen(will={"order_response": "accept"}, speech="At once, my lord.")
    ij4 = main.post_parley_interject(main.InterjectRequest(auto=True))
    check("4a Fetch on Page while addressing Wife carried + surfaced + delivered",
          (out4.get("turn") or {}).get("winner_id") == WIFE and out4.get("carried_order_pending") is True
          and wn4.get("carried_order") is True and wn4.get("winner_id") == PAGE
          and ij4.get("spoke") is True and (ij4.get("turn") or {}).get("winner_id") == PAGE
          and (_gen_calls[-1]["kw"].get("order_proposal") or {}).get("who_cid") == QUARRY
          and PAGE not in main.parley_carried_orders)

    # 5. To: all where Speaker A leaves -> B still surfaced at len(members) == 1
    reset_parley([WIFE, NONSRV])
    pt.select_speaker = lambda *a, **kw: {
        "settled": False, "winning_id": WIFE, "highest_bid": 8,
        "winner_bid": {"bid": 8, "interrupt": False, "motive": "probe"},
        "bids": {WIFE: {"bid": 8, "interrupt": False, "motive": "probe"}},
        "prompts": {}, "bidding_prompt": "", "roster_refreshed": False}
    set_gen(speech="I must go now.", leave_room=True)
    out5 = chat_cmd("Hear me, both of you.", "all", leave_tok(NONSRV))
    pt.select_speaker = _orig_sel
    wn5 = main.post_parley_who_next()
    check("5a To: all sets owed_addressee & who_next surfaces B even at len(members)==1",
          WIFE not in main.active_parley_members and NONSRV in main.active_parley_members
          and (main.parley_owed_addressee or {}).get("cid") == NONSRV and out5.get("carried_order_pending") is True
          and wn5.get("asked") is True and wn5.get("carried_order") is True and wn5.get("winner_id") == NONSRV)
finally:
    main.run_dialogue_generation, pt.select_speaker = _orig_gen, _orig_sel

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
