"""
PDA reaction probe - what bystanders do when two people are tender in front of them
(bf1107 U4, user 11-07), plus A-MEMORY-1 (a room's owner is not a witness to the guest she
invited) and the arrival witness path (D-DOOR-3).

THE LAWS THIS PINS
------------------------------------------------------------------------------
  P1  no model -> the SERVER picks, deterministically: every awake free bystander is asked once,
      each leaves a third-person memory (mem_pda_*) and a decision-ledger row; running the same
      event twice (after a reset) gives the same reactions.
  P2  one event per (room, pair) per hour: a repeat is spent; a RISE in level is a new event.
  P3  candidates exclude held souls (parley members etc.) and the pair; nobody is asked in a
      room with no bystander.
  P4  'leave' moves the soul out of the room and holds her out (a goto order of origin
      'pda_leave'); a displeased soul's model-written line reaches the room's feed, and a soul
      with no line says nothing.
  P5  the model path: at most MAX_MODEL_PER_EVENT bystanders are asked, only with the lord in the
      room; the model's thought rides the ledger as the reason, the memory never carries it; an
      illegal answer is the server's pick; a multi-person parley hold makes no model call.
  P6  a servant never rebukes the lord to his face (server_pick).
  P7  ARRIVAL: a soul who walks into a room where a pair holds an embrace sees it; stay=True
      (a door press) turns 'leave' into displeasure.
  M1  A-MEMORY-1: the room's owner who is the actor's hold partner writes no strange_bed /
      behind_the_bolt for anyone, and the partner is never a witness; the owner who is alone
      with an intruder still remembers (pose_probe's law).

The model is NEVER live here: _call_model and model_available are the probe's.

Run on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe pda_reaction_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

DB_PATH = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import contact_engine as ce        # noqa: E402
from db import decisions                   # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import eyeshot                     # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import order_engine                # noqa: E402
from db import pda_reaction as pda         # noqa: E402
from db import send_out as so              # noqa: E402
from db import sneak_state                 # noqa: E402
from db import door_locks                  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402
from db.roster import fort_roster          # noqa: E402

# --- the stage: the lord's keep ------------------------------------------------
PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
KEEP = FORT = None
for (anchor,) in rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id", {"p": PID}):
    for sid, stype in rows("MATCH (s:LocationNode)-[:CONTAINS]->"
                           "(l:LocationNode {id: $l}) RETURN s.id, s.type "
                           "ORDER BY s.id", {"l": anchor}):
        if stype == "Structure":
            up = rows("MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode "
                      "{id: $s}) WHERE f.type = 'Fortification' RETURN f.id "
                      "ORDER BY f.id", {"s": sid})
            if up:
                KEEP, FORT = sid, up[0][0]
assert KEEP, "no keep around the lord in this world"


def role_of(rid):
    return sneak_state._room_facts(conn, rid)[1]


ROOMS = [r for (r,) in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": KEEP})]
ROOM = None
for rid in ROOMS:
    if role_of(rid) not in ("family_chamber", "lodging", "guest_chamber"):
        continue
    if so._exit_room(conn, "probe", rid, 0, {})[0]:
        ROOM = rid
        break
assert ROOM, "no chamber with an exit in this keep"
ROOM_NAME = sneak_state._room_facts(conn, ROOM)[0]
print(f"  [stage] room {ROOM_NAME!r} ({role_of(ROOM)})")

# --- the cast ---------------------------------------------------------------------
ROS = fort_roster(conn, FORT, exclude_player=True, with_casting=True)
RIDS = [r["id"] for r in ROS]
NOBLE = {c for (c,) in rows(
    "MATCH (c:Character) WHERE c.id IN $ids "
    "AND coalesce(c.is_noble, false) = true RETURN c.id", {"ids": RIDS})}
AGES = ce.ages_of(conn, RIDS)
grown = [c for c in RIDS if AGES.get(c) is not None and AGES[c] >= 18
         and not rows("MATCH (c:Character {id: $c}) WHERE coalesce(c.is_placeholder, false) "
                      "RETURN c.id", {"c": c})]
nobles = [c for c in grown if c in NOBLE]
commons = [c for c in grown if c not in NOBLE]
assert len(nobles) >= 2 and len(commons) >= 8, "a cast of grown nobles and commoners"
A, B = nobles[0], nobles[1]
BYS = commons[:4]                       # the bystanders
EXTRA = commons[4:8]                    # owner / witness / arriver / spare
NAME = {c: rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": c})[0][0]
        for c in [A, B] + BYS + EXTRA}

# --- the clock and the patches --------------------------------------------------------
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
BASE = _today.toordinal() * 1440 + 12 * 60
conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
             {"d": de.date_of_abs(BASE), "t": BASE % 1440})
NOW = BASE
HELD, ASLEEP = set(), set()
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(HELD)
ie._journey_riders = lambda: set()
de.live_overrides = lambda conn_, fort_: {}
sneak_state._observer_state = lambda m, hour, day_key: {"asleep": m["cid"] in ASLEEP,
                                                        "on_watch": False}

MODEL = {"up": False, "reply": None, "calls": []}
pda.model_available = lambda: MODEL["up"]


def _fake_call(system, payload):
    MODEL["calls"].append((system, payload))
    return MODEL["reply"]


pda._call_model = _fake_call


class FakeMain:
    def __init__(self):
        self.witnessed_history = {}
        self.active_parley_members = set()


FM = FakeMain()


def fresh(level_reset=True):
    pda.reset()
    ie._held_poses.clear()
    HELD.clear()
    MODEL.update(up=False, reply=None)
    del MODEL["calls"][:]
    FM.witnessed_history.clear()
    for c in [A, B] + BYS + EXTRA:                 # an earlier section's leaver holds no order
        try:
            order_engine.clear(conn, c)
        except Exception:
            pass
    # a clean ledger and memory shelf per section (the probe's clock is fixed, so the ledger's
    # same-day exact-repeat rule and the one-memory-per-minute id would swallow a repeat)
    for q in ("MATCH (x:Decision) DETACH DELETE x",
              "MATCH (m:MemoryNode) WHERE m.id STARTS WITH 'mem_pda_' DETACH DELETE m"):
        try:
            conn.execute(q)
        except Exception:
            pass


def pda_mems(cid):
    return rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.id STARTS WITH 'mem_pda_' RETURN m.subjective_summary ORDER BY m.id",
                {"c": cid})


def ledger(cid):
    return rows("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) "
                "WHERE x.kind = 'reacted_to_affection' RETURN x.data, x.reason ORDER BY x.id",
                {"c": cid})


def locs(extra=None):
    d = {A: ROOM, B: ROOM}
    d.update({c: ROOM for c in BYS})
    d.update(extra or {})
    return d


# ---------------------------------------------------------------------------
print("\n--- P1: no model -> the server's deterministic pick ---")
fresh()
L1 = locs()
r1 = pda.react(conn, A, B, "embrace", NOW, locations=L1, player_id=PID, M=FM)
print(f"  [P1] {r1}")
check("P1a all four bystanders were asked, none by a model",
      r1["candidates"] == 4 and r1["asked"] == 0 and r1["server"] == 4, str(r1))
check("P1b each left a third-person memory naming the pair and the room",
      all(len(pda_mems(c)) == 1 and NAME[A] in pda_mems(c)[0][0] and NAME[B] in pda_mems(c)[0][0]
          for c in BYS), str([pda_mems(c) for c in BYS]))
check("P1c each left a ledger row, with no reason (the server decided)",
      all(len(ledger(c)) == 1 and ledger(c)[0][1] == "" for c in BYS))
first = {c: json.loads(ledger(c)[0][0])["did"] for c in BYS}
# the same event on a fresh slate reacts the same way (new world copy not needed: compare picks)
fresh()
picks_a = []
for c in BYS:
    profs, _f, _s = pda._profiles(conn, [{"cid": c}], A, B, ROOM, NOW)
    picks_a.append(pda.server_pick(profs[0], 2, False, True, tuple(sorted((A, B))), 12))
fresh()
picks_b = []
for c in BYS:
    profs, _f, _s = pda._profiles(conn, [{"cid": c}], A, B, ROOM, NOW)
    picks_b.append(pda.server_pick(profs[0], 2, False, True, tuple(sorted((A, B))), 12))
check("P1d the server pick is deterministic", picks_a == picks_b and all(
    p in pda.REACTIONS for p in picks_a), f"{picks_a} {picks_b}")

# ---------------------------------------------------------------------------
print("\n--- P2/P3: cooldown, a rise, held souls, empty rooms ---")
fresh()
r = pda.react(conn, A, B, "kiss", NOW + 100, locations=locs(), player_id=PID, M=FM)
check("P2a a kiss in a room of four reacts", r["candidates"] == 4, str(r))
n_dec = sum(len(ledger(c)) for c in BYS)
r = pda.react(conn, A, B, "kiss", NOW + 110, locations=locs(), player_id=PID, M=FM)
check("P2b the same kiss ten minutes later is spent (no candidates, no new rows)",
      r["candidates"] == 0 and sum(len(ledger(c)) for c in BYS) == n_dec, str(r))
r = pda.react(conn, A, B, "intimate", NOW + 120, locations=locs(), player_id=PID, M=FM)
check("P2c a RISE (kiss -> intimate) is a new event", r["candidates"] == 4, str(r))
r = pda.react(conn, A, B, "kiss", NOW + 100 + 61 + 400, locations=locs(), player_id=PID, M=FM)
check("P2d an hour on, the same pair reacts again", r["candidates"] == 4, str(r))
fresh()
HELD.add(BYS[0])
r = pda.react(conn, A, B, "embrace", NOW + 2000, locations=locs(), player_id=PID, M=FM)
check("P3a a parley member is not a candidate", r["candidates"] == 3 and not pda_mems(BYS[0]),
      str(r))
fresh()
r = pda.react(conn, A, B, "embrace", NOW + 3000, locations={A: ROOM, B: ROOM}, player_id=PID, M=FM)
check("P3b a pair alone in a room is nobody's business", r["candidates"] == 0, str(r))
fresh()
ASLEEP.add(BYS[1])
r = pda.react(conn, A, B, "embrace", NOW + 4000, locations=locs(), player_id=PID, M=FM)
ASLEEP.discard(BYS[1])
check("P3c a sleeper is not asked", r["candidates"] == 3 and not pda_mems(BYS[1]), str(r))
fresh()
r = pda.react(conn, A, B, "handhold", NOW + 5000, locations=locs(), player_id=PID, M=FM)
check("P3d a hug / hand-hold / dance is no display", r["candidates"] == 0, str(r))

# ---------------------------------------------------------------------------
print("\n--- P4: leaving, displeasure and the spoken line ---")
fresh()
_real_pick = pda.server_pick
pda.server_pick = lambda prof, *a, **k: "leave"
v = BYS[0]
r = pda.react(conn, A, B, "coupling", NOW + 6000, locations=(L4 := locs()), player_id=PID, M=FM)
pda.server_pick = _real_pick
check("P4a 'leave' moves every leaver out of the room", all(L4[c] != ROOM for c in BYS),
      str({c: L4[c] for c in BYS}))
order = order_engine.active_order(conn, v, NOW + 6001)
check("P4b ...and a goto order of origin pda_leave holds her out for LEAVE_MIN",
      bool(order) and order.get("kind") == "goto" and order.get("origin") == "pda_leave"
      and order.get("room") == L4[v] and order.get("by") == v
      and int(order["until"]) - (NOW + 6000) <= pda.LEAVE_MIN + 1, str(order))
check("P4c ...no goto is left running, and the ledger says she left",
      not ie._note(v).get("goto") and json.loads(ledger(v)[0][0])["did"] == "left the room")
check("P4d ...and her memory says she left", "left the room" in pda_mems(v)[0][0], str(pda_mems(v)))
check("P4d2 ...she was a candidate once: one memory, one ledger row",
      len(pda_mems(v)) == 1 and len(ledger(v)) == 1)
fresh()
pda.server_pick = lambda prof, *a, **k: "displeasure"
r = pda.react(conn, A, B, "intimate", NOW + 7000, locations=locs(), player_id=PID, M=FM)
pda.server_pick = _real_pick
check("P4e a server-picked displeasure says NOTHING aloud (no canned voice)",
      not any("says" in h[1] for hist in FM.witnessed_history.values() for h in hist),
      str(FM.witnessed_history))

# ---------------------------------------------------------------------------
print("\n--- P5: the model path ---")
fresh()
MODEL.update(up=True, reply={"reaction": "displeasure", "line": "Have you no shame.",
                             "thought": "I am scandalised by this."})
r = pda.react(conn, A, B, "intimate", NOW + 8000, locations=locs({PID: ROOM}), player_id=PID, M=FM)
check("P5a with the lord in the room exactly MAX_MODEL_PER_EVENT bystanders are asked",
      r["asked"] == pda.MAX_MODEL_PER_EVENT and r["server"] == 4 - pda.MAX_MODEL_PER_EVENT, str(r))
check("P5b the payload follows the prompt's own shape",
      all(set(c[1]) >= {"you", "the_two", "they_are_doing", "married_to_each_other", "room"}
          and c[0] == pda.PDA_CHOICE_SYS for c in MODEL["calls"]))
check("P5c the jobs finish", pda.wait_idle(20.0))
modelled = [c for c in BYS if ledger(c) and ledger(c)[0][1]]
check("P5d the model's thought is the ledger reason of exactly the asked souls",
      len(modelled) == pda.MAX_MODEL_PER_EVENT
      and all(ledger(c)[0][1] == "I am scandalised by this." for c in modelled), str(modelled))
check("P5e ...and never a memory", not any("scandalised" in m[0] for c in BYS for m in pda_mems(c)))
check("P5f ...the model's own line reaches the room's feed (not canned)",
      any("Have you no shame." in h[1] for hist in FM.witnessed_history.values() for h in hist),
      str(FM.witnessed_history))
fresh()
MODEL.update(up=True, reply={"reaction": "explode", "line": "x", "thought": "y"})
r = pda.react(conn, A, B, "intimate", NOW + 9000, locations=locs({PID: ROOM}), player_id=PID, M=FM)
pda.wait_idle(20.0)
check("P5g an illegal answer is the server's pick (a row, no reason)",
      all(len(ledger(c)) == 1 and ledger(c)[0][1] == "" for c in BYS))
fresh()
MODEL.update(up=True, reply={"reaction": "look_away", "line": "", "thought": "t"})
r = pda.react(conn, A, B, "intimate", NOW + 10000, locations=locs(), player_id=PID, M=FM)
check("P5h the lord out of the room: no model call", r["asked"] == 0 and not MODEL["calls"],
      str(r))
fresh()
MODEL.update(up=True, reply={"reaction": "look_away", "line": "", "thought": "t"})
_real_hold = pda._multi_parley_hold
pda._multi_parley_hold = lambda: True
r = pda.react(conn, A, B, "intimate", NOW + 11000, locations=locs({PID: ROOM}), player_id=PID, M=FM)
pda._multi_parley_hold = _real_hold
check("P5i a multi-person parley hold: no model call, the server picks",
      r["asked"] == 0 and r["server"] == 4 and not MODEL["calls"], str(r))
fresh()
MODEL.update(up=False)

# ---------------------------------------------------------------------------
print("\n--- P6: a servant never rebukes the lord ---")
sub = {"cid": "probe_s", "traits": ["Wrathful", "Brave", "Zealous"], "hidden": [], "age": 30,
       "strictness": "strict", "relations": ["spouse", "kin"], "subordinate": True}
got = {pda.server_pick(dict(sub, cid=f"s{i}"), 4, False, False, ("a", "b"), i % 24)
       for i in range(200)}
check("P6a a subordinate, however wrathful, never shows displeasure", "displeasure" not in got,
      str(got))
peer = dict(sub, subordinate=False)
got = {pda.server_pick(dict(peer, cid=f"s{i}"), 4, False, False, ("a", "b"), i % 24)
       for i in range(200)}
check("P6b an equal who is wrathful kin does", "displeasure" in got, str(got))
calm = {"cid": "x", "traits": ["Lustful", "Gregarious"], "hidden": [], "age": 30,
        "strictness": "lax", "relations": [], "subordinate": False}
got = [pda.server_pick(dict(calm, cid=f"c{i}"), 1, True, False, ("a", "b"), 9) for i in range(100)]
check("P6c most people are unbothered by a married pair's kiss",
      got.count("unbothered") >= 90, str(got.count("unbothered")))

# ---------------------------------------------------------------------------
print("\n--- P7: arrival (D-DOOR-3) ---")
fresh()
ARR = EXTRA[0]
ie.begin_pose(conn, "embrace", [A, B], NOW + 12000, {A: ROOM, B: ROOM}, by_cid=A)
L7 = {A: ROOM, B: ROOM, ARR: ROOM, PID: ROOM}
r = pda.on_arrival(conn, ARR, NOW + 12000, locations=L7, player_id=PID, M=FM)
check("P7a a soul who walks in on an embrace is asked (and only she)",
      r["candidates"] == 1 and len(pda_mems(ARR)) == 1
      and pda_mems(ARR)[0][0].startswith("Walked in on"), f"{r} {pda_mems(ARR)}")
r = pda.on_arrival(conn, ARR, NOW + 12010, locations=L7, player_id=PID, M=FM)
check("P7b ...once", r["candidates"] == 0 and len(pda_mems(ARR)) == 1, str(r))
fresh()
ie.begin_pose(conn, "embrace", [A, B], NOW + 13000, {A: ROOM, B: ROOM}, by_cid=A)
pda.server_pick = lambda prof, *a, **k: "leave"
L7b = {A: ROOM, B: ROOM, ARR: ROOM}
pda.on_arrival(conn, ARR, NOW + 13000, locations=L7b, player_id=PID, M=FM, stay=True)
pda.server_pick = _real_pick
check("P7c a door press (stay) cannot 'leave': she stays and shows displeasure",
      L7b[ARR] == ROOM and json.loads(ledger(ARR)[0][0])["did"] == "showed displeasure",
      str(ledger(ARR)))
fresh()
ie.begin_pose(conn, "embrace", [A, B], NOW + 14000, {A: ROOM, B: ROOM}, by_cid=A)
r = pda.on_arrival(conn, ARR, NOW + 14000, locations={A: ROOM, B: ROOM, ARR: ROOM + "_other"},
                   player_id=PID, M=FM)
check("P7d a soul not in that room sees nothing", r["candidates"] == 0, str(r))
ie._held_poses.clear()

# ---------------------------------------------------------------------------
print("\n--- M1: A-MEMORY-1, the owner and her guest ---")
fresh()
OWN, WIT, ACT = EXTRA[1], EXTRA[2], EXTRA[3]
N1 = de.now_abs(conn)
for obs in (OWN, WIT):
    for rel in ("HAS_MET", "KNOWS_NAME"):
        conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                     f"CREATE (a)-[:{rel}]->(b)", {"a": obs, "b": ACT})
orig = (door_locks._room_row(conn, ROOM) or {}).get("blob") or {}
b2 = dict(orig)
b2["owner_cids"] = [OWN]
conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $s",
             {"id": ROOM, "s": json.dumps(b2)})
actor = {"id": ACT, "name": NAME[ACT], "roles": []}


class _M(FakeMain):
    pass


def mems_of(cid, key):
    return rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.id STARTS WITH $p RETURN m.id", {"c": cid, "p": f"mem_ev_pose_{key}"})


# the intruder, owner alone: the old law stands
M0 = _M()
n = eyeshot.remember_if_transgression(conn, M0, ROOM, actor, "lie",
                                      {ACT: ROOM, OWN: ROOM}, N1)
check("M1a an owner alone with an intruder on her bed still remembers (pose_probe's law)",
      n == 1 and len(mems_of(OWN, "strange_bed")) == 1, f"wrote {n}")
# the invited guest: the owner is his embrace partner
M1 = _M()
ie.begin_pose(conn, "embrace", [ACT, OWN], N1 + 500, {ACT: ROOM, OWN: ROOM}, by_cid=OWN)
n = eyeshot.remember_if_transgression(conn, M1, ROOM, actor, "lie",
                                      {ACT: ROOM, OWN: ROOM, WIT: ROOM}, N1 + 500)
check("M1b the owner who holds the actor writes nothing for herself or anyone (no strange bed)",
      n == 0 and not mems_of(OWN, "strange_bed")[1:] and not mems_of(WIT, "strange_bed"),
      f"wrote {n}")
ie._held_poses.clear()
# a partner who is NOT the owner is never his witness
OTHER = BYS[0]
for rel in ("HAS_MET", "KNOWS_NAME"):
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                 f"CREATE (a)-[:{rel}]->(b)", {"a": OTHER, "b": ACT})
ie.begin_pose(conn, "embrace", [ACT, OTHER], N1 + 1500, {ACT: ROOM, OTHER: ROOM}, by_cid=OTHER)
n = eyeshot.remember_if_transgression(conn, _M(), ROOM, actor, "lie",
                                      {ACT: ROOM, OTHER: ROOM}, N1 + 1500)
check("M1d the actor's own hold partner is never his witness", n == 0
      and not mems_of(OTHER, "strange_bed"), f"wrote {n}")
ie._held_poses.clear()
conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $s",
             {"id": ROOM, "s": json.dumps(orig)})

# ---------------------------------------------------------------------------
print("\n--- P8: BARE - one soul stark naked in plain sight (user 11-17) ---")
from db import light_state  # noqa: E402
_real_light = light_state.room_light
light_state.room_light = lambda *a, **k: {"level": "lit"}
_cloth_A = rows("MATCH (c:Character {id: $c}) RETURN c.clothing", {"c": A})[0][0] or ""


def _cloth(cid, txt):
    conn.execute("MATCH (c:Character {id: $c}) SET c.clothing = $t", {"c": cid, "t": txt})


def bare_ledger(cid):
    return rows("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) "
                "WHERE x.kind = 'reacted_to_nakedness' RETURN x.data ORDER BY x.id", {"c": cid})


try:
    fresh()
    _cloth(A, "A blue wool cotehardie.")
    L8 = {A: ROOM, **{c: ROOM for c in BYS}}
    r = pda.react_bare(conn, A, NOW + 20000, locations=L8, player_id=PID, M=FM)
    check("P8a a dressed soul draws nothing", r["candidates"] == 0, str(r))
    _cloth(A, "Naked.")
    r = pda.react_bare(conn, A, NOW + 20000, locations=L8, player_id=PID, M=FM)
    check("P8b stark naked in a room of four: all four react", r["candidates"] == 4, str(r))
    check("P8c ...each remembers seeing HER naked (one soul, no pair)",
          all(pda_mems(c) and f"{NAME[A]} naked" in pda_mems(c)[0][0]
              and " and " not in pda_mems(c)[0][0].split(" naked")[0] for c in BYS),
          str([pda_mems(c) for c in BYS]))
    check("P8d ...and a reacted_to_nakedness ledger row, not an affection one",
          all(bare_ledger(c) for c in BYS) and not any(ledger(c) for c in BYS))
    r = pda.react_bare(conn, A, NOW + 20010, locations=L8, player_id=PID, M=FM)
    check("P8e ...once an hour", r["candidates"] == 0, str(r))
    _cloth(A, "Nothing but a linen shirt.")
    fresh()
    r = pda.react_bare(conn, A, NOW + 21000, locations=L8, player_id=PID, M=FM)
    check("P8f underthings alone are not 'stark naked'", r["candidates"] == 0, str(r))
    _cloth(A, "Naked.")
    # a lesser reaction: across a day of hours, fewer walk out than from the act itself
    fresh()
    _pr = pda._profiles(conn, pda._candidates(conn, ROOM, A, B, {A: ROOM, B: ROOM, **L8},
                                               NOW, PID), A, B, ROOM, NOW)[0]
    _lb = sum(pda.server_pick(p, pda.BARE, False, False, (A, A), h) == "leave"
              for p in _pr for h in range(24))
    _lc = sum(pda.server_pick(p, 4, False, False, (A, B), h) == "leave"
              for p in _pr for h in range(24))
    _ub = sum(pda.server_pick(p, pda.BARE, False, False, (A, A), h) == "unbothered"
              for p in _pr for h in range(24))
    check("P8g bare is the lesser rung: fewer leave than for coupling, most carry on",
          _lb < _lc and _ub >= len(_pr) * 12, f"leave bare {_lb} vs coupling {_lc}; "
          f"unbothered {_ub}/{len(_pr) * 24}")
    # the model path: its own prompt, its own payload
    fresh()
    MODEL.update(up=True, reply={"reaction": "look_away", "line": "", "thought": "I look away."})
    r = pda.react_bare(conn, A, NOW + 22000, locations={**L8, PID: ROOM}, player_id=PID, M=FM)
    check("P8h the model is asked with PDA_BARE_SYS and a 'the_naked_one' payload",
          r["asked"] >= 1 and all(c[0] == pda.PDA_BARE_SYS and "the_naked_one" in c[1]
                                  and "the_two" not in c[1] for c in MODEL["calls"]),
          str([(c[0][:40], sorted(c[1])) for c in MODEL["calls"]]))
    pda.wait_idle(20.0)
    # an arrival on a naked soul, nobody tender in the room
    fresh()
    r = pda.on_arrival(conn, ARR, NOW + 23000, locations={A: ROOM, ARR: ROOM}, player_id=PID,
                       M=FM)
    check("P8i a soul who walks in on someone naked reacts (only she)",
          r["candidates"] == 1 and pda_mems(ARR)
          and pda_mems(ARR)[0][0].startswith(f"Walked in on {NAME[A]} naked"),
          f"{r} {pda_mems(ARR)}")
    # asleep and bare in her bed is nobody's affront
    fresh()
    ASLEEP.add(A)
    r = pda.react_bare(conn, A, NOW + 24000, locations=L8, player_id=PID, M=FM)
    ASLEEP.discard(A)
    check("P8j a sleeper, bare abed, draws nothing", r["candidates"] == 0, str(r))
    # pitch dark: nothing is seen
    fresh()
    light_state.room_light = lambda *a, **k: {"level": "pitch"}
    r = pda.react_bare(conn, A, NOW + 25000, locations=L8, player_id=PID, M=FM)
    light_state.room_light = lambda *a, **k: {"level": "lit"}
    check("P8k in pitch dark nothing is seen", r["candidates"] == 0, str(r))
    # review B1: one's OWN spouse bare is calmer than a stranger, never jealous anger
    _base = {"cid": "x", "traits": ["Wrathful"], "hidden": [], "strictness": "", "age": 30,
             "subordinate": False}
    _sp = [pda.server_pick(dict(_base, cid=f"s{i}", relations=["spouse"]), pda.BARE, False,
                           True, (A, A), h) for i in range(6) for h in range(24)]
    _st = [pda.server_pick(dict(_base, cid=f"s{i}", relations=["stranger"]), pda.BARE, False,
                           True, (A, A), h) for i in range(6) for h in range(24)]
    check("P8m a spouse seeing their own partner bare is less bothered than a stranger",
          _sp.count("unbothered") > _st.count("unbothered"),
          f"spouse unbothered {_sp.count('unbothered')} vs stranger {_st.count('unbothered')}")
    # review B2: a bare walk through an EMPTY room spends no hour
    fresh()
    r = pda.react_bare(conn, A, NOW + 27000, locations={A: ROOM}, player_id=PID, M=FM)
    r2 = pda.react_bare(conn, A, NOW + 27005, locations=L8, player_id=PID, M=FM)
    check("P8n an empty room spends nothing: the room filling a minute later still reacts",
          r["candidates"] == 0 and r2["candidates"] == 4, f"{r} {r2}")
    # review S4: a hidden sneaker's skin is not seen
    fresh()
    _real_vis = sneak_state.visible_to
    sneak_state.visible_to = lambda c_, o, s, f=None: s != A
    try:
        r = pda.react_bare(conn, A, NOW + 28000, locations=L8, player_id=PID, M=FM)
    finally:
        sneak_state.visible_to = _real_vis
    check("P8o a naked sneaker nobody can see draws nothing", r["candidates"] == 0, str(r))
    # a small child running bare
    _kid = next((c for c in RIDS if AGES.get(c) is not None and AGES[c] < pda.BARE_MIN_AGE), None)
    if _kid:
        fresh()
        _ck = rows("MATCH (c:Character {id: $c}) RETURN c.clothing", {"c": _kid})[0][0] or ""
        _cloth(_kid, "Naked.")
        r = pda.react_bare(conn, _kid, NOW + 26000, locations={_kid: ROOM, **L8},
                           player_id=PID, M=FM)
        _cloth(_kid, _ck or "Naked.")
        check("P8l a small child bare is no one's affront", r["candidates"] == 0, str(r))
    else:
        print("SKIP P8l: no child under BARE_MIN_AGE in the roster")
finally:
    light_state.room_light = _real_light
    _cloth(A, _cloth_A or "Naked.")

# ---------------------------------------------------------------------------
print("\n--- P9: W4.3 ONE room-change hook (every walker sees, placements do not) ---")
import time as _time_p9  # noqa: E402
import move_engine  # noqa: E402
from db import outfit_store  # noqa: E402

# Pick a 3-room chain R_START -> R_MID -> R_END inside KEEP (no iron locks) so
# transit, follow, search and _party_cross all work on any world topology.
R_START = R_MID = R_END = None
for _rm in ROOMS:
    _adjs = [x for x in sneak_state._adjacent_rooms(conn, _rm)
             if x in ROOMS and not door_locks.lock_engaged(conn, x, _rm)]
    if len(_adjs) < 2 or not so._exit_room(conn, ARR, _rm, NOW, {})[0]:
        continue
    for _i in range(len(_adjs)):
        for _j in range(_i + 1, len(_adjs)):
            if ie._first_step(conn, _adjs[_i], _adjs[_j]) == _rm:
                R_START, R_MID, R_END = _adjs[_i], _rm, _adjs[_j]
                break
        if R_MID:
            break
    if R_MID:
        break
assert R_MID, "no 3-room chain in this keep"

_orig_pid_loc = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"c": PID})
_orig_arr_loc = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"c": ARR})
_orig_pid_loc = _orig_pid_loc[0][0] if _orig_pid_loc else None
_orig_arr_loc = _orig_arr_loc[0][0] if _orig_arr_loc else None


def _restore_edge(cid, lid):
    if not lid:
        return
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": lid})


try:
    # (a) follower stepping into an embrace reacts
    fresh()
    ie._notes.clear()
    _t9a = NOW + 30000
    door_locks._grant(ARR, R_MID, _t9a)
    ie.begin_pose(conn, "embrace", [A, B], _t9a, {A: R_MID, B: R_MID}, by_cid=A)
    L9a = {A: R_MID, B: R_MID, ARR: R_START, PID: R_END}
    ie._note(ARR)["follow"] = {
        "t_cid": A, "t_name": NAME[A], "is_player": False,
        "started_min": _t9a - 10, "last_step_min": _t9a - 10,
        "started_tick": ie._pulse_tick["n"] - 1, "last_step_tick": ie._pulse_tick["n"] - 1,
        "stalls": 0, "max_min": 120,
    }
    ie._advance_follows(conn, FORT, L9a, [{"cid": ARR, "name": NAME[ARR]}], PID, [], _t9a)
    check("P9a follower stepping into an embrace reacts",
          len(pda_mems(ARR)) == 1 and pda_mems(ARR)[0][0].startswith("Walked in on"),
          str(pda_mems(ARR)))

    # (b) searcher stepping into an embrace reacts
    fresh()
    ie._notes.clear()
    ie._last_seen.clear()
    _t9b = NOW + 31000
    door_locks._grant(ARR, R_MID, _t9b)
    ie.begin_pose(conn, "embrace", [A, B], _t9b, {A: R_MID, B: R_MID}, by_cid=A)
    L9b = {A: R_MID, B: R_MID, ARR: R_START, PID: R_END}
    ie._note_sighting(ARR, PID, R_END, _t9b)
    ie._begin_search(conn, FORT, ARR, NAME[ARR], {"is_player": True, "name": "the lord"},
                     {"why": "a word"}, L9b, [{"cid": ARR, "name": NAME[ARR]}],
                     PID, [], _t9b - 10)
    _s9b = ie._note(ARR).get("search")
    if _s9b:
        _s9b["last_step_min"] = _t9b - 10
        _s9b["last_step_tick"] = ie._pulse_tick["n"] - 1
    ie._advance_searches(conn, FORT, L9b, [{"cid": ARR, "name": NAME[ARR]}], PID, [], _t9b)
    check("P9b searcher stepping into an embrace reacts",
          len(pda_mems(ARR)) == 1 and pda_mems(ARR)[0][0].startswith("Walked in on"),
          str(pda_mems(ARR)))

    # (c) goto passing THROUGH the room (transit) reacts
    fresh()
    ie._notes.clear()
    _t9c = NOW + 32000
    door_locks._grant(ARR, R_MID, _t9c)
    door_locks._grant(ARR, R_END, _t9c)
    ie.begin_pose(conn, "embrace", [A, B], _t9c, {A: R_MID, B: R_MID}, by_cid=A)
    L9c = {A: R_MID, B: R_MID, ARR: R_START, PID: R_END}
    ie._begin_goto(conn, FORT, ARR, NAME[ARR], R_END, "dest", L9c, _t9c - 10)
    _g9c = ie._note(ARR).get("goto")
    if _g9c:
        _g9c["last_step_min"] = _t9c - 10
        _g9c["last_step_tick"] = ie._pulse_tick["n"] - 1
    ie._advance_gotos(conn, FORT, L9c, [{"cid": ARR, "name": NAME[ARR]}], PID, [], _t9c)
    check("P9c goto passing THROUGH a room with an embrace (transit) reacts",
          len(pda_mems(ARR)) == 1 and pda_mems(ARR)[0][0].startswith("Walked in on"),
          f"loc={L9c.get(ARR)} mems={pda_mems(ARR)}")

    # (d) lord's companion carried by _party_cross reacts with stay=True (does not leave)
    fresh()
    ie._notes.clear()
    _t9d = NOW + 33000
    ie.begin_pose(conn, "embrace", [A, B], _t9d, {A: R_MID, B: R_MID}, by_cid=A)
    L9d = {A: R_MID, B: R_MID, PID: R_START, ARR: R_START}
    move_engine.configure(
        conn, lambda: L9d,
        party_resolve=lambda old, new, fl, **kw: {"carried": [ARR], "walkers": [ARR]})
    pda.server_pick = lambda prof, *a, **k: "leave"
    try:
        move_engine._party_cross(PID, R_START, R_MID)
    finally:
        pda.server_pick = _real_pick
    check("P9d _party_cross companion reacts with stay=True and stays in room",
          L9d.get(ARR) == R_MID and len(pda_mems(ARR)) == 1
          and json.loads(ledger(ARR)[0][0])["did"] == "showed displeasure",
          f"loc={L9d.get(ARR)} mems={pda_mems(ARR)} led={ledger(ARR)}")

    # (e) NEGATIVES: settle_gotos across the room, and pda _leave walk-out into a kiss
    fresh()
    ie._notes.clear()
    _t9e = NOW + 34000
    door_locks._grant(ARR, R_MID, _t9e)
    ie.begin_pose(conn, "kiss", [A, B], _t9e, {A: R_MID, B: R_MID}, by_cid=A)
    L9e1 = {A: R_MID, B: R_MID, ARR: R_START, PID: R_END}
    ie._begin_goto(conn, FORT, ARR, NAME[ARR], R_MID, "dest", L9e1, _t9e)
    ie.settle_gotos(conn, L9e1, _t9e)
    check("P9e1 NEGATIVE: settle_gotos span jump gives no reaction",
          L9e1.get(ARR) == R_MID and not pda_mems(ARR) and not ledger(ARR),
          f"loc={L9e1.get(ARR)} mems={pda_mems(ARR)}")

    fresh()
    ie._notes.clear()
    _t9e2 = NOW + 34500
    _rex, _ = so._exit_room(conn, ARR, R_START, _t9e2, {ARR: R_START})
    door_locks._grant(ARR, _rex, _t9e2)
    ie.begin_pose(conn, "kiss", [A, B], _t9e2, {A: _rex, B: _rex}, by_cid=A)
    L9e_lv = {A: _rex, B: _rex, ARR: R_START, PID: R_END}
    pda._leave(conn, ARR, NAME[ARR], R_START, L9e_lv, _t9e2)
    check("P9e2 NEGATIVE: pda._leave walk-out into a kiss gives no reaction",
          L9e_lv.get(ARR) == _rex and not pda_mems(ARR) and not ledger(ARR),
          f"loc={L9e_lv.get(ARR)} mems={pda_mems(ARR)}")

    # (e2) R-W4 #4 NEGATIVES: set_npc_live, place_npc, settle_or_threshold, player _write_both
    #      CONTROL: _party_cross carrying a companion in does react
    fresh()
    ie._notes.clear()
    _t9f0 = NOW + 35000
    door_locks._grant(ARR, R_MID, _t9f0)
    ie.begin_pose(conn, "kiss", [A, B], _t9f0, {A: R_MID, B: R_MID}, by_cid=A)
    L9n = {A: R_MID, B: R_MID, ARR: R_START, PID: R_START}
    move_engine.configure(
        conn, lambda: L9n,
        party_resolve=lambda old, new, fl, **kw: {"carried": [ARR], "walkers": [ARR]})
    move_engine.set_npc_live(ARR, R_MID)
    _ok_live = L9n.get(ARR) == R_MID and not pda_mems(ARR)
    L9n[ARR] = R_START
    move_engine.place_npc(ARR, R_MID)
    _ok_place = L9n.get(ARR) == R_MID and not pda_mems(ARR)
    L9n[ARR] = R_START
    ie.settle_or_threshold(conn, ARR, NAME[ARR], R_MID, L9n, _t9f0, "probe")
    _ok_settle = L9n.get(ARR) == R_MID and not pda_mems(ARR)
    _arr_calls = [0]
    _real_on_arr = pda.on_arrival

    def _spy_on_arr(*a, **kw):
        _arr_calls[0] += 1
        return _real_on_arr(*a, **kw)

    pda.on_arrival = _spy_on_arr
    try:
        L9n[PID] = R_START
        move_engine._write_both(PID, R_MID, old=R_START)
        _ok_player = _arr_calls[0] == 0
        # CONTROL: _party_cross carrying ARR into R_MID does fire on_arrival
        L9n[PID] = R_START
        L9n[ARR] = R_START
        move_engine._party_cross(PID, R_START, R_MID)
        _ok_ctrl = _arr_calls[0] >= 1 and len(pda_mems(ARR)) == 1
    finally:
        pda.on_arrival = _real_on_arr
    check("P9e2 NEGATIVES (set_npc_live, place_npc, settle_or_threshold, player _write_both) "
          "give no arrival reaction; CONTROL _party_cross does",
          _ok_live and _ok_place and _ok_settle and _ok_player and _ok_ctrl,
          f"live={_ok_live} place={_ok_place} settle={_ok_settle} "
          f"player={_ok_player} ctrl={_ok_ctrl}")

    # (f) _stage_arrival admit into the lord's room with the lord in an embrace: sees and stays
    fresh()
    ie._notes.clear()
    ie._live_approaches.clear()
    _t9f = NOW + 36000
    door_locks._grant(ARR, R_MID, _t9f)
    ie.begin_pose(conn, "embrace", [PID, A], _t9f, {PID: R_MID, A: R_MID}, by_cid=PID)
    L9f = {PID: R_MID, A: R_MID, ARR: R_START}
    pda.server_pick = lambda prof, *a, **k: "leave"
    try:
        ie._stage_arrival(conn, {"cid": ARR, "name": NAME[ARR], "fort_id": FORT},
                           {"why": "a word", "urgent": True}, L9f, PID, [],
                           R_MID, cordial=True, now_min=_t9f)
    finally:
        pda.server_pick = _real_pick
    check("P9f _stage_arrival admit on lord's embrace: seeker sees and stays",
          L9f.get(ARR) == R_MID and len(pda_mems(ARR)) == 1
          and json.loads(ledger(ARR)[0][0])["did"] == "showed displeasure",
          f"loc={L9f.get(ARR)} mems={pda_mems(ARR)} led={ledger(ARR)}")

    # (g) timing + 0 clock reads on the fast path (200 _set_room calls into an occupied room
    #     with no hold and nobody bare)
    fresh()
    ie._notes.clear()
    outfit_store.bare_index(conn)
    L9g = {A: R_MID, B: R_MID, BYS[0]: R_MID, BYS[1]: R_MID, ARR: R_START}
    _clock_calls = [0]
    _real_now_abs = de.now_abs

    def _spy_now_abs(*a, **kw):
        _clock_calls[0] += 1
        return _real_now_abs(*a, **kw)

    de.now_abs = _spy_now_abs
    try:
        _t0 = _time_p9.perf_counter()
        for _i in range(200):
            ie._set_room(conn, L9g, ARR, R_MID if _i % 2 == 0 else R_START)
        _ms = (_time_p9.perf_counter() - _t0) * 1000.0
    finally:
        de.now_abs = _real_now_abs
    print(f"  [P9g] 200 _set_room calls: {_ms:.1f} ms, clock_calls={_clock_calls[0]}")
    check("P9g 200 _set_room calls into occupied room (no hold, nobody bare): <150 ms and 0 clock reads",
          _ms < 150.0 and _clock_calls[0] == 0,
          f"{_ms:.1f} ms, clock_calls={_clock_calls[0]}")
finally:
    _restore_edge(PID, _orig_pid_loc)
    _restore_edge(ARR, _orig_arr_loc)
    ie._held_poses.clear()
    ie._notes.clear()

# === P10 (on-foot P1.2b, S3.10): outdoor PDA 'leave' withdraws along the street ===
_t9_rows = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1")
if _t9_rows:
    _t9 = _t9_rows[0][0]
    _st9_rows = rows("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
                     "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"t": _t9})
    _L9 = {A: _t9}
    _ex9, _ex9_nm = so._exit_room(conn, A, _t9, NOW + 29000, _L9)
    _dest9 = pda._leave(conn, A, "Bystander", _t9, _L9, NOW + 29000)
    _loc9 = _L9.get(A)
    _t9_loc = (rows("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": _loc9})[0][0]
               if _loc9 else None)
    check("P10 outdoor PDA 'leave' in a town succeeds (no 'no door she may use') and never lands in a Room",
          bool(_dest9) and _loc9 != _t9 and _t9_loc != "Room"
          and (not _st9_rows or _ex9 is not None),
          f"ex={_ex9} dest={_dest9} loc={_loc9} ({_t9_loc})")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("FAILED:", f)
sys.exit(1 if FAILED else 0)
