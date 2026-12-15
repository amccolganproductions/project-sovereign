"""WP-NPCLIGHT — souls decide for themselves to light and put out lights.

Headless (NO_LLM), deterministic. The clock is forced, `locations` is a dict
this probe writes, and `lamplighter._npc_run` / `on_pass` are asked, as
tick_engine asks them once per stride, what the souls of the lord's own
building do with their lights:

  N1      the gate: `light` and `snuff` are in INTENTS (which silently
          demotes anything unlisted to brood), their aliases land, the
          schema's enum and the rules' menu offer both
  A1-A7   ARRIVE TO STAY: a soul who comes to stay in a dark room lights one
          light, lowest idx first; the lord sees it only in his own room;
          nobody has arrived on the first pass; a soul walking through does
          not light; a guest with no flame does not
  B0-B6   LAST ONE OUT: the last awake soul out pinches out what a soul's
          hand lit — not what the schedule keeps, not the hall's watch light,
          not with the lord (unhidden) still in the room; lying down to sleep
          does it too
  C1-C3   SNEAKERS: a soul on a secret beat, in its beat's room, with nobody
          else awake there, puts the lights out — quietly, nameless to a lord
          who cannot see it
  D1-D4   THE PRIVATE HOUR: one light goes out, nobody named, only with
          nobody else awake; the household's private-release lane does it
          through _execute, in her own room only
  E0-E6   THE WATCH: a guard on watch finds his torch put out, relights it
          after ten minutes, stamps relit_at, grows suspicious of a skulking
          lord, says it once (the household's relight stays silent), and not
          twice inside the hour
  F0-F7   TEMPERAMENT (the traits are quoted from db/traits.json in
          lamplighter.py): a miser lights only in the pitch dark and pinches
          out his own light as he goes; a fearful soul lying down keeps a
          light; the zealous keep the chapel lamp; where a small child sleeps
          the light is not put out
  G0-G3   NO FIGHTS: one soul's hand on one fitting is spent for the hour;
          nobody's choice undoes a servant's fresh relight
  N2-N4   THE IDLE BRAIN: the ctx knows what the room offers, a `light`
          decision crosses _decide_llm's gate and _execute enacts it through
          act_engine's own verb without moving the clock, `snuff` puts her own
          light out first, a spent hand or an empty room broods; the
          understudy offers them only when the room answers

OLD WORLDS: a keep built before the room lighting epic carries only candle
stands and kept fires. Where a rule needs a fitting a room does not have (a
torch bracket in the guard room, a sanctuary lamp in the chapel), this probe
hangs one on its world copy — exactly what a freshly built keep carries.

Run on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_light_probe
"""
import datetime
import inspect
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import world_clock  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import lamplighter as ll  # noqa: E402
from db import light_state as ls  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import idle_engine as ie  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import sneak_state  # noqa: E402
from db import pastime_engine  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402
from db.memory_gen import _age_on  # noqa: E402

# --- N1: the gate ------------------------------------------------------------
check("N1 `light` is a decidable intent (INTENTS)", "light" in ie.INTENTS)
check("N1b `snuff` is a decidable intent (INTENTS)", "snuff" in ie.INTENTS)
check("N1c the aliases land on them",
      ie.normalize_intent("douse") == "snuff"
      and ie.normalize_intent("light_candle") == "light"
      and ie.normalize_intent("kindle") == "light")
check("N1d no alias steals another intent's name",
      all(k not in ie.INTENTS for k in ie._INTENT_ALIASES))
# Idle v2 (2026-10-06): the schema's intent field is a bare list of names
# (`eat | rest | ... | light | snuff | brood`) - no per-intent gloss in the
# enum any more; the glosses live once, in the rules' menu.
import re as _re  # noqa: E402
_enum_m = _re.search(r"<one of: ([^>]*?) — or", ie.IDLE_STATIC_SCHEMA)
_enum_names = ({x.strip() for x in _enum_m.group(1).split("|")}
               if _enum_m else set())
check("N1e the schema's enum and the rules' menu offer both",
      {"light", "snuff"} <= _enum_names
      and "- light:" in ie.IDLE_STATIC_RULES
      and "- snuff:" in ie.IDLE_STATIC_RULES, str(sorted(_enum_names)))

# --- The stage: the lord's keep ---------------------------------------------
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
if KEEP is None:
    best = rows("MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' "
                "AND s.type = 'Structure' AND r.type = 'Room' "
                "RETURN f.id, s.id, count(r) AS n ORDER BY n DESC, s.id")
    assert best, "no keep in this world"
    FORT, KEEP = best[0][0], best[0][1]
print(f"  [stage] keep {KEEP} of fort {FORT}")

ROOMS = {}
for rid, raw, z, nm in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                            "(r:LocationNode) WHERE r.type = 'Room' "
                            "RETURN r.id, r.blob, r.z_level, r.name "
                            "ORDER BY r.id", {"s": KEEP}):
    meta = ls._meta_from(raw, z, nm)
    ap, out = ls.room_aperture(meta[0], meta[1], meta[2])
    ROOMS[rid] = {"name": nm, "role": meta[0], "outdoor": out, "ap": ap,
                  "cls": ls.schedule_class(meta[0], meta[1], nm,
                                           bedroom=meta[4])}


def lightables(rid):
    return sorted((x for x in ls.room_lights(conn, rid)
                   if ls.is_lightable(x[1], ROOMS[rid]["outdoor"])),
                  key=lambda x: x[0])


_hung = [0]


def hang(rid, name):
    _hung[0] += 1
    aid = f"loc_npclightprobe_{_hung[0]:02d}"
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": aid, "n": name, "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": rid, "a": aid})
    return aid


def clean(rid):
    """No hand on any light of the room: the schedule answers."""
    for aid, _n, blob in ls.room_lights(conn, rid):
        b = ls._blob(blob)
        for k in ("lit", "lit_at", "by", "relit_at"):
            b.pop(k, None)
        conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b",
                     {"id": aid, "b": json.dumps(b)})
    ls.clear_caches()


def blob_of(aid):
    return ls._blob(rows("MATCH (a:LocationNode {id: $id}) RETURN a.blob",
                         {"id": aid})[0][0])


def indoor(cls):
    return [rid for rid, r in sorted(ROOMS.items())
            if r["cls"] == cls and not r["outdoor"] and r["ap"] >= 0.5]


WATCH = next((rid for rid, r in sorted(ROOMS.items())
              if r["cls"] == "watch" and not r["outdoor"]), None) \
    or next((rid for rid, r in sorted(ROOMS.items()) if r["cls"] == "watch"),
            None)
assert WATCH, "no watch room in this keep"
CHAPEL = next((rid for rid, r in sorted(ROOMS.items())
               if r["cls"] == "sacred"), None)
HALL = next((rid for rid, r in sorted(ROOMS.items())
             if r["cls"] == "hall"), None)
_chambers = indoor("chamber")
assert len(_chambers) >= 2, "this keep has fewer than two chambers"
CHAMBER, MCHAMBER = _chambers[0], _chambers[1]
SPECIAL = {CHAMBER, MCHAMBER, WATCH, CHAPEL, HALL}
OTHER = next(rid for rid, r in sorted(ROOMS.items())
             if rid not in SPECIAL and not r["outdoor"]
             and not lightables(rid))            # a bare room: no lights
if not lightables(CHAMBER):
    hang(CHAMBER, "Candle Stand")
if not lightables(MCHAMBER):
    hang(MCHAMBER, "Candle Stand")
M_RUSH = hang(MCHAMBER, "Rushlight Holder")   # the miser's dim little light
W_TORCH = hang(WATCH, "Torch Bracket")
C_LAMP = hang(CHAPEL, "Sanctuary Lamp") if CHAPEL else None
if HALL and len(lightables(HALL)) < 2:
    for _k in range(2 - len(lightables(HALL))):
        hang(HALL, "Torch Bracket")
for rid in (CHAMBER, MCHAMBER, WATCH, CHAPEL, HALL):
    if rid:
        clean(rid)
C_LIGHTS = lightables(CHAMBER)
CANDLE = C_LIGHTS[0][0]
CNOUN = ll.noun_for(C_LIGHTS[0][1])[0]
M_CANDLE = lightables(MCHAMBER)[0][0]
MNOUN = ll.noun_for(lightables(MCHAMBER)[0][1])[0]
print(f"  [stage] chamber {ROOMS[CHAMBER]['name']} {[x[1] for x in C_LIGHTS]};"
      f" miser's {ROOMS[MCHAMBER]['name']}; watch {ROOMS[WATCH]['name']};"
      f" chapel {ROOMS[CHAPEL]['name'] if CHAPEL else None};"
      f" hall {ROOMS[HALL]['name'] if HALL else None};"
      f" bare {ROOMS[OTHER]['name']}")

# --- The clock: consecutive midwinter days from a new moon ------------------
# (The miser's "pitch" wants the moon's faint term small: it goes first.)
_new = min((datetime.date(1066, 11, 20) + datetime.timedelta(days=k)
            for k in range(30)), key=world_clock.moon_illum)
DAYS = [_new + datetime.timedelta(days=k) for k in range(12)]
print(f"  [clock] {DAYS[0]} (moon {world_clock.moon_illum(DAYS[0]):.2f}) "
      f"to {DAYS[-1]}")


def eve(day):
    return world_clock.sun_times(day)["civil_dusk"] + 60


def night(day):
    return world_clock.bedtime(day) + 70


NOON = 12 * 60
WATCH_T = 22 * 60 + 30


def set_clock(day, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": day, "t": int(minute)})


def tick(day, minute):
    return day.toordinal() * 1440 + int(minute)


def npc(locs, day, minute):
    set_clock(day, minute)
    return ll._npc_run(conn, locs, PID)


def hand(aid, lit, by, day, minute):
    set_clock(day, minute)
    assert ls.set_asset_lit(conn, aid, lit, by=by)


def lit_now(rid, aid, day, minute):
    return bool(ls.room_light(conn, rid, date=day, minute=minute)["lit"]
                .get(aid))


def level(rid, day, minute):
    return ls.room_light(conn, rid, date=day, minute=minute)["level"]


def all_out(rid, day, minute, by="player"):
    for aid, _n, _b in lightables(rid):
        hand(aid, False, by, day, minute)


# --- The cast ----------------------------------------------------------------
from db.roster import fort_roster  # noqa: E402
ROSTER = sorted(fort_roster(conn, FORT, exclude_player=True,
                            with_casting=True), key=lambda r: r["id"])
TEMPER = ll.MISER_TRAITS | ll.FEARFUL_TRAITS | ll.PIOUS_TRAITS


def traits(r):
    return set((r.get("visible_traits") or []) + (r.get("hidden_traits") or []))


def rkey(r):
    return role_key_of(r["roles"] or [])


def awake(r, day, minute):
    return not ie._is_asleep({"cid": r["id"], "role_key": rkey(r)},
                             (minute % 1440) // 60, day.isoformat())


def age(r, day):
    return _age_on(r.get("dob"), day)


def adult(r, day):
    a = age(r, day)
    return a is not None and a >= 16


D0 = DAYS[0]
plain = [r for r in ROSTER if adult(r, D0) and not (traits(r) & TEMPER)
         and not r.get("is_placeholder")
         and rkey(r) not in ("guard", "guard_sergeant")
         and all(awake(r, d, eve(d)) and awake(r, d, NOON)
                 and not awake(r, d, night(d)) for d in DAYS)]
assert len(plain) >= 3, f"too few plain souls awake by day ({len(plain)})"
SID, S2, S3 = plain[0]["id"], plain[1]["id"], plain[2]["id"]
SNAME = plain[0]["name"]
print(f"  [cast] {SNAME}, {plain[1]['name']}, {plain[2]['name']}")


def first(pred):
    return next((r for r in ROSTER if pred(r)), None)


MISER = first(lambda r: adult(r, D0) and "Greedy" in traits(r)
              and not (traits(r) & ll.FEARFUL_TRAITS)
              and awake(r, DAYS[0], eve(DAYS[0])) and awake(r, DAYS[8], NOON))
FEAR = first(lambda r: adult(r, D0) and (traits(r) & ll.FEARFUL_TRAITS)
             and not awake(r, DAYS[8], night(DAYS[8])))
PIOUS = first(lambda r: adult(r, D0) and "Zealous" in traits(r)
              and not (traits(r) & (ll.MISER_TRAITS | ll.FEARFUL_TRAITS))
              and awake(r, DAYS[9], NOON))
GUARD = first(lambda r: rkey(r) in ("guard", "guard_sergeant")
              and all(awake(r, d, WATCH_T) for d in (DAYS[6], DAYS[7]))
              and ll._on_watch_of({"cid": r["id"], "role_key": rkey(r)},
                                  WATCH_T // 60, True))
CHILD = first(lambda r: (lambda a: a is not None and 2 <= a
                         < ll.SMALL_CHILD_AGE)(age(r, D0))
              and not awake(r, DAYS[9], night(DAYS[9])))
if CHILD is None and len(plain) > 3:
    # No small child under this roof: on this world COPY, one grown soul of
    # the household is made five (her dob is all the rule reads).
    CHILD = dict(plain[3])
    CHILD["dob"] = datetime.date(D0.year - 5, 1, 1)
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                 {"c": CHILD["id"], "d": CHILD["dob"]})
    if awake(CHILD, DAYS[9], night(DAYS[9])):
        CHILD = None
print(f"  [cast] miser {MISER and MISER['name']}, fearful "
      f"{FEAR and FEAR['name']}, zealous {PIOUS and PIOUS['name']}, guard "
      f"{GUARD and GUARD['name']}, child {CHILD and CHILD['name']}")

# A guest: a living grown soul housed anywhere but under this fort's roof,
# awake. (The set difference in Python — never a correlated NOT EXISTS.)
from db.roster import fort_tree_ids  # noqa: E402
_home_tree = set(fort_tree_ids(conn, FORT))
GUEST = None
_anchors = {}
for gid, gdob, anchor in rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.dob, l.id ORDER BY c.id LIMIT 400"):
    _anchors.setdefault(gid, [gdob, set()])[1].add(anchor)
for gid, (gdob, anchors) in sorted(_anchors.items()):
    if anchors & _home_tree:
        continue
    a = _age_on(gdob, D0)
    if a is not None and a >= 16 and not ie._is_asleep(
            {"cid": gid, "role_key": None}, eve(DAYS[2]) // 60,
            DAYS[2].isoformat()):
        GUEST = gid
        break

# The lord knows these souls by face and name (the beats name them).
from db import acquaintance, name_knowledge  # noqa: E402
for c in [SID] + [x["id"] for x in (MISER, FEAR, PIOUS, GUARD) if x]:
    acquaintance.ensure_has_met(conn, PID, c)
    name_knowledge.ensure_knows_name(conn, PID, c, "probe", 0)
try:
    conn.execute("ALTER TABLE GameState ADD pastime_state STRING DEFAULT ''")
except Exception:
    pass                                     # a booted world has it already
pastime_engine.clear(conn)
sneak_state.ensure_column(conn)
sneak_state.clear_sneaking(conn, PID)


def line(tmpl, name, thing):
    return ll._cap(tmpl.format(name=name, thing=thing))


def sneak(on, day, minute):
    if on:
        sneak_state.dev_set(conn, PID, "on", tick(day, minute))
    else:
        sneak_state.clear_sneaking(conn, PID)


# --- F0-F2: A MISER LIGHTS ONLY IN THE PITCH DARK ------------------------------
if MISER:
    MID, MNAME = MISER["id"], MISER["name"]
    D = DAYS[0]
    E = eve(D)
    ll.npc_reset()
    clean(MCHAMBER)
    all_out(MCHAMBER, D, E - 5)
    hand(M_RUSH, True, "player", D, E - 5)      # one little rushlight burns
    lv = level(MCHAMBER, D, E)
    check("F0 (the miser's room: dark, not pitch)", lv == "dark", f"level {lv}")
    npc({PID: OTHER, MID: OTHER}, D, E)
    npc({PID: OTHER, MID: MCHAMBER}, D, E + 1)
    check("F1 a miser in the merely dark lights nothing more",
          not lit_now(MCHAMBER, M_CANDLE, D, E + 1))
    hand(M_RUSH, False, "player", D, E + 2)
    lv = level(MCHAMBER, D, E + 3)
    npc({PID: OTHER, MID: OTHER}, D, E + 3)
    npc({PID: OTHER, MID: MCHAMBER}, D, E + 4)
    check("F2 in the pitch dark he lights one",
          lv == "pitch" and lit_now(MCHAMBER, M_CANDLE, D, E + 4)
          and blob_of(M_CANDLE).get("by") == MID,
          f"level {lv}, blob={blob_of(M_CANDLE)}")
else:
    print("  (F0-F3 skipped: no Greedy soul in this keep)")

# --- A: ARRIVE TO STAY -----------------------------------------------------------
D = DAYS[1]
E = eve(D)
ll.npc_reset()
clean(CHAMBER)
all_out(CHAMBER, D, E - 5)                       # the lord put them out
check("A0 (the chamber is dark: every light put out)",
      ls.level_rank(level(CHAMBER, D, E)) < ls.level_rank("dim"))
got = npc({PID: CHAMBER, SID: OTHER}, D, E - 1)
check("A1 the first pass sees nobody arrive (they were simply there)",
      got == [], f"got {got}")
got = npc({PID: CHAMBER, SID: CHAMBER}, D, E)
exp = line(ll.LINE_NPC_LIGHTS, SNAME, CNOUN)
check("A2 a soul come to stay lights a light — and the lord sees who",
      got == [exp], f"got {got}, want [{exp!r}]")
b = blob_of(CANDLE)
check("A3 ...the lowest idx first, by the soul's own hand",
      b.get("lit") is True and b.get("by") == SID
      and lit_now(CHAMBER, CANDLE, D, E), f"blob={b}")
check("A3b ...and ONE light only", sum(
    1 for aid, _n, _b in C_LIGHTS if blob_of(aid).get("by") == SID) == 1)

D = DAYS[2]
E = eve(D)
ll.npc_reset()
clean(CHAMBER)
all_out(CHAMBER, D, E - 5)
npc({PID: OTHER, S2: OTHER}, D, E - 1)
got = npc({PID: OTHER, S2: CHAMBER}, D, E)
check("A4 the lord elsewhere: no beat, but the light is lit",
      got == [] and blob_of(CANDLE).get("by") == S2, f"got {got}")

ll.npc_reset()
clean(CHAMBER)
all_out(CHAMBER, D, E + 5)
npc({PID: OTHER, S3: OTHER}, D, E + 6)
ie._note(S3)["goto"] = {"dest": OTHER, "dest_name": "elsewhere"}
npc({PID: OTHER, S3: CHAMBER}, D, E + 7)
check("A5 a soul only walking through lights nothing",
      not lit_now(CHAMBER, CANDLE, D, E + 7), f"blob={blob_of(CANDLE)}")
ie._note(S3)["goto"] = {"dest": CHAMBER, "dest_name": "here"}
ll.npc_reset()
npc({PID: OTHER, S3: OTHER}, D, E + 8)
npc({PID: OTHER, S3: CHAMBER}, D, E + 9)
check("A6 ...but a soul walking TO it (her goto's end) lights one",
      lit_now(CHAMBER, CANDLE, D, E + 9)
      and blob_of(CANDLE).get("by") == S3, f"blob={blob_of(CANDLE)}")
ie._note(S3).pop("goto", None)
if GUEST:
    ll.npc_reset()
    clean(CHAMBER)
    all_out(CHAMBER, D, E + 20)
    npc({PID: OTHER, GUEST: OTHER}, D, E + 21)
    npc({PID: OTHER, GUEST: CHAMBER}, D, E + 22)
    check("A7 a guest from another roof, with no flame here, lights nothing",
          not lit_now(CHAMBER, CANDLE, D, E + 22), f"blob={blob_of(CANDLE)}")
else:
    print("  (A7 skipped: no guest soul found in another fort)")

# --- B: LAST ONE OUT -----------------------------------------------------------------
D = DAYS[3]
ll.npc_reset()
clean(CHAMBER)
hand(CANDLE, True, SID, D, NOON)                 # a soul lit it by day
check("B0 (a soul's light burns by day, the schedule would not keep it)",
      lit_now(CHAMBER, CANDLE, D, NOON + 1))
npc({PID: OTHER, SID: CHAMBER, S2: CHAMBER}, D, NOON + 1)
got = npc({PID: OTHER, SID: OTHER, S2: CHAMBER}, D, NOON + 2)
check("B1 one leaves, another stays: the light burns on",
      lit_now(CHAMBER, CANDLE, D, NOON + 2), f"got {got}")
got = npc({PID: OTHER, SID: OTHER, S2: OTHER}, D, NOON + 3)
check("B2 the last one out pinches it out by her own hand; the lord "
      "elsewhere hears nothing",
      not lit_now(CHAMBER, CANDLE, D, NOON + 3) and got == []
      and blob_of(CANDLE).get("by") == S2,
      f"got {got}, blob={blob_of(CANDLE)}")

ll.npc_reset()
clean(CHAMBER)
hand(CANDLE, True, SID, D, NOON + 20)
sneak(True, D, NOON + 20)
npc({PID: CHAMBER, SID: CHAMBER}, D, NOON + 21)
got = npc({PID: CHAMBER, SID: OTHER}, D, NOON + 22)
exp = line(ll.LINE_NPC_PINCHES, SNAME, CNOUN)
check("B3 the lord hidden in the room sees the last one out pinch it out",
      got == [exp], f"got {got}, want [{exp!r}]")
sneak(False, D, NOON + 23)

ll.npc_reset()
clean(CHAMBER)
hand(CANDLE, True, SID, D, NOON + 30)
npc({PID: CHAMBER, SID: CHAMBER}, D, NOON + 31)
got = npc({PID: CHAMBER, SID: OTHER}, D, NOON + 32)
check("B4 the lord in the room (not hiding): nobody puts his light out",
      lit_now(CHAMBER, CANDLE, D, NOON + 32), f"got {got}")

if HALL:
    H0 = lightables(HALL)[0][0]
    ll.npc_reset()
    clean(HALL)
    hand(H0, True, SID, D, NOON + 40)
    npc({PID: OTHER, SID: HALL}, D, NOON + 41)
    npc({PID: OTHER, SID: OTHER}, D, NOON + 42)
    check("B5 the hall's watch light (idx 0) is never theirs to put out",
          lit_now(HALL, H0, D, NOON + 42), f"blob={blob_of(H0)}")

E = eve(D)
ll.npc_reset()
clean(CHAMBER)
npc({PID: OTHER, SID: CHAMBER}, D, E)
npc({PID: OTHER, SID: OTHER}, D, E + 1)
check("B5b a light the SCHEDULE keeps lit is not put out by the last one out",
      lit_now(CHAMBER, CANDLE, D, E + 1), f"blob={blob_of(CANDLE)}")

D = DAYS[4]
N = night(D)
ll.npc_reset()
clean(CHAMBER)
hand(CANDLE, True, S3, D, N - 5)
check("B6a (a soul's light burns after bedtime)", lit_now(CHAMBER, CANDLE, D, N))
npc({PID: OTHER, SID: OTHER}, D, N)
npc({PID: OTHER, SID: CHAMBER}, D, N + 1)        # comes to bed, asleep
check("B6 lying down to sleep, the last soul about puts it out",
      not lit_now(CHAMBER, CANDLE, D, N + 1)
      and blob_of(CANDLE).get("by") == SID, f"blob={blob_of(CANDLE)}")

# --- C: SNEAKERS ---------------------------------------------------------------------
D = DAYS[5]
E = eve(D)
ll.npc_reset()
clean(CHAMBER)
_real_beats = sneak_state._beat_sneakers
sneak_state._beat_sneakers = lambda _c, _f: {
    S3: {"template": "tryst", "event_id": None, "room": CHAMBER,
         "partner": None}}
try:
    check("C0 (the chamber is lit by the schedule)",
          lit_now(CHAMBER, CANDLE, D, E))
    npc({PID: CHAMBER, S3: OTHER, SID: CHAMBER}, D, E)
    got = npc({PID: CHAMBER, S3: CHAMBER, SID: CHAMBER}, D, E + 1)
    check("C1 someone else awake is there: the skulker leaves the light be",
          lit_now(CHAMBER, CANDLE, D, E + 1), f"got {got}")
    sneak(True, D, E + 2)
    got = npc({PID: CHAMBER, S3: CHAMBER, SID: OTHER}, D, E + 2)
    exp = line(ll.LINE_SNEAK_SNUFF, "someone", CNOUN)
    check("C2 alone (but for a hidden lord), the skulker puts it out, "
          "quietly — and the lord cannot say who",
          not lit_now(CHAMBER, CANDLE, D, E + 2) and exp in got,
          f"got {got}, want {exp!r}")
    check("C3 ...by the skulker's own hand",
          blob_of(CANDLE).get("by") == S3, f"blob={blob_of(CANDLE)}")
    sneak(False, D, E + 3)
finally:
    sneak_state._beat_sneakers = _real_beats

# --- D: THE PRIVATE HOUR -------------------------------------------------------------
E = eve(D) + 30
ll.npc_reset()
clean(CHAMBER)
set_clock(D, E)
got_id = ll.private_moment(conn, CHAMBER, [SID, S2],
                           locations={PID: CHAMBER, SID: CHAMBER,
                                      S2: CHAMBER, S3: CHAMBER},
                           player_id=PID, events=[])
check("D1 somebody else awake is there: nothing is private, nothing goes out",
      got_id is None and lit_now(CHAMBER, CANDLE, D, E), f"id={got_id}")
sneak(True, D, E)
ev = []
got_id = ll.private_moment(conn, CHAMBER, [SID, S2],
                           locations={PID: CHAMBER, SID: CHAMBER, S2: CHAMBER},
                           player_id=PID, events=ev)
exp = ll._cap(ll.LINE_PRIVATE_OUT.format(thing=CNOUN))
check("D2 the pair alone put one light out; nobody named",
      got_id == CANDLE and not lit_now(CHAMBER, CANDLE, D, E)
      and ev == [exp], f"id={got_id}, ev={ev}, want [{exp!r}]")
sneak(False, D, E)

roster = de._load_roster(conn, FORT)
by_cid = {m["cid"]: m for m in roster}
own = None
for rid in _chambers:
    if not lightables(rid):
        continue
    for (cid,) in rows("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode "
                       "{id: $r}) RETURN c.id ORDER BY c.id", {"r": rid}):
        m = by_cid.get(cid)
        if m and cid != PID and adult({"dob": m.get("dob")}, D0):
            own = (rid, m)
            break
    if own:
        break
if own:
    D = DAYS[6]
    E = eve(D)
    ORM, OM = own
    ll.npc_reset()
    clean(ORM)
    O_LIGHT = lightables(ORM)[0][0]
    ONOUN = ll.noun_for(lightables(ORM)[0][1])[0]
    locs = {PID: ORM, OM["cid"]: ORM}
    sneak(True, D, E)
    set_clock(D, E)
    ctx = ie._snapshot_context(conn, FORT, OM, roster, locs, PID,
                               de.now_abs(conn))
    ev = []
    applied = ie._execute(conn, FORT, ctx,
                          {"intent": "private_release", "target": None,
                           "doing": "", "again_min": 30}, locs, PID, ev)
    exp = ll._cap(ll.LINE_PRIVATE_OUT.format(thing=ONOUN))
    check("D3 the household's private hour, in her own room: the light goes "
          "out (through _execute)",
          applied == "private_release:30m"
          and not lit_now(ORM, O_LIGHT, D, E) and exp in ev,
          f"applied={applied}, ev={ev}")
    sneak(False, D, E)
    ll.npc_reset()
    clean(ORM)
    set_clock(D, E + 40)
    ctx = ie._snapshot_context(conn, FORT, OM, roster,
                               {OM["cid"]: OTHER, PID: OTHER}, PID,
                               de.now_abs(conn))
    ie._execute(conn, FORT, ctx,
                {"intent": "private_release", "target": None, "doing": "",
                 "again_min": 30}, {OM["cid"]: OTHER, PID: OTHER}, PID, [])
    check("D4 ...not in a room that is not hers",
          lit_now(ORM, O_LIGHT, D, E + 40))
else:
    print("  (D3-D4 skipped: nobody grown sleeps in a lit chamber here)")

# --- E: THE WATCH --------------------------------------------------------------------
if GUARD:
    GID, GNAME = GUARD["id"], GUARD["name"]
    D = DAYS[6]
    T = WATCH_T
    ll.npc_reset()
    ll.reset()
    clean(WATCH)
    check("E0 (the watch keeps its torch lit after dark)",
          lit_now(WATCH, W_TORCH, D, T))
    sneak(True, D, T)
    hand(W_TORCH, False, "player", D, T)          # the lord puts it out
    npc({PID: WATCH, GID: WATCH}, D, T + 1)
    got = npc({PID: WATCH, GID: WATCH}, D, T + 5)
    check("E1 five minutes on the guard has not found it out",
          not lit_now(WATCH, W_TORCH, D, T + 5), f"got {got}")
    set_clock(D, T + 10)
    got = ll.on_pass(conn, {PID: WATCH, GID: WATCH}, None, minutes=1)
    exp = line(ll.LINE_WATCH_RELIGHT, GNAME, "torch")
    check("E2 ten minutes on the guard on watch finds it out and relights it "
          "— and it is said once",
          got == [exp] and lit_now(WATCH, W_TORCH, D, T + 10),
          f"got {got}, want [{exp!r}]")
    b = blob_of(W_TORCH)
    check("E3 ...by his own hand, and the relight is stamped",
          b.get("by") == GID and b.get("relit_at") == tick(D, T + 10),
          f"blob={b}")
    check("E4 ...and his eyes are sharp against the skulking lord",
          sneak_state._is_suspicious(GID, PID, tick(D, T + 11)))
    sneak(False, D, T + 11)
    hand(W_TORCH, False, "player", D, T + 15)
    got = npc({PID: WATCH, GID: WATCH}, D, T + 30)
    check("E5 put out again: not relit twice inside the hour",
          not lit_now(WATCH, W_TORCH, D, T + 30), f"got {got}")
    D = DAYS[7]
    ll.npc_reset()
    clean(WATCH)
    hand(W_TORCH, False, "player", D, T)
    npc({PID: OTHER, GID: WATCH}, D, T + 1)
    got = npc({PID: OTHER, GID: WATCH}, D, T + 12)
    check("E6 the lord elsewhere: the torch is relit, nobody tells him",
          got == [] and lit_now(WATCH, W_TORCH, D, T + 12), f"got {got}")
else:
    print("  (E skipped: no guard on watch at 22:00 in this keep)")

# --- F3-F7: TEMPERAMENT ----------------------------------------------------------------
if MISER:
    D = DAYS[8]
    ll.npc_reset()
    clean(MCHAMBER)
    hand(M_CANDLE, True, MID, D, NOON)
    npc({PID: MCHAMBER, MID: MCHAMBER, S2: MCHAMBER}, D, NOON + 1)
    got = npc({PID: MCHAMBER, MID: OTHER, S2: MCHAMBER}, D, NOON + 2)
    exp = line(ll.LINE_NPC_PINCHES, MNAME, MNOUN)
    check("F3 a miser pinches out his own light as he goes, company or no, "
          "and the lord watching sees it",
          not lit_now(MCHAMBER, M_CANDLE, D, NOON + 2) and got == [exp],
          f"got {got}, want [{exp!r}]")
if FEAR:
    FID = FEAR["id"]
    D = DAYS[8]
    N = night(D)
    ll.npc_reset()
    clean(CHAMBER)
    npc({PID: OTHER, FID: OTHER}, D, N)
    npc({PID: OTHER, FID: CHAMBER}, D, N + 1)           # lies down, asleep
    check("F4 a fearful soul lying down in the dark keeps a light",
          lit_now(CHAMBER, CANDLE, D, N + 1)
          and blob_of(CANDLE).get("by") == FID, f"blob={blob_of(CANDLE)}")
    npc({PID: OTHER, FID: CHAMBER, SID: CHAMBER}, D, N + 2)
    check("F5 ...and the next to lie down there does not put it out",
          lit_now(CHAMBER, CANDLE, D, N + 2), f"blob={blob_of(CANDLE)}")
else:
    print("  (F4-F5 skipped: no Craven or Paranoid soul asleep at night here)")
if PIOUS and CHAPEL:
    ZID, ZNAME = PIOUS["id"], PIOUS["name"]
    D = DAYS[9]
    ll.npc_reset()
    clean(CHAPEL)
    hand(C_LAMP, False, "player", D, NOON)       # the lord put the lamp out
    npc({PID: CHAPEL, ZID: OTHER}, D, NOON + 1)
    got = npc({PID: CHAPEL, ZID: CHAPEL}, D, NOON + 2)
    exp = line(ll.LINE_NPC_LIGHTS, ZNAME, "lamp")
    check("F6 the zealous keep the chapel lamp, even by day",
          lit_now(CHAPEL, C_LAMP, D, NOON + 2) and got == [exp],
          f"got {got}, want [{exp!r}]")
else:
    print("  (F6 skipped: no Zealous soul or no chapel in this keep)")
if CHILD:
    KID = CHILD["id"]
    D = DAYS[9]
    N = night(D)
    ll.npc_reset()
    clean(CHAMBER)
    hand(CANDLE, True, S3, D, N - 5)
    npc({PID: OTHER, KID: CHAMBER, SID: OTHER}, D, N)
    npc({PID: OTHER, KID: CHAMBER, SID: CHAMBER}, D, N + 1)
    check("F7 where a small child sleeps, the one lying down leaves the "
          "light burning", lit_now(CHAMBER, CANDLE, D, N + 1),
          f"blob={blob_of(CANDLE)}")
else:
    print("  (F7 skipped: no small child asleep at night in this keep)")

# --- G: NO FIGHTS --------------------------------------------------------------------
D = DAYS[10]
E = eve(D)
ll.npc_reset()
clean(CHAMBER)
all_out(CHAMBER, D, E - 5)
npc({PID: OTHER, SID: OTHER}, D, E)
npc({PID: OTHER, SID: CHAMBER}, D, E + 1)
check("G0 (she lights it on coming in)", lit_now(CHAMBER, CANDLE, D, E + 1))
hand(CANDLE, False, "player", D, E + 2)
npc({PID: OTHER, SID: OTHER}, D, E + 3)
npc({PID: OTHER, SID: CHAMBER}, D, E + 4)
check("G1 the same soul, the same light, inside the hour: not again",
      not lit_now(CHAMBER, CANDLE, D, E + 4), f"blob={blob_of(CANDLE)}")
npc({PID: OTHER, SID: OTHER}, D, E + 62)
npc({PID: OTHER, SID: CHAMBER}, D, E + 63)
check("G2 an hour on, she may", lit_now(CHAMBER, CANDLE, D, E + 63))
clean(CHAMBER)
set_clock(D, E + 70)
ll._stamp_relit(conn, CANDLE, tick(D, E + 70))
ls.clear_caches()
got = ll.npc_light(conn, S2, CHAMBER, "snuff",
                   locations={PID: OTHER, S2: CHAMBER}, player_id=PID,
                   events=[])
check("G3 a light a servant relit inside the hour: her choice to snuff it "
      "comes to nothing", got == "brood" and lit_now(CHAMBER, CANDLE, D, E + 70),
      f"got {got}")

# --- N2-N4: the idle brain, end to end ----------------------------------------------
D = DAYS[11]
E = eve(D)
ll.npc_reset()
clean(CHAMBER)
all_out(CHAMBER, D, E - 5)
set_clock(D, E)
member = by_cid.get(SID) or {"cid": SID, "name": SNAME, "role_key": None,
                             "traits": set(), "age": 30}
locs = {PID: CHAMBER, SID: CHAMBER}
ctx = ie._snapshot_context(conn, FORT, member, roster, locs, PID,
                           de.now_abs(conn))
lh = ctx.get("lights_here") or {}
check("N2 the soul's ctx knows what she could do with the lights",
      lh.get("can_light") is True and CANDLE in (lh.get("unlit") or []),
      f"lights_here={lh}")
# v2: the user message is built by idle_render (not inside _decide_llm), so
# the "never reads it" pin watches BOTH: the caller and the renderer.
from db import idle_render as _idle_render  # noqa: E402
check("N2b ...as data only: the decide prompt's user message never reads it",
      "lights_here" not in inspect.getsource(ie._decide_llm)
      and "lights_here" not in inspect.getsource(_idle_render))


class _Msg:
    content = json.dumps({"reasoning": "It is dark.", "intent": "light",
                          "target": None, "resolve": None,
                          "doing": "She lights the candle.", "again_min": 30})
    reasoning_content = None


class _Resp:
    choices = [type("C", (), {"message": _Msg()})()]


class _Stub:
    class chat:
        class completions:
            @staticmethod
            def create(**_kw):
                return _Resp()


dec = ie._decide_llm(_Stub(), ctx)
check("N3 a `light` decision crosses _decide_llm's gate (not brood)",
      dec.get("intent") == "light", f"intent={dec.get('intent')}")
t0 = world_clock.tick_index(conn)
ev = []
applied = ie._execute(conn, FORT, ctx, dec, locs, PID, ev)
exp = line(ll.LINE_NPC_LIGHTS, SNAME, CNOUN)
check("N3b _execute lights it by her own hand, and the lord sees who",
      applied == f"light:{CNOUN}" and blob_of(CANDLE).get("by") == SID
      and exp in ev, f"applied={applied}, ev={ev}")
check("N3c ...and the clock did not move (the pump owns the clock)",
      world_clock.tick_index(conn) == t0)
ctx2 = ie._snapshot_context(conn, FORT, member, roster, locs, PID,
                            de.now_abs(conn))
ev = []
applied = ie._execute(conn, FORT, ctx2, dict(dec, intent="snuff"), locs, PID,
                      ev)
exp = line(ll.LINE_NPC_PINCHES, SNAME, CNOUN)
check("N3d `snuff` puts her own light out first",
      applied == f"snuff:{CNOUN}" and not lit_now(CHAMBER, CANDLE, D, E)
      and exp in ev, f"applied={applied}, ev={ev}")
applied = ie._execute(conn, FORT, ctx2, dict(dec, intent="light"), locs, PID,
                      [])
check("N3e light it again inside the hour: the hand is spent, the hour "
      "broods", applied == "brood", f"applied={applied}")
set_clock(D, E + 80)
applied = ie._execute(conn, FORT, ctx2, dict(dec, intent="snuff"),
                      {PID: OTHER, SID: OTHER}, PID, [])
check("N3f nothing to put out where she stands: brood",
      applied == "brood", f"applied={applied}")

base_ctx = {"cid": SID, "name": SNAME, "letter": None, "arc": None,
            "grudge": None, "flame": None, "goals": [], "co_present": [],
            "traits": [], "values": [], "duty_binds": False, "stress": 0,
            "needs": None, "reach": [], "held": False}
picks = {ie._decide_understudy(dict(base_ctx, now_min=h * 60,
                                    lights_here={"can_light": True}))["intent"]
         for h in range(24)}
check("N4 the understudy may choose `light` when the room is dark and a "
      "flame is to hand", "light" in picks, f"picks={picks}")
picks = {ie._decide_understudy(dict(base_ctx, now_min=h * 60,
                                    lights_here=None))["intent"]
         for h in range(24)}
check("N4b ...and never when the room offers nothing",
      "light" not in picks and "snuff" not in picks, f"picks={picks}")
picks = {ie._decide_understudy(dict(
    base_ctx, now_min=h * 60, traits=["Greedy (a miser)"],
    lights_here={"can_light": False, "needless": ["x"]}))["intent"]
    for h in range(24)}
check("N4c a miser may put out a light nobody needs", "snuff" in picks,
      f"picks={picks}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
