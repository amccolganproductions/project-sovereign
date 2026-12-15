"""
Attempt / command / addressing probe — deed channel A3.

THE LAW THIS PINS (the user's decisions of 2026-09-27)
------------------------------------------------------
Prose never changes the world. The player's typed words and *asterisks* are
flavour: no listener may turn them into a deed, an attempt or an order.

  1. A line WITHOUT an attempt chip rolls no dice, and no LLM is asked
     whether it was an attempt (the per-turn referee, main.classify_attempt,
     is retired).
  2. An attempt chip rolls at the tier its STAKE names (small/favour/against/
     grave -> easy/average/hard/nigh_impossible), and the stake rides the
     outcome to the soul.
  3. Violence: "kill" reaches _settle_violence lethal; "blow" does not;
     "wound" is not lethal but takes the grave-wound branch.
  4. A bribe's coin is the TOKEN's amount, and it is what the escrow weighs.
  5. A typed "[sit on the bench]" is stripped from the echo and the record and
     seats nobody.
  6. "Fetch <name>" typed with no chip synthesizes no order, and the model's
     own `order` key does not make one either.
  7. A command chip puts the order to the soul it NAMES — carried to their
     next turn when someone else holds this floor.
  8. Addressing: the history stamp, the addressee-favoured bid, a cut-in still
     possible above the interrupt threshold, the owed-priority claim, and the
     cut-in's volatile note.

Offline, deterministic: every model call is a stub or a spy. Runs on a COPY of
the world through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe attempt_command_probe
"""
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
import parley_session as ps  # noqa: E402
import act_engine      # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import challenge as ch  # noqa: E402
from db import errand_engine as ee  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import pose_store  # noqa: E402
from db import drama_engine as de  # noqa: E402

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


conn = main.conn


# --- stand-ins --------------------------------------------------------------
class _FakeCompletions:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        raise RuntimeError("probe: no model may be called here")


class _FakeClient:
    """Records every call and answers none: a call is the failure."""
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = _FakeCompletions(self.calls)


class _StubM:
    """The main-owned bits _run_challenge reads, and nothing else."""
    character_moods = {}
    character_locations = {}

    @staticmethod
    def _mood_now(_conn):
        return 1000


class _StubSess:
    def __init__(self):
        self.challenge_rolls = {}
        self.members = set()


class _StopTurn(Exception):
    pass


# --- the cast ---------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 12")]
A, B, C = named[0], named[1], named[2]
QUARRY = named[3]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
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
actor = dict(player)
tgt = dict(npc_dict[A])

# ===========================================================================
# 1. No chip, no dice, no referee
# ===========================================================================
print("\n--- 1. a line without an attempt chip ---")
check("1a the per-turn referee is gone from main",
      not hasattr(main, "classify_attempt")
      and not hasattr(main, "_CLASSIFY_SYS")
      and not hasattr(pt, "force_attempt_type"))
_fc = _FakeClient()
_rolls = []
_orig_roll = ch.roll_challenge


def _spy_roll(*a, **kw):
    _rolls.append((a, kw))
    return _orig_roll(*a, **kw)


ch.roll_challenge = _spy_roll
try:
    d, r = pt._run_challenge(
        _StubM, conn, _fc, actor, tgt,
        "Hand me the keys to the strongroom or I will see you flogged",
        trade_side_effects=True, tag="probe", sess=_StubSess(),
        attempt=None, player=actor)
finally:
    ch.roll_challenge = _orig_roll
check("1b a threatening line with no chip rolls nothing",
      d is None and r is None and not _rolls)
check("1c ...and asks no model anything", not _fc.calls)

# ===========================================================================
# 2. The stake names the tier
# ===========================================================================
print("\n--- 2. an attempt chip rolls at its stake's tier ---")
_want = {"small": ("easy", 30), "favour": ("average", 50),
         "against": ("hard", 65), "grave": ("nigh_impossible", 92)}
for _stake, (_tier, _dc) in _want.items():
    _v = ch.attempt_verdict("persuasion", _stake)
    check(f"2a stake {_stake} -> {_tier}", (_v or {}).get("tier") == _tier)
check("2b an unknown stake or ctype arms nothing",
      ch.attempt_verdict("persuasion", "enormous") is None
      and ch.attempt_verdict("juggling", "small") is None)
for _stake, (_tier, _dc) in _want.items():
    d, r = pt._run_challenge(
        _StubM, conn, _FakeClient(), actor, tgt, "a word",
        trade_side_effects=False, tag="probe", sess=_StubSess(),
        attempt={"ctype": "persuasion", "stake": _stake})
    check(f"2c chip at stake {_stake} rolls at DC {_dc}",
          r is not None and r["tier"] == _tier and r["dc"] == _dc)
    check(f"2d ...and the stake rides the outcome ({_stake})",
          d is not None and ch.stake_clause("persuasion", _stake) in d)

# ===========================================================================
# 3. Violence: the stake decides lethal
# ===========================================================================
print("\n--- 3. violence stakes ---")
_settled = []
_orig_settle = pt._settle_violence


def _spy_settle(m, conn_, actor_, winner_, cls, res, sess, tag, **kw):
    _settled.append(dict(cls))
    return ""


pt._settle_violence = _spy_settle
try:
    for _stake in ("kill", "blow", "wound"):
        pt._run_challenge(
            _StubM, conn, None, actor, tgt, "a word",
            trade_side_effects=True, tag="probe", sess=_StubSess(),
            attempt={"ctype": "violence", "stake": _stake}, player=actor)
finally:
    pt._settle_violence = _orig_settle
check("3a every violence chip reaches _settle_violence", len(_settled) == 3)
if len(_settled) == 3:
    check("3b 'kill' is lethal", _settled[0].get("lethal") is True)
    check("3c 'a blow' is not lethal and no wound",
          _settled[1].get("lethal") is False and not _settled[1].get("wound"))
    check("3d 'to wound' is not lethal, but a wound",
          _settled[2].get("lethal") is False and _settled[2].get("wound") is True)

# The wound branch for real: a landed "to wound" cuts, a landed blow does not.
_StubM.character_locations = {pid: room, A: room, B: room}
_now = de.now_abs(conn)


def _health(cid):
    return rows("MATCH (c:Character {id:$c}) RETURN coalesce(c.health, 100)",
                {"c": cid})[0][0]


def _wounded(cid):
    from db import temp_traits_engine as tte
    return any(t.get("trait") == "Wounded"
               for t in tte.get_active_temp_traits(conn, cid, _now))


_hb = _health(B)
pt._settle_violence(_StubM, conn, actor, dict(npc_dict[B]),
                    {"lethal": False, "wound": False}, {"band": "success"},
                    None, "probe", now_min=_now)
check("3e a landed blow draws no blood",
      _health(B) == _hb and not _wounded(B))
_ha = _health(A)
pt._settle_violence(_StubM, conn, actor, dict(npc_dict[A]),
                    {"lethal": False, "wound": True}, {"band": "success"},
                    None, "probe", now_min=_now)
check("3f a landed 'to wound' cuts: health falls and the card is dealt",
      _health(A) < _ha and _wounded(A))
check("3g ...and nobody died of it",
      not rows("MATCH (c:Character {id:$c}) RETURN coalesce(c.is_dead,false)",
               {"c": A})[0][0])

# ===========================================================================
# 4. A bribe's coin is the token's amount, and the escrow weighs it
# ===========================================================================
print("\n--- 4. bribe amount and escrow ---")
_ctx_seen = []
_moved = []
_orig_give = dax._give_gold


def _landed_roll(conn_, actor_, target_, ctype, tier, ctx=None):
    _ctx_seen.append(dict(ctx or {}))
    return {"ctype": ctype, "tier": tier, "dc": 50, "roll": 90, "mod": 0,
            "total": 90, "margin": -40, "band": "success",
            "directive": ch.build_directive(ctype, "success", False),
            "breakdown": []}


def _spy_give(conn_, a, b, amount):
    _moved.append(amount)
    return amount


ch.roll_challenge = _landed_roll
dax._give_gold = _spy_give
try:
    _poor = dict(actor, gold=3)
    d_p, r_p = pt._run_challenge(
        _StubM, conn, None, _poor, tgt,
        "Here are a thousand pounds for you",   # the words are NOT the sum
        trade_side_effects=True, tag="probe", sess=_StubSess(),
        attempt={"ctype": "bribery", "stake": "favour", "amount": 40})
    check("4a the token's amount (not the words) reaches the dice",
          _ctx_seen and _ctx_seen[-1].get("bribe_amount") == 40)
    check("4b a purse that cannot cover the promise fails on its face",
          r_p is not None and r_p["band"] == "full_failure" and not _moved)
    _rich = dict(actor, gold=5000)
    d_r, r_r = pt._run_challenge(
        _StubM, conn, None, _rich, tgt, "for your trouble",
        trade_side_effects=True, tag="probe", sess=_StubSess(),
        attempt={"ctype": "bribery", "stake": "favour", "amount": 40})
    check("4c a covered bribe that lands moves exactly the token's coin",
          r_r is not None and r_r["band"] == "success" and _moved == [40])
    _moved.clear()
    pt._run_challenge(
        _StubM, conn, None, _rich, tgt, "Take these 500 pence",
        trade_side_effects=True, tag="probe", sess=_StubSess(),
        attempt={"ctype": "bribery", "stake": "favour"})
    check("4d a sum named only in the WORDS moves no coin",
          _ctx_seen[-1].get("bribe_amount") == 0 and not _moved)
finally:
    ch.roll_challenge = _orig_roll
    dax._give_gold = _orig_give

# ===========================================================================
# The chat door, driven for real up to the bid round.
# ===========================================================================
_snap = {}
_orig_select = pt.select_speaker


def _stop_at_select(*a, **kw):
    _snap["history"] = list(main.session_history)
    _snap["addressee"] = kw.get("addressee")
    _snap["direct_engage_id"] = kw.get("direct_engage_id")
    _snap["owed"] = main.parley_owed_addressee
    raise _StopTurn()


def chat(message, members, tokens=None, addressee=None, to_npc=None):
    """One /api/chat line into a live parley of `members`, stopped at the
    bid round (nothing after it is this probe's business)."""
    pin_cast()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = []
    _snap.clear()
    pt.select_speaker = _stop_at_select
    try:
        main.post_chat_turn(main.ChatRequest(
            message=message, tokens=tokens, addressee=addressee,
            to_npc=to_npc))
    except Exception:
        pass
    finally:
        pt.select_speaker = _orig_select
    return _snap


# ===========================================================================
# 5. Typed brackets are stripped and seat nobody
# ===========================================================================
print("\n--- 5. typed [brackets] ---")
_acts = []
_orig_perform = act_engine.perform_act


def _spy_perform(*a, **kw):
    _acts.append(("perform", a[2] if len(a) > 2 else kw.get("verb")))
    return _orig_perform(*a, **kw)


# (A second spy on act_engine.try_prose_act stood here: the typed-prose hook is
# RETIRED, 2026-10-06 - the function no longer exists, so there is nothing for
# a typed line to reach but perform_act, which stays spied.)
pose_store.clear_pose(conn, pid)
main.parley_poses.clear()
act_engine.perform_act = _spy_perform
try:
    s5 = chat("Rest a while with me. [sit on the bench] *I sit on the bench*",
              [A])
finally:
    act_engine.perform_act = _orig_perform
_line5 = next((t for n, t in s5.get("history", []) if n == player["name"]), "")
check("5a the turn reached the bid round", "history" in s5)
check("5b the bracket is stripped from the record", "[" not in _line5
      and "Rest a while" in _line5)
check("5c nothing executed an act for it", not _acts)
check("5d ...and the lord sits nowhere",
      not (pose_store.get_pose(conn, pid) or {}).get("station"))

# ===========================================================================
# 6. "Fetch Sarra" typed with no chip is no order
# ===========================================================================
print("\n--- 6. a spoken fetch ---")
_quarry_name = rows("MATCH (c:Character {id:$c}) RETURN c.name",
                    {"c": QUARRY})[0][0]
_first = (_quarry_name or "Sarra").split()[0]
_fetches, _orders, _gen = [], [], []
_orig_start = ee.start_fetch
_orig_give_order = oe.give_order
_orig_gen = main.run_dialogue_generation


def _canned_gen(order=None, will=None, speech="As you say, my lord."):
    def _g(*a, **kw):
        _gen.append(kw)
        return ("t", "", speech, {}, None, False, False, None, "none",
                "probe prompt", order, will or {})
    return _g


def _spy_start(*a, **kw):
    _fetches.append(a)
    return None


def _spy_give_order(*a, **kw):
    _orders.append(a)
    return None


def run_turn(winner_cid, *, command=None, attempt=None, order=None,
             will=None, speech="As you say, my lord.", source="A word.",
             members=None):
    """resolve_turn on the REAL engine, with the generation stubbed."""
    pin_cast()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *(members or [winner_cid])}
    main.turns_since_last_speech = {c: 0 for c in (members or [winner_cid])}
    main.session_history = [(player["name"], source)]
    _p, _npcs = main.fetch_characters(conn)
    _nd = {n["id"]: n for n in _npcs}
    main.run_dialogue_generation = _canned_gen(order, will, speech)
    try:
        return pt.resolve_turn(
            main, conn, None, _p, _npcs, _nd, [_p] + _npcs,
            _nd[winner_cid], {"bid": 8, "interrupt": False},
            actor=_p, source_text=source, trade_side_effects=True,
            full_brackets=True, tag="probe", command=command,
            attempt=attempt)
    finally:
        main.run_dialogue_generation = _orig_gen


ee.start_fetch = _spy_start
oe.give_order = _spy_give_order
try:
    s6 = chat(f"Fetch {_first} to me at once.", [A])
    check("6a the chat door puts no order proposal on a spoken fetch",
          "history" in s6 and not _fetches)
    _gen.clear()
    run_turn(A, source=f"Fetch {_first} to me at once.",
             speech=f"I shall fetch {_first} for you, my lord.",
             order={"do": "fetch", "who": _first, "place": None,
                    "minutes": None})
    check("6b no chip: the soul is put no order", _gen
          and _gen[-1].get("order_proposal") is None)
    check("6c the prose sniffer and the model's own order key start no "
          "errand", not _fetches)
finally:
    ee.start_fetch = _orig_start
    oe.give_order = _orig_give_order

# ===========================================================================
# 7. A command chip is put to the soul it names
# ===========================================================================
print("\n--- 7. command chips ---")
_now = de.now_abs(conn)
_att, _cmd, _v = main._deed_chips(
    conn, player, npcs,
    [{"verb": "command", "do": "fetch", "target_cid": B, "who_cid": QUARRY}],
    "Go and find them.", _now)
check("7a the chip resolves to ids: whom to fetch, by whom",
      _cmd and _cmd["target_cid"] == B
      and _cmd["proposal"]["do"] == "fetch"
      and _cmd["proposal"]["who_cid"] == QUARRY)
_a2, _c2, _v2 = main._deed_chips(
    conn, player, npcs,
    [{"verb": "command", "do": "fetch", "target_cid": B, "who_cid": "nobody"}],
    "", _now)
check("7b a fetch of nobody arms nothing, and says so",
      _c2 is None and _v2 and _v2[0]["outcome"] == "impossible")
_a3, _c3, _v3 = main._deed_chips(
    conn, player, npcs,
    [{"verb": "attempt", "ctype": "persuasion", "stake": "against",
      "target_cid": A}], "", _now)
check("7c an attempt chip is read off the tokens, not the words",
      _a3 and _a3["target_cid"] == A and _a3["stake"] == "against")

ee.start_fetch = _spy_start
oe.give_order = _spy_give_order
try:
    main.parley_carried_orders.clear()
    _gen.clear()
    run_turn(A, command=_cmd, members=[A, B])
    check("7d A holds the floor: the order for B is NOT put to A",
          _gen and _gen[-1].get("order_proposal") is None)
    check("7e ...it is carried to B's own next turn",
          main.parley_carried_orders.get(B, {}).get("who_cid") == QUARRY)
    _gen.clear()
    _fetches.clear()
    run_turn(B, members=[A, B], will={"order_response": "accept"})
    _put = _gen[-1].get("order_proposal") if _gen else None
    check("7f B's next turn is put the carried order",
          _put and _put.get("do") == "fetch" and _put.get("who_cid") == QUARRY)
    check("7g ...and B's acceptance sends B, for the chip's quarry",
          _fetches and _fetches[-1][2] == B and _fetches[-1][6] == QUARRY)
    check("7h the carried order is spent", B not in main.parley_carried_orders)
    _gen.clear()
    run_turn(B, command=_cmd, members=[A, B], will={"order_response": "refuse"})
    check("7i a chip at the speaker is put to them directly",
          _gen and (_gen[-1].get("order_proposal") or {}).get("who_cid")
          == QUARRY)
    _orders.clear()
    _fetches.clear()
    run_turn(B, command=_cmd, members=[A, B],
             order={"do": "go", "place": "the chapel", "who": None,
                    "minutes": None})
    check("7j a model order naming ANOTHER charge than the one put moves "
          "nobody", not _orders and not _fetches)

    # 7k - THE PUSH-BACK PROSE NET IS REMOVED (2026-10-06; prose never changes
    # the world). A "?" or "perhaps / shall I / would you" in the page's own
    # speech used to keep him seated after an ACCEPTED fetch had started; the
    # channel for "I ask first" is `order_response: defer`. start_fetch is
    # stubbed to succeed here (the spy above returns None = refused, which never
    # reaches the walk-out), so the turn's leave_room is what is asserted.
    _fetches.clear()
    # A page whose quarry stands IN the room stays (parley_turn: "target is in
    # room - page stays"): a fetch needs a quarry to walk to. On a crowded world
    # (northwatchmoor) the quarry may be standing in the lord's room already, so
    # the fixture puts him in another room - the 7k question is the page's feet.
    _away = next((r[0] for r in rows(
        "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $r "
        "RETURN r.id ORDER BY r.id", {"r": room})), None)
    if _away:
        move_engine._write_both(QUARRY, _away)
    ee.start_fetch = lambda *a, **kw: (_fetches.append(a) or {"ok": True})
    _t7k = run_turn(B, command=_cmd, members=[A, B],
                    speech="Shall I fetch them now, perhaps? Would you rather "
                           "I did not?",
                    will={"order_response": "accept"})
    check("7k an ACCEPTED fetch takes the page out of the talk even when his "
          "words ask a question (only `defer` keeps him)",
          bool(_fetches) and bool((_t7k or {}).get("leave_room")))
    _fetches.clear()
    _t7k2 = run_turn(B, command=_cmd, members=[A, B],
                     speech="Shall I fetch them now, perhaps?",
                     will={"order_response": "defer"})
    check("7k control: `defer` (the typed channel) starts no errand and he "
          "stays", not _fetches and not (_t7k2 or {}).get("leave_room"))
finally:
    ee.start_fetch = _orig_start
    oe.give_order = _orig_give_order

# ===========================================================================
# 8. Addressing
# ===========================================================================
print("\n--- 8. addressing ---")
_label_b = main.masked_turn_name(pid, B, npc_dict[B]["name"],
                                 npc_dict[B].get("roles"))
s8 = chat("What say you to that?", [A, B], addressee=B)
_line8 = next((t for n, t in s8.get("history", []) if n == player["name"]), "")
from db import when as _when_a  # noqa: E402
check("8a the line carries whom it was for - on the line, not in its words",
      _when_a.addressee_of(_line8) == pt.addressee_label(_label_b) == _label_b
      and str(_line8) == "What say you to that?")
check("8b the bid round is handed the addressee (favoured, not engaged)",
      (s8.get("addressee") or {}).get("cid") == B
      and s8.get("direct_engage_id") is None)
check("8c the claim stands on the session",
      (s8.get("owed") or {}).get("cid") == B)
s8b = chat("Hear me, all of you.", [A, B], addressee="all")
_line8b = next((t for n, t in s8b.get("history", []) if n == player["name"]), "")
check("8d 'all' is filed as the whole circle, and claims nobody",
      _when_a.addressee_of(_line8b) == pt.addressee_label(None) == "all"
      and str(_line8b) == "Hear me, all of you." and s8b.get("owed") is None)
s8c = chat("What say you to that?", [A, B])
_line8c = next((t for n, t in s8c.get("history", []) if n == player["name"]), "")
check("8e an old client (no addressee) is untouched: no stamp, no claim",
      _line8c == "What say you to that?"
      and _when_a.addressee_of(_line8c) is None and s8c.get("owed") is None
      and s8c.get("addressee") is None)
s8d = chat("A word, both of you.", [A], addressee=B)
check("8f a two-hander is not stamped", next(
    (t for n, t in s8d.get("history", []) if n == player["name"]), "")
    == "A word, both of you.")


class _Arbiter:
    """Stands in for main in a bidding round: fixed bids, no LLM."""
    def __init__(self, bids):
        self._bids = bids
        self.tally = None

    def run_unified_bid_query(self, client, npcs_, hist, player_, conn_,
                              tally=""):
        self.tally = tally
        return dict(self._bids), "stub bid prompt"

    def find_fuzzy_bid(self, bids_json, name):
        return dict(bids_json.get(name) or {"bid": 0, "interrupt": False})


_bn = [{"id": "ad_a", "name": "Asked Soul"}, {"id": "ad_b", "name": "Eager Soul"}]
_bd = {n["id"]: n for n in _bn}
ps.set_formal(False)


def _round(bids, addressee=None, owed=None):
    sess = ps.NpcParley(["ad_a", "ad_b"])
    sess.owed_addressee = owed
    arb = _Arbiter(bids)
    out = pt.select_speaker(arb, conn, None, None, _bn, _bd,
                            [("Lord", "well?")], one_on_one=False, sess=sess,
                            addressee=addressee)
    return out, arb


_out, _arb = _round({"Asked Soul": {"bid": 2, "interrupt": False},
                     "Eager Soul": {"bid": 7, "interrupt": False}})
check("8g no addressee: the louder voice wins, exactly as before",
      _out["winning_id"] == "ad_b" and _out["highest_bid"] == 7)
_out, _arb = _round({"Asked Soul": {"bid": 2, "interrupt": False},
                     "Eager Soul": {"bid": 7, "interrupt": False}},
                    addressee="ad_a")
check("8h the addressee is favoured over a louder voice",
      _out["winning_id"] == "ad_a"
      and _out["highest_bid"] >= pt.ADDRESSEE_FLOOR)
check("8i ...and the arbiter is told whom the lord addressed",
      "Asked Soul" in (_arb.tally or ""))
_out, _ = _round({"Asked Soul": {"bid": 2, "interrupt": False},
                  "Eager Soul": {"bid": 10, "interrupt": True}},
                 addressee="ad_a")
check("8j the floor is not welded: a 10 with the interrupt flag cuts in",
      _out["winning_id"] == "ad_b")
_out, _ = _round({"Asked Soul": {"bid": 2, "interrupt": False},
                  "Eager Soul": {"bid": 10, "interrupt": False}},
                 addressee="ad_a")
check("8k a 10 WITHOUT the interrupt flag does not",
      _out["winning_id"] == "ad_a")
_out, _ = _round({"Asked Soul": {"bid": 1, "interrupt": False},
                  "Eager Soul": {"bid": 6, "interrupt": False}},
                 owed={"cid": "ad_a", "label": "the asked one"})
check("8l a following round keeps the owed addressee's priority",
      _out["winning_id"] == "ad_a")

# The claim on the real engine: a cut-in is told whom the words were for; the
# addressee speaking spends the claim.
main.parley_owed_addressee = {"cid": B, "label": _label_b}
_gen.clear()
run_turn(A, members=[A, B])
_note = (_gen[-1].get("turn_note") or "") if _gen else ""
check("8m a winner who is not the addressee is told they cut in",
      _note == pt.cut_in_note(_label_b))
check("8n ...and the claim survives the cut-in",
      (main.parley_owed_addressee or {}).get("cid") == B)
_gen.clear()
run_turn(B, members=[A, B])
check("8o the addressee's own turn carries no cut-in note",
      _gen and "turn_note" not in _gen[-1])
check("8p ...and spends the claim", main.parley_owed_addressee is None)
main.parley_owed_addressee = {"cid": B, "label": _label_b}
main._reset_parley_round_state()
check("8q a close empties the claim and the carried orders",
      main.parley_owed_addressee is None and not main.parley_carried_orders)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
