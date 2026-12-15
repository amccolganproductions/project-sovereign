"""Town fair probe (Living Towns, night run 2026-11-12): the feast, the fair and the market day made visible.

Pins `db/town_fair.py` and its readers (holy_day, schedule_model, street_crowd, move_engine.seed_street,
world_api /life, trade_engine, venue_life, calendar_view).

F1  A FEAST OF THE TOWN'S FAITH: holy_day.day_of answers a feast (full rest, the office at the feast
    hour), any_day_on is true on a Tuesday with a feast, the office phases are gather / office /
    PROCESSION (no after-talk) with the window and the sweep boundaries moved to match; the ordinary
    day and the weekly day are as before. In the town: the faithful are "In the procession" at the
    hour after the office, named to the church's door; the street places them along the ROAD ROUTE
    from that door to the square through the hour (nearer the square each ten minutes, on the route,
    never inside a building); the afternoon puts a share of the town at the ale on the green (on the
    market's ground); the street budget is a quarter larger; an ordinary day has none of it.
F2  THE FAIR: a chartered town (a Town or City) has three stable summer days, a village none; the
    budget is raised past the old ceiling; the stalls' extra is doubled; STRANGERS (thin souls of the
    county's other places) are drawn to the square, bounded by their share, "Visiting the fair" and
    sent home after closing; PERFORMERS (the tavern picker, a daytime window) play in the square
    from the town's people; the CONTEST-KEEPER is the richest soul and an arm-wrestle with him moves
    exactly the stake (the existing machinery: fight_law.arm_wrestle); an ordinary day has none.
F3  MARKET DAY: at most one performer, never on an ordinary day; the warden's label is untouched.
F4  THE CALENDAR: the fair is on a lord's own town's calendar, three days, from the start of the year;
    a feast carries the procession hour; the day's order lists them.

Headless (NO_LLM), deterministic, on a world COPY (the cast is minted on the copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_fair_probe
"""
import datetime
import json
import math
import os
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
    print(f"[town_fair_probe] {msg}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import world_api  # noqa: E402
from db import calendar_view  # noqa: E402
from db import fight_law  # noqa: E402
from db import holy_day  # noqa: E402
from db import outfit_store  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import religion  # noqa: E402
from db import religion_calendar  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_fair  # noqa: E402
from db import trade_engine  # noqa: E402
from db import trade_catalog  # noqa: E402
from db import venue_life  # noqa: E402
from db import weather  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, load_cached_layout  # noqa: E402

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


g_row = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0][0] if g_row and g_row[0][0] else None) or datetime.date(1066, 3, 1)
ORIG_TIME = int(g_row[0][1]) if g_row and g_row[0][1] is not None else 480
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
    holy_day.reset_memo()          # also town_fair.reset_memo
    sc.SEED_MEMO.clear()
    sc._PLAN_CACHE.clear()


# ===== the substrate: the largest town, a cast of the place's faith, a church on a door ==========
towns = sorted(((rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                      "WHERE b.type = 'Structure' RETURN count(b)", {"s": sid})[0][0], sid)
                for (sid,) in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                   "RETURN s.id ORDER BY s.id")), reverse=True)
TOWN = next((sid for n, sid in towns if town_fair.chartered_kind(conn, sid)), None)
check("substrate: the world has a chartered town (Town or City) with houses", bool(TOWN))
if not TOWN:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
TOWN_NAME = rows("MATCH (s:LocationNode {id: $s}) RETURN s.name", {"s": TOWN})[0][0]
KIND = sc.place_kind(conn, TOWN)
# the street's plain-day budget before any lift: its share of the town's own people, never under the
# kind's floor (street_crowd.budget since the two-layer crowd, Towns M1)
def BASE():
    return max(float(sc.BUDGET_BY_KIND[KIND]), sc.resident_count(conn, TOWN) * sc.STREET_SHARE)
PRID = holy_day.place_faith(conn, TOWN) or "rel_catholic"
check("substrate: the place keeps a visible faith (not a secret one)",
      not (holy_day.weekly_day(PRID) or {}).get("secret", False), PRID)
HOUSES = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
              "RETURN b.id, b.name, b.type, b.x, b.y ORDER BY b.id", {"s": TOWN})


def blob_of(bid):
    r = rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob", {"b": bid})
    try:
        return json.loads(r[0][0]) if r and r[0][0] else {}
    except (TypeError, ValueError):
        return {}


def set_sub(bid, sub, faith=None):
    b = blob_of(bid)
    b["charter_subcategory"] = sub
    if faith:
        b["faith"] = faith
    else:
        b.pop("faith", None)
    conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v", {"b": bid, "v": json.dumps(b)})
    holy_day.forget(TOWN)


for h in HOUSES:        # the copy's own houses of worship become plain houses: ours is the only one
    if blob_of(h[0]).get("charter_subcategory") in religion.RELIGIOUS_SUBCATS:
        set_sub(h[0], "Small House")
HOMES = [h for h in HOUSES if blob_of(h[0]).get("charter_subcategory") not in holy_day.KEEPER_SUBCATS]
if not load_cached_layout(TOWN):
    ensure_layout_geometry(conn, TOWN)
LAYOUT = load_cached_layout(TOWN) or {}
SLOT_IDS = {s_.get("structure_id") for s_ in (LAYOUT.get("buildings") or []) if s_.get("structure_id")}
church_pool = [h for h in HOMES if h[0] in SLOT_IDS]
check("substrate: a house with a door on the town's layout to be the church", bool(church_pool),
      f"{len(HOMES)} homes, {len(SLOT_IDS)} linked slots")
CHURCH = church_pool[0] if church_pool else HOMES[0]
set_sub(CHURCH[0], "Church", PRID)
CHURCH_NODE = {"id": CHURCH[0], "name": CHURCH[1], "type": CHURCH[2], "x": CHURCH[3], "y": CHURCH[4]}
reset_all()
check("substrate: the real house rule names the church for the place's faith",
      holy_day.house_of(conn, TOWN, PRID) == CHURCH_NODE)
PLAN = sc.plan_for(TOWN, LAYOUT)
check("substrate: the layout has roads, a Market lot and the church's door",
      bool(PLAN.roads) and PLAN.market is not None and CHURCH[0] in PLAN.doors)

# the cast: 170 ordinary souls, the place's faith, thin (placeholders), housed in the town's plain houses
SPECIAL = (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
           | set(sm.REEVE_ROLE_NAMES))
cands = [cid for cid, roles, noble in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
    if not noble and not (set(roles or []) & SPECIAL) and not outfit_store.is_martial(roles or [])]
CAST = cands[:170]
STRANGERS = cands[170:215]
check("substrate: souls enough for a town and for the county's strangers", len(CAST) >= 150 and len(STRANGERS) >= 20,
      f"{len(CAST)} {len(STRANGERS)}")
for i, cid in enumerate(CAST):
    hs = HOMES[i % len(HOMES)][0]
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": hs})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false, "
                 "c.is_placeholder = true, c.gold = 0", {"c": cid, "r": ["Peasant"] if i % 4 == 3 else ["Craftsman"]})
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                 "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": PRID})
    L[cid] = hs
RICH = CAST[7]
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 900", {"c": RICH})
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 400", {"c": CAST[11]})

# the county's other places, and strangers housed there
COUNTY = next((cid for cid, ctype in rows(
    "MATCH (co:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) RETURN co.id, co.type ORDER BY co.id",
    {"s": TOWN}) if ctype == "County"), None)
OTHERS = []
if COUNTY:
    for pid_, ptype in rows("MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(p:LocationNode) "
                            "WHERE p.type IN ['Settlement', 'Village'] AND p.id <> $s RETURN p.id, p.type ORDER BY p.id",
                            {"co": COUNTY, "s": TOWN}):
        hs = rows("MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                  "RETURN b.id ORDER BY b.id", {"p": pid_})
        if hs:
            OTHERS.append((pid_, ptype, [h_[0] for h_ in hs]))
if OTHERS:
    for i, cid in enumerate(STRANGERS):
        pid_, _pt, hs = OTHERS[i % len(OTHERS)]
        home = hs[i % len(hs)]
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                     {"c": cid, "s": home})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Peasant'], c.is_noble = false, "
                     "c.is_placeholder = true", {"c": cid})
        L[cid] = home
else:
    note("the county has no other place with houses: the strangers' checks are skipped")
reset_all()
set_weather_clear()

# ===== the days ============================================================================
FESTIVALS = religion_calendar.catalog.get(PRID)["holy_days"].get("festivals", [])
FAIR_DATES = town_fair.fair_dates(conn, TOWN, YEAR)


def _date_ok(d):
    return d.weekday() in (1, 2) and not town_fair.fair_on(conn, TOWN, d) and not sm._is_market_day(TOWN, d)


FEAST = None
for f in FESTIVALS:
    try:
        d = datetime.date(YEAR, f["month"], f["day"])
    except ValueError:
        continue
    if not town_fair.fair_on(conn, TOWN, d):
        FEAST = d
        break
ORDINARY = next((TODAY + datetime.timedelta(days=k) for k in range(60)
                 if _date_ok(TODAY + datetime.timedelta(days=k))
                 and not religion_calendar.feasts_on(TODAY + datetime.timedelta(days=k))
                 and not holy_day.is_new_year(TODAY + datetime.timedelta(days=k))), None)
MARKET = next((TODAY + datetime.timedelta(days=k) for k in range(60)
               if sm._is_market_day(TOWN, TODAY + datetime.timedelta(days=k))
               and not town_fair.fair_on(conn, TOWN, TODAY + datetime.timedelta(days=k))
               and not religion_calendar.feasts_on(TODAY + datetime.timedelta(days=k))), None)
check("substrate: a feast, a fair, an ordinary day and a market day for the town",
      bool(FEAST and len(FAIR_DATES) == 3 and ORDINARY and MARKET), f"{FEAST} {FAIR_DATES} {ORDINARY} {MARKET}")
FAIR1 = FAIR_DATES[1]
FDAY = holy_day.day_of(PRID, FEAST)
HOUR = FDAY["hour"]
PROC0, PROC1 = HOUR * 60 + 60, HOUR * 60 + 120

# ===== F1: the feast, in the rules =========================================================
check("F1a day_of answers a feast: a full rest, the feast hour, the feast def",
      FDAY and FDAY["rest"] == "full" and FDAY.get("feast") and 8 <= HOUR <= 13 and not FDAY["secret"], str(FDAY))
check("F1b any_day_on is true on a feast that is no weekly day, false on an ordinary day",
      holy_day.any_day_on(FEAST) and not holy_day.any_day_on(ORDINARY))
phases = [holy_day.office_phase(FDAY, m) for m in (HOUR * 60 - 31, HOUR * 60 - 30, HOUR * 60, HOUR * 60 + 59,
                                                    PROC0, PROC1 - 1, PROC1, PROC1 + 29)]
check("F1c the feast's phases: gather, office, then the PROCESSION for an hour, no after-talk",
      phases == [None, "gather", "office", "office", "procession", "procession", None, None], str(phases))
check("F1d the window and the sweep boundaries follow",
      holy_day.office_window(FDAY) == (HOUR * 60 - 30, PROC1)
      and holy_day.boundary_between(FEAST, PROC1 - 1, PROC1)
      and holy_day.office_on_now(FEAST, HOUR * 60 + 5) and not holy_day.office_on_now(FEAST, PROC0 + 5))
WEEKLY = next((TODAY + datetime.timedelta(days=k) for k in range(14)
               if holy_day.day_of(PRID, TODAY + datetime.timedelta(days=k))
               and not holy_day.day_of(PRID, TODAY + datetime.timedelta(days=k)).get("feast")), None)
if WEEKLY:
    wd = holy_day.day_of(PRID, WEEKLY)
    check("F1e the weekly day is as before: an after-talk of 30 minutes, no procession",
          holy_day.office_phase(wd, wd["hour"] * 60 + 60) == "after"
          and holy_day.office_phase(wd, wd["hour"] * 60 + 90) is None
          and holy_day.office_window(wd) == (wd["hour"] * 60 - 30, wd["hour"] * 60 + 90))
tengri = holy_day.day_of("rel_tengri", datetime.date(YEAR, 3, 21))
norse = holy_day.day_of("rel_norse", datetime.date(YEAR, 6, 21))
sunni = holy_day.day_of("rel_sunni", datetime.date(YEAR, 5, 20))
check("F1f a faith with no weekly day keeps its feast; a night or evening rite holds a feast by day; "
      "a daytime service hour stands",
      tengri and tengri["hour"] == holy_day.FEAST_DEFAULT_HOUR and norse and norse["hour"] == 10
      and sunni and sunni["hour"] == 12, f"{tengri} {norse} {sunni}")

# the town: souls of the faith on the feast
sample = CAST[:60]
procs = {c: sched(c, PROC0 + 15, FEAST) for c in sample}
check("F1g the faithful are 'In the procession' the hour after the office, named to the church's door",
      all((s or {}).get("activity") == holy_day.ACT_PROCESSION and s.get("door_of") == CHURCH[0]
          and s["node"]["id"] == TOWN for s in procs.values()),
      str({c: (s or {}).get("activity") for c, s in list(procs.items())[:3]}))
off = {c: act(c, HOUR * 60 + 20, FEAST) for c in sample[:20]}
check("F1h ... at the church for the office before it (as the weekly day)",
      all(a == holy_day.ACT_OFFICE for a in off.values()), str(set(off.values())))
noon = {c: act(c, PROC1 + 90, FEAST) for c in sample[:30]}
check("F1i ... and the procession is over by then: nobody still in it, nobody labouring",
      holy_day.ACT_PROCESSION not in noon.values()
      and not any(a in ("At their labours", "In the fields") for a in noon.values()), str(set(noon.values())))
check("F1j the ordinary day has no procession, no green, no fair label (the same souls)",
      not any(act(c, m, ORDINARY) in (holy_day.ACT_PROCESSION, town_fair.ACT_GREEN, town_fair.ACT_FAIR)
              for c in sample[:30] for m in (PROC0 + 15, 15 * 60)))

# the street places them along the route
route = PLAN.procession_route(CHURCH[0])
check("F1k the procession has a road route from the church door to the square", bool(route) and len(route) >= 3,
      str(route and len(route)))
if route:
    rlen = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(route, route[1:]))
    cx, cz = PLAN.square_centre()

    def seg_dist(px, pz):
        best = 1e9
        for (x1, z1), (x2, z2) in zip(route, route[1:]):
            best = min(best, sc._seg_dist(px, pz, x1, z1, x2, z2))
        return best

    def route_rem(px, pz):
        best_d, best_s, acc = 1e9, 0.0, 0.0
        for (x1, z1), (x2, z2) in zip(route, route[1:]):
            dx, dz = x2 - x1, z2 - z1
            l2 = dx * dx + dz * dz
            u = 0.0 if l2 <= 1e-12 else max(0.0, min(1.0, ((px - x1) * dx + (pz - z1) * dz) / l2))
            qx, qz = x1 + u * dx, z1 + u * dz
            d = math.hypot(px - qx, pz - qz)
            seg_len = math.sqrt(l2)
            if d < best_d:
                best_d = d
                best_s = acc + u * seg_len
            acc += seg_len
        return max(0.0, rlen - best_s)

    means, offroute, inside = [], [], []
    for mm in (0, 15, 30, 45, 59):
        ds = []
        for c in sample:
            x, z = PLAN.place(c, holy_day.ACT_PROCESSION, HOUR + 1, mm, door_of=CHURCH[0])
            ds.append(route_rem(x, z))
            if seg_dist(x, z) > 2.5:
                offroute.append((mm, c, round(seg_dist(x, z), 1)))
            if PLAN.in_footprint(x, z, 0.0):
                inside.append((mm, c))
        means.append(sum(ds) / len(ds))
    check("F1l the column walks to the square: nearer it at 10, 25, 40 and 55 minutes into the hour",
          all(a > b for a, b in zip(means, means[1:])), str([round(m) for m in means]))
    check("F1m ...every one of them within 2.5 m of the route, none inside a building",
          not offroute and not inside, f"{offroute[:3]} {inside[:3]}")
    xs = [PLAN.place(c, holy_day.ACT_PROCESSION, HOUR + 1, 59, door_of=CHURCH[0]) for c in sample]
    far_end = max(math.hypot(x - cx, z - cz) for x, z in xs)
    check("F1n ...and by the hour's end all are at the square", far_end <= 0.06 * rlen + 4.0,
          f"{far_end:.1f} of route {rlen:.0f}")
    lead = PLAN.place(sample[0], town_fair.ACT_LEADING, HOUR + 1, 30, door_of=CHURCH[0])
    check("F1o the priest leads: placed at the column's head (nearest the square)",
          math.hypot(lead[0] - cx, lead[1] - cz)
          <= min(math.hypot(x - cx, z - cz) for x, z in
                 [PLAN.place(c, holy_day.ACT_PROCESSION, HOUR + 1, 30, door_of=CHURCH[0]) for c in sample]) + 3.0)
check("F1p classify: the procession labels walk the route, nothing else does",
      sc.StreetPlan.classify(holy_day.ACT_PROCESSION) == "procession"
      and sc.StreetPlan.classify(town_fair.ACT_LEADING) == "procession"
      and sc.StreetPlan.classify(holy_day.ACT_OFFICE) == "streets")

# the ale on the green
green = {c: act(c, 15 * 60, FEAST) for c in CAST}
n_green = sum(1 for a in green.values() if a == town_fair.ACT_GREEN)
check("F1q the afternoon puts a share of the town (a fifth to two thirds) at the ale on the green",
      0.2 <= n_green / len(CAST) <= 0.7, f"{n_green}/{len(CAST)}")
check("F1r ...not before 14:00 nor from 17:00",
      not any(act(c, 13 * 60 + 30, FEAST) == town_fair.ACT_GREEN or act(c, 17 * 60 + 5, FEAST) == town_fair.ACT_GREEN
              for c in CAST[:40]))
gx = [PLAN.place(c, town_fair.ACT_GREEN, 15, 10) for c, a in green.items() if a == town_fair.ACT_GREEN]
check("F1s ...standing on the market's ground", all(PLAN.on_market(x, z, 8.0) for x, z in gx), str(len(gx)))
sc_feast = sc.budget(conn, TOWN, FEAST)
boost = max(town_fair.FEAST_BOOST, sc.MARKET_DAY_BOOST if sm._is_market_day(TOWN, FEAST) else 1.0)
check("F1t the street budget on a feast is a quarter larger (not stacked on the market day)",
      sc_feast == int(round(BASE() * boost)) and sc_feast > sc.budget(conn, TOWN, ORDINARY),
      f"{sc_feast} vs {sc.budget(conn, TOWN, ORDINARY)} base {BASE():.1f}")
_f1u_eve = venue_life._service_eve(PRID, FEAST)
_f1u_base = next(
    (FEAST + datetime.timedelta(days=k) for k in range(1, 30)
     if not venue_life._feast_today(PRID, FEAST + datetime.timedelta(days=k))
     and venue_life._service_eve(PRID, FEAST + datetime.timedelta(days=k)) == _f1u_eve),
    ORDINARY,
)
check("F1u taverns: a feast doubles the habit, the fair counts as a market day for a house",
      venue_life._is_fair(conn, TOWN, FAIR1) and not venue_life._is_fair(conn, TOWN, ORDINARY)
      and venue_life.habit_p({"id": "x", "age": 30, "traits": [], "roles": [], "faith": PRID}, FEAST)
      >= 1.9 * venue_life.habit_p({"id": "x", "age": 30, "traits": [], "roles": [], "faith": PRID}, _f1u_base))

# ===== F2: the fair ========================================================================
check("F2a the fair is three consecutive summer days, the same on every ask, none for a village",
      len(FAIR_DATES) == 3 and FAIR_DATES[1] - FAIR_DATES[0] == datetime.timedelta(days=1)
      and datetime.date(YEAR, 6, 10) <= FAIR_DATES[0] <= datetime.date(YEAR, 8, 5)
      and town_fair.fair_dates(conn, TOWN, YEAR) == FAIR_DATES
      and [town_fair.fair_index(conn, TOWN, d) for d in FAIR_DATES] == [0, 1, 2]
      and town_fair.fair_index(conn, TOWN, FAIR_DATES[0] - datetime.timedelta(days=1)) is None
      and town_fair.fair_index(conn, TOWN, FAIR_DATES[2] + datetime.timedelta(days=1)) is None)
village = next((sid for (sid,) in rows("MATCH (s:LocationNode) WHERE s.type = 'Village' RETURN s.id ORDER BY s.id")), None)
starts = {town_fair.fair_start(f"loc_{i}", YEAR) for i in range(30)}
check("F2b a village has no fair; towns differ among themselves (a hash of the id)",
      (village is None or not town_fair.fair_dates(conn, village, YEAR)) and len(starts) >= 8, str(len(starts)))
fb = sc.budget(conn, TOWN, FAIR1)
check("F2c the fair's budget is the bigger boost (above the market day's), past the old ceiling of 60 for a city",
      fb == int(round(BASE() * town_fair.FAIR_BOOST)) and fb > sc.budget(conn, TOWN, MARKET)
      and (KIND != "City" or fb > 60), f"{fb} base {BASE():.1f} {KIND} market {sc.budget(conn, TOWN, MARKET)}")

# the stalls' extra, doubled
base_loaf = dict(trade_catalog.SHOP_STOCK["Market"]).get("loaf", 0)
blob_f, blob_o = {}, {}
trade_engine._ensure_market_day(blob_f, "Market", TOWN, FAIR1, {"stock": {}}, None, None, conn=conn)
mday = next((d for d in (TODAY + datetime.timedelta(days=k) for k in range(30))
             if sm._is_market_day(TOWN, d) and not town_fair.fair_on(conn, TOWN, d)), None)
trade_engine._ensure_market_day(blob_o, "Market", TOWN, mday, {"stock": {}}, None, None, conn=conn)
check("F2d the Market's extra stands twice as full on a day of the fair as on a market day",
      base_loaf > 0 and (blob_f.get("market_day") or {}).get("extra", {}).get("loaf") == 2 * base_loaf
      and (blob_o.get("market_day") or {}).get("extra", {}).get("loaf") == base_loaf,
      f"{blob_f} {blob_o}")
blob_n = {}
check("F2e ...and the ordinary day has none",
      not trade_engine._ensure_market_day(blob_n, "Market", TOWN, ORDINARY, {"stock": {}}, None, None, conn=conn)
      and "market_day" not in blob_n)

# more at the stalls
mk_fair = sum(1 for c in CAST if act(c, 14 * 60 + 30, FAIR1) in ("At the market", town_fair.ACT_GREEN))
mk_ord = sum(1 for c in CAST if act(c, 14 * 60 + 30, ORDINARY) == "At the market")
check("F2f more of the town are in the square (stalls or green) at half past two on a day of the fair", mk_fair > mk_ord,
      f"{mk_fair} vs {mk_ord}")
import world_clock as _wc_tf
_ord_cl = _wc_tf.market_hours(ORDINARY, is_fair=False)[1]
_fair_cl = _wc_tf.market_hours(FAIR1, is_fair=True)[1]
_late_m = _ord_cl + 11
late = sum(1 for c in CAST if act(c, _late_m, FAIR1) == "At the market")
late_o = sum(1 for c in CAST if act(c, _late_m, ORDINARY) == "At the market")
check("F2g ...and the stalls stay open past the ordinary market close until the fair closes",
      _fair_cl > _ord_cl and late > 0 and late_o == 0, f"{late} vs {late_o} (at {_late_m}, ord {_ord_cl}, fair {_fair_cl})")


def clear_street():
    for cid in [c for c, loc in list(L.items()) if loc == TOWN and c != PID]:
        L.pop(cid, None)
    sc.SEED_MEMO.clear()
    town_fair.VISITING.clear()


def on_street():
    return {c for c, loc in L.items() if loc == TOWN and c != PID}


HOMED = {r[0] for r in rows("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $s}) RETURN c.id", {"s": TOWN})}

if OTHERS:
    # strangers drawn to the square
    clear_street()
    set_clock(11 * 60 + 5, FAIR1)
    L[PID] = TOWN
    move_engine.seed_street(TOWN)
    st = {c for c in on_street() if c in town_fair.VISITING}
    room = town_fair.stranger_room(conn, TOWN, FAIR1, fb)
    check("F2h strangers are drawn to the fair's square: some, bounded by their share of the budget",
          1 <= len(st) <= room and len(on_street() - HOMED) <= fb,
          f"{len(st)} strangers, room {room}, street {len(on_street() - HOMED)}, budget {fb}")
    check("F2i ...thin souls of the county's OTHER places, 'Visiting the fair' until it closes",
          all((sm.resolve_schedule(conn, c) or {}).get("activity") == town_fair.ACT_FAIR
                  and (sm.resolve_schedule(conn, c) or {}).get("node", {}).get("id") == TOWN for c in st),
          str([(sm.resolve_schedule(conn, c) or {}).get("activity") for c in list(st)[:3]]))
    check("F2j ...whose own house is in another place of the county",
          all(rows("MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $c}) "
                   "RETURN p.id", {"c": c})[0][0] != TOWN for c in st))
    again = move_engine.seed_street(TOWN)
    st2 = {c for c in on_street() if c in town_fair.VISITING}
    check("F2k a second look within the quarter hour stands no more strangers than their share", len(st2) <= room,
          f"{len(st2)} room {room}")
    # a save RELOADED mid-fair: the strangers' places come back with the save, the per-process VISITING
    # memo does not - they are re-marked as visiting (else the street sweep sends them home mid-fair and a
    # second batch is stood on top of the first)
    kept_st = set(st2)
    town_fair.VISITING.clear()
    sc.SEED_MEMO.clear()
    real_sweep, sent_home = tick_engine._street_home_sweep, []

    def spy_sweep(*a, **k):
        r = real_sweep(*a, **k)
        sent_home.append(set(kept_st) - on_street())
        return r

    tick_engine._street_home_sweep = spy_sweep
    try:
        move_engine.seed_street(TOWN)
    finally:
        tick_engine._street_home_sweep = real_sweep
    now_vis = {c for c in on_street() if c in town_fair.VISITING}
    check("F2k2 a reload mid-fair: the strangers already standing are marked visiting again BEFORE the street "
          "is swept (the sweep sends none of them home), no second batch beside them",
          sent_home and not any(sent_home) and kept_st <= now_vis and len(now_vis) <= room,
          f"swept home {[len(x) for x in sent_home]}, {len(kept_st - now_vis)} lost, {len(now_vis)} visiting, "
          f"room {room}")
    # FX4 B7: a reload with the lord INSIDE a town building - no seed_street runs, the first tick's own
    # street sweep must restore them before it sweeps (else it sends the saved strangers home mid-fair)
    town_fair.VISITING.clear()
    sc.SEED_MEMO.clear()
    tick_engine._street_home_sweep(TOWN, L, set(), FAIR1.toordinal() * 1440 + 11 * 60 + 10, force=True)
    check("F2k3 a reload inside a town building: the first street sweep leaves the saved strangers be",
          kept_st <= on_street() and kept_st <= set(town_fair.VISITING),
          f"{len(kept_st - on_street())} swept home, {len(kept_st - set(town_fair.VISITING))} unmarked")
    life = world_api.world_settlement_life(TOWN)
    vis = [p for p in life["people"] if p["activity"] == town_fair.ACT_FAIR]
    check("F2l /life draws them, 'Visiting the fair', on the market's ground",
          len(vis) >= 1 and all(PLAN.on_market(p["x"], p["z"], 8.0) for p in vis), str(len(vis)))
    check("F2m /life tells the day: fair day 2 of 3", (life.get("town_day") or {}).get("fair") == 1,
          str(life.get("town_day")))
    # the sweep before fair dispersal leaves them be; after closing it sends them home
    _still_open_m = _fair_cl - 25
    set_clock(_still_open_m, FAIR1)
    tick_engine._street_home_sweep(TOWN, L, set(), FAIR1.toordinal() * 1440 + _still_open_m, force=True)
    check("F2n the sweep before fair dispersal leaves them be (the fair is still open)", set(st) <= on_street(),
          f"{len(set(st) - on_street())} sent home early")
    _closed_m = _fair_cl + 20
    set_clock(_closed_m, FAIR1)
    tick_engine._street_home_sweep(TOWN, L, set(), FAIR1.toordinal() * 1440 + _closed_m, force=True)
    check("F2o after closing the sweep sends every stranger home", not (on_street() & set(st)),
          str(len(on_street() & set(st))))
    # an ordinary day: none
    clear_street()
    set_clock(11 * 60 + 5, ORDINARY)
    move_engine.seed_street(TOWN)
    check("F2p an ordinary day draws no stranger", not any(c in town_fair.VISITING for c in on_street())
          and not (on_street() & set(STRANGERS)))
    # before the fair opens
    clear_street()
    set_clock(8 * 60 + 20, FAIR1)
    move_engine.seed_street(TOWN)
    check("F2q ... and none before it opens (08:20 of the fair's day)", not (on_street() & set(STRANGERS)))

# performers
perf_f = town_fair.cast(conn, TOWN, FAIR1)
pf = perf_f["performers"]
RES_IDS = {c for c, _g in town_fair._residents(conn, TOWN, FAIR1)}
check("F2r the fair has performers in the square (up to three, all different, all grown ordinary people of the town)",
      1 <= len(pf) <= town_fair.PERFORMERS_FAIR and len({p["cid"] for p in pf}) == len(pf)
      and all(p["cid"] in RES_IDS for p in pf), str(pf))
if pf:
    p0 = pf[0]
    mid = (p0["start"] + p0["end"]) // 2
    a0 = act(p0["cid"], mid, FAIR1)
    check("F2s a performer's day names the square: 'Playing the <instrument>' or 'Juggling' in the square",
          a0 == p0["activity"] and a0.endswith(" in the square")
          and (a0 == town_fair.ACT_JUGGLE or any(i in a0 for i in venue_life.INSTRUMENTS)), str(a0))
    px, pz = PLAN.place(p0["cid"], a0, mid // 60, mid % 60)
    cx, cz = PLAN.square_centre()
    check("F2t ...and he stands in the middle of the square (within 4 m), never in a building",
          math.hypot(px - cx, pz - cz) <= 4.0 and not PLAN.in_footprint(px, pz))
    check("F2u ...outside his stretch he is the townsman he was",
          act(p0["cid"], p0["start"] - 90, FAIR1) != a0 and act(p0["cid"], 17 * 60 + 30, FAIR1) != a0)
    clear_street()
    set_clock(mid + 3, FAIR1)
    move_engine.seed_street(TOWN)
    check("F2v the street seeds him first (asked for ahead of the town)", p0["cid"] in on_street())

# the contest-keeper and the contest
kp = perf_f["keeper"]
taken = {p["cid"] for p in pf}
rich_list = sorted(((g, c) for c, g in town_fair._residents(conn, TOWN, FAIR1) if g >= town_fair.KEEPER_PURSE_MIN
                    and c not in taken), key=lambda t: (-t[0], t[1]))
check("F2w the contest-keeper is the richest ordinary soul who can stand a stake (not a performer)",
      kp and rich_list and kp["cid"] == rich_list[0][1], f"{kp} {rich_list[:2]}")
if kp:
    KID = kp["cid"]
    check("F2x ...keeping the contests at the green from 10:00 to 16:00",
          act(KID, 12 * 60, FAIR1) == town_fair.ACT_KEEPER and act(KID, 9 * 60, FAIR1) != town_fair.ACT_KEEPER
          and act(KID, 16 * 60 + 30, FAIR1) != town_fair.ACT_KEEPER)
    kx, kz = PLAN.place(KID, town_fair.ACT_KEEPER, 12, 0)
    cx, cz = PLAN.square_centre()
    check("F2y ...at the square, outside every building", math.hypot(kx - cx, kz - cz) <= 7.0
          and not PLAN.in_footprint(kx, kz))
    # THE CONTEST: the existing machinery moves exactly the stake, loser to winner, from real purses
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 600", {"c": PID})
    L[PID] = TOWN
    L[KID] = TOWN

    def gold(cid):
        return rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0]
    before = (gold(PID), gold(KID))
    now_min = FAIR1.toordinal() * 1440 + 12 * 60
    res = fight_law.arm_wrestle(conn, PID, KID, 120, now_min, locations=L)
    after = (gold(PID), gold(KID))
    check("F2z the lord's arm-wrestle with the keeper for a stake moves exactly the stake, loser to winner "
          "(no coin made or lost)",
          res.get("ok") and sum(before) == sum(after) and abs(after[0] - before[0]) == 120
          and (res["winner"] == PID) == (after[0] > before[0]), f"{res} {before} {after}")
    res2 = fight_law.arm_wrestle(conn, PID, KID, 99999, now_min + 90, locations=L)
    check("F2za ...a stake above either purse is refused with nothing moved",
          not res2.get("ok") and (gold(PID), gold(KID)) == after, str(res2))

# an ordinary day and a market day
check("F2zb an ordinary day has no performer, no keeper", town_fair.cast(conn, TOWN, ORDINARY)["performers"] == []
      and town_fair.cast(conn, TOWN, ORDINARY)["keeper"] is None)

# ===== F3: market day ======================================================================
mdays = [d for d in (TODAY + datetime.timedelta(days=k) for k in range(120))
         if sm._is_market_day(TOWN, d) and not town_fair.fair_on(conn, TOWN, d)
         and not religion_calendar.feasts_on(d)][:12]
counts = [len(town_fair.cast(conn, TOWN, d)["performers"]) for d in mdays]
check("F3a market days: never more than one performer, and some days have one",
      mdays and max(counts) <= 1 and sum(counts) >= 1, str(counts))
check("F3b ...and the keeper is the fair's alone", all(town_fair.cast(conn, TOWN, d)["keeper"] is None for d in mdays))
warden = next((c for c, roles in rows("MATCH (c:Character) WHERE c.roles IS NOT NULL RETURN c.id, c.roles")
               if any(r in sm.REEVE_ROLE_NAMES for r in (roles or []))), None)
if warden:
    note("a reeve exists in the world: his 'Overseeing the market' is schedule_model's, untouched here")

# ===== F5: nothing else changes on an ordinary day ===========================================
odd = []
for c in CAST[:50]:
    for m in (9 * 60, 11 * 60, 13 * 60 + 30, 15 * 60, 19 * 60):
        a = act(c, m, ORDINARY)
        if a in (holy_day.ACT_PROCESSION, town_fair.ACT_GREEN, town_fair.ACT_FAIR, town_fair.ACT_KEEPER) \
                or (a or "").endswith(" in the square"):
            odd.append((c, m, a))
check("F5 an ordinary day: no soul of the town has a feast, fair or square label at any hour", not odd, str(odd[:3]))

# ===== F4: the calendar ====================================================================
set_clock(ORIG_TIME, TODAY)
ctx = calendar_view._Ctx(conn, PID)
seat_county = ctx.seat.get("county_id")
if seat_county:
    from db import clergy_gen
    seat_town = clergy_gen._county_town(conn, seat_county)
    check("F4a the lord's own towns include the town of his seat county",
          seat_town and seat_town[0] in [t[0] for t in ctx.own_towns], f"{ctx.own_towns} {seat_town}")
ctx.own_towns = [(TOWN, TOWN_NAME)]
fair_entries = []
for d in FAIR_DATES + [FAIR_DATES[0] - datetime.timedelta(days=1), FAIR_DATES[2] + datetime.timedelta(days=1)]:
    fair_entries.append([e for e in calendar_view._entries_for(ctx, d, with_birthdays=False)
                         if e["kind"] == "custom" and "fair" in e["title"].lower()])
check("F4b the fair is on the calendar: three days, 'The fair at <town>', none on the days either side",
      all(len(fair_entries[i]) == 1 for i in range(3)) and not fair_entries[3] and not fair_entries[4]
      and fair_entries[1][0]["title"] == f"The fair at {TOWN_NAME} (day 2 of 3)"
      and fair_entries[1][0].get("place_id") == TOWN, str(fair_entries[:3]))
fe = [e for e in calendar_view._entries_for(ctx, FEAST, with_birthdays=False)
      if e["kind"] == "feast" and e.get("place_id") == TOWN]
check("F4c a feast of the town's faith carries the town's procession hour",
      len(fe) == 1 and fe[0].get("minute") == PROC0 and "procession" in fe[0]["title"]
      and f"{PROC0 // 60:02d}:00" in fe[0]["title"], str(fe))
check("F4d an ordinary day has neither",
      not [e for e in calendar_view._entries_for(ctx, ORDINARY, with_birthdays=False)
           if e.get("place_id") == TOWN and e["kind"] in ("feast", "custom")])
# the day's order lists them for the lord's own town
set_clock(ORIG_TIME, TODAY)
own =calendar_view._Ctx(conn, PID).own_towns
chartered_own = [t for t in own if town_fair.chartered_kind(conn, t[0])]
if chartered_own:
    sid_o, name_o = chartered_own[0]
    fd = town_fair.fair_dates(conn, sid_o, YEAR)
    day = fd[0] if fd[0] >= TODAY else town_fair.fair_dates(conn, sid_o, YEAR + 1)[0]
    dv = calendar_view.day_view(conn, PID, day)
    check("F4e the day's order lists the fair at the lord's own town",
          any(r["kind"] == "custom" and r["title"].startswith(f"The fair at {name_o}") for r in dv["rows"]),
          str([r["title"] for r in dv["rows"]]))
else:
    note("the lord's own towns are not chartered here: the day's order check is skipped")

# ===== restore =============================================================================
weather.weather_at = _real_weather_at
sm._WET_MEMO.clear()
reset_all()
set_clock(ORIG_TIME, TODAY)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
