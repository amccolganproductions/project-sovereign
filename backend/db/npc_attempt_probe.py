"""
NPC attempt probe — the `attempt` act (TRY SOMEONE) and violence that reads
its target (deed gaps, 2026-09-28).

THE LAW THIS PINS
-----------------
Prose never changes the world, and since the free-text classifier retired
(9df2378) no NPC could make a contested attempt at all. The `attempt` act
gives the dice back, through the grammar:

  a. NPC -> NPC: the act rolls through the player's own machinery; the
     target's next turn is handed the carried outcome NAMING the attempter;
     the attempter's next turn is told what its try came to; a repeat at
     the same stake is the standing verdict, not a fresh roll.
  b. NPC -> player: a deception that LANDS is invisible (no dice, no deed on
     the wire); one that fails shows the dice and the sensed-lie line;
     intimidation that lands raises the player's stress; extraction,
     bribery and haggle are not in the player-target enum.
  c. Seduction is absent from the grammar for a minor target, and for a
     minor attempter — and the executor refuses it on the fallback too.
  d. Violence reads the target: asleep with nobody awake is an AUTOMATIC
     success; each table row lands in the roll's parts; a stub context is
     safe; the automatic success still flows through the one settle (the
     kill path is untouched); no age modifier exists.
  e. A background scene (npc_scene's lane) carries outcomes on its own
     NpcParley.

THE VERB FENCE (2026-11-10): `attempt` left the MODEL's grammar and prompt
(used 2 times in 2326 replies; a stray one under json_schema is dropped by
deed_menu.act_allowed). The executor, the dice and the player's chips stay:
the act turns below ride the json_object fallback lane, where they still run,
and the grammar checks read deed_menu.attempt_variants (the builder, kept).

Offline, deterministic: the model is a stub and the dice are forced where a
band matters. Runs on a COPY of the world through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe npc_attempt_probe
"""
import inspect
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
import parley_session as ps  # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import challenge as ch  # noqa: E402
from db import deed_menu  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db.ages import is_infant  # noqa: E402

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

# --- the cast: the player's keep, three grown souls ------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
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
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 17 * 365
    except Exception:
        return False


souls = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.dob ORDER BY c.id") if _grown(r[1])][:4]
A, B, C, D = souls


def pin_cast():
    for _c in (A, B, C, D):
        move_engine._write_both(_c, room)


pin_cast()
player, npcs = main.fetch_characters(conn)
npc_dict = {n["id"]: n for n in npcs}
check("the cast is in the room", all(c in npc_dict for c in (A, B, C)))
check("the cast is grown", all((npc_dict[c].get("age") or 0) >= 16
                               for c in (A, B, C)))
NAME = {c: npc_dict[c]["name"] for c in (A, B, C)}

# --- forced dice ------------------------------------------------------------
_orig_roll = ch.roll_challenge
_rolls = []
_force = {"band": "success"}


def _forced_roll(conn_, actor_, target_, ctype, tier, ctx=None):
    _rolls.append({"actor": actor_.get("id"), "target": (target_ or {}).get("id"),
                   "ctype": ctype, "tier": tier, "ctx": dict(ctx or {})})
    return {"ctype": ctype, "tier": tier, "dc": ch.DC_BY_TIER.get(tier, 50),
            "roll": 42, "mod": 3, "total": 45, "margin": 5,
            "band": _force["band"],
            "directive": ch.build_directive(ctype, _force["band"], False),
            "breakdown": [{"name": f"{ctype} traits", "mod": 3}]}


# --- the generation stub ------------------------------------------------------
_gen = []
_orig_gen = main.run_dialogue_generation


def _canned(acts=None, menu=None, speech="So it is."):
    def _g(*a, **kw):
        _gen.append(kw)
        will = {}
        if acts is not None:
            # THE VERB FENCE (2026-11-10): `attempt` left the model's grammar,
            # and under json_schema the server drops it (act_allowed). The
            # executor and the dice it pins here are untouched and still run
            # on the json_object fallback lane, which is what these turns
            # now ride.
            will = {"deeds": {"structured": True, "acts": list(acts),
                              "feelings": [], "mood": None,
                              "voice": "normal", "reply_to_offer": None,
                              "menu": menu or {}, "strays": [],
                              "grammar": "json_object"}}
        return ("t", "", speech, {}, None, False, False, None, "none",
                "probe prompt", None, will)
    return _g


def scene_turn(sess, pair, winner_cid, actor_cid, acts=None):
    """An npc_scene turn: player None, full_brackets off, its own NpcParley
    — the exact call db/npc_scene.py makes."""
    pin_cast()
    nd = {c["id"]: c for c in pair}
    menu = None
    if acts is not None:
        menu = deed_menu.build_deed_menu(conn, nd[winner_cid], pair, sess,
                                         locations=main.character_locations)
        acts = [dict(a, target=deed_menu.alias_for(menu, a["target"]))
                if a.get("target") else a for a in acts]
    main.run_dialogue_generation = _canned(acts, menu)
    try:
        return pt.resolve_turn(
            main, conn, None, None, pair, nd, pair, nd[winner_cid],
            {"bid": 10, "interrupt": False, "motive": "probe"},
            actor=nd[actor_cid], source_text="A word.",
            trade_side_effects=False, full_brackets=False, sniff_acts=False,
            sess=sess, tag="probe")
    finally:
        main.run_dialogue_generation = _orig_gen


def player_turn(winner_cid, acts=None, members=None):
    """A turn of the player's own parley, the attempter answering him."""
    pin_cast()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    mem = members or [winner_cid]
    main.active_parley_members = {pid, *mem}
    main.turns_since_last_speech = {c: 0 for c in mem}
    main.session_history = [(player["name"], "Well?")]
    _p, _npcs = main.fetch_characters(conn)
    _nd = {n["id"]: n for n in _npcs}
    allc = [_p] + _npcs
    menu = deed_menu.build_deed_menu(
        conn, _nd[winner_cid], allc, pt._session_for(main, _p),
        locations=main.character_locations)
    acts = [dict(a, target=deed_menu.alias_for(menu, a["target"]))
            for a in (acts or [])]
    main.run_dialogue_generation = _canned(acts, menu)
    try:
        return pt.resolve_turn(
            main, conn, None, _p, _npcs, _nd, allc, _nd[winner_cid],
            {"bid": 8, "interrupt": False}, actor=_p, source_text="Well?",
            trade_side_effects=True, full_brackets=True, tag="probe")
    finally:
        main.run_dialogue_generation = _orig_gen


def attempt(target, ctype, stake="favour", amount=None):
    return {"verb": "attempt", "target": target, "ctype": ctype,
            "stake": stake, "amount": amount}


# ===========================================================================
# 0. Mirrors and the parametrised directive
# ===========================================================================
print("\n--- 0. mirrors ---")
check("0a the grammar's ctypes are challenge's NPC ctypes",
      tuple(deed_menu.ATTEMPT_CTYPES) == tuple(ch.NPC_ATTEMPT_CTYPES)
      and tuple(deed_menu.ATTEMPT_AT_PLAYER) == tuple(ch.NPC_ATTEMPT_AT_PLAYER))
check("0b the stakes are the chip's stakes, everywhere",
      tuple(deed_menu.ATTEMPT_STAKES) == tuple(ch.STAKE_TIERS)
      == tuple(dax._ATTEMPT_STAKES))
check("0c every NPC ctype has dice rules, and none is violence",
      all(c in ch.CHALLENGE_RULES for c in ch.NPC_ATTEMPT_CTYPES)
      and "violence" not in ch.NPC_ATTEMPT_CTYPES)
check("0d build_directive without an actor still says 'the player'",
      "the player tried to persuade you"
      in ch.build_directive("persuasion", "success", False))
check("0e ...and names the attempter when given",
      f"{NAME[A]} tried to persuade you"
      in ch.build_directive("persuasion", "success", False,
                            actor_name=NAME[A]))
# THE VERB FENCE (2026-11-10): the model is no longer taught `attempt` (used
# 2 times in 2326 real replies); the player's attempts and the dice remain.
check("0f the static rules no longer offer the model an 'attempt' deed",
      "'attempt'" not in main.DLG_STATIC_SCHEMA_HEAD
      and "Try Someone" not in main.DLG_STATIC_SCHEMA_HEAD)

# ===========================================================================
# c. Seduction and minors, at the grammar
# ===========================================================================
print("\n--- c. seduction is never offered with a minor ---")


def _variants(menu):
    # The builder itself (deed_menu.attempt_variants, kept for its readers):
    # since the verb fence it no longer joins act_variants (check c0 below).
    return [v for v in deed_menu.attempt_variants(menu)
            if v["properties"]["verb"].get("const") == "attempt"]


def _enum_for(menu, real):
    al = deed_menu.alias_for(menu, real)
    for v in _variants(menu):
        if al in v["properties"]["target"]["enum"]:
            return v["properties"]["ctype"]["enum"]
    return None


_pl = dict(player, age=30)
_adultB = dict(npc_dict[B], age=30)
_childC = dict(npc_dict[C], age=12)
_m_adult = deed_menu.build_deed_menu(
    conn, dict(npc_dict[A], age=30), [_pl, _adultB, _childC], None,
    locations=main.character_locations)
check("c0 the model's grammar carries no attempt variant (the verb fence)",
      not any(v["properties"]["verb"].get("const") == "attempt"
              for v in deed_menu.act_variants(_m_adult)))
check("c1 an adult target: seduction offered",
      "seduction" in (_enum_for(_m_adult, B) or []))
check("c2 a MINOR target: seduction absent, the rest offered",
      (_enum_for(_m_adult, C) or ["seduction"]) and
      "seduction" not in (_enum_for(_m_adult, C) or ["seduction"])
      and "persuasion" in (_enum_for(_m_adult, C) or []))
_m_child = deed_menu.build_deed_menu(
    conn, dict(npc_dict[A], age=14), [_pl, _adultB, _childC], None,
    locations=main.character_locations)
check("c3 a MINOR attempter: seduction in no enum at all",
      _variants(_m_child) and all(
          "seduction" not in v["properties"]["ctype"]["enum"]
          for v in _variants(_m_child)))
_m_unknown = deed_menu.build_deed_menu(
    conn, dict(npc_dict[A], age=None), [_pl, _adultB], None,
    locations=main.character_locations)
check("c4 an UNKNOWN age is not grown: no seduction",
      all("seduction" not in v["properties"]["ctype"]["enum"]
          for v in _variants(_m_unknown)))
_ex = dax.execute_structured(
    conn, dict(npc_dict[A], age=30),
    {"acts": [attempt(deed_menu.alias_for(_m_adult, C), "seduction")]},
    _m_adult, tag="probe")
check("c5 the executor refuses seduction of a minor on the fallback",
      not any(r.get("kind") == "attempt" for r in _ex))
check("c6 the challenge child guard (second fence) still stands",
      "CHILD_AGE_MAX" in inspect.getsource(ch.roll_challenge)
      and "child_guard" in inspect.getsource(ch.roll_challenge))

# ===========================================================================
# b(grammar). The player-target variant
# ===========================================================================
print("\n--- b. the player-target enum ---")
_pv = _enum_for(_m_adult, pid)
check("b1 the player sits in an attempt variant of his own",
      _pv is not None and any(
          v["properties"]["target"]["enum"] == ["c0"]
          for v in _variants(_m_adult)))
check("b2 extraction, bribery and haggle are not in the player's enum",
      _pv is not None and not ({"extraction", "bribery", "haggle"} & set(_pv))
      and {"persuasion", "seduction", "deception", "intimidation"} <= set(_pv))
check("b3 other targets carry the full enum",
      set(_enum_for(_m_adult, B) or []) == set(ch.NPC_ATTEMPT_CTYPES))
_pvar = next(v for v in _variants(_m_adult)
             if v["properties"]["target"]["enum"] == ["c0"])
check("b4 no coin can be offered the player (amount is null there)",
      _pvar["properties"]["amount"] == {"type": "null"})
check("b5 every attempt variant: verb first, all keys required, in order",
      all(list(v["properties"]) == ["verb", "target", "ctype", "stake",
                                    "amount"]
          and v["required"] == list(v["properties"])
          for v in _variants(_m_adult)))
_ex2 = dax.execute_structured(
    conn, dict(npc_dict[A], age=30),
    {"acts": [attempt("c0", "bribery", amount=5)]}, _m_adult, tag="probe")
check("b6 the executor refuses bribery at the player on the fallback",
      not any(r.get("kind") == "attempt" for r in _ex2))
_ex3 = dax.execute_structured(
    conn, dict(npc_dict[A], age=30),
    {"acts": [attempt(deed_menu.alias_for(_m_adult, B), "persuasion"),
              attempt(deed_menu.alias_for(_m_adult, B), "deception")]},
    _m_adult, tag="probe")
check("b7 one attempt a turn: the second is dropped",
      [r.get("ctype") for r in _ex3 if r.get("kind") == "attempt"]
      == ["persuasion"])

# ===========================================================================
# a / e. NPC -> NPC, on the background scene's own lane
# ===========================================================================
print("\n--- a. NPC -> NPC, carried both ways ---")
ch.roll_challenge = _forced_roll
try:
    sess = ps.NpcParley([A, B])
    pair = [npc_dict[A], npc_dict[B]]
    _rolls.clear()
    _force["band"] = "partial_success"
    t1 = scene_turn(sess, pair, A, B, acts=[attempt(B, "persuasion", "against")])
    check("a1 the act rolls A on B at the stake's tier",
          len(_rolls) == 1 and _rolls[0]["actor"] == A
          and _rolls[0]["target"] == B and _rolls[0]["ctype"] == "persuasion"
          and _rolls[0]["tier"] == "hard")
    check("a2 nothing of an NPC-on-NPC try reaches the wire",
          t1.get("npc_roll") is None and t1.get("roll") is None)
    check("a3 the outcome is carried to B and to A",
          [r["role"] for r in sess.carried_challenges.get(B, [])] == ["target"]
          and [r["role"] for r in sess.carried_challenges.get(A, [])]
          == ["attempter"])
    _gen.clear()
    scene_turn(sess, pair, B, A)
    _od = (_gen[-1].get("outcome_directive") or "") if _gen else ""
    check("a4 B's next turn is handed the outcome, naming A",
          ch.build_directive("persuasion", "partial_success", False,
                             actor_name=NAME[A]) in _od
          and "the player" not in _od)
    check("a5 ...with the stake that was put",
          ch.stake_clause("persuasion", "against") in _od)
    check("a6 B's record is spent", B not in sess.carried_challenges)
    _gen.clear()
    scene_turn(sess, pair, A, B)
    _od_a = (_gen[-1].get("outcome_directive") or "") if _gen else ""
    check("a7 A's own next turn is told what its try came to",
          ch.try_result_line("persuasion", "partial_success",
                             NAME[B]) in _od_a)
    _rolls.clear()
    scene_turn(sess, pair, A, B, acts=[attempt(B, "persuasion", "favour")])
    check("a8 the same ask at a lower stake is the standing verdict: no dice",
          not _rolls and any(r.get("standing") for r in
                             sess.carried_challenges.get(B, [])))
    _rolls.clear()
    scene_turn(sess, pair, A, B, acts=[attempt(B, "persuasion", "grave")])
    check("a9 an escalated stake rolls anew", len(_rolls) == 1
          and _rolls[0]["tier"] == "nigh_impossible")
    # A bribe: the amount weighs the dice; bf1107c C1 (user 11-07: NPCs move
    # coin): a landed one PAYS exactly the sum (or what the briber holds), a
    # failed one moves nothing, and a standing verdict never pays twice.
    def _gold(c):
        return rows("MATCH (c:Character {id:$c}) RETURN coalesce(c.gold,0)",
                    {"c": c})[0][0]
    main.conn.execute("MATCH (c:Character {id:$c}) SET c.gold = 50", {"c": A})
    pair[0]["gold"] = 50
    _ga0, _gb0 = _gold(A), _gold(B)
    _rolls.clear()
    _force["band"] = "full_failure"
    sess_f = ps.NpcParley([A, B])
    scene_turn(sess_f, pair, A, B, acts=[attempt(B, "bribery", "small", 3)])
    check("a10 an NPC bribe's amount rides the dice",
          _rolls and _rolls[-1]["ctx"].get("bribe_amount") is not None)
    check("a11 a FAILED NPC bribe moves no coin",
          _gold(A) == _ga0 and _gold(B) == _gb0)
    _force["band"] = "success"
    sess_s = ps.NpcParley([A, B])
    t_s = scene_turn(sess_s, pair, A, B,
                     acts=[attempt(B, "bribery", "small", 3)])
    check("a12 a landed NPC bribe moves exactly the sum, A to B",
          _gold(A) == _ga0 - 3 and _gold(B) == _gb0 + 3)
    check("a13 ...and shows as a coin deed the scene can narrate",
          any(d.get("coin") and "3d" in d.get("text", "")
              for d in (t_s.get("deeds") or [])))
    scene_turn(sess_s, pair, A, B, acts=[attempt(B, "bribery", "small", 3)])
    check("a14 the standing verdict pays nothing again",
          _gold(A) == _ga0 - 3 and _gold(B) == _gb0 + 3)
    main.conn.execute("MATCH (c:Character {id:$c}) SET c.gold = 2", {"c": A})
    pair[0]["gold"] = 2
    _gb1 = _gold(B)
    scene_turn(ps.NpcParley([A, B]), pair, A, B,
               acts=[attempt(B, "bribery", "small", 9)])
    # (the executor clamps the sum to the purse, so 2d is what is offered)
    check("a15 a short purse never mints coin: what A had moves, no more",
          _gold(A) >= 0 and _gold(A) + _gold(B) == 2 + _gb1
          and _gold(B) - _gb1 <= 2)
finally:
    ch.roll_challenge = _orig_roll

print("\n--- e. the background lane's grammar and prompt ---")


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class _Fake:
    def __init__(self):
        self.calls = []
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                return _Resp(json.dumps({
                    "thought": "t", "acts": [], "speech": "Aye.", "beat": "",
                    "feelings": [], "mood": None, "voice": "normal",
                    "leave_room": False, "order": None, "resolve": None,
                    "order_response": None, "note_to_self": None,
                    "stated_facts": {}, "change_clothing": None}))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


_fk = _Fake()
try:
    main.run_dialogue_generation(_fk, npc_dict[A], [], conn,
                                 [npc_dict[A], npc_dict[B]],
                                 sess=ps.NpcParley([A, B]), lane="background")
except Exception as _gx:
    print(f"   background generation raised: {_gx}")
_call = _fk.calls[-1] if _fk.calls else {}
_schema = (((_call.get("response_format") or {}).get("json_schema") or {})
           .get("schema")) or {}
_avs = [v for v in ((((_schema.get("properties") or {}).get("acts") or {})
                     .get("items") or {}).get("anyOf") or [])
        if v["properties"]["verb"].get("const") == "attempt"]
# THE VERB FENCE (2026-11-10): the model's lane closed - no attempt in a
# background scene's grammar or prompt either (the executor still runs on
# the fallback lane, section a above).
check("e1 a background scene's grammar offers NO attempt act",
      bool(_schema) and not _avs)
_sys = next((mm["content"] for mm in _call.get("messages") or []
             if mm["role"] == "system"), "")
check("e2 ...and its prompt does not teach it",
      bool(_sys) and "'attempt'" not in _sys and "Try Someone" not in _sys)
check("e3 the scene's NpcParley holds its own carried book",
      hasattr(ps.NpcParley(), "carried_challenges"))

# ===========================================================================
# b. NPC -> the player
# ===========================================================================
print("\n--- b. NPC -> the player ---")


def _stress(cid):
    return rows("MATCH (c:Character {id:$c}) RETURN coalesce(c.stress,0)",
                {"c": cid})[0][0]


ch.roll_challenge = _forced_roll
try:
    main.challenge_rolls.clear()
    main._reset_parley_round_state()
    _force["band"] = "success"
    _rolls.clear()
    tb1 = player_turn(A, acts=[attempt(pid, "deception")])
    check("b8 a deception on the player is rolled",
          len(_rolls) == 1 and _rolls[0]["target"] == pid)
    check("b9 ...and one that LANDS is invisible: no dice, no deed",
          tb1.get("npc_roll") is None and tb1.get("roll") is None
          and not any(ch.sensed_lie_line(NAME[A]) == d.get("text")
                      for d in tb1.get("deeds") or []))
    check("b10 ...and the liar is told NOTHING of how it went (his reply "
          "is the only answer; user 2026-09-28)",
          not any(r["role"] == "attempter"
                  for r in main.parley_carried_challenges.get(A, [])))
    main.challenge_rolls.clear()
    main._reset_parley_round_state()
    _force["band"] = "full_failure"
    tb2 = player_turn(A, acts=[attempt(pid, "deception")])
    check("b11 a FAILED deception shows the dice",
          (tb2.get("npc_roll") or {}).get("band") == "full_failure"
          and (tb2.get("npc_roll") or {}).get("by") == A)
    check("b12 ...and the sensed-lie line",
          any(d.get("text") == ch.sensed_lie_line(NAME[A]).strip()
              or "not telling you the truth" in (d.get("text") or "")
              for d in tb2.get("deeds") or []))
    main.challenge_rolls.clear()
    main._reset_parley_round_state()
    conn.execute("MATCH (c:Character {id:$c}) SET c.stress = 10", {"c": pid})
    _s0 = _stress(pid)
    _force["band"] = "success"
    tb3 = player_turn(A, acts=[attempt(pid, "intimidation", "against")])
    check("b13 a landed threat raises the player's stress",
          _stress(pid) > _s0)
    check("b14 ...with the dice and a deed line shown",
          (tb3.get("npc_roll") or {}).get("ctype") == "intimidation"
          and any("threat" in (d.get("text") or "")
                  for d in tb3.get("deeds") or []))
    main.challenge_rolls.clear()
    main._reset_parley_round_state()
    _s1 = _stress(pid)
    _force["band"] = "success"
    tb4 = player_turn(A, acts=[attempt(pid, "persuasion")])
    check("b15 persuasion shows the dice and forces nothing",
          (tb4.get("npc_roll") or {}).get("ctype") == "persuasion"
          and _stress(pid) == _s1 and not tb4.get("deeds"))
    # A threat at the lord that FAILS FLAT writes nothing on him (his
    # feelings are his to play) and costs the attempter face instead.
    main.challenge_rolls.clear()
    main._reset_parley_round_state()
    _op = lambda: rows("MATCH (a:Character {id:$a})-[e:OPINION_OF]->"
                       "(b:Character {id:$b}) RETURN e.score",
                       {"a": pid, "b": A})
    _s2, _o2, _a2 = _stress(pid), _op(), _stress(A)
    _force["band"] = "full_failure"
    player_turn(A, acts=[attempt(pid, "intimidation", "against")])
    check("b15b a failed threat leaves the player's stress and regard alone",
          _stress(pid) == _s2 and _op() == _o2)
    check("b15c ...and costs the attempter face",
          _stress(A) > _a2)
    check("b15d no try at the player carries an outcome to the attempter",
          not any(r["role"] == "attempter"
                  for rs in main.parley_carried_challenges.values()
                  for r in rs))
    check("b16 the chat and interject wires fall back to the NPC's roll",
          'turn_roll or turn.get("npc_roll")' in inspect.getsource(main)
          and 'turn["roll"] or turn.get("npc_roll")' in inspect.getsource(main))
    main._reset_parley_round_state()
    check("b17 a close empties the carried attempts",
          not main.parley_carried_challenges)
finally:
    ch.roll_challenge = _orig_roll
    main.challenge_rolls.clear()

# ===========================================================================
# d. Violence reads the target
# ===========================================================================
print("\n--- d. the violence table ---")
from db import verb_law as _vl  # noqa: E402
from db import body_truth as _bt  # noqa: E402
_orig_asleep, _orig_resolve = _vl._asleep, _bt.resolve_room
_state = {"asleep": set(), "truths": {}}


def _fake_asleep(conn_, cid, now_min):
    return cid in _state["asleep"]


def _fake_resolve(conn_, room_id, cids, now_min=None, **kw):
    return {c: dict({"posture": "stand", "bind_role": None},
                    **_state["truths"].get(c, {})) for c in cids}, {}


_vroom = "probe_violence_room"
_vlocs = {pid: _vroom, A: _vroom}
_actor = dict(player)
_tgt = dict(npc_dict[A])


def vmod(asleep=(), truths=None, locs=None, cards=()):
    _state["asleep"] = set(asleep)
    _state["truths"] = truths or {}
    return ch._mod_violence(conn, _actor, _tgt,
                            {"room": _vroom, "locations": locs or _vlocs},
                            1000, cards)


def part(parts, name):
    return next((p["mod"] for p in parts if p["name"] == name), None)


_vl._asleep, _bt.resolve_room = _fake_asleep, _fake_resolve
_roles0 = {c: rows("MATCH (c:Character {id:$c}) RETURN c.roles", {"c": c})[0][0]
           for c in (A, B, C)}
try:
    for _c in (A, B, C):
        conn.execute("MATCH (c:Character {id:$c}) SET c.roles = $r",
                     {"c": _c, "r": ["Probe Commoner"]})
    m0, p0, auto0 = vmod(asleep={A}, truths={A: {"posture": "rest"}})
    check("d1 asleep with nobody awake: automatic success", auto0 is True)
    _res = ch.roll_challenge(conn, _actor, _tgt, "violence", "very_hard",
                             ctx={"room": _vroom, "locations": _vlocs,
                                  "now_abs": 1000})
    check("d2 ...the roll is band 'success' with no d100",
          _res.get("band") == "success" and _res.get("roll") is None
          and _res.get("auto_success") is True)
    _locs3 = dict(_vlocs, **{B: _vroom})
    m1, p1, a1 = vmod(asleep={A}, truths={A: {"posture": "rest"}}, locs=_locs3)
    check("d3 asleep, someone else awake: +25, not automatic",
          not a1 and part(p1, "target asleep") == 25)
    m2, p2, _ = vmod(asleep={A, B}, truths={A: {"posture": "rest"},
                                            B: {"posture": "rest"}},
                     locs=_locs3)
    check("d4 a sleeper everyone else sleeps through: automatic too",
          _ is True)
    _, p5, _a5 = vmod(asleep={A}, truths={A: {"posture": "stand"}})
    check("d5 the schedule says asleep but the body stands: awake",
          not _a5 and part(p5, "target asleep") is None)
    _, p6, _ = vmod(truths={A: {"posture": "rest", "bind_role": "beneath"}})
    check("d6 pinned (beneath): +30, and only the strongest body row",
          part(p6, "target pinned") == 30
          and part(p6, "target lying down") is None)
    _, p7, _ = vmod(truths={A: {"bind_role": "held_from_behind"}})
    check("d7 held from behind: +20", part(p7, "target held from behind") == 20)
    _, p8, _ = vmod(truths={A: {"posture": "rest"}})
    check("d8 lying down, awake: +15", part(p8, "target lying down") == 15)
    _, p9, _ = vmod(cards={"Drunk"})
    check("d9 drunk: +12", part(p9, "target drunk") == 12)
    _, p10, _ = vmod(cards={"Wounded"})
    check("d10 already wounded: +10", part(p10, "target wounded") == 10)
    conn.execute("MATCH (c:Character {id:$c}) SET c.roles = ['Guard']",
                 {"c": A})
    _, p11, _ = vmod()
    check("d11 a martial target: -20", part(p11, "target armed") == -20)
    conn.execute("MATCH (c:Character {id:$c}) SET c.roles = $r",
                 {"c": A, "r": ["Probe Commoner"]})
    conn.execute("MATCH (c:Character {id:$c}) SET c.roles = ['Guard']",
                 {"c": B})
    _, p12, _ = vmod(locs=_locs3)
    check("d12 one awake guard in the room: -15",
          part(p12, "guards at hand") == -15)
    conn.execute("MATCH (c:Character {id:$c}) SET c.roles = ['Knight']",
                 {"c": C})
    _locs13 = dict(_locs3, **{C: _vroom})
    _, p13, _ = vmod(locs=_locs13)
    check("d13 two guards: capped at -30", part(p13, "guards at hand") == -30)
    _, p13b, _ = vmod(asleep={B, C}, truths={B: {"posture": "rest"},
                                             C: {"posture": "rest"}},
                      locs=_locs13)
    check("d14 sleeping guards guard nothing",
          part(p13b, "guards at hand") is None)
    _, p15, _ = vmod(truths={pid: {"posture": "kneel"}})
    check("d15 the attacker kneeling: -15", part(p15, "attacker low") == -15)
    _, p16, _ = vmod(truths={pid: {"bind_role": "beneath"}})
    check("d16 the attacker underneath: -15", part(p16, "attacker low") == -15)
    _res17 = ch.roll_challenge(conn, _actor, _tgt, "violence", "average",
                               ctx={"room": _vroom, "locations": _vlocs,
                                    "now_abs": 1000})
    check("d17 the rows ride the roll's breakdown",
          _res17.get("roll") is not None
          and isinstance(_res17.get("breakdown"), list))
finally:
    _vl._asleep, _bt.resolve_room = _orig_asleep, _orig_resolve
    for _c, _r in _roles0.items():
        conn.execute("MATCH (c:Character {id:$c}) SET c.roles = $r",
                     {"c": _c, "r": list(_r or [])})

check("d18 a stub context (no room) adds nothing and never crashes",
      ch._mod_violence(conn, _actor, _tgt, {}, 0) == (0, [], False)
      and ch._mod_violence(conn, {}, None, None, 0) == (0, [], False))
_stub_res = ch.roll_challenge(conn, _actor, _tgt, "violence", "average",
                              ctx={"now_abs": 1000})
check("d19 roll_challenge on a stub context rolls as before",
      _stub_res.get("roll") is not None and not _stub_res.get("auto_success"))
_real = ch._mod_violence(conn, _actor, _tgt,
                         {"room": room, "locations": main.character_locations},
                         de.now_abs(conn))
check("d20 the real stores answer without a crash",
      isinstance(_real, tuple) and len(_real) == 3)
_src = inspect.getsource(ch._mod_violence)
check("d21 no age modifier of any kind",
      "age" not in "".join(ch.VIOLENCE_MODS)
      and 'get("age")' not in _src and "'age'" not in _src
      and ".age" not in _src)


class _StubM:
    character_moods = {}
    character_locations = {pid: _vroom, A: _vroom}

    @staticmethod
    def _mood_now(_conn):
        return 1000


class _StubSess:
    def __init__(self):
        self.challenge_rolls = {}
        self.members = set()


_settled = []
_orig_settle = pt._settle_violence
_orig_mv = ch._mod_violence


def _spy_settle(m, conn_, actor_, winner_, cls, res, sess, tag, **kw):
    _settled.append({"cls": dict(cls), "band": res.get("band")})
    return ""


pt._settle_violence = _spy_settle
ch._mod_violence = lambda *a, **k: (0, [{"name": "asleep, nobody awake",
                                         "mod": 0}], True)
try:
    _d, _r = pt._run_challenge(
        _StubM, conn, None, _actor, _tgt, "a word", trade_side_effects=True,
        tag="probe", sess=_StubSess(),
        attempt={"ctype": "violence", "stake": "kill"}, player=_actor)
finally:
    pt._settle_violence = _orig_settle
    ch._mod_violence = _orig_mv
check("d22 an automatic success flows through the one settle, lethal",
      len(_settled) == 1 and _settled[0]["band"] == "success"
      and _settled[0]["cls"].get("lethal") is True)
check("d23 ...and shows no dice (none were cast)", _r is None and bool(_d))
_sv = inspect.getsource(pt._settle_violence)
check("d24 the kill path is untouched: murder through crime_actions, "
      "the victim unblocked",
      "_crime_v.murder(" in _sv and "blocked=_blocked" in _sv
      and "_blocked.discard(actor[\"id\"])" in _sv)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
