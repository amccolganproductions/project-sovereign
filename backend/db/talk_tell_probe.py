"""Offline probe for W4a — THE WORD: an NPC in a talk may TELL what it knows;
the "Ask about..." chip (`deed_menu.py`, `dialogue_actions.py`, `parley_turn.py`,
`npc_scene.py`, `main.py`).

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe talk_tell_probe
"""
import json
import os
import shutil
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import (  # noqa: E402
    deed_menu,
    deed_record,
    deeds,
    drama_engine,
    name_knowledge,
    word,
    word_spread,
)
import dialogue_actions as dax  # noqa: E402
import parley_session  # noqa: E402
import parley_turn  # noqa: E402

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)

fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label}" + (f" ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class _Fake:
    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))

        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _structured(acts=(), speech="Listen closely.", beat="", feelings=(),
                mood=None, voice="normal"):
    return {
        "thought": "t",
        "acts": list(acts),
        "voice": voice,
        "speech": speech,
        "beat": beat,
        "feelings": list(feelings),
        "mood": mood,
        "leave_room": False,
        "order": None,
        "resolve": None,
        "order_response": None,
        "note_to_self": None,
        "stated_facts": {},
    }


def _holds(cid, did):
    r = word._one(
        conn,
        "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed {id: $d}) "
        "RETURN r.via, coalesce(r.source, '')",
        {"c": cid, "d": did})
    return (r[0] or "", r[1] or "") if r else ("", "")


def _hops(cid, did):
    r = word._one(
        conn,
        "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed {id: $d}) "
        "RETURN r.hops", {"c": cid, "d": did})
    return int(r[0] or 0) if r else -1


def _set_edge(table, a, b, score):
    conn.execute(
        f"MATCH (:Character {{id: $a}})-[r:{table}]->(:Character {{id: $b}}) "
        f"DELETE r", {"a": a, "b": b})
    conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
        f"CREATE (a)-[:{table} {{score: $s}}]->(b)",
        {"a": a, "b": b, "s": int(score)})


now = drama_engine.now_abs(conn)

from db import noble_travel  # noqa: E402
import move_engine  # noqa: E402

pid = word._one(
    conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
    "ORDER BY c.id LIMIT 1")[0]
fort_id = noble_travel._fort_of(pid)
keep_rows = word._rows(
    conn,
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room_id = main.character_locations.get(pid)
assert room_id, "the player stands nowhere"

crow = word._one(
    conn,
    "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
    "(f:LocationNode {id: $f}) RETURN co.id ORDER BY co.id LIMIT 1",
    {"f": fort_id})
county_id = crow[0] if crow else ""

_today = word._one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
_grown = word._rows(
    conn,
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
_grown = [r for r in _grown if (_today - r[2]).days >= 20 * 365]
assert len(_grown) >= 8, f"need >=8 grown NPCs, got {len(_grown)}"
S, B1, B2, D1, D2, V1, V2, UNK = [r[0] for r in _grown[:8]]
for _c in (S, B1, B2):
    move_engine._write_both(_c, room_id)

player, _npcs = main.fetch_characters(conn, scene_ids=[pid, S, B1, B2])
pname = player["name"]
_by_id = {n["id"]: n for n in _npcs}
S_NAME = _grown[0][1] or S
D1_NAME = _grown[3][1] or D1
D2_NAME = _grown[4][1] or D2

# Clear any pre-existing deeds on S, pid, B1, B2 so the test state is clean.
for cid in (S, pid, B1, B2):
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
        {"c": cid})

# Ensure S trusts/likes pid so tell_odds(conn, S, pid, deed, now) > 0.
_set_edge("OPINION_OF", S, pid, 50)
_set_edge("TRUST_OF", S, pid, 50)
_set_edge("FEAR_OF", S, pid, 0)
for target in (D1, D2, V1, V2):
    _set_edge("OPINION_OF", S, target, 0)
    _set_edge("FEAR_OF", S, target, 0)

from db import acquaintance  # noqa: E402
acquaintance.ensure_has_met(conn, S, pid)

# Speaker S knows the names of D1, D2, V1, V2.
for target in (D1, D2, V1, V2):
    name_knowledge.ensure_knows_name(conn, S, target, "met", now - 100)

speaker = _by_id[S]
byst1 = _by_id[B1]
byst2 = _by_id[B2]
all_chars = [player, speaker, byst1, byst2]
locs = {c["id"]: room_id for c in all_chars}

# ---------------------------------------------------------------------------
# (b) Empty tellable list: act_variants lacks `tell`, turn_schema keys intact
# ---------------------------------------------------------------------------
print("\n=== (a) & (b) Tellable list filtering, ranking, cap=4, t1.. aliases, schema ===")
WANT_KEYS = [
    "thought", "acts", "voice", "speech", "beat", "feelings", "mood",
    "leave_room", "new_purpose", "resolve", "order_response",
    "note_to_self",
    ]
sess0 = types.SimpleNamespace(members={pid, S})
menu0 = deed_menu.build_deed_menu(
    conn, speaker, all_chars, sess0, locations=locs, now_min=now, room_id=room_id)
vars0 = deed_menu.act_variants(menu0)
schema0 = deed_menu.turn_schema(menu0)
check("(b.1) empty tellable_deeds -> act_variants has no 'tell' variant",
      menu0["tellable_deeds"] == []
      and not any(v["properties"]["verb"].get("const") == "tell" for v in vars0))
check("(b.2) turn_schema top-level keys unchanged when empty",
      list(schema0["properties"]) == WANT_KEYS
      and schema0["required"] == WANT_KEYS)
check("(b.3) menu_prompt_lines has empty 'tellable' when list is empty",
      deed_menu.menu_prompt_lines(menu0).get("tellable", "") == "")

# Record 5 valid deeds that S holds and pid does not, plus excluded deeds:
# - d_already: pid already holds
# - d_own: S is the actor
# - d_unk: S learned via saw_unknown
# - d_hush: hushed on S
# - d_disb: disbelieved by S
d1 = deeds.record(conn, "officer_dismissed", D1, victim_id=V1, fort_id=fort_id,
                  county_id=county_id, minute=now - 30, deed_id="tt_d1", teach_doers=False)
d2 = deeds.record(conn, "prisoner_ransomed", D1, victim_id=V2, fort_id=fort_id,
                  county_id=county_id, minute=now - 25, deed_id="tt_d2", teach_doers=False)
d3 = deeds.record(conn, "prisoner_banished", D2, victim_id=V1, fort_id=fort_id,
                  county_id=county_id, minute=now - 20, deed_id="tt_d3", teach_doers=False)
d4 = deeds.record(conn, "prisoner_released", D2, victim_id=V2, fort_id=fort_id,
                  county_id=county_id, minute=now - 15, deed_id="tt_d4", teach_doers=False)
d5 = deeds.record(conn, "lawful_kill", D1, victim_id=V1, fort_id=fort_id,
                  county_id=county_id, minute=now - 40, deed_id="tt_d5", teach_doers=False)

for did in (d1, d2, d3, d4, d5):
    deeds.learn(conn, S, did, "saw", now - 10, feel=False, queue=False)

d_already = deeds.record(conn, "prisoner_released", D2, victim_id=V1, fort_id=fort_id,
                         county_id=county_id, minute=now - 10, deed_id="tt_already", teach_doers=False)
deeds.learn(conn, S, d_already, "saw", now - 10, feel=False, queue=False)
deeds.learn(conn, pid, d_already, "saw", now - 10, feel=False, queue=False)

d_own = deeds.record(conn, "officer_dismissed", S, victim_id=V1, fort_id=fort_id,
                     county_id=county_id, minute=now - 10, deed_id="tt_own", teach_doers=True)

d_unk = deeds.record(conn, "officer_dismissed", D1, victim_id=V1, fort_id=fort_id,
                     county_id=county_id, minute=now - 10, deed_id="tt_unk", teach_doers=False)
deeds.learn(conn, S, d_unk, "saw_unknown", now - 10, feel=False, queue=False)

d_hush = deeds.record(conn, "officer_dismissed", D1, victim_id=V1, fort_id=fort_id,
                      county_id=county_id, minute=now - 10, deed_id="tt_hush", teach_doers=False)
deeds.learn(conn, S, d_hush, "saw", now - 10, feel=False, queue=False)
conn.execute(
    "MATCH (:Character {id: $s})-[r:KNOWS_DEED]->(:Deed {id: $d}) "
    "SET r.hushed_by = $h",
    {"s": S, "d": d_hush, "h": D1})

d_disb = deeds.record(conn, "officer_dismissed", D1, victim_id=V1, fort_id=fort_id,
                      county_id=county_id, minute=now - 10, deed_id="tt_disb", teach_doers=False)
deeds.learn(conn, S, d_disb, "told", now - 10, feel=False, queue=False,
            belief="disbelieved")

# deeds.record takes no severity (the catalogue gives it); the ranking
# test wants these, so set them on the nodes (orchestrator, W4a audit).
for _sid, _sv in {'tt_d1': 2, 'tt_d2': 3, 'tt_d3': 5, 'tt_d4': 4, 'tt_d5': 1, 'tt_already': 5, 'tt_own': 5, 'tt_unk': 5, 'tt_hush': 5, 'tt_disb': 5}.items():
    conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s",
                 {"d": _sid, "s": _sv})

menu1 = deed_menu.build_deed_menu(
    conn, speaker, all_chars, sess0, locations=locs, now_min=now, room_id=room_id)
td_ids = [x["id"] for x in menu1["tellable_deeds"]]
check("(a.1) tellable_deeds capped at 4 and ranked by severity*freshness",
      td_ids == [d3, d4, d2, d1], f"got {td_ids}")
check("(a.2) excluded deeds (listener holds, own, saw_unknown, hushed, disbelieved) omitted",
      all(x not in td_ids for x in (d_already, d_own, d_unk, d_hush, d_disb, d5)))
check("(a.3) tellable_deeds aliased t1..t4 in list order",
      [deed_menu.alias_for(menu1, did) for did in td_ids] == ["t1", "t2", "t3", "t4"]
      and [deed_menu.real_id(menu1, f"t{i}") for i in range(1, 5)] == td_ids)
check("(a.4) every tellable deed has a non-empty rendered line",
      all(bool(x.get("line")) for x in menu1["tellable_deeds"]))

vars1 = deed_menu.act_variants(menu1)
tell_var = next((v for v in vars1
                 if v["properties"]["verb"].get("const") == "tell"), None)
schema1 = deed_menu.turn_schema(menu1)
lines1 = deed_menu.menu_prompt_lines(menu1)
check("(b.4) non-empty tellable_deeds -> act_variants includes 'tell' with t1..t4 enum",
      tell_var is not None
      and tell_var["properties"]["deed"].get("enum") == ["t1", "t2", "t3", "t4"])
check("(b.5) turn_schema top-level keys unchanged when non-empty",
      list(schema1["properties"]) == WANT_KEYS
      and schema1["required"] == WANT_KEYS)
check("(b.6) TELL_ACT_LINE included in people prompt lines and tellable section formatted",
      deed_menu.TELL_ACT_LINE in lines1["people"]
      and lines1["tellable"].startswith(
          "WHAT YOU COULD TELL THEM — things you know that they do not:\n- t1: "))

# ---------------------------------------------------------------------------
# (c) execute_structured resolves t1 and drops an unknown deed
# ---------------------------------------------------------------------------
print("\n=== (c) execute_structured resolves t1 and drops unknown ===")
res_ok = dax.execute_structured(
    conn, speaker, {"acts": [{"verb": "tell", "deed": "t1"}]}, menu1, tag="probe")
check("(c.1) execute_structured resolves t1 to {'verb': 'tell', 'deed_id': d3}",
      res_ok == [{"verb": "tell", "deed_id": d3}], f"got {res_ok}")

res_bad = dax.execute_structured(
    conn, speaker,
    {"acts": [{"verb": "tell", "deed": "t99"},
              {"verb": "tell", "deed": d_already}]},
    menu1, tag="probe")
check("(c.2) execute_structured drops unknown alias and deed not in tellable_deeds",
      res_bad == [], f"got {res_bad}")

# ---------------------------------------------------------------------------
# (d) Applying a `tell` act in a player parley teaches listeners & emits verdict
# ---------------------------------------------------------------------------
print("\n=== (d) Player parley tell act application (aloud vs whisper) ===")
saved_members = set(main.active_parley_members)
saved_whisper = main.is_whispering
saved_pwhisper = main.player_whispering
saved_locs = dict(main.character_locations)
try:
    main.character_locations.update(locs)
    # Remove player's knowledge of D2's name to verify cast name propagation
    conn.execute(
        "MATCH (:Character {id: $p})-[r:KNOWS_NAME]->(:Character {id: $d}) DELETE r",
        {"p": pid, "d": D2})
    sess_d = parley_session.PlayerParley(main, pid)
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, S])
    main.is_whispering = False
    main.player_whispering = False

    fake_d = _Fake(_structured(
        acts=[{"verb": "tell", "deed": "t1"}],
        speech="Did you hear what happened?",
        voice="normal"))
    turn_d = parley_turn.resolve_turn(
        main, conn, fake_d, player, [speaker, byst1, byst2],
        {c["id"]: c for c in (speaker, byst1, byst2)},
        all_chars, speaker, {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="What news?", trade_side_effects=False,
        full_brackets=True, sess=sess_d, tag="probe")


    check("(d.1) aloud tell teaches player and overhearing bystanders with via='told', source=S",
          _holds(pid, d3) == ("told", S)
          and _holds(B1, d3) == ("told", S)
          and _holds(B2, d3) == ("told", S))
    check("(d.1b) the hearer's copy is one hop further than the teller's",
          _hops(pid, d3) == _hops(S, d3) + 1,
          f"pid={_hops(pid, d3)} S={_hops(S, d3)}")
    has_d2_name = bool(word._one(
        conn,
        "MATCH (:Character {id: $p})-[:KNOWS_NAME]->(:Character {id: $d}) RETURN 1",
        {"p": pid, "d": D2}))
    check("(d.2) cast names travel to hearer on tell", has_d2_name)
    deeds_wire = turn_d.get("deeds") or []
    check("(d.3) player newly learning emits narration verdict on turn['deeds']",
          any(x.get("who") == S and x.get("style") == "done"
              and f"{S_NAME} tells you what they know: " in (x.get("text") or "")
              for x in deeds_wire),
          f"deeds={deeds_wire}")

    # Whispered turn: only members (pid, S, B1) learn; non-member bystander B2 does NOT.
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, S, B1])
    fake_w = _Fake(_structured(
        acts=[{"verb": "tell", "deed": "t1"}],
        speech="Keep this between us.",
        voice="whisper"))
    turn_w = parley_turn.resolve_turn(
        main, conn, fake_w, player, [speaker, byst1, byst2],
        {c["id"]: c for c in (speaker, byst1, byst2)},
        all_chars, speaker, {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Whisper it.", trade_side_effects=False,
        full_brackets=True, sess=sess_d, tag="probe")
    check("(d.4) whispered tell teaches member (pid, B1) but NOT non-member bystander B2",
          _holds(pid, d4) == ("told", S)
          and _holds(B1, d4) == ("told", S)
          and _holds(B2, d4) == ("", ""))
finally:
    main.active_parley_members.clear()
    main.active_parley_members.update(saved_members)
    main.is_whispering = saved_whisper
    main.player_whispering = saved_pwhisper
    main.character_locations.clear()
    main.character_locations.update(saved_locs)

# ---------------------------------------------------------------------------
# (e) ask_about narrows the list to deeds about that person & adds prompt line
# ---------------------------------------------------------------------------
print("\n=== (e) ask_about narrows tellable_deeds and adds prompt line ===")
sess_ask = types.SimpleNamespace(members={pid, S}, ask_about=D1)
menu_ask = deed_menu.build_deed_menu(
    conn, speaker, all_chars, sess_ask, locations=locs, now_min=now, room_id=room_id)
ask_ids = [x["id"] for x in menu_ask["tellable_deeds"]]
# Remaining untold deeds about D1 that S holds: d2, d1, d5
check("(e.1) ask_about=D1 keeps only deeds whose cast includes D1",
      ask_ids == [d2, d1, d5], f"got {ask_ids}")
lines_ask = deed_menu.menu_prompt_lines(menu_ask)["tellable"]
check("(e.2) menu_prompt_lines carries 'They have asked what you know of {name}.' under header",
      f"WHAT YOU COULD TELL THEM — things you know that they do not:\n"
      f"They have asked what you know of {D1_NAME}.\n- t1: " in lines_ask,
      f"got {lines_ask!r}")

# ---------------------------------------------------------------------------
# (f) _deed_chips ask_about: known soul vs unknown soul
# ---------------------------------------------------------------------------
print("\n=== (f) _deed_chips ask_about validation and verdicts ===")
name_knowledge.ensure_knows_name(conn, pid, D1, "met", now - 50)
conn.execute(
    "MATCH (:Character {id: $p})-[r:KNOWS_NAME]->(:Character {id: $u}) DELETE r",
    {"p": pid, "u": UNK})
for _x, _y in ((pid, UNK), (UNK, pid)):
    conn.execute(
        "MATCH (:Character {id: $p})-[r:HAS_MET]->(:Character {id: $u}) "
        "DELETE r", {"p": _x, "u": _y})
    conn.execute(
        "MATCH (:Character {id: $p})-[r:KNOWS_NAME]->(:Character {id: $u}) "
        "DELETE r", {"p": _x, "u": _y})

out_ok = {}
_a, _c, v_ok = main._deed_chips(
    conn, player, [speaker], [{"verb": "ask_about", "who": D1}],
    "", now, out=out_ok)
check("(f.1) ask_about on a known soul emits done verdict and sets parley_ask_about",
      len(v_ok) == 1
      and v_ok[0]["verb"] == "ask_about"
      and v_ok[0]["outcome"] == "done"
      and v_ok[0]["line"] == f"*You ask what they know of {D1_NAME}.*"
      and getattr(main, "parley_ask_about", None) == D1,
      f"v_ok={v_ok}")

out_ref = {}
_a, _c, v_ref = main._deed_chips(
    conn, player, [speaker], [{"verb": "ask_about", "who": UNK}],
    "", now, out=out_ref)
check("(f.2) ask_about on an unknown soul is refused with the refusal verdict",
      len(v_ref) == 1
      and v_ref[0]["verb"] == "ask_about"
      and v_ref[0]["outcome"] == "impossible"
      and v_ref[0]["line"] == "*You know no one by that name to ask after.*"
      and getattr(main, "parley_ask_about", None) is None,
      f"v_ref={v_ref}")

# ---------------------------------------------------------------------------
# (g) NPC-NPC scene: resolve_turn teaches nobody, it returns turn["tells"]
# ---------------------------------------------------------------------------
print("\n=== (g) NPC-NPC scene: tells ride the turn, nothing taught yet ===")
acquaintance.ensure_has_met(conn, S, B1)
main.character_locations.update(locs)
sess_n = parley_session.NpcParley([S, B1])
fake_n = _Fake(_structured(
    acts=[{"verb": "tell", "deed": "t1"}], speech="Hear this.", voice="normal"))
turn_n = parley_turn.resolve_turn(
    main, conn, fake_n, None, [speaker, byst1],
    {c["id"]: c for c in (speaker, byst1)},
    [speaker, byst1], speaker, {"bid": 10, "interrupt": False, "motive": "x"},
    actor=None, source_text=None, trade_side_effects=False,
    full_brackets=False, sess=sess_n, tag="probe")
tells_n = (turn_n or {}).get("tells") or []
check("(g.1) off-player turn carries the told deed on turn['tells']",
      len(tells_n) == 1 and tells_n[0] in (d1, d2, d5, d_already), f"tells={tells_n}")
check("(g.2) ...and nothing is taught inside resolve_turn",
      bool(tells_n) and _holds(B1, tells_n[0]) == ("", ""),
      f"B1 holds {_holds(B1, tells_n[0]) if tells_n else None}")

print(f"{TOTAL - len(fails)} passed, {len(fails)} failed")
if fails:
    print(f"FAILED: {fails}")
    sys.exit(1)
