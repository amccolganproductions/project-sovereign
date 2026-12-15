"""
The verb fence (2026-11-10): the acts grammar has a catch-all, and the MENU is
the law on the server.

Measured before the build: the fence works character by character, the static
prompt advertised `gaze` while the grammar held it only beside a window, and the
model's "g"+"aze" became `go` or `give` with an invented sum (10 of 60 replays;
0 of 60 once `gaze` was legal). Under test:

  1. The acts union ends in ONE catch-all ({verb, target}); act_variants itself
     returns only the real variants. `gaze` is offered with no stations; no
     `attempt` variant is offered to the model.
  2. Under the json_schema grammar an act the menu does not offer is DROPPED
     and nothing runs in its place: an unknown verb, a `go` to no offered
     place, a `touch` with no `do` (never defaulted to a touch). A verb that is
     itself an EXPRESSION is taken as that emote.
  3. The held look: a gaze at the one she speaks with is nothing; a gaze at
     "the treeline" is one row, free text; the same gaze again is nothing; a
     gaze at a window station is still the pose.
  4. `new_purpose: false` nulls `resolve` at the unpack (main.dialogue_call);
     the key ABSENT changes nothing; key order puts it just before `resolve`.
  5. The road: a ride-and-talk parley offers no place (no go/lead, no WHERE
     YOUR FEET block), and a rider's `leave_room` or bare `go` is a farewell -
     she stays in the party. The held look is told in YOUR BODY RIGHT NOW.
  6. The static prompt's emote list is EXPRESSIONS, exactly.

No model, no network: the LLM is a fake. Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe verb_fence_probe
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import scene_context   # noqa: E402
import dialogue_actions as dax  # noqa: E402
import dialogue_prompts  # noqa: E402
from db import deed_menu           # noqa: E402
from db import pose_book           # noqa: E402
from db import idle_engine as ie    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn


def verbs_of(variants):
    return [((v.get("properties") or {}).get("verb") or {}).get("const")
            for v in variants]


# ---------------------------------------------------------------------------
# A hand-built menu: the lord (c0) and Ann (c1) in the talk, Bob (c2) standing
# by, a window, one place. Aliases as build_deed_menu gives them.
# ---------------------------------------------------------------------------
MENU = {
    "people": [{"id": "pc", "label": "the one before you"},
               {"id": "ann", "label": "Ann"},
               {"id": "bob", "label": "Bob Smith"}],
    "members": ["pc", "ann"],
    "player_ids": ["pc"],
    "stations": [{"id": "win", "label": "the window", "verbs": ["gaze"],
                  "free": True}],
    "places": [{"id": "hall", "label": "Great Hall"}],
    "names": {"pc": "Lord Probe", "ann": "Ann", "bob": "Bob Smith"},
    "attempt_ctypes": {"pc": ["persuasion"], "ann": ["persuasion"],
                       "bob": ["persuasion"]},
    "purse": 10, "room_id": "probe_room", "speaker_id": "probe_spk",
}
_alias = {"c0": "pc", "c1": "ann", "c2": "bob", "s1": "win", "p1": "hall"}
MENU["alias"] = dict(_alias)
MENU["alias_of"] = {v: k for k, v in _alias.items()}
SPK = {"id": "probe_spk", "name": "Probe Speaker"}


def run(acts, menu=MENU, looks=None, grammar="json_schema"):
    turn = {"acts": acts, "feelings": [], "mood": None, "voice": None}
    if grammar:
        turn["grammar"] = grammar
    return dax.execute_structured(conn, SPK, turn, menu, looks=looks)


def act_rows(res):
    # The rows an act writes (the voice / mood rows are not acts).
    return [r for r in res if r.get("kind") not in ("whisper", "mood", "stat")]


# ===========================================================================
print("\n--- 1. the grammar ---")
sch = deed_menu.turn_schema(MENU)
union = sch["properties"]["acts"]["items"]["anyOf"]
real = deed_menu.act_variants(MENU)
check("1a. the acts union ends in the one catch-all",
      union[-1] == deed_menu.CATCH_ALL_ACT
      and sum(1 for v in union if v == deed_menu.CATCH_ALL_ACT) == 1,
      json.dumps(union[-1]))
check("1b. the catch-all is {verb <=24} and nothing else (a second key would swallow real acts)",
      deed_menu.CATCH_ALL_ACT["required"] == ["verb"]
      and list(deed_menu.CATCH_ALL_ACT["properties"]) == ["verb"]
      and deed_menu.CATCH_ALL_ACT["additionalProperties"] is False
      and deed_menu.CATCH_ALL_ACT["properties"]["verb"].get("maxLength") == 24)
check("1c. act_variants does NOT hold the catch-all (every variant has a const verb)",
      all(verbs_of(real)) and deed_menu.CATCH_ALL_ACT not in real,
      str(verbs_of(real)))
_bare = {"people": [], "members": [], "stations": [], "places": []}
_gz = [v for v in deed_menu.act_variants(_bare)
       if v["properties"]["verb"].get("const") == "gaze"]
check("1d. gaze is offered with NO stations, target free words up to 60",
      len(_gz) == 1 and _gz[0]["properties"]["target"] == {"type": "string",
                                                           "maxLength": 60},
      str(_gz))
check("1e. no attempt variant reaches the model's grammar",
      "attempt" not in verbs_of(real)
      and "attempt" not in verbs_of(union[:-1]))
check("1f. gaze left the station-gated pose loop (one gaze variant, beside a window too)",
      verbs_of(real).count("gaze") == 1)
_em = next(v for v in real if v["properties"]["verb"].get("const") == "emote")
check("1g. the emote enum is EXPRESSIONS, in order",
      _em["properties"]["do"]["enum"] == list(dax.EXPRESSIONS))
_keys = list(sch["properties"])
check("1h. new_purpose is a boolean immediately before resolve",
      "new_purpose" in _keys
      and _keys.index("new_purpose") + 1 == _keys.index("resolve")
      and sch["properties"]["new_purpose"] == {"type": "boolean"}
      and sch["required"] == _keys, str(_keys))

# ===========================================================================
print("\n--- 2. the menu is the law on the server ---")
res = run([{"verb": "dance_a_jig", "target": "c1"}])
check("2a. an unknown verb is dropped and nothing runs in its place",
      act_rows(res) == [], str(res))
_nogo = dict(MENU, places=[])
res = run([{"verb": "go", "target": "p1"}], menu=_nogo)
check("2b. a `go` to a place this turn does not offer is dropped",
      act_rows(res) == [], str(res))
res = run([{"verb": "go", "target": "p1"}])
check("2b'. ...while an offered `go` still runs",
      any(r.get("kind") == "goto" and r.get("target_id") == "hall"
          for r in res), str(res))
res = run([{"verb": "touch", "target": "c1"}])
check("2c. a `touch` with no `do` (the catch-all's bare shape) is dropped, "
      "never defaulted to a touch", act_rows(res) == [], str(res))
res = run([{"verb": "give", "target": "c0"}])
check("2c'. a `give` with no amount is dropped (no invented sum)",
      act_rows(res) == [], str(res))
res = run([{"verb": "nod", "target": "c1"}])
check("2d. a verb that is an EXPRESSION becomes that emote, aimed at its person",
      len(act_rows(res)) == 1 and res[0].get("kind") == "emote"
      and res[0].get("verb") == "nod" and res[0].get("target_id") == "ann",
      str(res))
res = run([{"verb": "shrug", "target": "the treeline"}])
check("2d'. ...and aimed at nobody when its target is no person offered",
      len(act_rows(res)) == 1 and res[0].get("verb") == "shrug"
      and res[0].get("target_id") is None, str(res))
res = run([{"verb": "attempt", "target": "c0", "ctype": "persuasion",
            "stake": "small", "amount": None}])
check("2e. a stray `attempt` from the model is dropped",
      act_rows(res) == [], str(res))
res = run([{"verb": "farewell", "target": None},
           {"verb": "stand", "target": None}])
check("2e'. a bare deed written through the catch-all (target null) still runs",
      any(r.get("kind") == "end" for r in res)
      and any(r.get("kind") == "pose" and r.get("verb") == "stand"
              for r in res), str(res))
res = run([{"verb": "farewell", "target": "c1"}])
check("2e''. ...but a bare deed aimed at someone is no deed the menu offers",
      act_rows(res) == [], str(res))
res = run([{"verb": "touch", "target": "c1"}], grammar=None)
check("2f. the json_object fallback (no grammar key) keeps today's habits "
      "(a bare touch is a touch there)",
      any(r.get("kind") == "contact" and r.get("verb") == "touch"
          for r in res), str(res))

# ===========================================================================
print("\n--- 3. the held look ---")
# A talk of TWO (the speaker and Ann): only there do her eyes have a default.
PAIR = dict(MENU, members=["ann"])
# Among three or more (MENU: the lord and Ann with her) there is no default:
# fixing her eyes on ONE of them is a deliberate look, said once, then held.
_GL = {}
res = run([{"verb": "gaze", "target": "c1"}], looks=_GL, menu=MENU)
_r = act_rows(res)
check("3A. among three, a gaze at one member is ONE row and is held",
      len(_r) == 1 and _r[0].get("target_id") == "ann"
      and _r[0].get("free") is False and "probe_spk" in _GL, str(res))
res = run([{"verb": "gaze", "target": "c1"}], looks=_GL, menu=MENU)
check("3B. ...and the same gaze again is nothing", act_rows(res) == [], str(res))
res = run([{"verb": "gaze", "target": "Dunmere"}], looks={}, menu=dict(
    MENU, names=dict(MENU["names"], ann="Ann of Dunmere")))
check("3C. the place a soul is OF never names her (a look at 'Dunmere' is words)",
      [r.get("free") for r in act_rows(res)] == [True], str(res))
LOOKS = {}
res = run([{"verb": "gaze", "target": "c1"}], looks=LOOKS, menu=PAIR)
check("3a. a gaze at the one she speaks with (the default) is nothing",
      act_rows(res) == [] and "probe_spk" not in LOOKS, str(res))
res = run([{"verb": "gaze", "target": "the treeline"}], looks=LOOKS, menu=PAIR)
_r = act_rows(res)
check("3b. a gaze at 'the treeline' is ONE row, an emote with free text",
      len(_r) == 1 and _r[0].get("verb") == "gaze"
      and _r[0].get("kind") == "emote" and _r[0].get("free") is True
      and _r[0].get("target") == "the treeline"
      and _r[0].get("target_id") is None and _r[0].get("value") == "gaze",
      str(res))
check("3b'. ...and the look is held", (LOOKS.get("probe_spk") or {}).get(
    "label") == "the treeline", str(LOOKS))
res = run([{"verb": "gaze", "target": "The Treeline"}], looks=LOOKS, menu=PAIR)
check("3c. the same gaze again (the held target) is nothing",
      act_rows(res) == [], str(res))
res = run([{"verb": "gaze", "target": "Bob"}], looks=LOOKS, menu=PAIR)
_r = act_rows(res)
check("3d. a gaze at a bystander by name moves the look to him (one row, a person)",
      len(_r) == 1 and _r[0].get("target_id") == "bob"
      and _r[0].get("free") is False, str(res))
res = run([{"verb": "gaze", "target": "c1"}], looks=LOOKS, menu=PAIR)
_r = act_rows(res)
check("3e. a gaze back at the talk returns the eyes home, said once",
      len(_r) == 1 and _r[0].get("target_id") == "ann"
      and "probe_spk" not in LOOKS, str(res))
res = run([{"verb": "gaze", "target": "c1"}], looks=LOOKS, menu=PAIR)
check("3e'. ...and once home, the same gaze is nothing again",
      act_rows(res) == [], str(res))
res = run([{"verb": "gaze", "target": "the treeline"},
           {"verb": "face", "do": "toward", "target": "c1"}], looks=LOOKS, menu=PAIR)
check("3f. a `face` brings the eyes home",
      "probe_spk" not in LOOKS, str(LOOKS))
res = run([{"verb": "gaze", "target": "s1"}], looks=LOOKS, menu=PAIR)
check("3g. a gaze at a window station is still the pose (she steps to it)",
      any(r.get("kind") == "pose" and r.get("verb") == "gaze"
          and r.get("station_id") == "win" for r in res), str(res))
res = run([{"verb": "gaze", "target": "the window"}], looks={})
check("3h. ...by its name too", any(r.get("kind") == "pose"
                                   and r.get("station_id") == "win"
                                   for r in res), str(res))
_amb = dict(MENU, people=MENU["people"] + [{"id": "jane",
                                             "label": "Jane Smith"}],
            names=dict(MENU["names"], jane="Jane Smith"))
_g = dax.resolve_gaze("Smith", _amb)
check("3i. an ambiguous name (two Smiths) is plain words",
      _g is not None and _g["kind"] == "words", str(_g))
_g = dax.resolve_gaze("Jane", _amb)
check("3i'. ...while one clear match is that person",
      _g is not None and _g["kind"] == "person" and _g["id"] == "jane", str(_g))
_g = dax.resolve_gaze("x" * 90 + "\x07", MENU)
check("3j. control characters stripped, kept to 60 characters",
      _g is not None and len(_g["text"]) == 60 and "\x07" not in _g["text"])

# ===========================================================================
print("\n--- 4. new_purpose gates resolve at the unpack ---")


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, *replies):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()

    def prompt_text(self):
        return "\n".join(str(m.get("content") or "")
                         for c in self.calls
                         for m in c.get("messages") or [])


def _turn(**extra):
    t = {"thought": "t", "acts": [], "voice": "normal", "speech": "Aye.",
         "beat": "", "feelings": [], "mood": None, "leave_room": False}
    t.update(extra)
    t.setdefault("resolve", {"place": "Great Hall", "minutes": 60,
                             "because": "to wait"})
    t.update({"order_response": None, "note_to_self": None})
    return t


def _call(reply):
    plan = main.DialoguePlan(
        LS="the lord", _deed_menu=None, _formal=False, _ring_slot=0,
        full_prompt_for_log="", lane="background",
        npc={"id": "probe_spk", "name": "Probe Speaker", "roles": []},
        system_prompt="s", think_budget=0, user_prompt="u")
    out = main.dialogue_call(_Fake(reply), plan)
    return out[-1] if isinstance(out[-1], dict) else {}


_w = _call(_turn(new_purpose=False))
check("4a. new_purpose false: resolve is null", _w.get("resolve") is None,
      str(_w))
_w = _call(_turn(new_purpose=True))
check("4b. new_purpose true: resolve stands",
      (_w.get("resolve") or {}).get("place") == "Great Hall", str(_w))
_w = _call(_turn())
check("4c. the key ABSENT changes nothing (resolve stands)",
      (_w.get("resolve") or {}).get("place") == "Great Hall", str(_w))
_t = {"resolve": {"place": "x"}, "new_purpose": "false"}
deed_menu.apply_gates(_t)
check("4d. only the boolean false gates (a string is not an answer)",
      _t["resolve"] == {"place": "x"})

# --- 4h. the heart key: a small model's own, never the big models' ---------
import llama_launch  # noqa: E402
import dialogue_prompts as _dp_h  # noqa: E402
check("4e. no heart key in a plain menu's schema (the 26B / 31B never see it)",
      "heart" not in _keys)
_hk = list(deed_menu.turn_schema(dict(MENU, heart_key=True))["properties"])
check("4f. a heart_key menu gets `heart` immediately before feelings, three steps",
      "heart" in _hk and _hk.index("heart") + 1 == _hk.index("feelings")
      and deed_menu.turn_schema(dict(MENU, heart_key=True))["properties"]["heart"]["enum"]
      == list(deed_menu.HEART_STEPS), str(_hk))
_f = [{"toward": "c1", "stat": "opinion", "delta": 1}]
for _step, _want in (("unmoved", []), ("stirred but unchanged", []), ("changed", _f)):
    _t = {"heart": _step, "feelings": list(_f)}
    deed_menu.apply_gates(_t)
    check(f"4g. heart '{_step}': feelings {'stand' if _want else 'are emptied'}",
          _t["feelings"] == _want, str(_t))
_t = {"feelings": list(_f)}
deed_menu.apply_gates(_t)
check("4h. the heart key ABSENT changes nothing (feelings stand)", _t["feelings"] == _f)
check("4i. only the small model is flagged: e4b yes, 26b no, nothing else on trial is",
      llama_launch.MODELS["e4b"].get("heart_key") is True
      and not llama_launch.MODELS["26b"].get("heart_key")
      and [m for m, v in llama_launch.MODELS.items() if v.get("heart_key")] == ["e4b"])
_blk = _dp_h.with_heart_key(_dp_h.DLG_STATIC_SCHEMA)
check("4j. the prompt line sits right before \"feelings\", once, and only when asked",
      _dp_h.DLG_HEART_KEY_LINE not in _dp_h.DLG_STATIC_SCHEMA
      and _blk.count(_dp_h.DLG_HEART_KEY_LINE) == 1
      and (_dp_h.DLG_HEART_KEY_LINE + _dp_h.DLG_HEART_KEY_ANCHOR) in _blk
      and _dp_h.with_heart_key(_blk) == _blk)
check("4k. the prompt's three steps are the grammar's three steps",
      " | ".join(deed_menu.HEART_STEPS) in _dp_h.DLG_HEART_KEY_LINE)

# ===========================================================================
print("\n--- 5. the road ---")
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("5-. the player stands in a room", bool(ROOM))
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _is_grown(dob):
    try:
        return (_today - dob).days >= 20 * 365
    except Exception:
        return False


_grown = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _is_grown(r[2])]
A = _grown[0][0]
move_engine._write_both(A, ROOM)
pose_book.release(conn, A)
player, npcs = main.fetch_characters(conn)
npcA = next((n for n in npcs if n["id"] == A),
            {"id": A, "name": _grown[0][1], "roles": [], "role_desc": "someone"})
ALL = [player, npcA]

_orig_bsc = scene_context.build_scene_context


def _road_scene(*a, **k):
    s = _orig_bsc(*a, **k)
    s["road_role"] = "column"
    s["journey"] = {"to_name": "Probe Town", "from_name": "Home", "day": 1,
                    "days": 2}
    return s


def reset_talk():
    ie.clear_held_poses()
    main.character_locations[A] = ROOM
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, A}
    main.turns_since_last_speech = {A: 0}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Ride with me a while.")]
    main.witnessed_history = {}
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    main.parley_looks.clear()


def road_turn(fake):
    return parley_turn.resolve_turn(
        main, conn, fake, player, [npcA], {A: npcA}, ALL, npcA,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Ride with me.", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe")


def _act_verbs(fake):
    _rf = (fake.calls[0].get("response_format") or {}) if fake.calls else {}
    _sch = ((_rf.get("json_schema") or {}).get("schema") or {})
    return verbs_of(((_sch.get("properties") or {}).get("acts") or {})
                    .get("items", {}).get("anyOf", [])[:-1])


import dialogue_dynamic_prompts as ddp  # noqa: E402
_FEET = (ddp.DYN_FEET_GO_OR_LEAD, ddp.DYN_FEET_LEAD_ONLY,
         ddp.DYN_FEET_OTHER_ROOMS)

# The control: the same room, NOT on the road, offers places.
reset_talk()
f0 = _Fake(_turn(resolve=None, new_purpose=False))
road_turn(f0)
_vs0 = _act_verbs(f0)
check("5-. control: off the road the same room offers `go` and the feet block",
      "go" in _vs0 and any(x in f0.prompt_text() for x in _FEET), str(_vs0))

scene_context.build_scene_context = _road_scene
try:
    reset_talk()
    main.parley_looks[A] = {"key": ("words", "the treeline"),
                            "label": "the treeline", "room": ROOM}
    f = _Fake(_turn(leave_room=True, resolve=None, new_purpose=False))
    t = road_turn(f)
    _vs = _act_verbs(f)
    check("5a. the road menu offers no go and no lead (no place)",
          bool(_vs) and "go" not in _vs and "lead" not in _vs, str(_vs))
    _pt = f.prompt_text()
    check("5b. ...and the prompt prints no WHERE YOUR FEET CAN TAKE YOU block",
          bool(_pt) and not any(x in _pt for x in _FEET))
    check("5c. a road `leave_room` keeps the rider in the party",
          A in main.active_parley_members
          and not any(e.get("kind") == "left" and e.get("cid") == A
                      for e in (t.get("roster_events") or [])),
          str(t.get("roster_events")))
    check("5d. ...and is a farewell (the talk ends)",
          bool(t.get("end_parley_requested")), str(t.get("leave_room")))
    check("5e. ...and she was walked nowhere",
          main.character_locations.get(A) == ROOM and not t.get("goto"))
    check("5f. a held look is told in YOUR BODY RIGHT NOW",
          "Your eyes rest on the treeline." in _pt)

    reset_talk()
    f = _Fake(_turn(acts=[{"verb": "go", "target": "p1"}], resolve=None,
                    new_purpose=False))
    t = road_turn(f)
    check("5g. a road bare `go` keeps the rider too, and is a farewell",
          A in main.active_parley_members
          and bool(t.get("end_parley_requested"))
          and main.character_locations.get(A) == ROOM
          and not any((r or {}).get("kind") == "goto"
                      for r in t.get("actions") or []),
          str((t.get("actions"), t.get("roster_events"))))
finally:
    scene_context.build_scene_context = _orig_bsc
    main.parley_looks.clear()

# --- 5h-5j. G#10: road_held fences holds & stand on the riding column (P2.1c) ---
import travel_api as _ta_vf  # noqa: E402
from db import drama_engine as _de_vf  # noqa: E402
_ta_vf.ensure_column(conn)
_col_room = _ta_vf.COLUMN_ROOM_ID
_prev_p, _prev_a = main.character_locations.get(pid), main.character_locations.get(A)
_prev_members = set(main.active_parley_members)
try:
    ie.clear_held_poses()
    main.character_locations[pid] = _col_room
    main.character_locations[A] = _col_room
    main.active_parley_members = {pid, A}
    _col_menu = deed_menu.build_deed_menu(
        conn, npcA, ALL, locations=main.character_locations, room_id=_col_room)
    _col_vs = verbs_of(deed_menu.act_variants(_col_menu))
    check("5h. on the column, road_held puts every person in no_hold",
          _col_menu.get("road_held") is True
          and pid in (_col_menu.get("no_hold") or ()),
          str((_col_menu.get("road_held"), _col_menu.get("no_hold"))))
    check("5i. on the column, no hold verb (offer/approach/place/bite) and no stand on menu",
          not ({"offer", "approach", "place", "bite", "stand"} & set(_col_vs)),
          str(_col_vs))
    _now_vf = _de_vf.now_abs(conn)
    _out1 = {}
    _b1, _e1, _ba1, _r1, _c1, _v1, _l1 = main._execute_player_tokens(
        conn, player, [npcA],
        [{"verb": "offer", "what": "embrace", "target_cid": A}],
        _now_vf, out=_out1)
    _out2 = {}
    _b2, _e2, _ba2, _r2, _c2, _v2, _l2 = main._execute_player_tokens(
        conn, player, [npcA],
        [{"verb": "hold_hands", "target_cid": A}],
        _now_vf, out=_out2)
    check("5j. player hold tokens on the column are refused (impossible, no reach, no hold)",
          _r1 is None and _r2 is None
          and any(v.get("verb") == "embrace" and v.get("outcome") == "impossible"
                  for v in _v1)
          and any(v.get("verb") == "hold_hands" and v.get("outcome") == "impossible"
                  for v in _v2)
          and ie.pose_of(pid) is None,
          str((_r1, _v1, _r2, _v2)))
finally:
    main.character_locations[pid] = _prev_p
    main.character_locations[A] = _prev_a
    main.active_parley_members = _prev_members

# ===========================================================================
print("\n--- 6. the static prompt lists the expressions ---")
_m = re.search(r"Passing Expression: 'emote' with do = one of: ([^;]+);",
               dialogue_prompts.DLG_STATIC_SCHEMA_HEAD)
_listed = [w.strip() for w in _m.group(1).split("|")] if _m else []
check("6a. the static prompt's emote list equals EXPRESSIONS exactly",
      tuple(_listed) == dax.EXPRESSIONS, str(_listed))
check("6b. the static prompt offers no `attempt` to the model",
      "'attempt'" not in dialogue_prompts.DLG_STATIC_SCHEMA_HEAD)
check("6c. gaze is its own deed line, out of the station pose line",
      "'warm' | 'work': target = station" in
      dialogue_prompts.DLG_STATIC_SCHEMA_HEAD
      and "  * 'gaze': a long, deliberate look" in
      dialogue_prompts.DLG_STATIC_SCHEMA_HEAD)
check("6d. the schema block names new_purpose right before resolve",
      re.search(r'"new_purpose": <boolean[^\n]*\n  "resolve"',
                dialogue_prompts.DLG_STATIC_SCHEMA_HEAD) is not None)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
