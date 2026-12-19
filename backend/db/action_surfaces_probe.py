"""
Action surfaces probe — the server half (playtest 2026-10-04, P1).

THE LAW THIS PINS
-----------------
  1. The turn law: at most THREE chips ride one line (an armed drama intent
     counts as one), and at most ONE of them moves the body — the first body
     move wins; every chip past either limit is refused with a verdict.
     A cup is not a posture (it rides beside one).
  2. A door chip {verb: "door", do, door_to} enacts `{do}_door` on one of the
     room's own doors, in the talk.
  3. The floor: a sit / lie / kneel aimed at "floor" / "ground" takes the bare
     ground (the room's own noun) — on the chip channel and on /api/act.
  4. Every parley drama verb arms; an attempt or command chip beside an armed
     intent is refused, and the armed-intent turn ships the normal path's
     turn state.
  5. The page's four commands run the endpoints' own helpers; a page sent out
     leaves the talk through the one door, never by closing the parley.
  6. Pickpocket / plant chips run crime_actions directly (no dice); a mark who
     FELT the hand answers this turn with the felt directive.
  7. A plant is felt by the mark like a pickpocket (its own seed key); felt,
     it is caught as a theft and the item stays planted.
  8. Draw steel rolls on an awake mark (the parley's Violence resolver): a
     success is the old murder path, a failure leaves the mark alive and
     knowing, a partial success wounds; a sleeper is the automatic kill.
  9. The pending-catch pass is one helper: the crime verbs and the taking
     hand return `caught` on the spot; a failed blade opens a confrontation
     with the mark (or the hue, a fearful mark off the lord's ground).

Offline, deterministic: every model call is a stub. Runs on a COPY of the
world through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe action_surfaces_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402  — boots the world copy as uvicorn would
import move_engine     # noqa: E402
import parley_turn as pt   # noqa: E402
import act_engine      # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import challenge as ch  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import drama_actions as da  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import sneak_state  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if (detail and not cond) else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn


class _StopTurn(Exception):
    pass


# --- the cast ---------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 12")]
A, B, C = named[0], named[1], named[2]
from db import noble_travel  # noqa: E402
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
check("the player stands in a room of the keep", bool(room))


def pin_cast():
    for _c in (A, B, C):
        move_engine._write_both(_c, room)


pin_cast()
player, npcs = main.fetch_characters(conn)
npc_dict = {n["id"]: n for n in npcs}
check("the cast is in the room", all(c in npc_dict for c in (A, B, C)))


def open_talk(members):
    pin_cast()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = []


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(g)})


def gold(cid):
    return rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)",
                {"c": cid})[0][0]


# ===========================================================================
# 1. The turn law
# ===========================================================================
print("\n--- 1. three chips a line, one body move ---")
B_ = main._is_body_move
check("1a postures and stations move the body",
      all(B_({"verb": v}) for v in ("sit", "lie", "kneel", "stand", "warm",
                                    "gaze", "work", "lay_mat", "roll_mat")))
check("1b the cup and the bite do not", not B_({"verb": "drink"})
      and not B_({"verb": "eat"}))
check("1c holds offered move the body (offer + legacy shapes)",
      B_({"verb": "offer", "what": "embrace"}) and B_({"verb": "hug"})
      and B_({"verb": "offer", "what": "lie_with"})
      and B_({"verb": "dance"}))
check("1d the peck, the kiss and the dress family do not",
      not B_({"verb": "peck"}) and not B_({"verb": "offer", "what": "kiss"})
      and not B_({"verb": "dress"}) and not B_({"verb": "undress"}))
check("1e face, shift, let go, a door and contempt move the body",
      all(B_({"verb": v}) for v in ("face", "shift", "let_go", "door",
                                    "slap", "shove", "push", "push_away")))
check("1f emotes, commands, attempts do not",
      not B_({"verb": "bow"}) and not B_({"verb": "command", "do": "go"})
      and not B_({"verb": "attempt", "ctype": "persuasion"}))

_k, _v = main._cap_turn_tokens(
    [{"verb": "sit", "target_id": "x"}, {"verb": "lie", "target_id": "y"},
     {"verb": "drink"}], player)
check("1g the first body move wins; the second is refused; the cup rides",
      [t["verb"] for t in _k] == ["sit", "drink"]
      and len(_v) == 1 and _v[0]["verb"] == "lie"
      and _v[0]["outcome"] == "impossible")
_k, _v = main._cap_turn_tokens(
    [{"verb": "bow"}, {"verb": "drink"}, {"verb": "eat"},
     {"verb": "curtsy"}], player)
check("1h a fourth chip is refused, the first three ride",
      len(_k) == 3 and len(_v) == 1 and _v[0]["verb"] == "curtsy")
_k, _v = main._cap_turn_tokens(
    [{"verb": "bow"}, {"verb": "drink"}, {"verb": "eat"}], player,
    intent={"verb": "confront"})
check("1i an armed intent counts as one of the three",
      len(_k) == 2 and len(_v) == 1 and _v[0]["verb"] == "eat")

# The chat door enforces it before anything runs: two postures, one acted.
_acts = []
_orig_perform = act_engine.perform_act
_orig_select = pt.select_speaker


def _spy_perform(*a, **kw):
    _acts.append(a[2] if len(a) > 2 else kw.get("act"))
    return _orig_perform(*a, **kw)


def _stop_at_select(*a, **kw):
    raise _StopTurn()


open_talk([A])
act_engine.perform_act = _spy_perform
pt.select_speaker = _stop_at_select
try:
    main.post_chat_turn(main.ChatRequest(
        message="A word.", tokens=[
            {"verb": "kneel"}, {"verb": "stand"}]))
except Exception:
    pass
finally:
    act_engine.perform_act = _orig_perform
    pt.select_speaker = _orig_select
check("1j the chat door acts only the first body move",
      _acts == ["kneel"], str(_acts))

# ===========================================================================
# 2. The door chip
# ===========================================================================
print("\n--- 2. a door chip ---")
_aff = act_engine.affordances_for(conn, room)
_door = (_aff.get("doors") or [None])[0]
_now = de.now_abs(conn)
if _door is None:
    print("SKIP: the room has no door")
else:
    open_talk([A])
    _out = {}
    _r = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "door", "do": "close",
                              "door_to": _door["room_id"]}], _now, out=_out)
    _ba = _r[2]
    check("2a the door chip enacts close_door on the room's door",
          bool(_ba) and _ba.get("act") == "close_door"
          and (_ba.get("ok") or _ba.get("refused")), str(_ba))
    _r2 = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "door", "do": "open",
                              "door_to": "no_such_room"}], _now, out={})
    check("2b a door the room does not have is refused with a verdict",
          _r2[2] is None and any(v["verb"] == "door"
                                 and v["outcome"] == "impossible"
                                 for v in _r2[5]))

# ===========================================================================
# 3. The floor
# ===========================================================================
print("\n--- 3. the floor ---")
from db import deed_menu  # noqa: E402
_noun = deed_menu.ground_of(conn, room)[1]
check("3a ground_for answers the room's own noun for either word",
      act_engine.ground_for(conn, room, "floor") == _noun
      and act_engine.ground_for(conn, room, "the ground") == _noun
      and act_engine.ground_for(conn, room, "the bench") is None)
open_talk([A])
from db import pose_book  # noqa: E402
pose_book.release(conn, pid)
_r = main._execute_player_tokens(
    conn, player, npcs, [{"verb": "sit", "target_id": "floor"}], _now,
    out={})
_ba = _r[2] or {}
check("3b a sit chip at the floor takes the bare floor",
      _ba.get("ok") and (_ba.get("pose") or {}).get("ground") == _noun,
      str(_ba))
pose_book.release(conn, pid)
_res = act_engine.post_act(act_engine.ActRequest(act="lie", target_id="floor"))
check("3c /api/act: target_id 'floor' lies on the floor",
      _res.get("ok") and (_res.get("pose") or {}).get("ground") == _noun,
      str(_res))
pose_book.release(conn, pid)
_res = act_engine.post_act(act_engine.ActRequest(act="kneel",
                                                 ground="floor"))
check("3d /api/act: an explicit `ground` kneels on it",
      _res.get("ok") and (_res.get("pose") or {}).get("ground") == _noun,
      str(_res))
pose_book.release(conn, pid)

# ===========================================================================
# 4. Drama arms, the intent wins, the armed turn ships the turn state
# ===========================================================================
print("\n--- 4. drama verbs ---")
check("4a every drama verb arms in a parley",
      set(da.VERB_LABELS) <= da.ARMED_VERBS)
_att, _cmd, _vv = main._deed_chips(
    conn, player, npcs,
    [{"verb": "attempt", "ctype": "persuasion", "stake": "small",
      "target_cid": A},
     {"verb": "command", "do": "go", "target_cid": A, "place_id": room}],
    "Hear me.", _now, intent={"verb": "confront", "npc_id": A})
check("4b beside an intent, the attempt and the command are refused",
      _att is None and _cmd is None
      and sorted(v["verb"] for v in _vv) == ["attempt", "command"]
      and all(v["outcome"] == "impossible" for v in _vv))
open_talk([A])
_pe = {"verb": "hug", "partners": [pid, A]}
_orig_ai = main.ai_client
main.ai_client = None    # the canned performance: no model is asked
try:
    _armed = main._armed_intent_turn(
        {"verb": "confront", "event_id": "", "npc_id": A}, player, npcs,
        "Explain yourself.", None, pose_engaged=_pe, pose_broken=None,
        fade=None, fade_choice={"partner_cid": A}, fade_events=["a beat"],
        lead_started={"cid": A}, dismissed=[C],
        dismissed_events=[{"kind": "left", "cid": C}],
        player_emote="bow", player_contact=None)
finally:
    main.ai_client = _orig_ai
_t = (_armed or {}).get("turn") or {}
check("4c the armed turn ships pose churn and the lead under `turn`",
      _t.get("pose_engaged") == _pe and _t.get("lead_started") == {"cid": A})
check("4d ...and the fade, the dismissed and the emote at the top",
      (_armed or {}).get("fade_choice") == {"partner_cid": A}
      and (_armed or {}).get("dismissed") == [C]
      and (_armed or {}).get("player_emote") == "bow"
      and ((_armed or {}).get("world") or {}).get("events") == ["a beat"])

# ===========================================================================
# 5. The page's four commands
# ===========================================================================
print("\n--- 5. the page's commands ---")
from db.household_generator import page_of  # noqa: E402
from db import valet_engine as ve  # noqa: E402
from db import errand_engine as ee  # noqa: E402
PAGE = page_of(conn, pid)
if not PAGE:
    print("SKIP: the player has no page")
else:
    move_engine._write_both(PAGE, room)
    player, npcs = main.fetch_characters(conn)
    _calls = []
    _leaves = []
    _orig = {"attend": ve.page_attend, "wait": ve.page_wait,
             "dismiss": ve.page_dismiss, "ctx": ee._command_context,
             "val": ee._validate_target, "word": ee.start_word,
             "leave": main.post_parley_leave}

    def _stub_attend():
        _calls.append(("attend",))
        return {"ok": True, "narration": "The page falls in at your heel."}

    def _stub_wait(body):
        _calls.append(("wait", body.where,
                       PAGE in main.active_parley_members))
        return {"ok": True, "narration": "The page steps without."}

    def _stub_dismiss():
        _calls.append(("dismiss", PAGE in main.active_parley_members))
        return {"ok": True, "narration": "The page bows and is gone."}

    def _busy_dismiss():
        raise HTTPException(status_code=409,
                            detail={"reason": "already_dismissed"})

    def _stub_ctx(ignore_parley=False):
        _calls.append(("ctx", ignore_parley))
        return {"pid": pid, "page": PAGE, "fort": fort_id,
                "locations": main.character_locations, "roster": [],
                "rmap": {PAGE: {"name": "The Page"}, B: {"name": "Bee"}},
                "now_min": _now, "principal_name": player["name"]}

    def _stub_val(cc, cid):
        return cc["rmap"][cid]

    def _stub_word(*a, **kw):
        _calls.append(("word", a[6], a[8]))
        return {"actor_name": "The Page"}

    ve.page_attend, ve.page_wait, ve.page_dismiss = (
        _stub_attend, _stub_wait, _stub_dismiss)
    ee._command_context, ee._validate_target, ee.start_word = (
        _stub_ctx, _stub_val, _stub_word)
    main.post_parley_leave = lambda: _leaves.append(1)
    try:
        open_talk([PAGE])
        _o = {}
        _a, _c, _vv = main._deed_chips(
            conn, player, npcs,
            [{"verb": "command", "do": "attend", "target_cid": PAGE}],
            "", _now, out=_o)
        check("5a Attend me runs the page_attend helper",
              ("attend",) in _calls and _c is None
              and _vv and _vv[0]["outcome"] == "done")
        _calls.clear()
        _o = {}
        _a, _c, _vv = main._deed_chips(
            conn, player, npcs,
            [{"verb": "command", "do": "wait", "where": "without",
              "target_cid": PAGE}], "", _now, out=_o)
        check("5b Wait without runs page_wait with the page stood aside",
              ("wait", "without", False) in _calls, str(_calls))
        check("5c ...and he leaves the talk through the one door, not by "
              "closing it",
              PAGE not in main.active_parley_members and not _leaves
              and [d["cid"] for d in _o.get("dismissed") or []] == [PAGE])
        _calls.clear()
        open_talk([PAGE, A])
        ve.page_dismiss = _busy_dismiss
        _o = {}
        _a, _c, _vv = main._deed_chips(
            conn, player, npcs,
            [{"verb": "command", "do": "dismiss_page", "target_cid": PAGE}],
            "", _now, out=_o)
        check("5d a refused dismissal puts the page back and says why",
              PAGE in main.active_parley_members
              and _vv and _vv[0]["outcome"] == "impossible"
              and _vv[0]["line"]
              == main._PAGE_REFUSAL_LINES["already_dismissed"]
              and not _o.get("dismissed"))
        ve.page_dismiss = _stub_dismiss
        _o = {}
        main._deed_chips(
            conn, player, npcs,
            [{"verb": "command", "do": "dismiss_page", "target_cid": PAGE}],
            "", _now, out=_o)
        check("5e Give leave runs page_dismiss and the page leaves the talk",
              ("dismiss", False) in _calls
              and PAGE not in main.active_parley_members and not _leaves)
        _calls.clear()
        open_talk([PAGE])
        _o = {}
        _a, _c, _vv = main._deed_chips(
            conn, player, npcs,
            [{"verb": "command", "do": "word", "target_cid": PAGE,
              "who_cid": B}], "Tell her I will ride at dawn.", _now, out=_o)
        check("5f Send with a word gives the order inside the talk "
              "(ignore_parley) and carries the player's words",
              ("ctx", True) in _calls
              and ("word", B, "Tell her I will ride at dawn.") in _calls,
              str(_calls))
        check("5g ...and the page leaves the talk on the errand",
              PAGE not in main.active_parley_members
              and [d["cid"] for d in _o.get("dismissed") or []] == [PAGE])
    finally:
        ve.page_attend, ve.page_wait, ve.page_dismiss = (
            _orig["attend"], _orig["wait"], _orig["dismiss"])
        ee._command_context, ee._validate_target, ee.start_word = (
            _orig["ctx"], _orig["val"], _orig["word"])
        main.post_parley_leave = _orig["leave"]

# ===========================================================================
# 6. Pickpocket / plant chips in the talk
# ===========================================================================
print("\n--- 6. the covert hand as a chip ---")
_orig_notice = jm.pickpocket_notice_p
_orig_glance = sneak_state.theft_witness_check
_orig_roll = ch.roll_challenge
_rolled = []


def _spy_roll(*a, **kw):
    _rolled.append(a)
    return _orig_roll(*a, **kw)


def _clock(step=37):
    """A fresh minute per deed: catch_sneaker keys its event on the minute."""
    conn.execute("MATCH (g:GameState) SET g.current_time = "
                 "(g.current_time + $s) % 1440", {"s": step})
    return de.now_abs(conn)


player, npcs = main.fetch_characters(conn)
open_talk([A])
set_gold(A, 200)
sneak_state.clear_pending_challenges()
jm.pickpocket_notice_p = lambda *a, **kw: 1.0     # the mark always feels it
ch.roll_challenge = _spy_roll
try:
    _g0, _p0 = gold(A), gold(pid)
    _o = {}
    _a, _c, _vv = main._deed_chips(
        conn, player, npcs,
        [{"verb": "attempt", "ctype": "pickpocket", "target_cid": A}],
        "", _clock(), out=_o)
    _cr = _o.get("crime") or {}
    check("6a a pickpocket chip lifts the coin with no stake and no dice",
          _a is None and gold(A) < _g0 and gold(pid) > _p0 and not _rolled)
    check("6b ...the mark felt it, and the caller is told so",
          _cr.get("felt") is True and _cr.get("target_cid") == A
          and _cr.get("ctype") == "pickpocket")
    check("6c ...the catch is the talk's now (nothing left for /api/room)",
          sneak_state.peek_pending_challenge() is None and _cr.get("event_id"))
    _st = rows("MATCH (e:EventNode {id: $e}) RETURN e.state",
               {"e": _cr.get("event_id") or ""})
    check("6d ...and the rumor clock has started",
          bool(_st) and _st[0][0] == "rumor", str(_st))
    check("6e the verdict carries the feed line",
          _vv and _vv[0]["verb"] == "pickpocket"
          and _vv[0]["outcome"] == "done" and _vv[0]["line"])

    # The chat door: the mark answers this turn, with the felt directive.
    _seen = {}

    def _sel_mark(*a, **kw):
        _seen["direct"] = kw.get("direct_engage_id")
        return {"winning_id": A, "highest_bid": 8,
                "bids": {A: {"bid": 8, "interrupt": False}},
                "bidding_prompt": ""}

    def _resolve_capture(*a, **kw):
        _seen["system_extra"] = kw.get("system_extra")
        raise _StopTurn()

    _orig_resolve = pt.resolve_turn
    open_talk([A])
    set_gold(A, 200)
    _clock()
    pt.select_speaker, pt.resolve_turn = _sel_mark, _resolve_capture
    try:
        main.post_chat_turn(main.ChatRequest(
            message="Fine weather.", tokens=[
                {"verb": "attempt", "ctype": "pickpocket",
                 "target_cid": A}]))
    except Exception:
        pass
    finally:
        pt.select_speaker, pt.resolve_turn = _orig_select, _orig_resolve
    check("6f the mark who felt it holds this floor",
          _seen.get("direct") == A, str(_seen))
    check("6g ...and their reply carries the felt directive",
          _seen.get("system_extra")
          == main.PICKPOCKET_FELT_DIRECTIVE.format(player=player["name"]),
          str(_seen.get("system_extra")))

    # A plant chip.
    conn.execute("MATCH (i:ItemNode {id: 'probe_as_token'}) DETACH DELETE i")
    probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'probe_as_token', "
                 "name: 'a graven ring', blob: '{}'})")
    conn.execute("MATCH (c:Character {id: $c}), "
                 "(i:ItemNode {id: 'probe_as_token'}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid})
    open_talk([A])
    _o = {}
    main._deed_chips(
        conn, player, npcs,
        [{"verb": "attempt", "ctype": "plant", "target_cid": A,
          "item_id": "probe_as_token"}], "", _clock(), out=_o)
    _own = rows("MATCH (c:Character)-[:OWNS_ITEM]->"
                "(i:ItemNode {id: 'probe_as_token'}) RETURN c.id")
    check("6h a plant chip leaves the item with the mark, felt",
          _own and _own[0][0] == A and (_o.get("crime") or {}).get("felt"))
finally:
    jm.pickpocket_notice_p = _orig_notice
    ch.roll_challenge = _orig_roll
    sneak_state.clear_pending_challenges()

# ===========================================================================
# 7. The plant's felt roll
# ===========================================================================
print("\n--- 7. the mark feels a plant ---")


def _new_token(tid):
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": tid})
    probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: $i, name: 'a token', blob: '{}'})",
                 {"i": tid})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": tid})


locs = {pid: room, B: room}
sneak_state.theft_witness_check = lambda *a, **kw: None  # no other eyes
try:
    jm.pickpocket_notice_p = lambda *a, **kw: 0.0
    _new_token("probe_as_t1")
    _ev = []
    _r = ca.plant_item(conn, pid, "probe_as_t1", B, room, locs, _clock(), _ev)
    check("7a unfelt and unseen: no catch", _r.get("ok") and not _r["felt"]
          and not _r["seen"])
    jm.pickpocket_notice_p = lambda *a, **kw: 1.0
    _new_token("probe_as_t2")
    sneak_state.clear_pending_challenges()
    _ev = []
    _r = ca.plant_item(conn, pid, "probe_as_t2", B, room, locs, _clock(), _ev)
    _rec = sneak_state.peek_pending_challenge() or {}
    _own = rows("MATCH (c:Character)-[:OWNS_ITEM]->"
                "(i:ItemNode {id: 'probe_as_t2'}) RETURN c.id")
    check("7b felt: caught by the MARK as a theft of the purse",
          _r["felt"] and _r["seen"] and _rec.get("observer") == B
          and _rec.get("kind") == "stealing")
    _det = rows("MATCH (e:EventNode {id: $e}) RETURN e.detail",
                {"e": _rec.get("event_id") or ""})
    _flags = (json.loads(_det[0][0] or "{}").get("flags") or {}) if _det \
        else {}
    check("7c ...they do not learn what was left (the catch names the purse)",
          _flags.get("item_id") == f"purse_{B}", str(_flags))
    check("7d ...and the item stays planted", _own and _own[0][0] == B)
    sneak_state.clear_pending_challenges()
    # The roll is the pickpocket's own probability, its own seed key.
    jm.pickpocket_notice_p = _orig_notice
    _new_token("probe_as_t3")
    _t3 = _clock()
    _p = _orig_notice(ca._char(conn, B)["traits"],
                      sneak_state.is_sneaking(conn, pid),
                      __import__("world_clock").is_dark_at(int(_t3)))
    _want = ca.h01(f"plant-felt|{pid}|{B}|{int(_t3) // 15}") < _p
    _r = ca.plant_item(conn, pid, "probe_as_t3", B, room, locs, _t3, [])
    check("7e the felt roll is the pickpocket's probability on its own key",
          _r["felt"] == _want, f"{_r} want felt={_want} p={_p}")
finally:
    jm.pickpocket_notice_p = _orig_notice
    sneak_state.theft_witness_check = _orig_glance
    sneak_state.clear_pending_challenges()

# ===========================================================================
# 8. Drawing steel rolls
# ===========================================================================
print("\n--- 8. draw steel ---")


def _fresh(cid):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: 0, "
                 "health: 100})", {"id": cid})
    # Stood in the room on the live map too: the settle reads reach there.
    main.character_locations[cid] = room


def _band_roll(band):
    def _r(conn_, actor_, target_, ctype, tier, ctx=None):
        _rolled.append((ctype, tier))
        return {"ctype": ctype, "tier": tier, "dc": 80, "roll": 50, "mod": 0,
                "total": 50, "margin": 30, "band": band,
                "directive": ch.build_directive(ctype, band, False),
                "breakdown": []}
    return _r


def _dead(cid):
    r = rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
             {"c": cid})
    return bool(r and r[0][0])


_orig_mv = ch._mod_violence
try:
    # Awake: nothing in the violence read says asleep.
    ch._mod_violence = lambda *a, **kw: (0, [], False)
    _fresh("probe_as_v1")
    _locs = {pid: room, "probe_as_v1": room}
    _rolled.clear()
    ch.roll_challenge = _band_roll("success")
    _r = ca.attempt_murder(conn, pid, "probe_as_v1", room, _locs, _clock(),
                           [], m=main)
    check("8a awake: the kill stake's Violence dice are rolled",
          _rolled and _rolled[0] == ("violence", "very_hard"), str(_rolled))
    check("8b a success is the old murder path (dead, a case)",
          _r.get("ok") and _r.get("dead") == "probe_as_v1"
          and _dead("probe_as_v1") and "case_id" in _r, str(_r))
    # Crimes & Punishment C3: a murder FOUND is pressing by nature (not a
    # grievance): the case is 'accused' (a commoner's, the lord's moot) or
    # 'bound_over' (a noble's, the shire), 'moot' when no one is known, or
    # 'inquiry' when an unseen murder opens an investigation first.
    _mc = rows("MATCH (k:CaseNode {id: $i}) RETURN k.state",
               {"i": _r.get("case_id") or ""}) if _r.get("case_id") else []
    check("8b2 ...the murder case is pressed by nature (never a grievance)",
          _mc and _mc[0][0] in ("accused", "bound_over", "moot", "inquiry"), str(_mc))

    _fresh("probe_as_v2")
    _locs = {pid: room, "probe_as_v2": room}
    ch.roll_challenge = _band_roll("full_failure")
    _t8 = _clock()
    _r = ca.attempt_murder(conn, pid, "probe_as_v2", room, _locs, _t8, [],
                           m=main)
    _mem = rows("MATCH (c:Character {id: 'probe_as_v2'})-[:HAS_MEMORY]->"
                "(m:MemoryNode) RETURN m.id")
    check("8c a failure: the mark lives", _r.get("ok") and _r.get("alive")
          and not _dead("probe_as_v2"), str(_r))
    check("8d ...and knows what was tried (the settle's own memory)",
          any(r[0] == f"mem_violence_probe_as_v2_{int(_t8)}" for r in _mem),
          str(_mem))
    try:
        _cases = rows("MATCH (k:CaseNode) WHERE k.victim_id = 'probe_as_v2' "
                      "OR k.accuser_id = 'probe_as_v2' RETURN k.id")
    except Exception:
        _cases = []   # a world whose doom book was never born
    check("8e ...and no case is minted for a blade that missed",
          not _cases and "case_id" not in _r, str(_cases))

    _fresh("probe_as_v3")
    _locs = {pid: room, "probe_as_v3": room}
    ch.roll_challenge = _band_roll("partial_success")
    _r = ca.attempt_murder(conn, pid, "probe_as_v3", room, _locs, _clock(),
                           [], m=main)
    _h = rows("MATCH (c:Character {id: 'probe_as_v3'}) RETURN c.health")
    check("8f a partial success wounds and the mark lives",
          _r.get("alive") and _r.get("wounded") and not _dead("probe_as_v3")
          and _h and (_h[0][0] or 100) < 100, f"{_r} {_h}")

    # Asleep (watched or not): the automatic kill, no dice.
    ch._mod_violence = lambda *a, **kw: (
        -10, [{"name": "target asleep", "mod": -10}], False)
    _fresh("probe_as_v4")
    _locs = {pid: room, "probe_as_v4": room, B: room}
    _rolled.clear()
    ch.roll_challenge = _band_roll("full_failure")
    _r = ca.attempt_murder(conn, pid, "probe_as_v4", room, _locs, _clock(),
                           [], m=main)
    check("8g a sleeper, even watched, is the automatic kill — no dice",
          not _rolled and _r.get("asleep") and _dead("probe_as_v4"), str(_r))
    ch._mod_violence = lambda *a, **kw: (
        0, [{"name": "asleep, nobody awake", "mod": 0}], True)
    check("8h the unwatched sleeper reads asleep too",
          ca.murder_mark_asleep(conn, pid, "probe_as_v4", room, 0,
                                locations=_locs))

    # The flight rule: a fearful mark off the lord's ground runs.
    ch._mod_violence = lambda *a, **kw: (0, [], False)
    _orig_home, _orig_rel = sneak_state._is_home_fort, ch._rel
    sneak_state._is_home_fort = lambda *a, **kw: False
    ch._rel = lambda *a, **kw: {"opinion": 0, "trust": 0, "fear": 40,
                                "attraction": 0}
    try:
        _fresh("probe_as_v5")
        _r = ca.attempt_murder(conn, pid, "probe_as_v5", room,
                               {pid: room, "probe_as_v5": room}, _clock(),
                               [], m=main)
        check("8i a fearful mark off the lord's ground flees",
              _r.get("alive") and _r.get("flight") is True)
        sneak_state._is_home_fort = lambda *a, **kw: True
        _fresh("probe_as_v6")
        _r = ca.attempt_murder(conn, pid, "probe_as_v6", room,
                               {pid: room, "probe_as_v6": room}, _clock(),
                               [], m=main)
        check("8j ...but never cries the hue on the lord's own ground",
              _r.get("alive") and _r.get("flight") is False)
    finally:
        sneak_state._is_home_fort, ch._rel = _orig_home, _orig_rel
finally:
    ch._mod_violence = _orig_mv
    ch.roll_challenge = _orig_roll

# ===========================================================================
# 9. The pending-catch pass, on the spot
# ===========================================================================
print("\n--- 9. caught, on the spot ---")
_orig_react = main.generate_witness_reaction
_react = {"choice": "confront", "line": None}
main.generate_witness_reaction = lambda *a, **kw: (_react["choice"],
                                                   _react["line"])
try:
    # A failed blade on an awake mark escalates directly to Stage-2 fight.
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    pin_cast()
    ch._mod_violence = lambda *a, **kw: (0, [], False)
    ch.roll_challenge = _band_roll("full_failure")
    _clock()
    from db import fight as _fight_as
    _fight_as._clear_fight_state(conn)
    _res = main.post_murder(main.MurderRequest(target_id=C))
    _ef = _res.get("escalated_fight") or {}
    _fst = _ef.get("state") or {}
    check("9a a failed blade on an awake mark escalates to Stage-2 fight (`escalated_fight`)",
          _res.get("alive") and bool(_ef.get("ok"))
          and bool(_fst.get("fight_id")) and _res.get("caught") is None,
          str(_res))
    _cur_f = _fight_as.current(conn)
    check("9b ...the fight is live between lord and mark (no stale parley opened)",
          _cur_f is not None and C in (_cur_f.get("fighters") or {})
          and C not in main.active_parley_members,
          f"fight={bool(_cur_f)} members={main.active_parley_members}")
    check("9c ...no skulking beat was filed for a blade",
          not any("skulking" in (t or "") for _n, t in main.session_history))
    _fight_as._clear_fight_state(conn)

    # A fearful mark off the lord's ground: the hue instead.
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    ca.clear_hue(pid)
    _cg = main._murder_failed_catch(player, C, {"flight": True,
                                                "fort": fort_id or ""}, room)
    check("9d a fleeing mark raises the hue instead",
          bool(ca.hue_on(pid, de.now_abs(conn)))
          and "hue and cry" in ((_cg or {}).get("narration") or "")
          and C not in main.active_parley_members)
    ca.clear_hue(pid)
    ch._mod_violence = _orig_mv
    ch.roll_challenge = _orig_roll

    # A felt pickpocket from the right-click: confronted on the spot.
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    pin_cast()
    set_gold(A, 200)
    sneak_state.clear_pending_challenges()
    jm.pickpocket_notice_p = lambda *a, **kw: 1.0
    _clock()
    _res = main.post_pickpocket(main.PickpocketRequest(target_id=A))
    _cg = _res.get("caught") or {}
    check("9e /api/crime/pickpocket returns `caught`, the mark confronting",
          _res.get("felt") and _cg.get("npc_id") == A
          and A in main.active_parley_members
          and sneak_state.peek_pending_challenge() is None, str(_res))

    # The same, while a talk with someone else is open: they join it.
    open_talk([B])
    set_gold(C, 200)
    _clock()
    _res = main.post_pickpocket(main.PickpocketRequest(target_id=C))
    _cg = _res.get("caught") or {}
    check("9f a catch while a talk is open brings the mark INTO it",
          _cg.get("joined") is True and B in main.active_parley_members
          and C in main.active_parley_members, str(_cg))

    # A plant felt from the right-click.
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    pin_cast()
    _new_token("probe_as_t4")
    _clock()
    _res = main.post_plant_item(main.PlantItemRequest(item_id="probe_as_t4",
                                                      target_id=B))
    check("9g /api/crime/plant: the felt mark's catch comes back `caught`",
          _res.get("felt") and (_res.get("caught") or {}).get("npc_id") == B,
          str(_res))
    jm.pickpocket_notice_p = _orig_notice

    # Nothing waiting: no `caught`.
    sneak_state.clear_pending_challenges()
    check("9h nothing pending: the pass answers None",
          main._resolve_pending_crime_catch(conn, pid, room) is None)

    # /api/room still runs the same pass, identically.
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    pin_cast()
    _react["choice"] = "challenge"
    sneak_state.catch_sneaker(conn, fort_id, pid, player["name"],
                              {"cid": B, "name": npc_dict[B]["name"]},
                              room, _clock(), [], kind="stealing",
                              item_id="probe_as_room")
    _room = main.get_room_details()
    _ee = _room.get("entry_event") or {}
    check("9i /api/room surfaces a waiting catch through the same pass",
          _ee.get("kind") == "caught_sneaking" and _ee.get("npc_id") == B
          and _ee.get("verbs") == ["face_them", "slip_away"], str(_ee))

    # The taking hand.
    _react["choice"] = "confront"
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    pin_cast()
    conn.execute("MATCH (i:ItemNode {id: 'probe_as_floor'}) DETACH DELETE i")
    probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'probe_as_floor', "
                 "name: 'a silver cup', blob: '{}'})")
    conn.execute("MATCH (i:ItemNode {id: 'probe_as_floor'}), "
                 "(l:LocationNode {id: $r}) CREATE (i)-[:ITEM_AT]->(l)",
                 {"r": room})

    def _seen_taking(conn_, fort_, locs_, pid_, room_, item_, now_, ev_):
        e, _r = sneak_state.catch_sneaker(
            conn_, fort_, pid_, player["name"],
            {"cid": B, "name": npc_dict[B]["name"]}, room_, now_, ev_,
            kind="stealing", item_id=item_)
        return e

    sneak_state.theft_witness_check = _seen_taking
    _clock()
    _orig_dark = main.player_dark_view
    main.player_dark_view = lambda *a, **kw: {}   # light enough to see by
    try:
        _res = main.take_item(main.TakeItemRequest(item_id="probe_as_floor"))
    finally:
        main.player_dark_view = _orig_dark
    check("9j /api/item/take: a seen taking comes back `caught`",
          _res.get("witnessed")
          and (_res.get("caught") or {}).get("npc_id") == B, str(_res))
finally:
    main.generate_witness_reaction = _orig_react
    sneak_state.theft_witness_check = _orig_glance
    jm.pickpocket_notice_p = _orig_notice
    ch._mod_violence = _orig_mv
    ch.roll_challenge = _orig_roll

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
