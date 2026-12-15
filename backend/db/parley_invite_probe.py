"""
Parley-invite probe — a conversation is a thing you ADD to.

THE TRAP THIS PINS
------------------
Right-clicking a second person while a parley was open opened a fresh
dialogue box client-side: new title, transcript wiped (DialoguePanel.open
clears the log), new epoch. The SERVER heard nothing — same members, same
transcript, mode still 'parley'. And /api/chat dropped `to_npc` on the floor
whenever a parley already had members, so the newcomer was never engaged and
the PREVIOUS partner went on answering under the new one's name, their words
streaming over the wrong wisp, while the abandoned talk was never closed or
reckoned.

The fix has two halves, and this probe pins the server's:

  * POST /api/parley/invite draws a present soul into the live talk (the
    player's half of the NPCs' own `[invite <name>]`), minting a placeholder
    on the way in — being called over IS being dealt with.
  * /api/chat aimed at a NON-member draws them in rather than answering as
    somebody else. Never answer as the wrong person.

The client's half — "Bring them into the talk" replacing "Speak with them"
mid-parley, and openParley closing a stale conversation properly — lives in
game/src/core/npcMenu.ts and game/src/core/parley.ts.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 parley_invite_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402  — boots the world copy as uvicorn would
import move_engine     # noqa: E402
from fastapi import HTTPException   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def invite(cid, with_members=None):
    return main.post_parley_invite(main.ParleyInviteRequest(
        npc_id=cid, with_members=with_members))


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
check("the player stands in a room of the keep", bool(room))

named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id LIMIT 20")]
FIRST, SECOND = named[0], named[1]
STAFF = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
             "AND coalesce(c.is_dead, false) = false RETURN c.id LIMIT 1")[0][0]
for cid in (FIRST, SECOND, STAFF):
    move_engine._write_both(cid, room)
# Someone standing nowhere near — the 404 case.
AWAY = next(c for c in named[2:] if main.character_locations.get(c) != room)
check("a keep placeholder is on hand", bool(STAFF))

# ---------------------------------------------------------------------------
# 1. Outside a parley there is nothing to add to.
# ---------------------------------------------------------------------------
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
main.active_parley_members = set()
try:
    invite(FIRST)
    check("invite refuses outside a parley", False)
except HTTPException as e:
    check("invite refuses outside a parley (409)", e.status_code == 409)

try:
    invite(FIRST, with_members=[AWAY])
    check("a box open on someone who is not here is no conversation", False)
except HTTPException as e:
    check("a box open on someone who is not here is no conversation (409)",
          e.status_code == 409)

# ---------------------------------------------------------------------------
# 1b. The box is open but no word has been spoken yet.
# ---------------------------------------------------------------------------
# A parley exists client-side the moment the window opens; server-side only
# from the first line. Calling someone over before you have said a word must
# still work — the client sends whom the box is open on, and the server seeds
# the talk from it. (The hall is mostly unminted staff, so presence here is
# the ROOM's answer, never the character sheet's.)
main.turns_since_last_speech = {}
r0 = invite(SECOND, with_members=[FIRST])
check("an unspoken box seeds a real conversation", r0["joined"] is True)
check("the soul the box was open on is in it",
      FIRST in main.active_parley_members)
check("and so is the one called over", SECOND in main.active_parley_members)
check("the world is in parley now",
      rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "parley")

# ---------------------------------------------------------------------------
# 2. The live talk grows.
# ---------------------------------------------------------------------------
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.active_parley_members = {pid, FIRST}
main.turns_since_last_speech = {FIRST: 0}

r = invite(SECOND)
check("the second soul is drawn in", r["joined"] is True)
check("they are truly a member", SECOND in main.active_parley_members)
check("the first partner keeps their place",
      FIRST in main.active_parley_members)
check("the newcomer may speak at once",
      main.turns_since_last_speech.get(SECOND) == 0)
check("the roster snapshot names them both",
      {m["cid"] for m in r["roster"]} == {FIRST, SECOND})
check("a joined roster event is emitted",
      r["roster_events"][0]["kind"] == "joined"
      and r["roster_events"][0]["how"] == "invited")
check("the player now knows their face",
      bool(rows("MATCH (a:Character {id:$a})-[:HAS_MET]->(b:Character {id:$b}) "
                "RETURN 1", {"a": pid, "b": SECOND})))

again = invite(SECOND)
check("inviting a member again is a quiet no-op",
      again["already"] is True and again["joined"] is False)

# ---------------------------------------------------------------------------
# 3. Being called over mints a placeholder's sheet.
# ---------------------------------------------------------------------------
check("the staff soul started unminted",
      rows("MATCH (c:Character {id:$i}) RETURN coalesce(c.is_placeholder,false)",
           {"i": STAFF})[0][0] is True)
# MINTING NEEDS THE MODEL, AND THE BATCH RUNNER FORBIDS IT. run_probes sets
# SOVEREIGN_NO_LLM=1 for every probe, so `generate_placeholder_character_on_demand`
# cannot run — and by deliberate design (see enrichment_retry_probe) a call it
# cannot make RAISES and writes nothing, leaving the soul thin rather than
# branding it with a canned sheet for good. So "mints the sheet" was
# unsatisfiable offline and had been red in every batch run, while being
# perfectly true with llama up. Both halves are asserted now, and the offline
# half is the more valuable one: it pins that a soul who cannot be enriched is
# NOT falsely stamped as written.
#
# 2026-10-05: THE FLAG DOES NOT MAKE THE MODEL UNREACHABLE. main.py builds
# `ai_client` unconditionally (OpenAI at 127.0.0.1:8080) and
# generate_placeholder_character_on_demand just calls that module global —
# nothing on that path reads SOVEREIGN_NO_LLM. So with a llama-server answering
# on :8080 during a batch run, the soul WAS minted and this check went red
# ("passes solo" / "flakes under suite load" in OPEN_ITEMS: it only ever
# followed whether llama happened to be up). For the offline half the model is
# now made truly unreachable instead of assumed so: `main.ai_client` is swapped
# for a client aimed at a port nobody listens on, no retries, restored in a
# finally. The mint is SYNCHRONOUS (post_parley_invite._mint calls the
# generator in the request, no thread, no queue — nothing admitted afterwards
# touches the model), so the swap around the one invite() call covers the
# whole mint and there is no race to wait out.
_offline = os.environ.get("SOVEREIGN_NO_LLM") == "1"
_real_client = main.ai_client
_real_gen = main.generate_placeholder_character_on_demand
_hold = None
_refused = []                          # offline: the mint tried and was refused


def _spy_gen(conn_, cid_):
    try:
        return _real_gen(conn_, cid_)
    except Exception as exc_:
        _refused.append((cid_, type(exc_).__name__))
        raise


if _offline:
    import socket                      # noqa: E402
    from openai import OpenAI          # noqa: E402
    # Bind (never listen) so the port is OURS for the whole run: a connect to
    # it is refused, and nothing else on the machine can take it meanwhile.
    _hold = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    _hold.bind(("127.0.0.1", 0))
    main.ai_client = OpenAI(
        base_url=f"http://127.0.0.1:{_hold.getsockname()[1]}/v1",
        api_key="not-needed", max_retries=0, timeout=3.0)
    main.generate_placeholder_character_on_demand = _spy_gen
try:
    r2 = invite(STAFF)
finally:
    main.ai_client = _real_client
    main.generate_placeholder_character_on_demand = _real_gen
    if _hold is not None:
        _hold.close()
_still_thin = rows(
    "MATCH (c:Character {id:$i}) RETURN coalesce(c.is_placeholder,false)",
    {"i": STAFF})[0][0]
if _offline:
    # Not vacuous: the mint really was attempted, and the model really refused.
    print(f"   (mint attempts refused by the unreachable model: {_refused})")
    check("the call-over DID try to mint, and the unreachable model refused",
          any(c == STAFF for c, _ in _refused))
    check("with no model, being called over does NOT brand the soul",
          _still_thin is True)
else:
    check("being called over mints the sheet", _still_thin is False)
check("and puts them in the talk",
      r2["joined"] is True and STAFF in main.active_parley_members)

# ---------------------------------------------------------------------------
# 4. Someone who is not here cannot be called over.
# ---------------------------------------------------------------------------
try:
    invite(AWAY)
    check("invite refuses an absent soul", False)
except HTTPException as e:
    check("invite refuses an absent soul (404)", e.status_code == 404)

# ---------------------------------------------------------------------------
# 5. /api/chat never answers as the wrong person.
# ---------------------------------------------------------------------------
# The old code silently ignored `to_npc` while a parley had members, and the
# soul the player was NOT addressing answered instead.
#
# Snapshot the membership INSIDE the guard rather than after the call: with
# no LLM the turn goes on to settle (nobody bids), and a settle legitimately
# empties the member set — asserting afterwards tests the settle, not the
# guard, and passes or fails on whichever way the turn happened to end.
main.active_parley_members = {pid, FIRST}
main.turns_since_last_speech = {FIRST: 0}
main.session_history = []
_snap = {}
_orig_met = main.ensure_has_met


def _spy_met(conn_, a, b):
    if b == SECOND:                     # the guard's own call, no other
        _snap["members"] = set(main.active_parley_members)
    return _orig_met(conn_, a, b)


main.ensure_has_met = _spy_met
try:
    main.post_chat_turn(main.ChatRequest(
        message="A word with you.", to_npc=SECOND))
except Exception as exc:
    print(f"   (the turn itself did not finish — no LLM: {type(exc).__name__})")
finally:
    main.ensure_has_met = _orig_met

check("a line aimed at a non-member draws them in, not answers over them",
      SECOND in _snap.get("members", set()))
check("the standing partner is not evicted by it",
      FIRST in _snap.get("members", set()))
check("and the player now knows the face they addressed",
      bool(rows("MATCH (a:Character {id:$a})-[:HAS_MET]->(b:Character {id:$b}) "
                "RETURN 1", {"a": pid, "b": SECOND})))

# ---------------------------------------------------------------------------
# 6. ADMISSION CLEARS THE KNOCK — membership and pendingness never coexist.
# ---------------------------------------------------------------------------
# The trap: an NPC knocks on a live parley (pending_join_requests), is then
# drawn in by invite or direct address — and the knock was never discarded.
# select_speaker forces a pending soul's bid to 0, so the stale entry muted
# a full member for the rest of the talk; with one voice left, a sub-4 round
# settled the whole parley shut mid-conversation.
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.active_parley_members = {pid, FIRST}
main.turns_since_last_speech = {FIRST: 0}
main.pending_join_requests = {SECOND}
invite(SECOND)
check("invite admits the knocker as a member",
      SECOND in main.active_parley_members)
check("and the knock itself is discarded",
      SECOND not in main.pending_join_requests)

# The direct-address draw-in (snapshot inside the guard, as section 5 does —
# the turn may settle afterwards and legitimately empty the sets).
main.active_parley_members = {pid, FIRST}
main.turns_since_last_speech = {FIRST: 0}
main.pending_join_requests = {SECOND}
main.session_history = []
_snap6 = {}
_orig_met6 = main.ensure_has_met


def _spy_met6(conn_, a, b):
    if b == SECOND:
        _snap6["members"] = set(main.active_parley_members)
        _snap6["pending"] = set(main.pending_join_requests)
    return _orig_met6(conn_, a, b)


main.ensure_has_met = _spy_met6
try:
    main.post_chat_turn(main.ChatRequest(
        message="And you — a word.", to_npc=SECOND))
except Exception as exc:
    print(f"   (the turn itself did not finish — no LLM: {type(exc).__name__})")
finally:
    main.ensure_has_met = _orig_met6

check("a direct address admits the knocker",
      SECOND in _snap6.get("members", set()))
check("and discards the knock in the same breath",
      SECOND not in _snap6.get("pending", {SECOND}))

# _council_absorb: a councillor who knocked earlier takes a seat unmuted.
# (Re-pin the cast first: the turns above spend game minutes, and an hourly
# rota reseat can walk a soul out of the room mid-probe — these sections
# test parley law, not the household's clock.)
import parley_session as _ps_probe  # noqa: E402
for _cid_pin in (FIRST, SECOND):
    move_engine._write_both(_cid_pin, room)
main.active_parley_members = {pid}
main.turns_since_last_speech = {}
main.pending_join_requests = {FIRST}
_ps_probe.set_formal(True, chair_id=FIRST, ev_id="probe_ev", ends_abs=10**9,
                     seated=[FIRST], room_id=room)
try:
    main._council_absorb()
    check("the absorbed councillor is seated",
          FIRST in main.active_parley_members)
    check("and their old knock is gone",
          FIRST not in main.pending_join_requests)
finally:
    _ps_probe.set_formal(False)

# ---------------------------------------------------------------------------
# 7. A MEMBER'S BID SURVIVES A STALE KNOCK (defence in depth).
# ---------------------------------------------------------------------------
# Even if some future join path forgets the discard: membership wins over
# pendingness in the bid gate itself.
import parley_turn as _pt_probe  # noqa: E402

main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
for _cid_pin in (FIRST, SECOND):
    move_engine._write_both(_cid_pin, room)   # the rota moves souls; re-pin
main.active_parley_members = {pid, FIRST, SECOND}
main.turns_since_last_speech = {FIRST: 0, SECOND: 0}
main.pending_join_requests = {FIRST}   # the stale knock, deliberately kept
main.session_history = []
main.parley_lull_streak = 0

player_row, all_npcs = main.fetch_characters(main.conn)
npcs7 = [n for n in all_npcs if n["id"] in (FIRST, SECOND)]
npc_dict7 = {n["id"]: n for n in npcs7}
_names7 = {n["id"]: n["name"] for n in npcs7}
_orig_bids = main.run_unified_bid_query


def _stub_bids(client, npcs_, hist, player_, conn_, tally=""):
    return ({_names7[FIRST]: {"bid": 6, "interrupt": False, "motive": "probe"},
             _names7[SECOND]: {"bid": 3, "interrupt": False, "motive": "probe"}},
            "stub bidding prompt")


main.run_unified_bid_query = _stub_bids
try:
    sel = _pt_probe.select_speaker(
        main, main.conn, main.ai_client, player_row, npcs7, npc_dict7, [])
finally:
    main.run_unified_bid_query = _orig_bids

check("a member with a stale knock still bids",
      (sel["bids"].get(FIRST) or {}).get("bid") == 6)
check("the round does not settle under him",
      sel["settled"] is False and sel["winning_id"] == FIRST)

# ---------------------------------------------------------------------------
# 8. A QUIET ROUND IS A LULL, NOT A GUILLOTINE (informal parleys).
# ---------------------------------------------------------------------------
# One sub-4 bid round used to close an ad-hoc multi-person parley outright —
# only a formal council was protected. Now: two narrated beats of silence,
# and only the THIRD consecutive quiet round is an honest ending.
for _cid_pin in (FIRST, SECOND):
    move_engine._write_both(_cid_pin, room)   # the rota moves souls; re-pin
main.active_parley_members = {pid, FIRST, SECOND}
main.turns_since_last_speech = {FIRST: 0, SECOND: 0}
main.pending_join_requests = set()
main.session_history = []
main.parley_lull_streak = 0


def _stub_low_bids(client, npcs_, hist, player_, conn_, tally=""):
    return ({_names7[FIRST]: {"bid": 3, "interrupt": False, "motive": "probe"},
             _names7[SECOND]: {"bid": 3, "interrupt": False, "motive": "probe"}},
            "stub bidding prompt")


main.run_unified_bid_query = _stub_low_bids
try:
    r_l1 = main.post_chat_turn(main.ChatRequest(message="Well?"))
    check("the first quiet round is a lull",
          r_l1.get("lull") is True and r_l1.get("settled") is False)
    check("the parley survives it",
          FIRST in main.active_parley_members
          and SECOND in main.active_parley_members)
    for _cid_pin in (FIRST, SECOND):
        move_engine._write_both(_cid_pin, room)   # each lull ticks the clock
    r_l2 = main.post_chat_turn(main.ChatRequest(message="Anyone?"))
    check("the second quiet round is still a lull", r_l2.get("lull") is True)
    for _cid_pin in (FIRST, SECOND):
        move_engine._write_both(_cid_pin, room)
    r_l3 = main.post_chat_turn(main.ChatRequest(message="...nothing?"))
    check("the third consecutive quiet round settles honestly",
          r_l3.get("settled") is True and not r_l3.get("lull"))
    check("the settle empties the members", len(main.active_parley_members) == 0)
    check("and leaves no doorway queue behind",
          len(main.pending_join_requests) == 0)
    check("and the lull streak is reset for the next talk",
          main.parley_lull_streak == 0)
finally:
    main.run_unified_bid_query = _orig_bids

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
