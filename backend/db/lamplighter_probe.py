"""WP-LIFE — the household lights the lamps (db/lamplighter.py).

Headless (NO_LLM), deterministic. The clock is forced minute by minute across
a midwinter day in a real great hall and `lamplighter.on_pass` is asked, as
tick_engine asks it once per stride, what the lord sees:

  M1-M3   the words: plural and singular nouns for every fitting kind
  M4-M6   the names: a stranger is their descriptor, a met-and-named servant
          is their name, a figure in the dark is "someone"
  M7-M16  one line per schedule boundary — dusk, bedtime, the dark of the
          morning, dawn — with the right wording; nothing on an ordinary
          minute; no second beat for a minute already seen; the unnamed line
          with no servant present; nothing with the lord elsewhere or asleep
  M17-M24 the relight: after ten minutes, only with a servant present, never
          while the lord sneaks, at most once an hour per fitting, and never
          over a servant's own hand

OLD WORLDS: the furnisher that hangs Torch Brackets on a great hall's long
walls runs only when a keep materializes, so a hall built before the room
lighting epic carries only its hearth and brazier (kept fires: nothing to
light). If no great hall in this world has two lightable fittings, the probe
hangs two Torch Brackets in the real one, on this world copy — exactly what a
freshly built hall would carry.

Run on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lamplighter_probe
"""
import datetime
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


# --- M1-M3: the words --------------------------------------------------------
for names, want in ((["Torch Bracket", "Torch Bracket"], "torches"),
                    (["Candle Stand", "Candelabrum", "Taper"], "candles"),
                    (["Rushlight Holder"], "rushlights"),
                    (["Wall Sconce"], "sconces"),
                    (["Hanging Lamp", "Sanctuary Lamp"], "lamps"),
                    (["Lantern"], "lanterns"),
                    (["Brazier"], "braziers"),
                    (["Cresset"], "cressets"),
                    (["Candle Stand", "Wall Sconce"], "lights")):
    got = ll.plural_for(names)
    check(f"M1 {names} -> {want!r}", got == want, f"got {got!r}")
for name, want in (("Candle Stand", "candle"), ("Candelabrum", "candle"),
                   ("Rushlight Holder", "rushlight"), ("Wall Sconce", "sconce"),
                   ("Torch Bracket", "torch"), ("Hanging Lamp", "lamp"),
                   ("Sanctuary Lamp", "lamp"), ("Lantern", "lantern"),
                   ("Brazier", "brazier"), ("Cresset", "cresset")):
    got = ll.noun_for(name)[0]
    check(f"M2 one {name!r} is a {want!r}", got == want, f"got {got!r}")
check("M3 a lantern is not a lamp", ll.noun_for("Lantern")[1] == "lanterns")

# --- The stage: a real great hall, its household, the lord ------------------
pid_row = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id LIMIT 1")
assert pid_row, "no player in this world"
PID = pid_row[0][0]

halls = []
for fid, rid, blob, rname in rows(
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE f.type = 'Fortification' AND r.type = 'Room' "
        "RETURN f.id, r.id, r.blob, r.name ORDER BY r.id"):
    if ls._blob(blob).get("room_role") == "great_hall":
        lights = [x for x in ls.room_lights(conn, rid)
                  if ls.is_lightable(x[1])]
        halls.append((len(lights), fid, rid, rname))
assert halls, "no great hall in this world"
halls.sort(key=lambda h: (-min(h[0], 2), h[2]))
n_lights, FORT, HALL, HALL_NAME = halls[0]
if n_lights < 2:
    print(f"  [stage] {HALL_NAME}: {n_lights} lightable fitting(s) — hanging "
          f"two Torch Brackets (an old world's hall)")
    for aid in ("loc_lampprobe_a", "loc_lampprobe_b"):
        probe_fixtures.create_cypher(conn,
            "CREATE (a:LocationNode {id: $id, name: 'Torch Bracket', "
            "type: 'AssetPoint', x: 0.0, y: 0.0, elevation: 0.0, "
            "local_x: 0.0, local_y: 0.0, width: 0.0, height: 0.0, "
            "z_level: 0, polygon: '[]', blob: $b})",
            {"id": aid, "b": json.dumps({"yaw": 0.0})})
        conn.execute("MATCH (r:LocationNode {id: $r}), "
                     "(a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
                     {"r": HALL, "a": aid})
LIGHTS = sorted((x for x in ls.room_lights(conn, HALL)
                 if ls.is_lightable(x[1])), key=lambda x: x[0])
print(f"  [stage] {HALL_NAME} ({HALL}): {[x[1] for x in LIGHTS]}")
# A clean slate: no hand on any of them.
for aid, _n, blob in LIGHTS:
    b = ls._blob(blob)
    for k in ("lit", "lit_at", "by", "relit_at"):
        b.pop(k, None)
    conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b",
                 {"id": aid, "b": json.dumps(b)})
ls.clear_caches()
ALL_NAMES = [x[1] for x in LIGHTS]
REST_NAMES = [x[1] for x in LIGHTS[1:]]      # idx 0 is the hall's watch light

from db.household_generator import role_key_of  # noqa: E402
from db.roster import fort_roster  # noqa: E402
from db import idle_engine as ie  # noqa: E402

DAY1 = datetime.date(1066, 12, 21)
ST1 = world_clock.sun_times(DAY1)
DUSK = ST1["civil_dusk"]
BED = world_clock.bedtime(DAY1)
DAY2 = DAY1 + datetime.timedelta(days=1)
RISE2 = world_clock.rising(DAY2)
DAWN2 = world_clock.sun_times(DAY2)["civil_dawn"]
print(f"  [clock] {DAY1}: dusk {DUSK // 60}:{DUSK % 60:02d}, bed "
      f"{BED // 60}:{BED % 60:02d}; {DAY2}: up {RISE2 // 60}:{RISE2 % 60:02d},"
      f" dawn {DAWN2 // 60}:{DAWN2 % 60:02d}")
assert RISE2 < DAWN2, "midwinter must rise before the light"


def awake(cid, key, date, minute):
    return not ie._is_asleep({"cid": cid, "role_key": key},
                             (minute % 1440) // 60, date.isoformat())


servant = None
for r in sorted(fort_roster(conn, FORT, exclude_player=True),
                key=lambda r: r["id"]):
    key = role_key_of(r["roles"] or [])
    if key == "hall_servant" or (servant is None and key in ll.SERVANT_ROLES):
        if awake(r["id"], key, DAY1, DUSK) and awake(r["id"], key, DAY2, RISE2):
            servant = (r["id"], r["name"], key)
            if key == "hall_servant":
                break
assert servant, "no household servant awake at dusk and at rising"
SID, SNAME, SKEY = servant
print(f"  [stage] servant {SNAME} ({SKEY})")

for q in ("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->"
          "(b:Character {id: $b}) DELETE r",
          "MATCH (a:Character {id: $a})-[r:HAS_MET]->"
          "(b:Character {id: $b}) DELETE r",
          "MATCH (a:Character {id: $b})-[r:HAS_MET]->"
          "(b:Character {id: $a}) DELETE r"):
    conn.execute(q, {"a": PID, "b": SID})
from db import pastime_engine  # noqa: E402
try:
    conn.execute("ALTER TABLE GameState ADD pastime_state STRING DEFAULT ''")
except Exception:
    pass                                     # a booted world has it already
pastime_engine.clear(conn)
from db import sneak_state  # noqa: E402
sneak_state.ensure_column(conn)
sneak_state.clear_sneaking(conn, PID)


def set_clock(date, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": date, "t": int(minute)})


def step(date, minute, locations, minutes=1):
    set_clock(date, minute)
    return ll.on_pass(conn, locations, None, minutes=minutes)


def person():
    return ll._people(conn, [SID], DAY1, DUSK)[0]


# --- M4-M6: the names --------------------------------------------------------
from db.name_knowledge import stranger_descriptor  # noqa: E402
lab = ll.label_for(conn, PID, person(), date=DAY1)
check("M4 a servant never met or named is their descriptor",
      lab != SNAME and lab[:2] in ("A ", "An"), f"got {lab!r}")
from db import acquaintance  # noqa: E402
from db import name_knowledge  # noqa: E402
acquaintance.ensure_has_met(conn, PID, SID)
name_knowledge.ensure_knows_name(conn, PID, SID, "probe", 0)
lab = ll.label_for(conn, PID, person(), date=DAY1)
check("M5 met and named, a servant is their name", lab == SNAME,
      f"got {lab!r}")
check("M6 a figure in the dark is 'someone'",
      ll.label_for(conn, PID, person(), date=DAY1, dark=True,
                   room_id=HALL) == "someone")


def named(tmpl, things):
    return ll._cap(tmpl[0].format(name=SNAME, things=things))


def unnamed(tmpl, things):
    return tmpl[1].format(things=things)


def want(tmpl, things, date, minute):
    return (named(tmpl, things) if awake(SID, SKEY, date, minute)
            else unnamed(tmpl, things))


WITH = {PID: HALL, SID: HALL}
ALONE = {PID: HALL}

# --- M7-M16: the boundaries --------------------------------------------------
got = step(DAY1, DUSK - 1, WITH)
check("M7 nothing the minute before dusk", got == [], f"got {got}")
got = step(DAY1, DUSK, WITH)
exp = want(ll.LINE_LIT_EVENING, ll.plural_for(ALL_NAMES), DAY1, DUSK)
check("M8 dusk: exactly one line, the servant lights the hall",
      got == [exp], f"got {got}, want [{exp!r}]")
check("M8b ...and names the servant the lord knows", SNAME in (got or [""])[0])
lit = ls.room_light(conn, HALL, date=DAY1, minute=DUSK)["lit"]
check("M8c ...and every light in the hall is burning",
      all(lit.get(x[0]) for x in LIGHTS), f"lit={lit}")
got = ll.on_pass(conn, WITH, None, minutes=1)
check("M9 the same minute seen twice (a crossing's pass) beats once",
      got == [], f"got {got}")
got = step(DAY1, DUSK + 5, WITH)
check("M10 nothing on an ordinary evening minute", got == [], f"got {got}")
got = step(DAY1, BED - 1, WITH)
check("M11 nothing the minute before bedtime", got == [], f"got {got}")
got = step(DAY1, BED, WITH)
exp = want(ll.LINE_OUT_NIGHT, ll.plural_for(REST_NAMES), DAY1, BED)
check("M12 bedtime: exactly one line, the lights put out for the night",
      got == [exp], f"got {got}, want [{exp!r}]")
got = step(DAY2, RISE2, WITH)
exp = want(ll.LINE_LIT_MORNING, ll.plural_for(REST_NAMES), DAY2, RISE2)
check("M13 the house rises in the dark: lit against the dark of the morning",
      got == [exp], f"got {got}, want [{exp!r}]")
got = step(DAY2, DAWN2, WITH)
exp = want(ll.LINE_OUT_DAWN, ll.plural_for(ALL_NAMES), DAY2, DAWN2)
check("M14 civil dawn: snuffed, daylight enough",
      got == [exp], f"got {got}, want [{exp!r}]")
# A five-minute stride that spans a boundary still beats, once.
DUSK2 = world_clock.sun_times(DAY2)["civil_dusk"]
got = step(DAY2, DUSK2 + 2, ALONE, minutes=5)
exp = unnamed(ll.LINE_LIT_EVENING, ll.plural_for(ALL_NAMES))
check("M15 no servant present: the unnamed line (and a 5-minute stride "
      "that spans dusk beats once)", got == [exp], f"got {got}, want [{exp!r}]")

DAY3 = DAY2 + datetime.timedelta(days=1)
DUSK3 = world_clock.sun_times(DAY3)["civil_dusk"]
elsewhere = None
for (rid,) in rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                   "(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                   "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                   {"f": FORT}):
    if rid == HALL:
        continue
    # HARNESS: "nothing to light" is the lamplighter's own test (_run): the
    # room's fittings as ITS aperture reads them, so an open-air court (whose
    # torches and braziers ARE lightable out of doors) is not a room where
    # the lord is told nothing.
    _row = rows("MATCH (r:LocationNode {id: $id}) RETURN r.blob, r.z_level, "
                "r.name", {"id": rid})[0]
    _meta = ls._meta_from(_row[0], _row[1], _row[2])
    _ap, _out = ls.room_aperture(_meta[0], _meta[1], _meta[2])
    if _out and _meta[0] not in ls.OUTDOOR_ROLES:
        continue
    if not [x for x in ls.room_lights(conn, rid, outdoor=_out)
            if ls.is_lightable(x[1], _out)]:
        elsewhere = rid
        break
got = step(DAY3, DUSK3, {PID: elsewhere or FORT, SID: HALL})
lit3 = ls.room_light(conn, HALL, date=DAY3, minute=DUSK3)["lit"]
check("M16 the lord elsewhere: the hall is lit and nobody tells him",
      got == [] and all(lit3.get(x[0]) for x in LIGHTS), f"got {got}")

DAY4 = DAY3 + datetime.timedelta(days=1)
DUSK4 = world_clock.sun_times(DAY4)["civil_dusk"]
try:
    pastime_engine._save(conn, {"pid": PID, "activity": "sleep until morning",
                                "started_abs": 0, "planned_minutes": 600,
                                "elapsed": 30, "interrupted": None})
    got = step(DAY4, DUSK4, WITH)
    check("M16b the lord asleep: no beat", got == [], f"got {got}")
    DAY5 = DAY4 + datetime.timedelta(days=1)
    DUSK5 = world_clock.sun_times(DAY5)["civil_dusk"]
    pastime_engine._save(conn, {"pid": PID, "activity": "sleep until morning",
                                "started_abs": 0, "planned_minutes": 600,
                                "elapsed": 600, "interrupted": None})
    got = step(DAY5, DUSK5, WITH)
    check("M16c a sleep that has run its span is over: he sees it",
          len(got) == 1, f"got {got}")
finally:
    pastime_engine.clear(conn)

# --- M17-M24: the relight ----------------------------------------------------
DAY6 = DAY1 + datetime.timedelta(days=5)
FIT = LIGHTS[1] if len(LIGHTS) > 1 else LIGHTS[0]
FIT_ID, FIT_NAME = FIT[0], FIT[1]
ONE = ll.noun_for(FIT_NAME)[0]
T0 = 17 * 60 + 30
set_clock(DAY6, T0)
ls.set_asset_lit(conn, FIT_ID, False, by=PID)
off = ls.room_light(conn, HALL, date=DAY6, minute=T0)["lit"].get(FIT_ID)
check("M17 the lord snuffs a light the house wants burning", off is False)
got = step(DAY6, T0 + 5, WITH)
check("M18 five minutes on: nobody has noticed yet", got == [], f"got {got}")
got = step(DAY6, T0 + 10, ALONE)
check("M19 ten minutes on, no servant in the room: it stays out",
      got == [], f"got {got}")
sneak_state.set_sneaking(conn, PID, DAY6.toordinal() * 1440 + T0 + 11)
check("M20a (the lord is sneaking)", sneak_state.is_sneaking(conn, PID))
got = step(DAY6, T0 + 11, WITH)
check("M20 a servant present but the lord sneaks: no relight",
      got == [], f"got {got}")
sneak_state.clear_sneaking(conn, PID)
got = step(DAY6, T0 + 12, WITH)
exp = ll._cap(ll.LINE_RELIGHT.format(name=SNAME, thing=ONE))
check("M21 a servant finds it out and lights it again",
      got == [exp], f"got {got}, want [{exp!r}]")
blob = ls._blob(rows("MATCH (a:LocationNode {id: $id}) RETURN a.blob",
                     {"id": FIT_ID})[0][0])
t_relit = DAY6.toordinal() * 1440 + T0 + 12
check("M21b the relight is the servant's hand, stamped",
      blob.get("lit") is True and blob.get("by") == SID
      and blob.get("relit_at") == t_relit, f"blob={blob}")
check("M21c ...and the light burns",
      ls.room_light(conn, HALL, date=DAY6, minute=T0 + 12)["lit"].get(FIT_ID)
      is True)
set_clock(DAY6, T0 + 15)
ls.set_asset_lit(conn, FIT_ID, False, by="player")
got = step(DAY6, T0 + 26, WITH)
check("M22 snuffed again: not relit twice inside the hour",
      got == [], f"got {got}")
got = step(DAY6, T0 + 12 + 60, WITH)
check("M23 an hour after the last relight, it is lit again",
      got == [exp], f"got {got}")
set_clock(DAY6, T0 + 12 + 70)
ls.set_asset_lit(conn, FIT_ID, False, by=SID)
got = step(DAY6, T0 + 12 + 60 + 75, WITH)
check("M24 a servant's own hand put it out: it is theirs to keep",
      got == [], f"got {got}")

# --- M25: two rooms' passes interleaved at one minute beat once each ---------
ll.reset()
check("M25 the first room's minute is claimed", ll._claim(conn, "room_a", 7))
check("M25b a second room at the same minute is claimed too",
      ll._claim(conn, "room_b", 7))
check("M25c the first room again, same minute: not twice (the old single "
      "cursor forgot it once another room was seen)",
      ll._claim(conn, "room_a", 7) is False)
ll.reset()

# --- M26: the lord's own light is read for naming, and never fatally --------
_w = ll._carried_weight(conn, PID)
check("M26 the lord's carried light reads as a weight (none lit: 0.0)",
      isinstance(_w, float) and _w >= 0.0, f"got {_w!r}")
_dark_base = {"score": 0.2, "level": "pitch", "lit": {}, "dark": True,
              "outdoor": False, "cls": "common"}
check("M26b a lantern in his hand lifts a pitch room to dim for naming",
      ls.level_rank(ls.with_presence(_dark_base, [], 2.0)["level"])
      > ls.level_rank("dark"))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
