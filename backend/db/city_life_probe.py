"""City life probe (Living Towns, night run 2026-11-12, plan P8): a city's life above a town's.

Pins `db/city_life.py` and its readers (reeves.town_notables, reeve_choosing.candidates/decide,
schedule_model, holy_day.house_of, finance_works._weeks_needed, towns_book, settlement_charter).

G1  THE GUILDS: one per craft present among the city's shops (the cloth guild holds weavers and
    tailors), none for a craft absent; a town has none.
G2  THE MASTER: the richest keeper of the craft; a tie the eldest, then the lowest id; a child never,
    however rich; a master who dies gives it to the next.
G3  THE NOTABLES: the masters are among reeves.town_notables of a city (the richest first), never of
    a town.
S1  THE SITTING: on the city's weekday (never its faith's own day) 14:00-17:00 each master is "Sitting
    with the guild masters" at the Guildhall (else the City Hall; neither: nowhere); another weekday,
    another hour, a soul who is no master, a town: nothing. The common path reads nothing.
C1  THE CHOOSING: a city's choice (reeve_choosing.candidates, decide on a dead mayor) is a guild master,
    the richest first, ahead of the inn keepers; a town's is the first notable as before.
K1  THE CATHEDRAL: the faith's house of a city with a Church and a Cathedral is the Cathedral; the bishop
    keeps it all day; on a feast every cleric of the faith leads from it; a town's priest is as before.
W1  THE WORKS: the building guilds of a city shorten every work of its county by 5% each (none: 1.0), only
    with a living master; a county without a city is untouched.
B1  THE BOOK: the city's line lists its quarters, each guild once, the Cathedral and the bishop, the
    day the masters sit; a name crosses only when the lord knows it; a town's line has none.
H1  THE CHARTER: every new city has a Guildhall and a Cathedral, with no other building moved.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe city_life_probe
"""
import datetime
import json
import os
import random
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED, NOTES = [], [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def note(msg):
    NOTES.append(msg)
    print(f"[city_life_probe] {msg}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import city_life  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import finance_works as fw  # noqa: E402
from db import holy_day  # noqa: E402
from db import name_knowledge  # noqa: E402
from db import outfit_store  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import religion  # noqa: E402
from db import religion_calendar  # noqa: E402
from db import reeve_choosing as rc  # noqa: E402
from db import reeves  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import town_fair  # noqa: E402
from db import towns_book  # noqa: E402
from db import weather  # noqa: E402

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


g_row = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0][0] if g_row and g_row[0][0] else None) or datetime.date(1066, 3, 1)
PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
YEAR = TODAY.year


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})


def sched(cid, minute, day):
    set_clock(minute, day)
    return sm.resolve_schedule(conn, cid)


def act(cid, minute, day):
    return (sched(cid, minute, day) or {}).get("activity")


_real_weather_at = weather.weather_at


def set_weather_clear():
    def _stub(conn_, node_id=None, minute=None, county_id=None):
        return {"county": county_id, "sky": "clear", "storm": False, "strength": 0.0, "cover": 0.1,
                "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
    weather.weather_at = _stub
    sm._WET_MEMO.clear()


def reset_all():
    holy_day.reset_memo()          # also town_fair and city_life
    city_life.reset_memo()
    rc_reset = getattr(reeves, "reset_notables_memo", None)
    if rc_reset:
        rc_reset()


# ===== the substrate: a seat-county Settlement turned City, a Town beside it ===================
def blob_of(bid):
    r = rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob", {"b": bid})
    try:
        return json.loads(r[0][0]) if r and r[0][0] else {}
    except (TypeError, ValueError):
        return {}


def save_blob(bid, b):
    conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v", {"b": bid, "v": json.dumps(b)})


def set_sub(bid, sub, faith=None, category="Function"):
    b = blob_of(bid)
    b["charter_subcategory"] = sub
    b["charter_category"] = category
    if faith:
        b["faith"] = faith
    else:
        b.pop("faith", None)
    save_blob(bid, b)


def set_kind(sid, kind):
    b = blob_of(sid)
    b["kind"] = kind
    save_blob(sid, b)


def nstruct(sid):
    return rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                "RETURN count(b)", {"s": sid})[0][0]


SEAT = ""
try:
    from db import render_ride
    SEAT = render_ride.seat_county(conn, PID) or ""
except Exception:
    SEAT = ""
settlements = [(nstruct(sid), sid) for (sid,) in rows(
    "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")]
in_seat = {r[0] for r in rows("MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                              "WHERE s.type = 'Settlement' RETURN s.id", {"c": SEAT})} if SEAT else set()
ranked = sorted(settlements, reverse=True)
CITY = next((sid for n, sid in ranked if sid in in_seat and n >= 24), None) or \
    next((sid for n, sid in ranked if n >= 24), None)
check("substrate: a Settlement with houses enough to be a city", bool(CITY))
if not CITY:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
TOWN = next((sid for n, sid in ranked if sid != CITY and n >= 4), None)
COUNTY = clergy_gen._county_above(conn, CITY)
CITY_NAME = rows("MATCH (s:LocationNode {id: $s}) RETURN s.name", {"s": CITY})[0][0]
PRID = holy_day.place_faith(conn, CITY) or "rel_catholic"
WD = holy_day.weekly_day(PRID) or {}
check("substrate: the city keeps a visible faith (not a secret one)", not WD.get("secret", False), PRID)

for sid in [CITY] + ([TOWN] if TOWN else []):
    for h in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                  "RETURN b.id ORDER BY b.id", {"s": sid}):
        if blob_of(h[0]).get("charter_subcategory") in (set(religion.RELIGIOUS_SUBCATS) | {"Guildhall", "City Hall", "Town Hall"}):
            set_sub(h[0], "Small House", category="Residential")
        # a plain house: no craft, no shop (the copy's own shops are not part of this fixture)
        elif blob_of(h[0]).get("charter_subcategory") in city_life.GUILD_OF_SUB:
            set_sub(h[0], "Small House", category="Residential")
HOMES = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                            "RETURN b.id ORDER BY b.id", {"s": CITY})
         if blob_of(r[0]).get("charter_subcategory") not in holy_day.KEEPER_SUBCATS]
check("substrate: homes enough for the fixture's shops", len(HOMES) >= 16, str(len(HOMES)))

SPECIAL = (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
           | set(sm.REEVE_ROLE_NAMES))
cands = [cid for cid, roles, noble in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
    if not noble and not (set(roles or []) & SPECIAL) and not outfit_store.is_martial(roles or [])]
check("substrate: souls enough to keep the fixture", len(cands) >= 40, str(len(cands)))
POOL = list(cands)


def place_soul(cid, struct, roles, gold, dob, faith=PRID):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": struct})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false, c.is_placeholder = true, "
                 "c.gold = $g, c.dob = $d, c.is_dead = false", {"c": cid, "r": roles, "g": int(gold), "d": dob})
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                 {"c": cid, "r": faith})
    L[cid] = struct


def born(years):
    return datetime.date(TODAY.year - years, 2, 9)


# the shops: (subcategory, gold, age) - the tie-breaks are the fixture
SHOP_PLAN = [
    ("Blacksmith", 300, 50),      # 0 the poorer smith
    ("Blacksmith", 900, 40),      # 1 the richer: the smiths' master
    ("Blacksmith", 99999, 12),    # 2 a boy with a forge: never a master
    ("Carpenter", 250, 45),       # 3 tie with the cooper in gold AND age: the lowest id
    ("Cooper", 250, 45),          # 4
    ("Weaver", 400, 61),          # 5 tie with the tailor in gold: the eldest
    ("Tailor", 400, 35),          # 6
    ("Bakery", 120, 38),          # 7 the bakers' master (alone)
]
EXTRA = [("Guildhall", HOMES[8]), ("Cathedral", HOMES[9]), ("Church", HOMES[10]), ("City Hall", HOMES[11])]
SHOPS = []                         # (struct, sub, cid)
for i, (sub, gold, age) in enumerate(SHOP_PLAN):
    struct = HOMES[i]
    set_sub(struct, sub)
    cid = POOL[i]
    place_soul(cid, struct, [city_life._title_of(sub).title()], gold, born(age))
    SHOPS.append((struct, sub, cid))
GUILDHALL, CATHEDRAL, CHURCH, CITYHALL = (h for _s, h in EXTRA)
set_sub(GUILDHALL, "Guildhall", category="Key")
set_sub(CATHEDRAL, "Cathedral", faith=PRID, category="Key")
set_sub(CHURCH, "Church", faith=PRID)
set_sub(CITYHALL, "City Hall", category="Key")
BISHOP, PRIEST, OUTSIDER = POOL[10], POOL[11], POOL[12]
place_soul(BISHOP, CATHEDRAL, ["Bishop"], 50, born(55))
place_soul(PRIEST, CHURCH, ["Priest"], 20, born(40))
place_soul(OUTSIDER, HOMES[12], ["Peasant"], 5, born(30))

# the town beside it: a smith and a hall, never a guild
TOWN_SMITH = None
if TOWN:
    t_homes = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                                  "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id", {"s": TOWN})]
    set_kind(TOWN, "Town")
    if t_homes:
        set_sub(t_homes[0], "Blacksmith")
        TOWN_SMITH = POOL[14]
        place_soul(TOWN_SMITH, t_homes[0], ["Blacksmith"], 700, born(44))
set_kind(CITY, "City")
reset_all()
set_weather_clear()

SMITH_POOR, SMITH_RICH, SMITH_BOY, CARP, COOP, WEAVER, TAILOR, BAKER = (c for _s, _sub, c in SHOPS)
check("substrate: the fixture's settlement is a City by the Mayor's own rule (clergy_gen._kind)",
      city_life.is_city(conn, CITY) and reeves.style_of(conn, CITY) == "Mayor"
      and (TOWN is None or (not city_life.is_city(conn, TOWN) and reeves.style_of(conn, TOWN) == "Reeve")))

# ===== G1: the guilds ================================================================================
D = city_life.day(conn, CITY, TODAY)
by_key = {g["key"]: g for g in D["guilds"]}
check("G1a one guild per craft present: smiths, carpenters and coopers, cloth, bakers - and no more",
      set(by_key) == {"smiths", "woodworkers", "cloth", "bakers"}, str(sorted(by_key)))
check("G1b the cloth guild holds the weaver's and the tailor's shops; the smiths' three forges",
      len(by_key.get("cloth", {}).get("shops", [])) == 2 and len(by_key.get("smiths", {}).get("shops", [])) == 3)
if TOWN:
    check("G1c a town has no guilds, no masters, no hall", city_life.day(conn, TOWN, TODAY)["guilds"] == []
          and city_life.masters(conn, TOWN, TODAY) == [] and not city_life.is_city(conn, TOWN))

# ===== G2: the master =================================================================================
check("G2a the richest keeper is the master (the smiths: 900 over 300)", by_key["smiths"]["master"] == SMITH_RICH)
check("G2b a child is never a master, however rich his forge", by_key["smiths"]["master"] != SMITH_BOY)
check("G2c a tie in gold goes to the eldest (the weaver, 61, over the tailor, 35)",
      by_key["cloth"]["master"] == WEAVER)
check("G2d a tie in gold and age goes to the lowest id",
      by_key["woodworkers"]["master"] == min(CARP, COOP), f"{by_key['woodworkers']['master']} {CARP} {COOP}")
check("G2e the lone baker is the bakers' master", by_key["bakers"]["master"] == BAKER)
order = [m[0] for m in city_life.masters(conn, CITY, TODAY)]
check("G2f the masters are listed richest first",
      order[0] == SMITH_RICH and order[1] == WEAVER and order[-1] == BAKER, str(order))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": SMITH_RICH})
reset_all()
check("G2g a master who dies gives it to the next keeper (the poorer smith, an adult)",
      city_life.day(conn, CITY, TODAY)["guilds"][0]["master"] in (SMITH_POOR,)
      or {g["key"]: g for g in city_life.day(conn, CITY, TODAY)["guilds"]}["smiths"]["master"] == SMITH_POOR)
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": SMITH_RICH})
reset_all()

# ===== G3: the notables ===============================================================================
head = reeves.reeve_of(conn, CITY, create=True)
notes_ = reeves.town_notables(conn, CITY, 12)
nc = [c for c, _w, _p in notes_]
check("G3a the city's notables hold its guild masters (richest first), after the head",
      head and nc[0] == head and nc.index(SMITH_RICH) < nc.index(WEAVER) < nc.index(BAKER), str(nc))
check("G3b ... named as what they are", dict((c, w) for c, w, _p in notes_).get(SMITH_RICH) == "master of the smiths")
if TOWN:
    tn = [c for c, _w, _p in reeves.town_notables(conn, TOWN, 12)]
    check("G3c a town's notables hold no guild master", TOWN_SMITH not in [c for c in tn if c == TOWN_SMITH]
          or "master of" not in " ".join(w for _c, w, _p in reeves.town_notables(conn, TOWN, 12)))

# ===== S1: the sitting ================================================================================
SIT = city_life.sitting_weekday(conn, CITY)
check("S1a the sitting day is Monday to Thursday and never the faith's own weekly day",
      SIT in city_life.SIT_WEEKDAYS and SIT != WD.get("weekday"), f"{SIT} {WD}")


def _quiet_day(weekday):
    for k in range(120):
        d = TODAY + datetime.timedelta(days=k)
        if (d.weekday() == weekday and not town_fair.fair_on(conn, CITY, d)
                and not religion_calendar.feasts_on(d)
                # the CITY'S faith's own rest day (city_life.sitting_weekday avoids only that
                # one): any_day_on counts every visible faith's weekday, which on holloway
                # covered every sitting weekday (Monday rel_matriarchal, Thursday norse/slavic)
                and not holy_day.is_new_year(d) and d.weekday() != WD.get("weekday")):
            return d
    return None


SITDAY = _quiet_day(SIT)
OTHERDAY = next((_quiet_day(w) for w in city_life.SIT_WEEKDAYS if w != SIT and _quiet_day(w)), None)
check("S1b substrate: a quiet sitting day and a quiet other day", bool(SITDAY and OTHERDAY), f"{SITDAY} {OTHERDAY}")
reset_all()
masters_now = [m[0] for m in city_life.masters(conn, CITY, SITDAY)]
a14 = {c: sched(c, 14 * 60 + 30, SITDAY) for c in (SMITH_RICH, WEAVER, BAKER, CARP if CARP in masters_now else COOP)}
check("S1c on the sitting day at half past two each master is 'Sitting with the guild masters' at the Guildhall",
      all((s or {}).get("activity") == city_life.ACT_SITTING and s["node"]["id"] == GUILDHALL for s in a14.values()),
      str({c: (s or {}).get("activity") for c, s in a14.items()}))
check("S1d ... and not before 14:00, from 17:00, nor on another weekday",
      act(SMITH_RICH, 13 * 60 + 59, SITDAY) != city_life.ACT_SITTING
      and act(SMITH_RICH, 17 * 60, SITDAY) != city_life.ACT_SITTING
      and act(SMITH_RICH, 14 * 60 + 30, OTHERDAY) != city_life.ACT_SITTING)
check("S1e a soul who is no master (a poorer smith, a peasant, the boy) is not sitting",
      all(act(c, 14 * 60 + 30, SITDAY) != city_life.ACT_SITTING for c in (SMITH_POOR, SMITH_BOY, OUTSIDER, TAILOR)))
if TOWN_SMITH:
    check("S1f a town's smith, however rich, is not sitting anywhere",
          act(TOWN_SMITH, 14 * 60 + 30, SITDAY) != city_life.ACT_SITTING)
# the hall falls back to the City Hall, and to nothing
set_sub(GUILDHALL, "Small House", category="Residential")
reset_all()
fb = sched(SMITH_RICH, 14 * 60 + 30, SITDAY)
check("S1g with no Guildhall the masters sit in the City Hall",
      (fb or {}).get("activity") == city_life.ACT_SITTING and fb["node"]["id"] == CITYHALL, str(fb))
set_sub(CITYHALL, "Small House", category="Residential")
reset_all()
check("S1h with neither hall there is no sitting (the master keeps his own day)",
      act(SMITH_RICH, 14 * 60 + 30, SITDAY) != city_life.ACT_SITTING)
set_sub(GUILDHALL, "Guildhall", category="Key")
set_sub(CITYHALL, "City Hall", category="Key")
reset_all()
calls = []
_real_day = city_life.day


def _spy(*a, **k):
    calls.append(a)
    return _real_day(*a, **k)


city_life.day = _spy
city_life.guild_post(conn, CITY, SMITH_RICH, OTHERDAY, 14 * 60 + 30)
city_life.guild_post(conn, CITY, SMITH_RICH, SITDAY, 10 * 60)
city_life.day = _real_day
check("S1i the common path (another weekday, another hour) reads nothing", not calls, str(calls))

# ===== C1: the choosing ===============================================================================
d_ord = datetime.date(YEAR, 9, 29).toordinal()
cs = rc.candidates(conn, CITY, {head}, d_ord)
first = [c for c, _w in cs][:4]
check("C1a a city's choice offers its guild masters first, the richest first",
      first == [SMITH_RICH, WEAVER, min(CARP, COOP), max(CARP, COOP)][:len(first)] or
      (first[:2] == [SMITH_RICH, WEAVER] and set(first[2:4]) <= {CARP, COOP, BAKER}), str(first))
check("C1b ... the whole of them ahead of any other notable",
      [c for c, _w in cs][:4] and all(c in {SMITH_RICH, WEAVER, CARP, COOP, BAKER} for c in [c for c, _w in cs][:4]),
      str(cs[:6]))
check("C1c the boy is never offered", SMITH_BOY not in [c for c, _w in cs])
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": head})
dec = rc.decide(conn, CITY, d_ord)
check("C1d a dead mayor is followed by the richest guild master",
      dec["kind"] == "new" and dec["why"] == "dead" and dec["chosen"] == SMITH_RICH, str(dec))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": head})
if TOWN:
    t_head = reeves.reeve_of(conn, TOWN, create=True)
    tcs = rc.candidates(conn, TOWN, {t_head}, d_ord)
    check("C1e a town's choice is the first notable as before (no master among its offers)",
          TOWN_SMITH not in [c for c, w in tcs if w.startswith("master of")], str(tcs[:3]))

# ===== K1: the cathedral ==============================================================================
reset_all()
house = holy_day.house_of(conn, CITY, PRID)
check("K1a the city's house for its faith is the Cathedral, though a Church stands too",
      house and house["id"] == CATHEDRAL, str(house))
set_sub(CATHEDRAL, "Small House", category="Residential")
reset_all()
check("K1b ... and the Church when there is no Cathedral (the preference, not a rule that hides the Church)",
      (holy_day.house_of(conn, CITY, PRID) or {}).get("id") == CHURCH)
set_sub(CATHEDRAL, "Cathedral", faith=PRID, category="Key")
reset_all()
bday = _quiet_day(OTHERDAY.weekday()) if OTHERDAY else TODAY
bs = [sched(BISHOP, m, bday) for m in (7 * 60, 10 * 60, 15 * 60, 18 * 60)]
check("K1c the bishop keeps the Cathedral all day (prayer, the parish)",
      all(s and s["node"]["id"] == CATHEDRAL for s in bs), str([(s or {}).get("node", {}).get("id") for s in bs]))
check("K1d a parish priest of the city keeps his own Church on an ordinary day",
      sched(PRIEST, 10 * 60, bday)["node"]["id"] == CHURCH)
FEASTS = []
for f in (religion_calendar.catalog.get(PRID)["holy_days"].get("festivals", []) or []):
    try:
        d = datetime.date(YEAR, f["month"], f["day"])
    except ValueError:
        continue
    if not town_fair.fair_on(conn, CITY, d):
        FEASTS.append(d)
FEAST = FEASTS[0] if FEASTS else None
if FEAST:
    fday = holy_day.day_of(PRID, FEAST)
    pr = sched(PRIEST, (fday["hour"] + 1) * 60 + 10, FEAST)
    check("K1e on a feast the priest of the faith leads the procession from the CATHEDRAL's door",
          pr and pr.get("activity") == town_fair.ACT_LEADING and pr.get("door_of") == CATHEDRAL, str(pr))
    bo = sched(BISHOP, fday["hour"] * 60 + 10, FEAST)
    check("K1f the bishop leads the feast's office there", bo and bo["node"]["id"] == CATHEDRAL
          and bo.get("activity") == "Leading the holy office", str(bo))
    fa = [sched(c, (fday["hour"] + 1) * 60 + 10, FEAST) for c in (SMITH_POOR, BAKER)]
    check("K1g the faithful's procession is named to the Cathedral's door",
          all(s and s.get("activity") == holy_day.ACT_PROCESSION and s.get("door_of") == CATHEDRAL for s in fa),
          str(fa))
else:
    note("the faith has no feast outside the fair: K1e-g skipped")
if TOWN:
    t_home = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                  "RETURN b.id ORDER BY b.id", {"s": TOWN})[-1][0]
    set_sub(t_home, "Church", faith=PRID)
    t_priest = POOL[15]
    place_soul(t_priest, t_home, ["Priest"], 10, born(41))
    reset_all()
    tp = sched(t_priest, 10 * 60, bday)
    check("K1h a town's priest keeps his church as before", tp and tp["node"]["id"] == t_home, str(tp))
    # K1i-k: a TOWN's priest on his faith's feast (review 2026-11-12): the procession starts from the house of
    # HIS faith (not whichever church-like building the name search finds first), and not in a storm
    if FEAST and len(t_homes) >= 3 and not town_fair.fair_on(conn, TOWN, FEAST):
        from db import religion_catalog as _rcat
        other_faith = next((r for r in _rcat.choosable_ids() if r != PRID), None)
        decoy = next((b for b in t_homes if b != t_home and b != t_homes[0]), None)
        if other_faith and decoy and decoy < t_home:
            set_sub(decoy, "Chapel", faith=other_faith)
            reset_all()
            fday_t = holy_day.day_of(PRID, FEAST)
            real_wx = weather.weather_at
            try:
                weather.weather_at = lambda c_, node_id=None, minute=None, county_id=None: {
                    "county": county_id, "sky": "clear", "storm": False, "strength": 0.0, "cover": 0.1,
                    "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
                sm._WET_MEMO.clear()
                dry = sched(t_priest, (fday_t["hour"] + 1) * 60 + 10, FEAST)
                check("K1i a town priest on his feast leads the procession from the house of HIS faith, "
                      "not the other faith's chapel the name search finds first",
                      dry and dry.get("activity") == town_fair.ACT_LEADING and dry.get("door_of") == t_home,
                      str(dry))
                weather.weather_at = lambda c_, node_id=None, minute=None, county_id=None: {
                    "county": county_id, "sky": "rain", "storm": True, "strength": 0.95, "cover": 0.9,
                    "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
                sm._WET_MEMO.clear()
                wet = sched(t_priest, (fday_t["hour"] + 1) * 60 + 10, FEAST)
                check("K1j ...and in a STORM he does not march out alone (the folk stay indoors)",
                      not wet or wet.get("activity") != town_fair.ACT_LEADING, str(wet))
            finally:
                weather.weather_at = real_wx
                sm._WET_MEMO.clear()
                set_sub(decoy, "Small House", category="Residential")
                reset_all()
        else:
            note("the town has no earlier structure to stand as another faith's chapel: K1i-j skipped")
    else:
        note("no feast outside the fair for the town (or too few houses): K1i-j skipped")

# ===== W1: the works ==================================================================================
spec = {"weeks": 20, "name": "x", "cost_d": 100, "key": "x"}
reset_all()
with_guilds = fw._weeks_needed(conn, COUNTY, spec)
f, names = city_life.works_factor(conn, COUNTY)
check("W1a the smiths and the carpenters and coopers of the city take a tenth off a work of the county",
      abs(f - 0.90) < 1e-9 and sorted(names) == ["Carpenters and Coopers", "Smiths"], f"{f} {names}")
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": SMITH_RICH})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": SMITH_POOR})
reset_all()
f1, names1 = city_life.works_factor(conn, COUNTY)
check("W1b a guild with no living master (the smiths) lends no hands", abs(f1 - 0.95) < 1e-9 and names1 == ["Carpenters and Coopers"],
      f"{f1} {names1}")
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": SMITH_RICH})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": SMITH_POOR})
set_kind(CITY, "Town")
reset_all()
without = fw._weeks_needed(conn, COUNTY, spec)
f0, names0 = city_life.works_factor(conn, COUNTY)
set_kind(CITY, "City")
reset_all()
check("W1c a county without a city is untouched (factor 1.0) and the guilds' weeks are the shorter",
      f0 == 1.0 and names0 == [] and with_guilds < without and with_guilds == int(round(without * 0.9)),
      f"{with_guilds} vs {without}")
check("W1d never below one week", fw._weeks_needed(conn, COUNTY, {"weeks": 1}) >= 1)

# ===== B1: the book ===================================================================================
reset_all()
entry = city_life.book_entry(conn, CITY, PID, TODAY)
keys_seen = [g["key"] for q in entry["quarters"] for g in q["guilds"]]
check("B1a the city's line lists each guild once, in a quarter named for the lord",
      sorted(keys_seen) == ["bakers", "cloth", "smiths", "woodworkers"]
      and all(q["name"] == city_life.QUARTER_NAMES.get(q["key"], q["key"]) for q in entry["quarters"]),
      str(entry["quarters"]))
check("B1b ... with the Cathedral, and the hour the masters sit",
      entry["cathedral"] and entry["cathedral"]["name"]
      and entry["sits"] and entry["sits"]["weekday_s"] == towns_book.WEEKDAYS[SIT], str(entry["cathedral"]) + str(entry["sits"]))
mp = {g["key"]: g["master"] for q in entry["quarters"] for g in q["guilds"]}
check("B1c a master's name does not cross while the lord does not know it",
      mp["smiths"] and mp["smiths"]["cid"] == SMITH_RICH and mp["smiths"]["name"] == "" and not mp["smiths"]["known"], str(mp["smiths"]))
name_knowledge.ensure_knows_name(conn, PID, SMITH_RICH, "probe", 0)
reset_all()
entry2 = city_life.book_entry(conn, CITY, PID, TODAY)
mp2 = {g["key"]: g["master"] for q in entry2["quarters"] for g in q["guilds"]}
check("B1d ... and does once he knows it", mp2["smiths"]["known"] and mp2["smiths"]["name"],
      str(mp2["smiths"]))
check("B1e a Town has no line", TOWN is None or city_life.book_entry(conn, TOWN, PID, TODAY) is None)
if CITY in in_seat:
    view = towns_book.view(conn, PID)
    pl = next((p for p in view["places"] if p["id"] == CITY), None)
    check("B1f the Towns book carries it for a city of the seat county, and none for the rest",
          pl and pl["kind"] == "City" and pl["city"] and pl["city"]["quarters"]
          and all(p["city"] is None for p in view["places"] if p["kind"] != "City"), str(pl and pl.get("city"))[:200])
else:
    note("the fixture city is outside the seat county: B1f skipped")

# ===== H1: the charter ================================================================================
from db import settlement_charter  # noqa: E402

subs_all, keys_n = [], []
for seed in range(40):
    random.seed(seed)
    ch = settlement_charter.SettlementCharter("City", has_river=bool(seed % 2), has_sea=(seed % 3 == 0),
                                              has_mountain=(seed % 5 == 0))
    bl_ = ch.generate_buildings()
    subs_all.append([b["subcategory"] for b in bl_])
    keys_n.append(sum(1 for b in bl_ if b["category"] == "Key"))
if subs_all:
    check("H1a every one of 40 generated cities has a Guildhall and a Cathedral",
          all("Guildhall" in s and "Cathedral" in s for s in subs_all),
          str(sum(1 for s in subs_all if "Guildhall" not in s)))
    check("H1b ... exactly one Guildhall, and the key buildings stay 3 to 5 (clergy_gen_probe C1's count)",
          all(s.count("Guildhall") == 1 for s in subs_all) and all(3 <= n <= 5 for n in keys_n), str(sorted(set(keys_n))))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
