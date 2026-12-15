"""The idle-brain epic's probe — grows with the milestones.

M1/M2 pins (the brain): the enriched decide context is whole — identity
(sex, age, marriage), the soul sheet's conscience lines, the room by name,
and an eyes-and-heart beside_you where unmet souls are DESCRIBED FIGURES,
never leaked names. The KV split's static half carries no persona.

Run with the game server STOPPED, on a world COPY:
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 talk_scene_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import probe_fixtures  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
# These checks test the busy-keep QUEUE (idle_engine.DEFER_BUSY_SCENES True =
# queue the scene, 2026-10-17): run them with the switch on.
ie.DEFER_BUSY_SCENES = True
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)
# bf1107 B-LOOP-3: orientation is not what this probe tests (romance_loop_probe has it)
conn.execute("MATCH (c:Character) SET c.sexuality = 'Bisexual'")
# ... and the same act at the same person is made once a game DAY now (B-LOOP-2): this probe repeats
# it many times in one day, so each _execute starts with a clean ledger.
from db import idle_engine as _ie_fx  # noqa: E402
_ex_fx = _ie_fx._execute


def _ex_fresh(*a, **k):
    try:
        conn.execute("MATCH (x:Decision) WHERE x.kind IN ['flirted', 'sought_intimacy'] DETACH DELETE x")
    except Exception:
        pass
    return _ex_fx(*a, **k)


_ie_fx._execute = _ex_fresh

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


fort, _staff = pick_fort(conn)
assert fort, "no staffed fort with plan rooms found"
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
assert prow, "no player in this world"
player_id = prow[0][0]

roster = de._load_roster(conn, fort)
now_min = (de.now_abs(conn) // 1440) * 1440 + 11 * 60  # mid-morning, awake

# Place a handful of souls in one believable room (the first member's own
# schedule room) so the snapshot has co-present souls to render.
subject = next((m for m in roster if not m["is_placeholder"]), None)
assert subject, "no enriched soul on the roster"
room = ie._schedule_room(conn, fort, subject["cid"], subject, now_min)
assert room, "the schedule oracle placed nobody"
locations = {}
for m in roster[:10]:
    locations[m["cid"]] = room
locations[player_id] = room

ctx = ie._snapshot_context(conn, fort, subject, roster, locations,
                           player_id, now_min)

# --- M1: the context is whole ---------------------------------------------
NEW_KEYS = ("sex", "age", "room_name", "wed_line", "dislikes", "wound",
            "never_would", "piety_word", "duty_binds", "is_noble",
            "military_strength", "health")
missing = [k for k in NEW_KEYS if k not in ctx]
check("the enriched context carries every new key", not missing,
      f"missing: {missing}")
check("the room has a name in the soul's eyes",
      ctx.get("room_name") is None or isinstance(ctx["room_name"], str))
check("age is a real number, not the old default-30 shrug",
      isinstance(ctx.get("age"), int) and ctx["age"] > 0)

co = [p for p in ctx["co_present"] if not p.get("is_player")]
check("co-present souls carry eyes-and-heart fields",
      co and all(("shown" in p and "tags" in p and "stranger" in p)
                 for p in co),
      f"co={len(co)}")

# Any soul rendered a stranger must be a described figure, not a name.
leaks = [p for p in co
         if p["stranger"] and p["name"] and p["name"].lower() in
         (p.get("shown") or "").lower()]
check("a stranger's true name never leaks into their shown figure",
      not leaks, f"leaked: {[p['name'] for p in leaks][:3]}")

lines = ie._beside_lines(ctx)
check("beside_you renders as lines", isinstance(lines, list) and
      all(isinstance(s, str) and s for s in lines))
print("  beside_you sample:")
for s in lines[:5]:
    print(f"    - {s[:110]}")

# --- M2: the KV split's static half is persona-free -----------------------
static = ie.IDLE_STATIC_RULES + ie.IDLE_STATIC_SCHEMA
check("the static prefix never names this soul",
      subject["name"] not in static and (ctx.get("room_name") or "@@") not in static)
# Idle v2 (2026-10-06): begin_courtship / begin_scheme are per-soul choices
# now (the shared prefix is byte-identical for every soul), so "STARTS A LONG
# ARC" left the static text on purpose. The same protection - the model is
# told what a choice DOES, not only how it feels - is pinned at both ends:
# the shared prefix teaches what each choice truly does, and the per-soul
# tail teaches what a courtship / a scheme commits her to.
from db import idle_render as _ir  # noqa: E402
_tail = "\n".join(_ir._tail({"age": 30, "grudge": {"cid": "x"}}, "", "", ""))
check("the static prefix teaches mechanics, not only flavour",
      "what each truly does" in static and "binds" in static
      and "learn more of a person" in static
      and "STARTS A LONG COURTSHIP" in _tail
      and "multi-day scheme" in _tail,  # was "STARTS A SCHEME"; reworded 2026-11-10 (prompt shortening)
      f"tail={_tail[:200]!r}")

# --- M0: a demoted intent tells no lies -----------------------------------
check("the canned 'demoted intent' first-person memory is gone (the ledger keeps the want)",
      not hasattr(ie, "_demoted_memory"))
check("a demoted seek is a ledger row: the want, outcome 'did not come to pass'",
      ie._outcome_words("brood", "seek_person") == "did not come to pass"
      and ie._target_label({"name": "Aldith"}) == "Aldith")
check("a demoted courtship at the lord stays nameless: 'the lord'",
      ie._target_label({"is_player": True, "name": "Hugh"}) == "the lord")

# --- M0: hunts refuse people who live beyond this keep --------------------
ghost = "cid_probe_ghost_afar"
probe_fixtures.create_cypher(conn,
    "CREATE (c:Character {id: $id, name: 'Ghost Of Elsewhere', "
    "is_dead: false})", {"id": ghost})
res = ie._begin_search(conn, fort, subject["cid"], subject["name"],
                       {"cid": ghost, "name": "Ghost Of Elsewhere"},
                       {"opening": None}, locations, roster, player_id,
                       [], now_min)
check("a seek at someone of another keep refuses without a hunt",
      res == "seek:not_here", f"got {res}")
check("...and leaves no live search behind",
      subject["cid"] not in ie.active_searchers())

# --- M3: talk is a scene, deferrals are honest ----------------------------
from db import npc_scene  # noqa: E402

now2 = now_min + 30
other_m = next((m for m in roster
                if m["cid"] != subject["cid"] and not m["is_placeholder"]),
               None)
assert other_m, "no second enriched soul"

# (1) The partner left during the think: brood, with the truthful memory.
locations[other_m["cid"]] = room + "_elsewhere"
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [],
                               "arc": None, "grudge": None, "flame": None,
                               "player_grudge": False},
                  {"intent": "talk",
                   "target": {"cid": other_m["cid"], "name": other_m["name"]},
                   "doing": f"{subject['name']} falls into talk with "
                            f"{other_m['name']}.",
                   "again_min": 30},
                  locations, player_id, [])
check("a talk whose partner had gone broods instead of lying",
      res == "brood", f"got {res}")
# Read the memory THIS act wrote, by its own id — "the newest short_term
# memory" is a different thing on a world that has been played, where a
# witnessed parley transcript sits at a later stamp than the plan note and
# the check failed on nobody's mistake.
_bnow = ie.de.now_abs(conn)
_bmem_id = (f"mem_will_{subject['cid']}_"
            f"{ie.de.date_of_abs(_bnow).toordinal()}_{_bnow % 1440}")
mem = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
           {"id": _bmem_id})
from db import decisions as _dec_ts  # noqa: E402
_led = _dec_ts.recent(conn, subject["cid"], limit=20, days=30)
check("...and the LEDGER keeps the want ('talked with', did not come to pass), never the act",
      any("talked with" in x and other_m["name"] in x and "did not come to pass" in x
          for x in _led) and not mem,
      f"ledger: {_led[:2]} memory: {mem[0][0] if mem else None}")

# (2) A live scene QUEUES the talk - filed as decided, no retry, no urge.
locations[other_m["cid"]] = room
ie._notes.pop(subject["cid"], None)
npc_scene._scene = {"stub": True}
# A queue needs a voice: the free slot's own gate (a realm with a voice and
# both souls written) is taken BEFORE queueing - a voiceless realm does not
# queue (it takes the site's ordinary non-busy outcome).
_rhv_q = ie._realm_has_voice
ie._realm_has_voice = lambda: True
try:
    res = ie._execute(conn, fort, {"cid": subject["cid"],
                                   "name": subject["name"],
                                   "room": room, "co_present": [],
                                   "arc": None, "grudge": None, "flame": None,
                                   "player_grudge": False},
                      {"intent": "talk",
                       "target": {"cid": other_m["cid"],
                                  "name": other_m["name"]},
                       "doing": "irrelevant", "again_min": 240},
                      locations, player_id, [])
finally:
    ie._realm_has_voice = _rhv_q
npc_scene._scene = None
n = ie._notes.get(subject["cid"]) or {}
_pq = n.get("pending_scene") or {}
check("a talk while the keep already converses is QUEUED, not denied",
      res == "talk:queued" and _pq.get("kind") == "talk"
      and _pq.get("t_cid") == other_m["cid"] and _pq.get("tone") == "talk",
      f"got {res} rec={_pq}")
check("...no urge bump and no five-minute retry: the 240-min rest is never "
      "charged either, because nothing has happened yet",
      n.get("urge", 0) == 0 and n.get("next_after", 0) <= ie.de.now_abs(conn),
      f"note={n}")
ie._notes.pop(subject["cid"], None)

# (3) NO_LLM + a placeholder partner: canned colour still carries the hour.
thin = next((m for m in roster
             if m["is_placeholder"] and m["cid"] != subject["cid"]), None)
if thin:
    locations[thin["cid"]] = room
    ie._notes.pop(subject["cid"], None)
    res = ie._execute(conn, fort,
                      {"cid": subject["cid"], "name": subject["name"],
                       "room": room, "co_present": [],
                       "arc": None, "grudge": None, "flame": None,
                       "player_grudge": False},
                      {"intent": "talk",
                       "target": {"cid": thin["cid"], "name": thin["name"]},
                       "doing": "x", "again_min": 30},
                      locations, player_id, [])
    # THE CANNED FALLBACK IS GONE (2026-09-03). mechanical_chats returns
    # nothing now, so a soul with no real partner to speak to broods instead
    # of trading weather lines: "I'm happy to remove the colour lines and
    # leave it up to the idle engine to start a conversation when you walk
    # into a room. It will get old quickly otherwise."
    check("a partner too thin to speak now broods, not canned colour",
          res == "brood", f"got {res}")
else:
    check("a partner too thin to speak now broods, not canned colour",
          True)  # no placeholder on this roster — nothing to pin

# --- M4: tones, budgets, the spoken opening stored ------------------------
opened = npc_scene.open_scene(conn, fort,
                              {"cid": subject["cid"],
                               "name": subject["name"]},
                              {"cid": other_m["cid"],
                               "name": other_m["name"]},
                              room, now2, opening="Well met, neighbor.",
                              reason="probe", tone="talk")
sc = npc_scene.live()
check("a toned talk opens with a 4-turn budget and both directives",
      opened and sc and sc.get("max_turns") == 4
      and set(sc.get("tone_extra") or {}) ==
      {subject["cid"], other_m["cid"]},
      f"opened={opened}")
check("...and the staged opening is stored to be SPOKEN",
      bool(sc and sc.get("opening") == "Well met, neighbor."))
npc_scene.close("probe done")
check("closing a scene puts both souls on cooldown",
      (ie._notes.get(subject["cid"]) or {}).get("next_after", 0) > 0
      and (ie._notes.get(other_m["cid"]) or {}).get("next_after", 0) > 0)

# --- M3: the ambient gate is gone — neutral pairs pass the time -----------
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_n1', name: 'Probe Neut One', "
             "is_dead: false})")
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_n2', name: 'Probe Neut Two', "
             "is_dead: false})")
pairm = [{"cid": "probe_n1", "name": "Probe Neut One",
          "is_placeholder": False},
         {"cid": "probe_n2", "name": "Probe Neut Two",
          "is_placeholder": False}]
chats = de.mechanical_chats(conn, fort,
                            {"probe_n1": room, "probe_n2": room},
                            pairm, now2 + 7)
# THE MECHANICAL CHANNEL IS SILENT NOW. This once guarded the opposite bug —
# an "ambient gate" that let only souls with an existing bond speak, leaving
# neutral pairs mute. The gate is still gone; what replaced canned colour is
# the idle engine opening a REAL scene (npc_scene.open_scene, covered by M2
# above). A room is quiet unless two souls are genuinely talking.
check("the mechanical channel says nothing at all now",
      not chats, f"chats={len(chats or [])}")

# --- M5: meeting strangers -------------------------------------------------
# (1) The resolver: descriptors resolve, hidden names never do, ambiguity is
# no one.
rctx = {"co_present": [
    {"cid": "s1", "name": "Aldith Weaver", "stranger": True,
     "shown": "A young woman — willow-built, fair-haired"},
    {"cid": "k1", "name": "Godwin Smith", "stranger": False,
     "shown": "Godwin Smith"},
], "people": [], "people_afar": [], "grudge": None, "flame": None,
    "player_name": "Count Alric of Harrow"}
t, unres = ie._resolve_target(rctx, "the young woman")
check("a described figure resolves to the stranger",
      t is not None and t.get("cid") == "s1", f"got {t}")
t, unres = ie._resolve_target(rctx, "Aldith Weaver")
check("a lucky guess at a stranger's hidden name never resolves",
      t is None and unres, f"got {t}")
rctx["co_present"].append({"cid": "s2", "name": "Mildryth Baker",
                           "stranger": True,
                           "shown": "A young woman — round-cheeked"})
t, unres = ie._resolve_target(rctx, "the young woman")
check("two young women is nobody (ambiguity resolves to no one)",
      t is None and unres, f"got {t}")
# The lord by his style: none of these is his stored name letter for letter,
# and every one of them used to fall through to the nearest bystander.
for _say in ("Count Alric", "Lord Alric", "Alric", "Count Alric of Harrow",
             "the Count", "my lord", "his lordship"):
    t, unres = ie._resolve_target(rctx, _say)
    check(f"'{_say}' resolves to the lord",
          t is not None and t.get("is_player") and not unres, f"got {t}")
t, unres = ie._resolve_target(rctx, "Godwin")
check("a known soul by first name still resolves to that soul",
      t is not None and t.get("cid") == "k1", f"got {t}")
t, unres = ie._resolve_target(rctx, "Alric Baker")
check("a name that is not the lord's does not become the lord",
      t is None and unres, f"got {t}")

# (2) Rapport: met + spoken is the courtship footing.
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'p_rom_a', name: 'Probe Suitor', "
             "gender: 'Male', is_dead: false, dob: date('1030-01-01')})")
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'p_rom_b', name: 'Probe Beloved', "
             "gender: 'Female', is_dead: false, dob: date('1032-01-01')})")
check("a never-met pair has no rapport",
      not ie._rapport(conn, "p_rom_a", "p_rom_b"))
conn.execute("MATCH (a:Character {id: 'p_rom_a'}), "
             "(b:Character {id: 'p_rom_b'}) CREATE (a)-[:HAS_MET]->(b)")
check("met alone is still not footing",
      not ie._rapport(conn, "p_rom_a", "p_rom_b"))
conn.execute("MATCH (a:Character {id: 'p_rom_a'}), "
             "(b:Character {id: 'p_rom_b'}) "
             "CREATE (a)-[:SPOKE_WITH {minutes: 30, exchanges: 8}]->(b)")
check("a shared half-hour of talk IS footing",
      ie._rapport(conn, "p_rom_a", "p_rom_b"))

# (3) begin_arc refuses the stranger, admits the acquaintance.
from db import romance_engine as rom  # noqa: E402
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'p_rom_c', name: 'Probe Stranger', "
             "gender: 'Female', is_dead: false, dob: date('1033-01-01')})")
arc0 = rom.begin_arc(conn, fort, {"cid": "p_rom_a", "name": "Probe Suitor"},
                     {"cid": "p_rom_c", "name": "Probe Stranger"}, now2)
check("begin_arc refuses a never-spoken stranger", arc0 is None,
      f"got {arc0}")
arc1 = rom.begin_arc(conn, fort, {"cid": "p_rom_a", "name": "Probe Suitor"},
                     {"cid": "p_rom_b", "name": "Probe Beloved"}, now2)
check("begin_arc admits the pair with real footing", bool(arc1),
      f"got {arc1}")

# (4) Talking at a stranger opens a MEET scene, and paces itself. A chosen
# talk now requires the realm to HAVE a voice (F1) — fake one for the pin.
import types  # noqa: E402
_voice = types.ModuleType("main")
_voice.ai_client = object()
_old_main_mod = sys.modules.get("main")
sys.modules["main"] = _voice
ie._notes.pop(subject["cid"], None)
locations[other_m["cid"]] = room
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [],
                               "arc": None, "grudge": None, "flame": None,
                               "player_grudge": False},
                  {"intent": "talk",
                   "target": {"cid": other_m["cid"], "name": other_m["name"],
                              "stranger": True,
                              "shown": "a figure by the hearth"},
                   "doing": "x", "opening": "Well met — I do not believe "
                                            "we are acquainted.",
                   "again_min": 30},
                  locations, player_id, [])
sc = npc_scene.live()
check("talking at a stranger opens a first-meeting scene",
      res == "talk:meet" and sc and sc.get("tone") == "meet"
      and sc.get("max_turns") == 5, f"got {res}")
npc_scene.close("probe done")
res2 = ie._execute(conn, fort, {"cid": subject["cid"],
                                "name": subject["name"],
                                "room": room, "co_present": [],
                                "arc": None, "grudge": None, "flame": None,
                                "player_grudge": False},
                   {"intent": "talk",
                    "target": {"cid": other_m["cid"],
                               "name": other_m["name"], "stranger": True,
                               "shown": "a figure by the hearth"},
                    "doing": "x", "again_min": 30},
                   locations, player_id, [])
check("a second new face within the half-day is declined (paced)",
      res2 == "brood", f"got {res2}")
if _old_main_mod is not None:
    sys.modules["main"] = _old_main_mod
else:
    sys.modules.pop("main", None)

# --- M6: confront_person ---------------------------------------------------
check("the old confront_player still speaks (alias)",
      ie.normalize_intent("confront_player") == "confront_person")
ie._notes.pop(subject["cid"], None)
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [],
                               "arc": None, "flame": None,
                               "grudge": {"cid": other_m["cid"],
                                          "name": other_m["name"],
                                          "over": "petty_quarrel"},
                               "player_grudge": False},
                  {"intent": "confront_person",
                   "target": {"cid": other_m["cid"], "name": other_m["name"]},
                   "doing": "x", "opening": "You will answer for it, here "
                                            "and now.",
                   "reasoning": "the quarrel still burns", "again_min": 30},
                  locations, player_id, [])
sc = npc_scene.live()
check("a mortal can now be confronted — a hostile hunt ends in a "
      "confront scene",
      res == "seek:found" and sc and sc.get("tone") == "confront"
      and sc.get("max_turns") == 5, f"got {res}")
check("...that carries the grievance for the wronged one's directive",
      bool(sc and "petty_quarrel" in (sc.get("reason") or "")))
npc_scene.close("probe done")

# --- M7: work, and unwind bows to the shift --------------------------------
ie._notes.pop(subject["cid"], None)
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [], "arc": None,
                               "grudge": None, "flame": None,
                               "player_grudge": False,
                               "duty": "Cooking, by the kitchens",
                               "duty_binds": True, "stress": 30,
                               "traits": ["Diligent"]},
                  {"intent": "work", "doing": "x", "again_min": 5},
                  locations, player_id, [])
n = ie._notes.get(subject["cid"]) or {}
check("work gives the hour to the post",
      res == "work" and n.get("next_after", 0) >= de.now_abs(conn) + 60,
      f"got {res}, next_after={n.get('next_after')}")
ie._notes.pop(subject["cid"], None)
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [], "arc": None,
                               "grudge": None, "flame": None,
                               "player_grudge": False,
                               "duty": "Serving, by the hall",
                               "duty_binds": True, "stress": 40,
                               "traits": [], "values": [], "likes": []},
                  {"intent": "unwind", "doing": "x", "again_min": 30},
                  locations, player_id, [])
check("unwind on shift below fraying becomes honest work", res == "work",
      f"got {res}")
ie._notes.pop(subject["cid"], None)
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [], "arc": None,
                               "grudge": None, "flame": None,
                               "player_grudge": False, "duty": None,
                               "duty_binds": False, "stress": 60,
                               "traits": [], "values": [], "likes": []},
                  {"intent": "unwind", "doing": "x", "again_min": 30},
                  locations, player_id, [])
check("off shift, unwind still eases the soul",
      isinstance(res, str) and res.startswith("unwind"), f"got {res}")

# --- F1: with no voice at all, a chosen talk takes the colour path ---------
sys.modules.pop("main", None)   # the realm is voiceless (NO_LLM probe truth)
ie._notes.pop(subject["cid"], None)
ie._notes.pop(other_m["cid"], None)
locations[other_m["cid"]] = room
res = ie._execute(conn, fort, {"cid": subject["cid"], "name": subject["name"],
                               "room": room, "co_present": [],
                               "arc": None, "grudge": None, "flame": None,
                               "player_grudge": False},
                  {"intent": "talk",
                   "target": {"cid": other_m["cid"], "name": other_m["name"]},
                   "doing": "x", "again_min": 30},
                  locations, player_id, [])
check("with no voice, a talk at an ENRICHED pair is colour, never a scene",
      res in ("talk:colour", "brood") and npc_scene.live() is None,
      f"got {res}")

# --- F1: a fallback line closes the scene wordless -------------------------
_fake_main = types.ModuleType("main")
_fake_main.FALLBACK_SPEECH = "I cannot find my words."
_fake_main.ai_client = object()
_fake_main.conn = conn
_fake_main.active_parley_members = []
_reck = {"n": 0}
_mems = []
_fake_main.fire_reckoning = \
    lambda **kw: _reck.__setitem__("n", _reck["n"] + 1)
_fake_main.generate_single_character_memory = \
    lambda *a, **kw: _mems.append(a)


def _fake_fetch(conn_, scene_ids=None):
    ids = list(scene_ids or [])
    names = {subject["cid"]: subject["name"], other_m["cid"]: other_m["name"],
             "probe_f2_a": "Osric Fowler", "probe_f2_b": "Leofrun Dyer"}
    return None, [{"id": i, "name": names.get(i, i)} for i in ids]


_fake_main.fetch_characters = _fake_fetch
_fake_pt = types.ModuleType("parley_turn")
_fake_pt.responses = []   # pop from the front; empty means the fallback line


def _fake_resolve(*a, **kw):
    text = (_fake_pt.responses.pop(0) if _fake_pt.responses
            else "I cannot find my words.")
    sess = kw.get("sess")
    winner = a[7] if len(a) > 7 else {"name": "Someone"}
    if sess is not None:
        sess.history.append((winner["name"], text))
        # The real resolve_turn also writes each present soul's witnessed
        # record — the memory writers read it at close.
        for _mid in list(getattr(sess, "members", []) or []):
            sess.witnessed.setdefault(_mid, []).append((winner["name"], text))
    return {"speech": text}


_fake_pt.resolve_turn = _fake_resolve
_old_pt_mod = sys.modules.get("parley_turn")
sys.modules["main"] = _fake_main
sys.modules["parley_turn"] = _fake_pt

now3 = now2 + 180
ie._notes.pop(subject["cid"], None)
ie._notes.pop(other_m["cid"], None)
opened = npc_scene.open_scene(conn, fort,
                              {"cid": subject["cid"], "name": subject["name"]},
                              {"cid": other_m["cid"], "name": other_m["name"]},
                              room, now3, opening=None, reason="probe",
                              tone="talk")
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now3)
check("a fallback line ends the talk honestly, wordless",
      opened and res == "scene:voiceless" and npc_scene.live() is None,
      f"opened={opened}, got {res}")
check("...no reckoning fires, no memory is written for empty words",
      _reck["n"] == 0 and not _mems, f"reck={_reck['n']}, mems={len(_mems)}")
check("...and both keep the urge to talk once the voice returns",
      (ie._notes.get(subject["cid"]) or {}).get("urge", 0) >= 3
      and (ie._notes.get(other_m["cid"]) or {}).get("urge", 0) >= 3)

# --- F2/F3: the seeded opening teaches, shows itself, and labels mask ------
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_f2_a', name: 'Osric Fowler', "
             "gender: 'Male', is_dead: false})")
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_f2_b', name: 'Leofrun Dyer', "
             "gender: 'Female', is_dead: false})")
f2a = {"cid": "probe_f2_a", "name": "Osric Fowler"}
f2b = {"cid": "probe_f2_b", "name": "Leofrun Dyer"}
locations["probe_f2_a"] = room
locations["probe_f2_b"] = room
_fake_pt.responses = []
now4 = now3 + 60
opened = npc_scene.open_scene(conn, fort, f2a, f2b, room, now4,
                              opening="Well met — I am Osric Fowler.",
                              reason="probe", tone="meet")
sc = npc_scene.live()
check("two true strangers open with BOTH transcript labels masked",
      opened and sc and (sc.get("labels") or {}).get("probe_f2_a", {})
      .get("Leofrun Dyer") and (sc.get("labels") or {})
      .get("probe_f2_b", {}).get("Osric Fowler"),
      f"labels={sc.get('labels') if sc else None}")
log_before = len(ie._decision_log)
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now4)
check("the seeded opening is spoken", res == "scene:line")
row = next((r for r in list(ie._decision_log)[::-1]
            if r.get("kind") == "scene" and "Osric Fowler" in str(r)
            and "Well met" in str(r.get("doing") or "")), None)
check("...and the monitor now SHOWS the mover's first words",
      len(ie._decision_log) > log_before and row is not None,
      f"rows+{len(ie._decision_log) - log_before}")
named = rows("MATCH (a:Character {id: 'probe_f2_b'})-[:KNOWS_NAME]->"
             "(b:Character {id: 'probe_f2_a'}) RETURN b.id")
check("a name voiced in the opening TEACHES the listener", bool(named))
_fake_pt.responses = ["A fine day for it, truly."]
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now4 + 2)
sc = npc_scene.live()
check("an introduction unmasks the next prompt's label",
      res == "scene:line" and sc is not None
      and "Osric Fowler" not in ((sc.get("labels") or {})
                                 .get("probe_f2_b") or {}),
      f"labels={sc.get('labels') if sc else None}")
# bf1107b P5 (user 11-07: "do they actually do actions?"): a scene line's row
# carries the deeds of its turn in short words - an offer, a pose, coin, a
# walk, and an offer put to her answered (worded from its settled deed).
_real_resolve = _fake_pt.resolve_turn
_whom = sc["b"] if sc else f2b


def _fake_resolve_acts(*a, **kw):
    out = _real_resolve(*a, **kw)
    out["actions"] = [
        {"verb": "lie_together", "target": "Leofrun Dyer", "kind": "handshake",
         "ok": True, "note": ""},
        {"verb": "kneel", "target": "", "kind": "pose", "ok": True},
        {"verb": "give", "target": "Leofrun Dyer", "kind": "gold", "ok": True,
         "value": 24},
        {"verb": "lead", "target": "", "kind": "lead", "ok": True},
        {"verb": "goto", "target": "Great Hall", "kind": "goto", "ok": True},
        {"verb": "opinion", "kind": "stat", "ok": True, "value": 1},
        {"verb": "decline", "kind": "pose_release", "ok": True,
         "note": "reply_to_offer"}]
    out["deeds"] = [{"who": "x", "text": "...", "style": "declined",
                     "offer": "refused", "offer_verb": "embrace",
                     "offer_by": _whom["cid"]}]
    return out


_fake_pt.resolve_turn = _fake_resolve_acts
_fake_pt.responses = ["Come, walk with me."]
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now4 + 4)
_fake_pt.resolve_turn = _real_resolve
row = next((r for r in list(ie._decision_log)[::-1]
            if r.get("kind") == "scene" and "walk with me" in str(r.get("doing") or "")), None)
_acts = (row or {}).get("acts") or []
_short = _whom["name"].split(" of ")[0]
check("a scene line's row carries its deeds in plain words (offer as 'intercourse')",
      res == "scene:line" and _acts[:1] == [f"declines an embrace from {_short}"]
      and "offers intercourse -> Leofrun Dyer" in _acts and "kneels" in _acts
      and "gives 2s -> Leofrun Dyer" in _acts and "leads to the Great Hall" in _acts
      and not any("opinion" in x or x == "declines" for x in _acts),
      f"res={res}, acts={_acts}")
check("...and a pure-speech line carries none",
      all(not r.get("acts") for r in list(ie._decision_log)
          if r.get("kind") == "scene" and "fine day" in str(r.get("doing") or "")))
npc_scene.close("probe done")
import time as _time  # noqa: E402
_time.sleep(0.4)      # the memory writers run on daemon threads
check("a real line makes the scene COUNT (the reckoning fires)",
      _reck["n"] == 1, f"reck={_reck['n']}")
osric_mem = next((a for a in _mems if a and a[0] == "probe_f2_a"), None)
leof_line = next(((n, t) for n, t in (osric_mem[3] if osric_mem else [])
                  if "fine day" in t), None)
check("the un-introduced side REMEMBERS a figure, not a name",
      leof_line is not None and leof_line[0] != "Leofrun Dyer"
      and str(leof_line[0]).startswith(("A ", "An ")),
      f"label={leof_line[0] if leof_line else None}")
leof_mem = next((a for a in _mems if a and a[0] == "probe_f2_b"), None)
osric_line = next(((n, t) for n, t in (leof_mem[3] if leof_mem else [])
                   if "Well met" in t), None)
check("the introduced side remembers the NAME they were given",
      osric_line is not None and osric_line[0] == "Osric Fowler",
      f"label={osric_line[0] if osric_line else None}")

# The fakes leave the stage.
sys.modules.pop("main", None)
if _old_pt_mod is not None:
    sys.modules["parley_turn"] = _old_pt_mod
else:
    sys.modules.pop("parley_turn", None)

# --- F4: one audience at a time — the waiter keeps the errand --------------
ie._notes.pop(subject["cid"], None)
now5 = now4 + 120
ie._live_approaches["ev_probe_pending"] = {
    "cid": "someone_else", "deadline": _time.monotonic() + 999}
evs = []
res = ie._stage_arrival(conn, {"cid": subject["cid"],
                               "name": subject["name"], "fort_id": fort},
                        {"opening": "My lord, a word."},
                        locations, player_id, evs, room,
                        cordial=True, now_min=now5)
n = ie._notes.get(subject["cid"]) or {}
check("with an audience pending, the next seeker WAITS, visibly",
      res == "seek:waits" and evs and "lingers nearby" in evs[0],
      f"got {res}, evs={evs[:1]}")
check("...keeps the urge and retries SOON, never on an hourly budget",
      n.get("urge", 0) >= 3
      and now5 < n.get("next_after", 0) <= now5 + 10,
      f"urge={n.get('urge')}, next_after={n.get('next_after')}")
evs2 = []
res = ie._stage_arrival(conn, {"cid": subject["cid"],
                               "name": subject["name"], "fort_id": fort},
                        {"opening": "My lord, a word."},
                        locations, player_id, evs2, room,
                        cordial=True, now_min=now5 + 6)
check("...and the linger is narrated once, not per retry",
      res == "seek:waits" and not evs2, f"evs2={evs2}")
ie._live_approaches.pop("ev_probe_pending", None)
evs3 = []
res = ie._stage_arrival(conn, {"cid": subject["cid"],
                               "name": subject["name"], "fort_id": fort},
                        {"opening": "My lord, a word."},
                        locations, player_id, evs3, room,
                        cordial=True, now_min=now5 + 12)
check("the door freed, the beat stages AT ONCE — no hourly wait",
      res == "seek_player" and evs3 and "approaches you" in evs3[0],
      f"got {res}, evs={evs3[:1]}")
ie._live_approaches.clear()

# --- THE ROOM READS THE LIVE SCENE, NOT A COPY IN THE SMALL-TALK PIPE ------
# The transcript used to be published into drama's `_recent_chats` — the pipe
# canned colour rides — which meant a live object had to survive a cache: the
# ambient tick was taught not to sweep it, a replay cooldown was exempted for
# it, and fort/minute staleness had to be satisfied by something neither stale
# nor remembered. Now every consumer asks the scene. `_recent_chats` is left
# DELIBERATELY EMPTY through all of this: anything that comes back came from
# the scene itself.
npc_scene._scene = {
    "room": room, "fort": fort,
    "a": {"cid": subject["cid"], "name": subject["name"]},
    "b": {"cid": other_m["cid"], "name": other_m["name"]},
    "lines": ["Truly, the hour is fine.", "Warm for the season.",
              "Come closer, then."],
    "line_low": [False, False, True],
}
de._recent_chats["fort"] = fort
de._recent_chats["minute"] = now5
de._recent_chats["chats"] = []
rec = npc_scene.room_exchange(room)
check("the room's ear reads the talk off the live scene",
      rec is not None and rec.get("kind") == "scene"
      and rec["lines"][0] == "Truly, the hour is fine.",
      f"rec={rec}")
check("...with a whispered line masked, the true one kept in the transcript",
      rec and "too low to catch" in rec["lines"][2]
      and npc_scene._scene["lines"][2] == "Come closer, then.")
check("a scene in another room is not this room's talk",
      npc_scene.room_exchange(room + "_elsewhere") is None)
amb = de.ambient_for_room(conn, fort, room, player_id, now5 + 90)
check("the ambient channel serves it with NOTHING in the chat cache",
      amb is not None and amb.get("kind") == "scene"
      and len(amb.get("lines") or []) == 3 and not de._recent_chats["chats"],
      f"amb={amb}")
check("...and it is exempt from the replay cooldown a snapshot would need",
      (de.ambient_for_room(conn, fort, room, player_id, now5 + 91) or {})
      .get("kind") == "scene")
check("an ear at the door hears the LATEST words, not the oldest",
      de.overhear_lines(room, now5 + 90, max_lines=2)
      == ["Warm for the season.", "*They lean close, voices too low to catch.*"],
      f"got {de.overhear_lines(room, now5 + 90, max_lines=2)}")
entry = de.exchange_for_entry(conn, fort, room, now5 + 90)
check("walking in mid-talk finds it too", entry is not None
      and entry.get("kind") == "scene" and entry["a_id"] == subject["cid"])
de.mechanical_chats(conn, fort, {"probe_n1": room, "probe_n2": room},
                    pairm, now5 + 30)
check("no canned colour squats in a room where two people really talk",
      all(c.get("room") != room for c in de._recent_chats["chats"]),
      f"chats={[(c.get('kind'), c.get('room')) for c in de._recent_chats['chats']]}")
check("...and the scene never enters the chat cache at all",
      all(c.get("kind") != "scene" for c in de._recent_chats["chats"]))
npc_scene._scene = None
de._recent_chats["chats"] = []
check("the talk over, the room's ear is empty — no stale copy anywhere",
      npc_scene.room_exchange(room) is None
      and de.ambient_for_room(conn, fort, room, player_id, now5 + 120) is None
      and de.exchange_for_entry(conn, fort, room, now5 + 120) is None)

# --- Door polish: a scene is audible from the next room — unless whispered -
class _SessStub:
    whispering = False


npc_scene._scene = {"room": "room_x", "lines": ["Well met."],
                    "line_low": [False], "sess": _SessStub()}
check("a loud scene is audible from the next room (murmur feed)",
      npc_scene.audible_room() == "room_x")
npc_scene._scene["line_low"] = [True]
check("a whispered lean-in makes no murmur",
      npc_scene.audible_room() is None)
npc_scene._scene = None
check("no scene, no murmur", npc_scene.audible_room() is None)

# --- THE LIVE INCIDENT (1): a scene with a LOD soul died on its 2nd line ---
# A lady crossed the room to have it out with her own lady-in-waiting, spoke
# her opening — and the talk closed in the same breath with "one of them is
# gone". Common staff live as PLACEHOLDERS, and every turn goes through
# fetch_characters, which filters them out: the quarry was simply not in the
# cast when the second line came due. The seek/confront lane never checked
# (the talk lane always had), so the check now lives at the ONE door.
from parley_session import release_background as _rel_bg  # noqa: E402
_rel_bg()   # the background slot must be free, whatever earlier left behind
npc_scene._scene = None
thin2 = next((m for m in roster if m["is_placeholder"]), None)
if thin2:
    check("a soul with no sheet is not fit to speak (NO_LLM: none to build)",
          npc_scene._fit_to_speak(conn, thin2["cid"]) is False)
    check("an enriched soul is fit to speak",
          npc_scene._fit_to_speak(conn, subject["cid"]) is True)
    locations[thin2["cid"]] = room
    opened = npc_scene.open_scene(conn, fort, subject, thin2, room, now5,
                                  opening="You will answer me.",
                                  reason="the whispers", tone="confront")
    check("the ONE door refuses a scene nobody could hold up their end of",
          opened is False and npc_scene.live() is None, f"opened={opened}")
    ie._notes.pop(subject["cid"], None)
    res = ie._finish_found(conn, fort, subject["cid"], subject["name"],
                           {"t_cid": thin2["cid"], "t_name": thin2["name"],
                            "is_player": False, "hostile": True,
                            "opening": "You will answer me.",
                            "why": "the whispers"},
                           locations, roster, player_id, [], now5)
    check("an arrival at someone who cannot speak reports the TRUTH",
          res == "seek:found-mute" and npc_scene.live() is None, f"got {res}")
    check("...and backs off, never retrying every five minutes for a voice",
          (ie._notes.get(subject["cid"]) or {}).get("next_after", 0)
          >= now5 + ie.THWART_BACKOFF[1],
          f"next_after={(ie._notes.get(subject['cid']) or {}).get('next_after')}")
else:
    for _t in ("a soul with no sheet is not fit to speak (NO_LLM: none to build)",
               "an enriched soul is fit to speak",
               "the ONE door refuses a scene nobody could hold up their end of",
               "an arrival at someone who cannot speak reports the TRUTH",
               "...and backs off, never retrying every five minutes for a voice"):
        check(_t, True)   # no placeholder on this roster — nothing to pin

# --- THE LIVE INCIDENT (2): the lord saw no bubbles and got no chips -------
# (Earth 2026-09-09.) The client learnt of a scene through /api/room, a talk
# at the lord's elbow staged no arrival and moved nobody, and the old design
# FROZE it on his clock, so nothing ever asked the client to look.
#
# RE-POINTED 2026-10-06 (conductor phase 3). This section pinned the answer of
# the day: a `refresh` flag (pop_heard_flag), a free opening of
# FREE_HEARD_LINES lines and then a park on `beat_min` (due() /
# parked_on_player()), a "Let them talk on" window (new_hearing_window), and the
# room payload's `paused`. The user retired all of it - no free lines, no
# freeze, no panel; "scene lines flow at the pipeline's pace and appear as
# speech bubbles over the speakers" - so the same two incidents are now pinned
# by their replacement: every line the lord hears rides the pulse as a bubble
# (pop_scene_talk), and a talk he stands in front of runs on like any other.
sys.modules["main"] = _fake_main
sys.modules["parley_turn"] = _fake_pt
for _cid, _nm, _g in (("probe_seen_a", "Wulfric Reeve", "Male"),
                      ("probe_seen_b", "Hild Barlow", "Female")):
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _cid}):
        probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $nm, gender: $g, "
                     "is_dead: false})", {"id": _cid, "nm": _nm, "g": _g})
sa = {"cid": "probe_seen_a", "name": "Wulfric Reeve"}
sb = {"cid": "probe_seen_b", "name": "Hild Barlow"}
locations["probe_seen_a"] = room
locations["probe_seen_b"] = room
locations[player_id] = room          # the lord stands in the room
now6 = now5 + 240
npc_scene.pop_scene_talk(player_id, locations)     # start from a clean queue
clock6 = de.now_abs(conn)            # the world clock, as the lord left it
opened = npc_scene.open_scene(conn, fort, sa, sb, room, now6,
                              opening="I saw what you did.",
                              reason="probe", tone="confront", max_turns=15)
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now6)
check("the opening line lands in front of the lord",
      opened and res == "scene:line", f"opened={opened}, got {res}")
talk = npc_scene.pop_scene_talk(player_id, locations)
check("...and the pulse carries it to the client as a bubble: the mover's, "
      "unveiled, on a talk he could join",
      talk is not None and talk["key"] == "probe_seen_a|probe_seen_b"
      and talk["joinable"] is True and len(talk["lines"]) == 1
      and talk["lines"][0]["cid"] == "probe_seen_a"
      and talk["lines"][0]["text"] == "I saw what you did."
      and talk["lines"][0]["whisper"] is False, f"got {talk}")
check("...once only — a drained queue stays drained",
      npc_scene.pop_scene_talk(player_id, locations) is None)
sc = npc_scene.live()
# NO FREEZE. The old probe pinned "the opening does NOT yet park the talk",
# "FREE_HEARD_LINES lines flow, then line N parks it on his clock (beat_min =
# now + MINUTES_PER_HEARD_LINE)" and "a minute spent frees the next line".
# Now there is no window and no park: line after line flows with the lord
# standing in the room, and not one of them moves the world's clock.
_fake_pt.responses = [f"line {i}" for i in range(2, 12)]
_ress = [npc_scene.advance(conn, fort, locations, roster, player_id, [],
                           _fake_main.ai_client, now6) for _ in range(10)]
check("ten lines flow in front of the lord on successive advances - no free "
      "window to spend, no park after the fourth",
      _ress == ["scene:line"] * 10 and len(sc["lines"]) == 11, f"got {_ress}")
check("...the lord is billed no game minutes for any of it - the clock stood "
      "still",
      de.now_abs(conn) == clock6, f"clock {clock6} -> {de.now_abs(conn)}")
check("...and the scene carries no gate: no beat_min, no heard window",
      "beat_min" not in sc and "heard_n" not in sc,
      f"keys={sorted(sc)}")
check("...none of the gate's machinery is left to ask",
      not any(hasattr(npc_scene, n) for n in (
          "due", "parked_on_player", "new_hearing_window", "pop_heard_flag",
          "FREE_HEARD_LINES", "MINUTES_PER_HEARD_LINE", "pop_parley_talk")))
talk = npc_scene.pop_scene_talk(player_id, locations)
check("the pulse is handed the last three lines, newest last (a lazy pulse "
      "must not unload a backlog of stale bubbles)",
      talk is not None and [ln["text"] for ln in talk["lines"]]
      == ["line 9", "line 10", "line 11"], f"got {talk}")
check("...each hung on the soul who spoke it (they alternate, the mover "
      "opened)",
      talk is not None and [ln["cid"] for ln in talk["lines"]]
      == ["probe_seen_a", "probe_seen_b", "probe_seen_a"], f"got {talk}")
check("...and the room payload no longer says anything is 'paused'",
      "paused" not in (npc_scene.room_exchange(room) or {"paused": 1}))
# ONE GATE, NOT TWO. The real-time reading beat is gone too.
check("there is no real-time beat left to disagree with the clock",
      "beat_until" not in (sc or {})
      and not hasattr(npc_scene, "READ_S_PER_WORD")
      and not hasattr(npc_scene, "READ_MIN_S")
      and not hasattr(npc_scene, "READ_MAX_S"),
      f"keys={sorted(sc or {})}")
# AND THE PAIR ARE STILL SAFE while the league thinks: every lane filters on
# _parley_members(), which carries the background scene's own members.
_mid_talk = ie._parley_members()
check("a soul mid-sentence owes the league nothing",
      {"probe_seen_a", "probe_seen_b"} <= set(_mid_talk),
      f"members={sorted(_mid_talk)}")
# ("Let them talk on" - new_hearing_window, a fresh window of free lines - is
# gone with the window. /api/scene/listen is kept answering as an inert no-op;
# world_clock_probe pins that on the real main, which this probe fakes.)

# A WHISPERED LINE IS THE VEIL IN ITS SPEAKER'S BUBBLE: the lord sees the
# lean-in and never the words - the old pop_parley_talk dropped the bubble
# altogether, and the room's ear masked the line with the very same text.
sc["sess"].whispering = True
_fake_pt.responses = ["a whispered secret"]
npc_scene.advance(conn, fort, locations, roster, player_id, [],
                  _fake_main.ai_client, now6)
sc["sess"].whispering = False
talk = npc_scene.pop_scene_talk(player_id, locations)
check("a line spoken LOW rides the pulse as the VEIL, in the whisper style, "
      "and the words stay out of the payload",
      talk is not None and len(talk["lines"]) == 1
      and talk["lines"][0]["text"] == npc_scene.LOW_VEIL
      and talk["lines"][0]["whisper"] is True
      and "whispered secret" not in str(talk)
      and sc["lines"][-1] == "a whispered secret", f"got {talk}")

locations[player_id] = room + "_elsewhere"
_fake_pt.responses = ["I did nothing of the kind."]
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now6 + 1)
check("a line nobody hears queues no bubble",
      res == "scene:line" and npc_scene.pop_scene_talk(player_id, locations)
      is None, f"got {res}")
check("...and an unwatched talk runs exactly as a watched one - no gate at all",
      "beat_min" not in npc_scene.live())
# THE END OF A TALK HE HEARD IS CARRIED TOO, and a farewell closes the scene in
# the same breath it is spoken: the last line must survive the close, with the
# word that the exchange is over (the client takes the Join away).
locations[player_id] = room
_fake_pt.responses = ["Then we are done, you and I."]


def _fake_resolve_leaving(*a, **kw):
    t = _fake_resolve(*a, **kw)
    t["leave_room"] = True
    return t


_fake_pt.resolve_turn = _fake_resolve_leaving
res = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                        _fake_main.ai_client, now6 + 2)
_fake_pt.resolve_turn = _fake_resolve
check("a farewell closes the talk", res == "scene:closed"
      and npc_scene.live() is None, f"got {res}")
talk = npc_scene.pop_scene_talk(player_id, locations)
check("...the farewell is still a bubble, the pulse says the exchange is "
      "over, and nothing is joinable any more",
      talk is not None and talk["over"] == ["probe_seen_a|probe_seen_b"]
      and [ln["text"] for ln in talk["lines"]] == ["Then we are done, you and I."]
      and talk["joinable"] is False, f"got {talk}")
check("and the league is free again once the talk is over",
      not (ie._parley_members() & {"probe_seen_a", "probe_seen_b"}))

# --- THE LORD'S OWN PARLEY IS NOT AN AUDIENCE (user, 2026-10-05) ------------
# A background scene in the lord's room, while HE is mid-parley with somebody
# else: it flows one line per pulse, rides the pulse as bubbles
# (pop_scene_talk) - with no Join, he is in a conversation - and does not START
# an LLM call while his own turn is being generated. When his parley closes the
# bubbles carry Join again.
#
# RE-POINTED 2026-10-06 (conductor phase 3): P1 (parks on his clock after the
# free window), P2 (due() / `paused`), the "asked no re-read" half of P3 and
# P6's fresh window / re-park were pins of the gate and its flag; all are gone
# with it. What stands is unchanged in spirit: the scene flows under his
# parley, the lines ride the pulse, the turn in flight is not interrupted.
import parley_session as _ps  # noqa: E402
nowP = now6 + 2000
locations["probe_seen_a"] = room
locations["probe_seen_b"] = room
locations[player_id] = room
_fake_main.active_parley_members = []
npc_scene.pop_scene_talk(player_id, locations)
_fake_pt.responses = []
opened = npc_scene.open_scene(conn, fort, sa, sb, room, nowP,
                              opening="Where were you last night?",
                              reason="probe", max_turns=15)
sc = npc_scene.live()
check("P0 setup: a scene opened with the lord in the room", opened and sc is not None)

# (a) WATCHED, no parley: it flows, nothing parks (the old P1 parked it after
# the free window), and the bubbles carry a Join.
_fake_pt.responses = [f"watched line {i}" for i in range(2, 7)]
for _i in range(1, 7):
    npc_scene.advance(conn, fort, locations, roster, player_id, [],
                      _fake_main.ai_client, nowP)
check("P1 watched with no parley: six lines in a row, nothing parks it on his "
      "clock (was: the free window parked it on the fourth)",
      len(sc["lines"]) == 6 and "beat_min" not in sc
      and de.now_abs(conn) == clock6, f"lines={len(sc['lines'])}")
talk = npc_scene.pop_scene_talk(player_id, locations)
check("P1 ...and the bubbles carry a Join (his own parley is not open)",
      talk is not None and talk["joinable"] is True, f"got {talk}")

# (b) HIS PARLEY OPENS (with a third soul): the same scene flows on.
_fake_main.active_parley_members = [player_id, "probe_parley_npc"]
check("P2 the parley predicate reads live", _ps.player_parley_busy() is True)
_fake_pt.responses = [f"parley line {i}" for i in range(5)]
_verdicts = []
for _i in range(5):
    _verdicts.append(npc_scene.advance(conn, fort, locations, roster,
                                       player_id, [], _fake_main.ai_client,
                                       nowP))
check("P3 five lines under his parley all flow, one per advance",
      _verdicts == ["scene:line"] * 5, f"got {_verdicts}")
check("P3 ...none set a gate, none moved his clock",
      "beat_min" not in sc and de.now_abs(conn) == clock6)

# (c) the lines ride the pulse as bubbles: last three, once - and no Join.
talk = npc_scene.pop_scene_talk(player_id, locations)
check("P4 the pulse is handed the last three lines, newest last",
      talk is not None and len(talk["lines"]) == 3
      and [ln["text"] for ln in talk["lines"]]
      == [f"parley line {i}" for i in (2, 3, 4)],
      f"got {talk}")
check("P4 ...each tagged with a speaker of the scene, and the exchange's key",
      talk is not None
      and all(ln["cid"] in ("probe_seen_a", "probe_seen_b")
              for ln in talk["lines"])
      and talk["key"] == "probe_seen_a|probe_seen_b",
      f"got {talk}")
check("P4 ...with NO Join: he is in a conversation of his own",
      talk is not None and talk["joinable"] is False, f"got {talk}")
check("P4 ...and drained: a second pop is empty",
      npc_scene.pop_scene_talk(player_id, locations) is None)
sc["sess"].whispering = True
_fake_pt.responses = ["a whispered line"]
npc_scene.advance(conn, fort, locations, roster, player_id, [],
                  _fake_main.ai_client, nowP)
sc["sess"].whispering = False
talk = npc_scene.pop_scene_talk(player_id, locations)
check("P4 a line spoken LOW under his parley is the veil too, never the words",
      talk is not None and talk["lines"][0]["text"] == npc_scene.LOW_VEIL
      and talk["lines"][0]["whisper"] is True
      and "whispered line" not in str(talk), f"got {talk}")
_save_locs = dict(locations)
locations[player_id] = room + "_elsewhere"
_fake_pt.responses = ["said with the lord elsewhere"]
npc_scene.advance(conn, fort, locations, roster, player_id, [],
                  _fake_main.ai_client, nowP)
check("P4 a line spoken while he stands in ANOTHER room is not queued",
      npc_scene.pop_scene_talk(player_id, locations) is None)
locations.update(_save_locs)

# (d) HIS OWN TURN IN FLIGHT: the scene line does not start its call.
_fake_pt.responses = ["a line that must wait"]
_n_lines, _n_turns = len(sc["lines"]), dict(sc["turns"])
check("P5 no turn in flight: the predicate is False",
      _ps.player_turn_inflight() is False)
with _ps.player_lane():
    check("P5 inside the lane the predicate is True",
          _ps.player_turn_inflight() is True)
    _v = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                           _fake_main.ai_client, nowP)
check("P5 a player turn in flight: the scene line yields",
      _v == "scene:yield", f"got {_v}")
check("P5 ...and consumed nothing - no call, no line, no turn counted",
      _fake_pt.responses == ["a line that must wait"]
      and len(sc["lines"]) == _n_lines and dict(sc["turns"]) == _n_turns
      and npc_scene.live() is sc)
check("P5 ...and the lane is free again after it",
      _ps.player_turn_inflight() is False)
_v = npc_scene.advance(conn, fort, locations, roster, player_id, [],
                       _fake_main.ai_client, nowP)
check("P5 the next pulse speaks the line it held back",
      _v == "scene:line" and _fake_pt.responses == [],
      f"got {_v}, left {_fake_pt.responses}")
npc_scene.pop_scene_talk(player_id, locations)
# A dead thread's claim must not hold the background shut for good.
_ps._lane_claims[10 ** 9] = _time.monotonic() - _ps.PLAYER_TURN_MAX_S - 5
check("P5 a claim older than the ceiling is a corpse and is ignored",
      _ps.player_turn_inflight() is False and 10 ** 9 not in _ps._lane_claims)
# ...and an exception inside the lane still releases it.
try:
    with _ps.player_lane():
        raise RuntimeError("turn blew up")
except RuntimeError:
    pass
check("P5 a turn that throws still frees the lane",
      _ps.player_turn_inflight() is False)

# (e) HIS PARLEY CLOSES: nothing to reset - the bubbles carry Join again.
_fake_main.active_parley_members = []
_fake_pt.responses = [f"after line {i}" for i in range(1, 6)]
_res_after = [npc_scene.advance(conn, fort, locations, roster, player_id, [],
                                _fake_main.ai_client, nowP)
              for _ in range(5)]
check("P6 after the parley, five lines flow with no minute and no gate",
      _res_after == ["scene:line"] * 5 and "beat_min" not in sc
      and de.now_abs(conn) == clock6, f"got {_res_after}")
talk = npc_scene.pop_scene_talk(player_id, locations)
check("P6 ...and the bubbles carry a Join once more",
      talk is not None and talk["joinable"] is True, f"got {talk}")
npc_scene.close("probe done")
_fake_main.active_parley_members = []
npc_scene.pop_scene_talk(player_id, locations)

# --- THE CONSENT PARLEY (2026-09-09): a bed is ASKED for, never taken -------
# seek_intimacy used to consummate on the spot the moment the quarry stood in
# the room — door bolted, IS_LOVER merged both ways, a child rolled — with
# nothing asked. Now a present quarry means a `proposition` scene, whoever
# they are; without a voice the mechanical consent door answers. Neither path
# mints a lover: that is a courtship DATE's work, and a proposition is not a
# date even between a courting pair.
def _lover_edges():
    return len(rows("MATCH (a:Character {id: $a})-[r:IS_LOVER]-(b:Character "
                    "{id: $b}) RETURN r", {"a": subject["cid"],
                                           "b": other_m["cid"]}))
_si_ctx = {"cid": subject["cid"], "name": subject["name"], "room": room,
           "co_present": [], "arc": None, "grudge": None, "flame": None,
           "player_grudge": False}
_si_dec = lambda: {"intent": "seek_intimacy",
                   "target": {"cid": other_m["cid"], "name": other_m["name"]},
                   "doing": "irrelevant", "again_min": 60}
locations[subject["cid"]] = room
locations[other_m["cid"]] = room
locations[player_id] = room + "_elsewhere"
ie._notes.pop(subject["cid"], None)
ie._notes.pop(other_m["cid"], None)
_lovers_before = _lover_edges()
now7 = now6 + 300
sys.modules["main"] = _fake_main
_fake_main.ai_client = object()
res = ie._execute(conn, fort, _si_ctx, _si_dec(), locations, player_id, [])
sc = npc_scene.live()
check("with a voice, wanting someone's bed opens a PROPOSITION scene",
      res == "seek_intimacy:asked" and sc is not None
      and sc.get("tone") == "proposition",
      f"got {res}, tone={sc.get('tone') if sc else None}")
check("...which is not dressed as a date", sc is not None and sc.get("date") is None)
check("...and its session BARS the reckoning from making lovers",
      sc is not None and getattr(sc["sess"], "bar_lover", False) is True)
check("...and each side is told its part, and only its part",
      sc is not None
      and "wanting their bed" in (sc.get("tone_extra") or {}).get(subject["cid"], "")
      and "warming toward you" in (sc.get("tone_extra") or {}).get(other_m["cid"], ""))
check("...and NOTHING was consummated by the asking alone",
      _lover_edges() == _lovers_before
      and not rows("MATCH (c:Character {id: $id}) WHERE c.last_intimacy_min = $t "
                   "RETURN c.id", {"id": subject["cid"], "t": now7}))
npc_scene.close("probe done")

ie._notes.pop(subject["cid"], None)
_fake_main.ai_client = None            # no voice in the realm
res = ie._execute(conn, fort, _si_ctx, _si_dec(), locations, player_id, [])
check("without a voice the consent door answers at once — yes or no, never a scene",
      res in ("seek_intimacy:1h", "seek_intimacy:refused")
      and npc_scene.live() is None, f"got {res}")
check("...and a mechanical yes makes no lover either — that is a date's work",
      _lover_edges() == _lovers_before, f"edges {_lovers_before}->{_lover_edges()}")
_fake_main.ai_client = object()

# Wanting the LORD is an approach, decided at _execute's own door — the lover
# pool names him by cid with no is_player flag, and the nudge endpoint never
# passes _decide_llm at all (Gemini review, 2026-09-09).
ie._notes.pop(subject["cid"], None)
_lord_dec = {"intent": "seek_intimacy",
             "target": {"cid": player_id, "name": "the lord"},
             "doing": "irrelevant", "again_min": 60}
locations[player_id] = room + "_far"
res = ie._execute(conn, fort, _si_ctx, _lord_dec, locations, player_id, [])
check("wanting the lord by cid alone becomes an approach, never the mortal branch",
      res in ("seek:begin", "brood") and npc_scene.live() is None
      and ((ie._notes.get(subject["cid"]) or {}).get("search") or {}).get("is_player") in (True, None),
      f"got {res}")
ie._notes.pop(subject["cid"], None)

# The hunt carries the tone: a quarry elsewhere is sought, and the scene the
# hunt ends in is the proposition, not an errand.
locations[other_m["cid"]] = room + "_elsewhere"
ie._notes.pop(subject["cid"], None)
res = ie._execute(conn, fort, _si_ctx, _si_dec(), locations, player_id, [])
_srch = (ie._notes.get(subject["cid"]) or {}).get("search") or {}
check("a quarry elsewhere is HUNTED, and the hunt knows what it is for",
      res == "seek:begin" and _srch.get("tone") == "proposition",
      f"got {res}, tone={_srch.get('tone')}")
ie._notes.pop(subject["cid"], None)
sys.modules.pop("main", None)
if _old_pt_mod is not None:
    sys.modules["parley_turn"] = _old_pt_mod
else:
    sys.modules.pop("parley_turn", None)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
