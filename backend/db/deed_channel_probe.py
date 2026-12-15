"""
Deed-channel probe — the structured NPC turn (Epic A, phase A1).

docs/deed_channel_contract.md is the law. What this pins:

  1. The dialogue call asks for `json_schema`, and the grammar's enums ARE the
     turn's DeedMenu ids (stations slot-qualified, people, doors, places) —
     the same ids the prompt shows through deed_menu.menu_prompt_lines.
  2. `reply_to_offer` is in the schema iff an offer to this speaker is
     pending, and then it is required.
  3. Key ORDER is the contract's, and every key is required (llama.cpp emits
     required keys in `properties` order — that is the fence).
  4. execute_structured maps every act family to the result kind the
     consumers already read; a structured sit on a bed's `:b` puts the body on
     exactly `:b` (end to end through parley_turn.resolve_turn).
  5. A stray `[sit on the bed]` in speech is stripped and seats NOBODY.
  6. Stray `*beats*` in speech move to the beat.
  7. An act naming an id the menu does not hold is dropped.
  8. A turn WITHOUT `acts` (the json_object fallback) still runs the bracket
     lane.
  9. A server that refuses the schema gets json_object once more.
 10. ALIASES: the prompt and the grammar speak short aliases (stations
     `s<n>`, doors `d<n>`, places `p<n>`, people `c<n>`, the player `c0`);
     the station aliasing is identical across menu builds for the same room;
     an alias act books the real station and slot; a real id still works on
     the json_object fallback; the furnished room's menu lines got shorter.

The LLM is a fake that captures the request and returns canned JSON.
Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deed_channel_probe
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_session  # noqa: E402
import parley_turn     # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import drama_engine as de    # noqa: E402
from db.ages import is_infant        # noqa: E402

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

# ---------------------------------------------------------------------------
# The stage: the player's keep, two grown souls, a two-place bed and a bench.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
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
ROOM = main.character_locations.get(pid)
check("the player stands in a keep room", bool(ROOM))

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 16 * 365
    except Exception:
        return False


souls = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if _grown(r[2])][:2]
A, B = (s[0] for s in souls)
for _cid in (A, B):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, pid):
    pose_book.release(conn, _cid)
main.parley_stances.clear()
main.parley_poses.clear()

_made = [0]


def furnish(name):
    _made[0] += 1
    aid = f"loc_deedprobe_{_made[0]:02d}"
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": aid, "n": name, "x": float(_made[0]),
         "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": aid})
    return aid


BED = furnish("Probe Bed")
BENCH = furnish("Probe Bench")

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}
npcA = by_id.get(A) or {"id": A, "name": souls[0][1], "roles": [],
                        "role_desc": "someone"}
npcB = by_id.get(B) or {"id": B, "name": souls[1][1], "roles": [],
                        "role_desc": "someone"}
ALL = [player, npcA, npcB]


# ---------------------------------------------------------------------------
# The fake LLM.
# ---------------------------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class BadRequestError(Exception):
    """Named like the OpenAI client's 400 — what llama returns for a schema
    it cannot convert."""


class _Fake:
    def __init__(self, reply, refuse_schema=False):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                if refuse_schema and (kw.get("response_format") or {}).get(
                        "type") == "json_schema":
                    raise BadRequestError("failed to parse grammar")
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye.", beat="", feelings=(), mood=None,
               voice="normal", **extra):
    t = {"thought": "t"}
    t.update({k: v for k, v in extra.items() if k == "reply_to_offer"})
    t.update({"acts": list(acts), "speech": speech, "beat": beat,
              "feelings": list(feelings), "mood": mood, "voice": voice,
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def generate(fake, npc=None, **kw):
    return main.run_dialogue_generation(fake, npc or npcA, [], conn, ALL,
                                        **kw)


# ---------------------------------------------------------------------------
# 1. The response_format is json_schema, the menu's ids its enums.
# ---------------------------------------------------------------------------
fake = _Fake(structured())
generate(fake)
call = fake.calls[-1] if fake.calls else {}
rf = call.get("response_format") or {}
check("1. the dialogue call asks for json_schema",
      rf.get("type") == "json_schema"
      and (rf.get("json_schema") or {}).get("strict") is True
      and (rf.get("json_schema") or {}).get("name") == "turn")
schema = ((rf.get("json_schema") or {}).get("schema")) or {}
variants = (((schema.get("properties") or {}).get("acts") or {})
            .get("items") or {}).get("anyOf") or []


def variant(verb):
    return next((v for v in variants
                 if (v["properties"]["verb"].get("const") == verb)), None)


def enum_of(verb, field="target"):
    v = variant(verb)
    if not v:
        return None
    f = v["properties"].get(field) or {}
    if "enum" in f:
        return f["enum"]
    for alt in f.get("anyOf") or ():
        if "enum" in alt:
            return alt["enum"]
    return None


menu = deed_menu.build_deed_menu(
    conn, npcA, ALL, parley_session.NpcParley([A]),
    locations=main.character_locations,
    dests=main._destinations_for(conn, A))
# Forensics: the schema as sent, beside the job's other scratch.
if os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
    try:
        with open(os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"],
                               "deed_turn_schema.json"), "w",
                  encoding="utf-8") as _sf:
            json.dump(schema, _sf, indent=1)
    except Exception as _sfx:
        print(f"   schema dump skipped: {_sfx}")
for _k, _v in deed_menu.menu_prompt_lines(menu).items():
    print(f"   menu line [{_k}]: {_v.strip()[:400]}")
# The grammar speaks ALIASES; the checks below read them back as real ids.
AL = menu["alias_of"]
REAL = menu["alias"]


def _reals(xs):
    return [REAL.get(x, x) for x in xs or []]


check("1. every grammar station is an alias s<n>, never a real id",
      bool(enum_of("sit"))
      and all(re.fullmatch(r"s\d+", x)
              for x in (enum_of("sit") or []) + (enum_of("lie") or [])))
check("1. stations are numbered s1.. in the stations line's own order",
      [AL.get(st["id"]) for st in menu["stations"]]
      == [f"s{i}" for i in range(1, len(menu["stations"]) + 1)])
sit_ids = _reals(enum_of("sit"))
lie_ids = _reals(enum_of("lie"))
check("1. the bed fans into its two places :a and :b in the sit enum",
      f"{BED}:a" in sit_ids and f"{BED}:b" in sit_ids)
check("1. the bench is a sit station and not a lie station",
      any(s.startswith(BENCH) for s in sit_ids)
      and not any(s.startswith(BENCH) for s in lie_ids)
      and f"{BED}:b" in lie_ids)
check("1. every station id in the grammar is a menu id",
      set(sit_ids) | set(lie_ids)
      <= {s["id"] for s in menu["stations"]})
check("1. the approach enum is the people present (player included, "
      "speaker not), as aliases; the player is c0",
      set(enum_of("approach") or []) == {"c0", AL.get(B)}
      and REAL.get("c0") == pid
      and bool(re.fullmatch(r"c\d+", AL.get(B) or "")))
check("1. door and place enums are the menu's, as aliases",
      (enum_of("door") or []) == [AL[d["id"]] for d in menu["doors"]]
      # Places arrive in main._destinations_for's order, which the probe's
      # own rebuild above need not reproduce (equal-distance ties on a bigger
      # keep): the law is WHICH places, once each, not the order.
      and sorted(enum_of("go") or []) == sorted(AL[p["id"]] for p in menu["places"])
      and all(re.fullmatch(r"d\d+", x) for x in enum_of("door") or [])
      and all(re.fullmatch(r"p\d+", x) for x in enum_of("go") or []))
check("1. the command enum never names the player",
      "c0" not in (enum_of("command") or ["c0"]))
_toward = ((((schema.get("properties") or {}).get("feelings") or {})
            .get("items") or {}).get("properties") or {}).get("toward") or {}
check("1. feelings.toward is 'self' plus the people's aliases",
      set(_toward.get("enum") or []) == {"self", "c0", AL.get(B)})
_fdelta = ((((schema.get("properties") or {}).get("feelings") or {})
            .get("items") or {}).get("properties") or {}).get("delta") or {}
check("1. feelings.delta is an integer held to -1..1 (a heart moves by small "
      "steps; the day's net is held to 25 in dialogue_actions.apply_felt)",
      _fdelta.get("type") == "integer" and _fdelta.get("minimum") == -1
      and _fdelta.get("maximum") == 1)
sysm = next((m["content"] for m in call.get("messages") or []
             if m["role"] == "system"), "")
userm = next((m["content"] for m in call.get("messages") or []
              if m["role"] == "user"), "")
check("1. the prompt shows the SAME station aliases (cached side)",
      deed_menu.id_tag(f"{BED}:b", menu) in sysm
      and deed_menu.id_tag(f"{BED}:b", menu) not in userm)
check("1. the prompt shows the people aliases on the volatile side",
      deed_menu.id_tag(B, menu) in userm
      and deed_menu.id_tag(B, menu) not in sysm)
check("1. the prompt never shows a real menu id",
      f"{BED}:b" not in sysm and f"{BED}:b" not in userm
      and "[id:" not in sysm and "[id:" not in userm
      and all(d["id"] not in sysm + userm for d in menu["doors"]))
check("1. sampler, timeout and max_tokens are unchanged",
      call.get("temperature") == 0.7 and call.get("timeout") == 45.0
      and call.get("max_tokens") == 900)

# ---------------------------------------------------------------------------
# 2. reply_to_offer iff an offer is pending, and then required.
# ---------------------------------------------------------------------------
check("2. no offer pending: no reply_to_offer in the schema",
      "reply_to_offer" not in (schema.get("properties") or {}))
fake2 = _Fake(structured(reply_to_offer="accept"))
generate(fake2, reach_ask={"verb": "hug", "actor_name": player["name"],
                           "actor_cid": pid})
schema2 = (((fake2.calls[-1].get("response_format") or {})
            .get("json_schema") or {}).get("schema")) or {}
check("2. an offer pending: reply_to_offer present and required",
      "reply_to_offer" in (schema2.get("properties") or {})
      and "reply_to_offer" in (schema2.get("required") or [])
      and schema2["properties"]["reply_to_offer"].get("enum")
      == ["accept", "decline"])

# ---------------------------------------------------------------------------
# 3. Key order.
# ---------------------------------------------------------------------------
# change_clothing is gone (clothes-values phase 2): the dress/undress acts.
WANT = ["thought", "acts", "voice", "speech", "beat", "feelings", "mood",
        "leave_room", "new_purpose", "resolve", "order_response",
        "note_to_self"]
check("3. key order is the contract's (ordinary parley)",
      list(schema.get("properties") or {}) == WANT
      and schema.get("required") == WANT)
WANT2 = WANT[:1] + ["reply_to_offer"] + WANT[1:]
check("3. ...reply_to_offer sits between thought and acts",
      list(schema2.get("properties") or {}) == WANT2)
_formal = deed_menu.turn_schema(menu, formal=True)
check("3. a formal sitting adds vote after order_response",
      list(_formal["properties"])
      == WANT[:11] + ["vote"] + WANT[11:])
check("3. every act variant puts `verb` first and requires all its keys",
      all(list(v["properties"])[0] == "verb"
          and v["required"] == list(v["properties"]) for v in variants))
_or_free = schema["properties"]["order_response"]
_or_put = deed_menu.turn_schema(dict(menu, order_put=True))["properties"]["order_response"]
check("3. order_response may be null when no command is put",
      "null" in json.dumps(_or_free))
check("3. ...and is REQUIRED (no null) on the turn a command is put (user 11-08)",
      "null" not in json.dumps(_or_put) and set(_or_put.get("enum") or ()) == {"accept", "refuse", "defer"})
check("3. acts is capped at three",
      schema["properties"]["acts"].get("maxItems") == 3
      and schema["properties"]["feelings"].get("maxItems") == 3)

# ---------------------------------------------------------------------------
# 4. execute_structured: each family to its kind.
# ---------------------------------------------------------------------------
_door = (menu["doors"] or [{}])[0].get("id")
_place = (menu["places"] or [{}])[0].get("id")
# The model's acts speak ALIASES (the grammar allows nothing else).
_aB = AL[B]
acts_all = [
    {"verb": "sit", "target": AL[f"{BED}:b"]},
    {"verb": "stand"},
    {"verb": "approach", "target": _aB},
    {"verb": "withdraw"},
    {"verb": "emote", "do": "nod", "target": "c0"},
    {"verb": "touch", "target": _aB},
    {"verb": "strike", "target": _aB, "do": "slap"},
    {"verb": "offer", "target": _aB, "what": "hug"},
    {"verb": "follow"},
    {"verb": "unfollow"},
    {"verb": "invite", "target": _aB},
    {"verb": "command", "target": _aB, "do": "release", "place": None,
     "who": None, "minutes": None},
    {"verb": "drink"},
    {"verb": "eat"},
    # let_go rides a batch of its own kind, not the offer's: an offer of a
    # hold drops a let_go in the same breath (bugs-1130, user 11-30).
    {"verb": "let_go"},
    {"verb": "farewell"},
]
if _door:
    acts_all.append({"verb": "door", "target": AL[_door], "do": "close"})
if _place:
    acts_all.append({"verb": "go", "target": AL[_place]})
    acts_all.append({"verb": "lead", "target": AL[_place]})
# The executor caps a turn at three acts, as the grammar does: feed them in
# threes and gather every result.
res = []
for i in range(0, len(acts_all), 3):
    res += dax.execute_structured(conn, npcA, {"acts": acts_all[i:i + 3]},
                                  menu, tag="probe")
kinds = [(r.get("verb"), r.get("kind")) for r in res]
print("   kinds:", kinds)
sit_r = next((r for r in res if r.get("verb") == "sit"), {})
check("4. sit -> pose on the exact :b place",
      sit_r.get("kind") == "pose" and sit_r.get("station_id") == f"{BED}:b"
      and sit_r.get("asset_id") == BED and sit_r.get("slot") == "b")
want_kinds = {("stand", "pose"), ("approach", "station"),
              ("withdraw", "station"), ("nod", "emote"),
              ("touch", "contact"), ("slap", "contact"),
              ("hug", "handshake"), ("let_go", "pose_release"),
              ("follow", "follow"), ("invite", "invite"),
              ("command", "command"), ("drink", "consume"),
              ("eat", "consume"), ("farewell", "end")}
if _door:
    want_kinds.add(("close", "door"))
if _place:
    want_kinds |= {("goto", "goto"), ("lead", "lead")}
check("4. every act family lands on its result kind",
      want_kinds <= set(kinds))
check("4. emote at c0 carries the player's real id",
      any(r.get("kind") == "emote" and r.get("target_id") == pid
          for r in res))
if _place:
    check("4. go/lead by alias carry the real place id",
          any(r.get("kind") == "goto" and r.get("target_id") == _place
              for r in res))
check("4. person targets ride as ids, not words",
      all(r.get("target_id") == B for r in res
          if r.get("kind") in ("contact", "handshake", "invite")))
check("4. a strike is violent, a touch is not",
      any(r.get("verb") == "slap" and r.get("violent") for r in res)
      and any(r.get("verb") == "touch" and not r.get("violent")
              for r in res))
# The NPC's cup is HER OWN (act_engine.consume): the act lane feeds her
# rolling tally, and the soul she speaks to is untouched (the 09-26 playtest
# made the player's mother drunk off his cup; the reverse must not happen).
def _cups(cid):
    r = conn.execute("MATCH (c:Character {id: $i}) RETURN "
                     "coalesce(c.drink_cups, 0)", {"i": cid})
    return int(r.get_next()[0]) if r.has_next() else -1
from db import keep_table as _kt_dp, room_items as _ri_dp
_probe_btl = _kt_dp.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=ROOM)
_a0, _b0 = _cups(npcA["id"]), _cups(B)
_dr = dax.execute_structured(conn, npcA, {"acts": [{"verb": "drink"}]},
                             menu, tag="probe")
_ri_dp.destroy_item(conn, _probe_btl)
check("4. an NPC's drink act is executed, not stubbed",
      any(r.get("kind") == "consume" and r.get("ok") for r in _dr))
check("4. ...it counts HER cup, and not the other soul's",
      _cups(npcA["id"]) >= _a0 + 1 and _cups(B) == _b0)
check("4. unfollow releases the tail",
      any(r.get("kind") == "follow" and r.get("value") is False
          for r in res))
if _door:
    check("4. a door act carries its adjoining room, not a phrase",
          any(r.get("kind") == "door" and r.get("act") == "close_door"
              and r.get("door_room_id") for r in res))
fr = dax.execute_structured(conn, npcA, {
    "acts": [], "feelings": [{"toward": _aB, "stat": "trust", "delta": 2},
                             {"toward": "self", "stat": "stress",
                              "delta": 1}],
    "mood": "calm", "voice": "whisper"}, menu, tag="probe")
check("4. feelings -> stat results by id; mood; voice -> sticky whisper",
      any(r["kind"] == "stat" and r.get("target_id") == B and r["ok"]
          for r in fr)
      and any(r["kind"] == "stat" and r["verb"] == "stress" for r in fr)
      and any(r["kind"] == "mood" and r["value"] == "calm" for r in fr)
      and any(r["kind"] == "whisper" and r["value"] is True for r in fr))
check("4. a stat entry's `value` is the delta that LANDED (trust +2 asked "
      "lands +1 at the turn cap, stress +1)",
      any(r["kind"] == "stat" and r["verb"] == "trust" and r["value"] == 1
          for r in fr)
      and any(r["kind"] == "stat" and r["verb"] == "stress"
              and r["value"] == 1 and r.get("self") for r in fr))
fr5 = dax.execute_structured(conn, npcA, {
    "acts": [], "feelings": [{"toward": _aB, "stat": "fear", "delta": 5}]},
    menu, tag="probe")
check("4. a delta past the turn cap lands as 1 (the entry reports the 1)",
      [r["value"] for r in fr5 if r["kind"] == "stat"] == [1])

# ---- 4 end to end: a structured sit on :b, through resolve_turn -----------
for _cid in (A, B):
    pose_book.release(conn, _cid)


def scene_turn(reply, refuse_schema=False):
    sess = parley_session.NpcParley([A, B])
    fake_t = _Fake(reply, refuse_schema=refuse_schema)
    turn = parley_turn.resolve_turn(
        main, conn, fake_t, None, [npcA, npcB], {n["id"]: n for n in
                                                  (npcA, npcB)},
        [npcA, npcB], npcA, {"bid": 10, "interrupt": False, "motive": "x"},
        actor=None, source_text=None, trade_side_effects=False,
        full_brackets=False, sess=sess, tag="probe")
    return turn, fake_t


turn4, _f4 = scene_turn(structured(
    acts=[{"verb": "lie", "target": AL[f"{BED}:b"]}]))
rec4 = pose_book.get(conn, A, de.now_abs(conn)) or {}
check("4. end to end: the body is booked on exactly :b",
      rec4.get("station") == f"{BED}:b" and rec4.get("verb") == "lie")
check("4. ...and the wire pose names :b",
      ((turn4 or {}).get("pose") or {}).get("station_id") == f"{BED}:b")

# ---------------------------------------------------------------------------
# 5. A stray [sit on the bed] in speech seats nobody.
# ---------------------------------------------------------------------------
for _cid in (A, B):
    pose_book.release(conn, _cid)
out5 = generate(_Fake(structured(
    speech="Come, rest a while. [sit on the probe bed] It is late.")))
check("5. the stray bracket is stripped from the words",
      "[" not in (out5[2] or "") and "sit on the" not in (out5[2] or ""))
check("5. ...and logged, never executed (it rides `strays`, not `acts`)",
      ((out5[11] or {}).get("deeds") or {}).get("strays")
      == ["[sit on the probe bed]"]
      and ((out5[11] or {}).get("deeds") or {}).get("acts") == [])
turn5, _f5 = scene_turn(structured(
    speech="Come, rest a while. [sit on the probe bed] It is late."))
rec5 = pose_book.get(conn, A, de.now_abs(conn)) or {}
check("5. end to end: nobody is seated by it",
      not rec5.get("station") and not (turn5 or {}).get("pose"))
check("5. end to end: the words the room hears carry no bracket",
      "[" not in ((turn5 or {}).get("speech") or ""))

# ---------------------------------------------------------------------------
# 6. Stray *beats* move to the beat.
# ---------------------------------------------------------------------------
sp6, bt6, _s6 = dax.structured_hygiene(
    "I would not. *She folds her arms.* Not tonight.", "She frowns.")
check("6. hygiene: the *beat* leaves the speech",
      "*" not in sp6 and "folds her arms" not in sp6
      and sp6.startswith("I would not.") and sp6.endswith("Not tonight."))
check("6. hygiene: ...and is appended to the beat",
      bt6 == "She frowns. She folds her arms.")
out6 = generate(_Fake(structured(
    speech="I would not. *She folds her arms.* Not tonight.",
    beat="She frowns.")))
check("6. through the generator: action = the beat, stray beat included",
      "folds her arms" in (out6[1] or "") and "*" not in (out6[2] or ""))

# ---------------------------------------------------------------------------
# 7. An unknown id is dropped.
# ---------------------------------------------------------------------------
r7 = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "sit", "target": "loc_nowhere:a"},
    {"verb": "approach", "target": "ch_nobody"},
    {"verb": "lie", "target": f"{BENCH}:a"}]}, menu, tag="probe")
check("7. unknown station, unknown person, and a verb the station does not "
      "serve are all dropped", r7 == [])
f7 = dax.execute_structured(conn, npcA, {"acts": [], "feelings": [
    {"toward": "ch_nobody", "stat": "trust", "delta": 3}]}, menu, tag="probe")
check("7. a feeling toward an unknown id is dropped", f7 == [])
r7b = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "sit", "target": "s99"},
    {"verb": "approach", "target": "c99"},
    {"verb": "go", "target": "p99"}]}, menu, tag="probe")
check("7. an unknown ALIAS is dropped like an unknown id", r7b == [])

# ---------------------------------------------------------------------------
# 8. A turn WITHOUT acts keeps the bracket lane.
# ---------------------------------------------------------------------------
for _cid in (A, B):
    pose_book.release(conn, _cid)
OLD = ('{"thought": "", "action": "", "speech": "[sit on the probe bench] '
       'Aye.", "stated_facts": {}, "change_clothing": null, '
       '"whisper": false, "leave_room": false, "order": null}')
out8 = generate(_Fake(OLD))
check("8. no acts: the generator leaves the bracket in the speech for the "
      "fallback lane", "[sit on the probe bench]" in (out8[2] or "")
      and (out8[11] or {}).get("deeds") is None)
turn8, _f8 = scene_turn(OLD)
rec8 = pose_book.get(conn, A, de.now_abs(conn)) or {}
check("8. end to end: the bracket still seats her on the bench",
      str(rec8.get("station") or "").startswith(BENCH))
check("8. ...and the bracket is stripped from the words",
      "[" not in ((turn8 or {}).get("speech") or ""))

# ---------------------------------------------------------------------------
# 9. A refused schema retries once as json_object.
# ---------------------------------------------------------------------------
fake9 = _Fake(OLD, refuse_schema=True)
out9 = generate(fake9)
check("9. schema refused -> one retry as json_object, turn not lost",
      [(c.get("response_format") or {}).get("type") for c in fake9.calls]
      == ["json_schema", "json_object"]
      and "Aye." in (out9[2] or ""))

# ---------------------------------------------------------------------------
# 10. Aliases.
# ---------------------------------------------------------------------------
for _cid in (A, B):
    pose_book.release(conn, _cid)


def _st_alias(m):
    return [(st["id"], m["alias_of"].get(st["id"])) for st in m["stations"]]


# (a) byte-stable: rebuild for the same room and scene after the room's
# occupancy changed (A is booked on :b), and for the other speaker.
_turn10a, _ = scene_turn(structured(
    acts=[{"verb": "sit", "target": AL[f"{BED}:b"]}]))
menu_again = deed_menu.build_deed_menu(
    conn, npcA, ALL, parley_session.NpcParley([A]),
    locations=main.character_locations,
    dests=main._destinations_for(conn, A))
menu_other = deed_menu.build_deed_menu(
    conn, npcB, ALL, parley_session.NpcParley([B]),
    locations=main.character_locations,
    dests=main._destinations_for(conn, B))
_line0 = deed_menu.menu_prompt_lines(menu)["stations"]
check("10a. the stations aliasing is identical across two builds for the "
      "same room and scene (occupancy changed between them)",
      _st_alias(menu) == _st_alias(menu_again)
      and deed_menu.menu_prompt_lines(menu_again)["stations"] == _line0
      and bool(_line0))
check("10a. ...and for the other speaker in the room",
      _st_alias(menu) == _st_alias(menu_other)
      and deed_menu.menu_prompt_lines(menu_other)["stations"] == _line0)
check("10a. the player is c0 for every speaker",
      menu_other["alias"].get("c0") == pid
      and menu_other["alias_of"].get(A) not in (None, "c0"))

# (b) a literal alias act, `s2`, books exactly the real station and slot.
for _cid in (A, B):
    pose_book.release(conn, _cid)
_s2 = REAL.get("s2")
_s2_st = next((st for st in menu["stations"] if st["id"] == _s2), {})
_s2_verb = "sit" if "sit" in (_s2_st.get("verbs") or ()) \
    else ((_s2_st.get("verbs") or ["sit"])[0])
_s2_m = re.match(r"^(.*):([a-c])$", str(_s2))
_s2_base, _s2_slot = (_s2_m.group(1), _s2_m.group(2)) if _s2_m \
    else (_s2, None)
print(f"   s2 = {_s2} ({_s2_st.get('label')}, verb {_s2_verb})")
r10 = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": _s2_verb, "target": "s2"}]}, menu, tag="probe")
check("10b. an alias act {verb, target: s2} resolves to the real station "
      "and its slot",
      bool(_s2) and len(r10) == 1 and r10[0].get("kind") == "pose"
      and r10[0].get("station_id") == _s2
      and r10[0].get("asset_id") == _s2_base
      and r10[0].get("slot") == _s2_slot)
_turn10b, _ = scene_turn(structured(
    acts=[{"verb": _s2_verb, "target": "s2"}]))
rec10 = pose_book.get(conn, A, de.now_abs(conn)) or {}
print(f"   s2 booked: {rec10.get('station')} ({rec10.get('verb')})")
check("10b. end to end: the body is booked on exactly s2's station and slot",
      rec10.get("station") == _s2 and rec10.get("verb") == _s2_verb)

# (c) a REAL id still works on the json_object fallback.
for _cid in (A, B):
    pose_book.release(conn, _cid)
# The feeling steps AWAY from a bound: a world may forge A's opinion of B
# already at +100, where +1 moves nothing (apply_felt "bound", no entry).
_o10c = conn.execute(
    f"MATCH (a:Character {{id:$a}})-[r:{dax._STAT_EDGES['opinion']}]->"
    "(b:Character {id:$b}) RETURN r.score", {"a": A, "b": B})
_d10c = -1 if (_o10c.has_next() and (_o10c.get_next()[0] or 0) >= 100) else 1
r10c = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "sit", "target": f"{BED}:a"},
    {"verb": "approach", "target": B}],
    "feelings": [{"toward": B, "stat": "opinion", "delta": _d10c}]},
    menu, tag="probe")
check("10c. real ids pass through the alias map as themselves",
      any(r.get("kind") == "pose" and r.get("station_id") == f"{BED}:a"
          and r.get("slot") == "a" for r in r10c)
      and any(r.get("kind") == "station" and r.get("target_id") == B
              for r in r10c)
      and any(r.get("kind") == "stat" and r.get("target_id") == B
              for r in r10c))
_turn10c, _f10c = scene_turn(structured(
    acts=[{"verb": "sit", "target": f"{BED}:a"}]), refuse_schema=True)
rec10c = pose_book.get(conn, A, de.now_abs(conn)) or {}
check("10c. end to end on the json_object fallback: a real id seats her on "
      "exactly :a",
      [(c.get("response_format") or {}).get("type") for c in _f10c.calls]
      [-2:] == ["json_schema", "json_object"]
      and rec10c.get("station") == f"{BED}:a")

# (d) the furnished room's menu lines are shorter than the real-id lines
# (the same lines, each alias tag written back as the old `[id: <real>]`).
_new = deed_menu.menu_prompt_lines(menu)
_old = {k: re.sub(r"\[([scdp]\d+)\]",
                  lambda mm: f"[id: {REAL.get(mm.group(1), mm.group(1))}]", v)
        for k, v in _new.items()}
for _k in _new:
    print(f"   line [{_k}]: real-id {len(_old[_k])} chars -> "
          f"alias {len(_new[_k])} chars")
_on, _nn = sum(map(len, _old.values())), sum(map(len, _new.values()))
print(f"   all menu lines: real-id {_on} chars -> alias {_nn} chars "
      f"({len(menu['stations'])} stations, {len(menu['doors'])} doors, "
      f"{len(menu['places'])} places, {len(menu['people'])} people)")
check("10d. the furnished room's prompt lines dropped (stations line and "
      "all four together)",
      len(menu["stations"]) >= 3
      and len(_new["stations"]) < len(_old["stations"]) and _nn < _on)

for _cid in (A, B):
    pose_book.release(conn, _cid)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
