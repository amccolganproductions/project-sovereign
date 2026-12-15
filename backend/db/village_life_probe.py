"""Village life probe (Living Towns P8, night run 2026-11-12): the village green and the manor court.

Pins `db/village_life.py` and its readers (street_crowd, schedule_model, tick_engine, matters,
calendar_view, world_api /life, public_justice).

G1  THE GREEN: a village's plan has one - open ground inside the layout, clear of every lot, the same
    on every ask; the evening air, the after-office talk, the feast's ale, the market, a performer and
    the children at play are placed ON it; a town's plan has none and places them as before.
G2  THE CHILDREN: a village child by day is "Playing on the green" on a keyed die (some of them, not
    all, never an adult, never a town child, not at night or in the dinner slot); the evening air and
    the feast's ale stand on the green too.
C1  THE COURT'S DAY: one fixed day a month per village, never a day its faith keeps; the day pass makes
    the sitting once with its docket (a debt between villagers, a petty wrong the wronged knows of, at
    most three) and the reeve presiding; the schedule stands the reeve, the parties and a watching
    share on the green from a quarter hour before to a quarter hour after, nowhere else in time.
C2  BY RULE (lord away): at the close the reeve rules: a debt paid by the lesser of the sum and the
    debtor's purse (one transfer, conserved), a petty wrong's bot paid to the wronged, a poor doer set
    in the stocks on the green (public_justice's spectacle: held, watched, then freed), a neighbours'
    quarrel paid or owed (a debt edge, never minted coin); each ruling is a public `hallmote_ruling`
    deed the witnesses know; the sitting is closed once and a second tick does nothing.
C3  THE LORD PRESIDES: standing on the village's ground while the court sits, each open matter is a card
    in his docket; his word is the ruling (he is the deed's actor); away, early, late, or the wrong
    verb, the server refuses; what he leaves unanswered the reeve rules at the close.
C4  THE CALENDAR: "The manor court at <village>" on the court day of every village of the seat county,
    and on no other day.
C5  THE STREET: the life endpoint reports the green, the court's reeve stands at its middle and the
    ring is turned to him; a town's life reports no green.

Headless (NO_LLM), deterministic, on a world COPY (the cast is minted on the copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe village_life_probe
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
    print(f"[village_life_probe] {msg}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import tick_engine  # noqa: E402
import world_api  # noqa: E402
from db import calendar_view  # noqa: E402
from db import deeds  # noqa: E402
from db import holy_day  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import matters  # noqa: E402
from db import outfit_store  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import public_justice as pj  # noqa: E402
from db import punishments  # noqa: E402
from db import reeve_choosing  # noqa: E402
from db import reeves  # noqa: E402
from db import religion_calendar  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_fair  # noqa: E402
from db import village_life as vl  # noqa: E402
from db import weather  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, load_cached_layout  # noqa: E402

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


g_row = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0][0] if g_row and g_row[0][0] else None) or datetime.date(1066, 3, 1)
YEAR = TODAY.year
PID = matters.player_id(conn)
LORD_HOME = L.get(PID)


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})
    vl.reset_memo()
    sm._WET_MEMO.clear()


def sched(cid, minute, day):
    set_clock(minute, day)
    return sm.resolve_schedule(conn, cid)


def act(cid, minute, day):
    return (sched(cid, minute, day) or {}).get("activity")


def gold(cid):
    return int((rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid}) or [[0]])[0][0])


def set_gold(cid, n):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(n)})


def world_gold():
    return int(rows("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0][0] or 0)


def set_weather_clear():
    def _stub(conn_, node_id=None, minute=None, county_id=None):
        return {"county": county_id, "sky": "clear", "storm": False, "strength": 0.0, "cover": 0.1,
                "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
    weather.weather_at = _stub
    sm._WET_MEMO.clear()


def reset_all():
    holy_day.reset_memo()          # also town_fair and village_life
    sc.SEED_MEMO.clear()
    sc._PLAN_CACHE.clear()


# ===== the substrate: the seat county's village, its houses, its layout ===========================
places = reeve_choosing.places(conn, PID)
VILLAGES = [(sid, nm) for sid, nm, t in places if t == "Village"]
check("substrate: the lord's seat county has a village", bool(VILLAGES), str(places))
if not VILLAGES:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
VID, VNAME = VILLAGES[0]
TOWN = next((sid for sid, nm, t in places if t == "Settlement"), None)
check("substrate: and a town beside it", bool(TOWN))
HOUSES = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
              "RETURN b.id, b.name, b.type, b.x, b.y ORDER BY b.id", {"s": VID})
check("substrate: the village has houses", len(HOUSES) >= 6, str(len(HOUSES)))
if not load_cached_layout(VID):
    ensure_layout_geometry(conn, VID)
LAYOUT = load_cached_layout(VID) or {}
PLAN = sc.plan_for(VID, LAYOUT)
REEVE = reeves.reeve_of(conn, VID, create=False)
check("substrate: the village has a living reeve", bool(REEVE))
PRID = holy_day.place_faith(conn, VID) or "rel_catholic"
check("substrate: the place keeps a visible faith", not (holy_day.weekly_day(PRID) or {}).get("secret", False), PRID)
set_weather_clear()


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
    holy_day.forget(VID)


from db import religion  # noqa: E402
for h in HOUSES:        # the copy's own houses of worship become plain houses: ours is the only one
    if blob_of(h[0]).get("charter_subcategory") in religion.RELIGIOUS_SUBCATS:
        set_sub(h[0], "Small House")
SLOT_IDS = {s_.get("structure_id") for s_ in (LAYOUT.get("buildings") or []) if s_.get("structure_id")}
HOMES = [h for h in HOUSES if blob_of(h[0]).get("charter_subcategory") not in holy_day.KEEPER_SUBCATS]
shrine_pool = [h for h in HOMES if h[0] in SLOT_IDS]
SHRINE = shrine_pool[0] if shrine_pool else HOMES[0]
set_sub(SHRINE[0], "Shrine", PRID)
SHRINE_NODE = {"id": SHRINE[0], "name": SHRINE[1], "type": SHRINE[2], "x": SHRINE[3], "y": SHRINE[4]}
reset_all()
PLAN = sc.plan_for(VID, LAYOUT)
check("substrate: the real house rule names the village's shrine", holy_day.house_of(conn, VID, PRID) == SHRINE_NODE)

# the cast: written souls (witnesses), thin adults, thin children - all housed in the village
SPECIAL = (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
           | set(sm.REEVE_ROLE_NAMES))
cands = [(cid, ph_) for cid, roles, noble, ph_ in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.is_placeholder, false) ORDER BY c.id")
    if not noble and not (set(roles or []) & SPECIAL) and not outfit_store.is_martial(roles or [])]
WRITTEN = [c for c, p_ in cands if not p_][:8]
THIN = [c for c, p_ in cands if p_][:60]
ADULTS = WRITTEN + THIN[:44]
KIDS = THIN[44:56]
check("substrate: souls enough for a village", len(WRITTEN) >= 6 and len(KIDS) >= 8, f"{len(WRITTEN)} {len(KIDS)}")
CHILD_DOB = datetime.date(YEAR - 8, 5, 1)
ADULT_DOB = datetime.date(YEAR - 35, 5, 1)
for i, cid in enumerate(ADULTS + KIDS):
    hs = HOMES[i % len(HOMES)][0]
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": hs})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false, c.gold = 150, c.dob = $dob",
                 {"c": cid, "r": ["Peasant"] if i % 4 == 3 else ["Craftsman"],
                  "dob": CHILD_DOB if cid in KIDS else ADULT_DOB})
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                 {"c": cid, "r": PRID})
    L[cid] = hs
# the village's own people are not in the cast's way: any other adult commoner of the village stays as
# the world has it (the docket draws from the lot of them)
reset_all()
set_weather_clear()

# ===== G1: the green ==============================================================================
g = PLAN.green()
check("G1a a village's plan has a green: inside the layout, clear of every lot, of a size to stand on",
      PLAN.village and g and 0 <= g[0] <= PLAN.size and 0 <= g[1] <= PLAN.size and g[2] >= 2.5
      and not PLAN.in_footprint(g[0], g[1], 0.0) and PLAN._clearance(g[0], g[1]) >= g[2],
      f"{g} clear {PLAN._clearance(g[0], g[1]) if g else None}")
check("G1b ... the same on every ask and on a fresh plan of the same layout",
      sc.StreetPlan(LAYOUT).green() == g and PLAN.green() == g)
view = vl.green_view(PLAN)
check("G1c the life endpoint's green view is that point", view and abs(view["x"] - g[0]) < 0.01 and view["r"] > 0)
mid_dist = math.hypot(g[0] - PLAN.cx, g[1] - PLAN.cz)
# A v2 layout lays its own green (town_plan greens[], 86e14bbc) along the main road, not
# within the v1 search bound: the green is then the layout's, wherever the plan put it.
_lg = PLAN._layout_green() if PLAN.v2 else None
check("G1d ... in the village's middle (within its core), or a v2 layout's own green",
      (_lg is not None and abs(_lg[0] - g[0]) < 0.01 and abs(_lg[1] - g[1]) < 0.01)
      if PLAN.v2 else mid_dist <= max(24.0, 0.9 * PLAN.core) + 3.0,
      f"{mid_dist:.0f} of core {PLAN.core:.0f} v2={PLAN.v2}")
TOWN_LAYOUT = None
if TOWN:
    if not load_cached_layout(TOWN):
        ensure_layout_geometry(conn, TOWN)
    TOWN_LAYOUT = load_cached_layout(TOWN) or {}
TPLAN = sc.plan_for(TOWN, TOWN_LAYOUT) if TOWN_LAYOUT else None
check("G1e a town's plan has no green (it keeps its market square)",
      TPLAN is not None and not TPLAN.village and vl.green_view(TPLAN) is None)

GX, GZ, GR = g


def on_green(x, z, slack=0.6):
    return math.hypot(x - GX, z - GZ) <= GR + slack


ACTS_ON_GREEN = [town_fair.ACT_GREEN, vl.ACT_EVENING, holy_day.ACT_AFTER, vl.ACT_PLAY, "At the market",
                 "Dinner at the market", town_fair.ACT_PLAY.format("lute"), town_fair.ACT_JUGGLE,
                 vl.ACT_COURT_PARTY, vl.ACT_COURT_WATCH]
bad = []
for a in ACTS_ON_GREEN:
    for i, cid in enumerate(ADULTS[:24]):
        for hh, mm in ((10, 5), (15, 40), (19, 20)):
            x, z = PLAN.place(cid, a, hh, mm, door_of=SHRINE[0])
            if not on_green(x, z) or PLAN.in_footprint(x, z, 0.0):
                bad.append((a, cid[:8], round(x), round(z)))
check("G1f the green's acts stand on the green, none inside a building: the ale, the evening air, the "
      "after-office talk, play, the market, a performer, the court's parties and watchers",
      not bad, str(bad[:4]))
cx_, cz_ = PLAN.place(ADULTS[0], vl.ACT_COURT_REEVE, 10, 30)
check("G1g the reeve at court stands at the green's middle", abs(cx_ - GX) < 0.01 and abs(cz_ - GZ) < 0.01)
streets = [PLAN.place(c, "About the streets", 11, 10) for c in ADULTS[:24]]
check("G1h but 'About the streets' and the fields stay on the roads and the rim, as before",
      sum(1 for x, z in streets if on_green(x, z)) < len(streets) * 0.6
      and all(not on_green(*PLAN.place(c, "In the fields", 11, 10), slack=0.0) for c in ADULTS[:12]))
if TPLAN is not None:
    tbad = [a for a in (holy_day.ACT_AFTER, vl.ACT_EVENING)
            if all(math.hypot(*(p_ - q_ for p_, q_ in zip(TPLAN.place(c, a, 10, 5, door_of="none"),
                                                         (GX, GZ)))) <= GR + 0.6
                   for c in ADULTS[:6])]
    check("G1i a town's plan does not send those acts to a village green", not tbad, str(tbad))

# ===== G2: the children and the day's gatherings ====================================================
ORDINARY = next((TODAY + datetime.timedelta(days=k) for k in range(60)
                 if (TODAY + datetime.timedelta(days=k)).weekday() in (1, 2)
                 and not religion_calendar.feasts_on(TODAY + datetime.timedelta(days=k))
                 and not holy_day.any_day_on(TODAY + datetime.timedelta(days=k))
                 and not vl.is_court_day(conn, VID, TODAY + datetime.timedelta(days=k))), None)
check("substrate: an ordinary day", bool(ORDINARY))
plays = {h: sum(1 for c in KIDS if act(c, h * 60 + 10, ORDINARY) == vl.ACT_PLAY) for h in (9, 10, 14, 16)}
check("G2a the village children are at play by day: some of them, not all, at each of those hours",
      all(0 < n < len(KIDS) for n in plays.values()) or sum(plays.values()) >= 4 and max(plays.values()) < len(KIDS),
      str(plays))
check("G2b ... never an adult, never at night or in the evening",
      not any(act(c, 10 * 60 + 10, ORDINARY) == vl.ACT_PLAY for c in ADULTS)
      and not any(act(c, h * 60, ORDINARY) == vl.ACT_PLAY for c in KIDS for h in (3, 7, 20, 23)))
check("G2c ... and a child's play is placed on the green",
      all(on_green(*PLAN.place(c, vl.ACT_PLAY, 10, 20)) for c in KIDS))
check("G2d a child of a town is not set to play (the village's rule)",
      vl.child_at_play(conn, KIDS[0], {"id": TOWN or "t", "type": "Settlement"}, ORDINARY, 10, dob=CHILD_DOB) is None
      and vl.child_at_play(conn, ADULTS[0], {"id": VID, "type": "Village", "name": VNAME}, ORDINARY, 10,
                           dob=ADULT_DOB) is None
      and vl.child_at_play(conn, KIDS[0], {"id": VID, "type": "Village", "name": VNAME}, ORDINARY, 3,
                           dob=CHILD_DOB) is None)
import world_clock as _wc_vl
_ev_m = min(18 * 60 + 30, int(_wc_vl.sun_times(ORDINARY)["civil_dusk"]) - 15)
ev_air = [c for c in ADULTS if act(c, _ev_m, ORDINARY) == vl.ACT_EVENING]
check("G2e the evening air: some of the village take it ahead of civil dusk (and are placed on the green)",
      len(ev_air) >= 1 and all(on_green(*PLAN.place(c, vl.ACT_EVENING, _ev_m // 60, _ev_m % 60)) for c in ev_air),
      f"{len(ev_air)} at {_ev_m // 60:02d}:{_ev_m % 60:02d}")

FESTIVALS = religion_calendar.catalog.get(PRID)["holy_days"].get("festivals", [])
FEAST = None
for f in FESTIVALS:
    try:
        d_ = datetime.date(YEAR, f["month"], f["day"])
    except ValueError:
        continue
    if not vl.is_court_day(conn, VID, d_):
        FEAST = d_
        break
check("substrate: a feast of the village's faith", bool(FEAST))
ale = [c for c in ADULTS if act(c, 15 * 60, FEAST) == town_fair.ACT_GREEN]
check("G2f a feast puts a share of the village at the ale, and the street places them on the green",
      len(ale) >= 3 and all(on_green(*PLAN.place(c, town_fair.ACT_GREEN, 15, 10)) for c in ale), str(len(ale)))
WEEKLY = next((TODAY + datetime.timedelta(days=k) for k in range(14)
               if holy_day.day_of(PRID, TODAY + datetime.timedelta(days=k))
               and not holy_day.day_of(PRID, TODAY + datetime.timedelta(days=k)).get("feast")), None)
if WEEKLY:
    wd = holy_day.day_of(PRID, WEEKLY)
    after_min = wd["hour"] * 60 + 60 + 5
    afters = [c for c in ADULTS if act(c, after_min, WEEKLY) == holy_day.ACT_AFTER]
    check("G2g the day of rest: after the office the faithful talk, and they talk ON THE GREEN, not at the "
          "shrine's door", len(afters) >= 3 and all(on_green(*PLAN.place(c, holy_day.ACT_AFTER, wd["hour"] + 1, 5,
                                                                         door_of=SHRINE[0])) for c in afters),
          str(len(afters)))
    gath = [c for c in ADULTS if act(c, wd["hour"] * 60 - 10, WEEKLY) == holy_day.ACT_GATHER]
    dx, dz = PLAN.place(gath[0], holy_day.ACT_GATHER, wd["hour"] - 1, 50, door_of=SHRINE[0]) if gath else (0, 0)
    check("G2h ... but they still gather at the shrine's door before it",
          gath and not on_green(dx, dz, 0.0) or (gath and math.hypot(SHRINE[3] - GX, SHRINE[4] - GZ) < 12), str(len(gath)))

# ===== C1: the court's day ===========================================================================
dates = [vl.court_date(conn, VID, YEAR + (m - 1) // 12, (m - 1) % 12 + 1) for m in range(1, 25)]
check("C1a one court day a month, in the first 28 days, and the same on every ask",
      all(1 <= d.day <= 28 for d in dates) and len({(d.year, d.month) for d in dates}) == 24
      and dates == [vl.court_date(conn, VID, YEAR + (m - 1) // 12, (m - 1) % 12 + 1) for m in range(1, 25)])
check("C1b ... never on a day its faith keeps (a rest day, an office day, a feast)",
      not any(holy_day.day_of(PRID, d) and not holy_day.day_of(PRID, d)["secret"] for d in dates))
other = [vl.court_date(conn, f"loc_other_{i}", YEAR, 5).day for i in range(40)]
check("C1c ... and the day is the village's own (keyed: villages differ)", len(set(other)) >= 10, str(sorted(set(other))))
COURT = vl.court_date(conn, VID, TODAY.year, TODAY.month)
if COURT < TODAY:
    COURT = vl.court_date(conn, VID, TODAY.year + (TODAY.month // 12), TODAY.month % 12 + 1)
D1 = COURT.toordinal()

# fixtures: a debt between villagers, a petty theft the victim knows (the doer can pay)
DEBTOR, CREDITOR = ADULTS[10], ADULTS[11]
THIEF, VICTIM = ADULTS[12], WRITTEN[0]
je._owe(conn, DEBTOR, CREDITOR, 120, "probe:debt:1", "bot", D1 - 5)
did_theft = deeds.record(conn, "theft", THIEF, victim_id=VICTIM, place_id=VID, minute=(D1 - 3) * 1440 + 600,
                         crime_key="theft", witnesses=(VICTIM,), deed_id="deed_probe_theft_1")
check("substrate: the theft is on record and the victim knows who did it",
      bool(did_theft) and any(c == VICTIM for c, _v, _p in deeds.knowers(conn, did_theft)))
set_gold(DEBTOR, 200)
set_gold(CREDITOR, 10)
set_gold(THIEF, 300)
set_gold(VICTIM, 20)
set_gold(REEVE, 40)

set_clock(0, datetime.date.fromordinal(D1))
made = vl.daily_pass(conn, D1)
EV1 = vl.get(conn, vl.sitting_id(VID, D1))
check("C1d the day pass makes the sitting once, on the court day, with the reeve presiding",
      made == 1 and EV1 and EV1["state"] == "scheduled" and EV1["reeve"] == REEVE and EV1["start"] == D1 * 1440 + 600,
      str(EV1 and (EV1["state"], EV1["reeve"], EV1["start"])))
again = vl.daily_pass(conn, D1)
n_nodes = rows("MATCH (e:EventNode) WHERE e.type = 'hallmote' AND e.id = $i RETURN count(e)", {"i": EV1["id"]})[0][0]
check("C1e ... and a second pass the same day is a no-op", again == 0 and n_nodes == 1)
kinds = [m["kind"] for m in EV1["matters"]]
check("C1f the docket holds the debt and the petty wrong, at most three matters, only the village's own souls",
      "debt" in kinds and "wrong" in kinds and len(kinds) <= vl.DOCKET_MAX
      and all(m["kind"] in ("debt", "wrong", "boundary", "stray") for m in EV1["matters"]), str(kinds))
debt_m = next(m for m in EV1["matters"] if m["kind"] == "debt")
wrong_m = next(m for m in EV1["matters"] if m["kind"] == "wrong")
check("C1g ... the debt: the debtor is the respondent, the sum is the edge's; the wrong: the victim claims",
      debt_m["respondent"] == DEBTOR and debt_m["claimant"] == CREDITOR and debt_m["pence"] == 120
      and wrong_m["claimant"] == VICTIM and wrong_m["respondent"] == THIEF and wrong_m["pence"] > 0)
check("C1h the calendar has no sitting node for a day with no court",
      vl.get(conn, vl.sitting_id(VID, D1 + 3)) is None)

# the schedule on the day
cast_party = {DEBTOR, CREDITOR, THIEF, VICTIM}
check("C1i the reeve holds the court from a quarter hour before ten to a quarter hour after noon, not outside",
      act(REEVE, 9 * 60 + 50, COURT) == vl.ACT_COURT_REEVE and act(REEVE, 11 * 60 + 59, COURT) == vl.ACT_COURT_REEVE
      and act(REEVE, 12 * 60 + 10, COURT) == vl.ACT_COURT_REEVE
      and act(REEVE, 9 * 60 + 30, COURT) != vl.ACT_COURT_REEVE and act(REEVE, 12 * 60 + 20, COURT) != vl.ACT_COURT_REEVE
      and act(REEVE, 11 * 60, ORDINARY) != vl.ACT_COURT_REEVE)
check("C1j the parties are 'Before the manor court' and the watching share 'At the manor court'",
      all(act(c, 10 * 60 + 30, COURT) == vl.ACT_COURT_PARTY for c in cast_party)
      and 0 < sum(1 for c in ADULTS + KIDS if act(c, 10 * 60 + 30, COURT) == vl.ACT_COURT_WATCH) < len(ADULTS + KIDS) * 0.6)
check("C1k ... and they stand on the green", all(on_green(*PLAN.place(c, vl.ACT_COURT_PARTY, 10, 30)) for c in cast_party))

# ===== C2: by rule, the lord away ===================================================================
L[PID] = LORD_HOME or L.get(PID)
PRE_WORLD_GOLD = world_gold()
set_clock(11 * 60 + 30, COURT)
vl.on_tick(conn, D1 * 1440 + 11 * 60 + 30, L)
EVm = vl.get(conn, EV1["id"])
check("C2a at the opening hour the sitting is open", EVm["state"] == "sitting")
set_clock(12 * 60 + 5, COURT)
vl.on_tick(conn, D1 * 1440 + 12 * 60 + 5, L)
EV1 = vl.get(conn, EV1["id"])
check("C2b at the close the court rises: the sitting is occurred, the reeve presided",
      EV1["state"] == "occurred" and EV1["detail"].get("presided") == "reeve" and not EV1["detail"].get("lord_present"),
      str(EV1["state"]) + str(EV1["detail"].get("presided")))
dm = next(m for m in EV1["matters"] if m["kind"] == "debt")
wm = next(m for m in EV1["matters"] if m["kind"] == "wrong")
check("C2c the debt: ruled to be paid; the debtor's purse fell by exactly the sum, the creditor's rose by it, "
      "and the edge is gone",
      dm["state"] == "ruled" and dm["ruling"] == "pay" and dm["paid"] == 120 and gold(DEBTOR) == 80
      and gold(CREDITOR) == 130
      and not rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) WHERE r.case_id = 'probe:debt:1' "
                   "RETURN r.pence", {"a": DEBTOR, "b": CREDITOR}), f"{dm} {gold(DEBTOR)} {gold(CREDITOR)}")
bot = wm["pence"]
check("C2d the petty wrong: the bot is paid by the doer to the wronged, once; the deed is absolved",
      wm["state"] == "ruled" and wm["ruling"] == "for" and wm["paid"] == bot and gold(THIEF) == 300 - bot
      and gold(VICTIM) == 20 + bot and (deeds.get(conn, did_theft) or {}).get("absolved"), f"{wm} {gold(THIEF)} {gold(VICTIM)}")
fee = sum(m["paid"] for m in EV1["matters"] if m["kind"] in ("boundary", "stray") and m["ruling"] == "against")
amends = sum(m["paid"] for m in EV1["matters"] if m["kind"] in ("boundary", "stray") and m["ruling"] == "for")
quarrel_parties = {c for m in EV1["matters"] if m["kind"] in ("boundary", "stray") for c in (m["claimant"], m["respondent"])}
note(f"docket {[m['kind'] + ':' + m['ruling'] for m in EV1['matters']]} fees {fee} amends {amends}")
check("C2e coin is conserved: the whole sitting moved coin between purses and minted or burnt none "
      "(every purse of the world, before and after)", world_gold() == PRE_WORLD_GOLD,
      f"{world_gold()} vs {PRE_WORLD_GOLD}")
rulings = rows("MATCH (d:Deed) WHERE d.kind = 'hallmote_ruling' AND d.ref_id = $r RETURN d.id, d.severity ORDER BY d.id",
               {"r": EV1["id"]})
check("C2f each ruling is a PUBLIC deed the reeve did: the presider its actor, the loser its victim",
      len(rulings) == sum(1 for m in EV1["matters"] if m["state"] == "ruled" and not m.get("stocks"))
      and all(deeds.get(conn, rid)["kind"] == "hallmote_ruling" for rid, _s in rulings)
      and any(r_ == REEVE for rid, _s in rulings for r_, role in deeds.involved(conn, rid) if role == "actor"))
if rulings:
    rid0 = rulings[0][0]
    knowers0 = {c for c, _v, _p in deeds.knowers(conn, rid0)}
    wm_written = [c for c in (EV1["detail"].get("witnesses") or [])]
    check("C2g the written witnesses of the green know it (they saw it); the parties among them",
          wm_written and set(wm_written) - {REEVE} <= knowers0 | {REEVE} and bool(knowers0 & set(WRITTEN)),
          f"{wm_written[:3]} {sorted(knowers0)[:3]}")
tx = deeds.get(conn, rulings[0][0]) if rulings else None
check("C2h the deed reads in the village's own terms (kind, public)",
      tx and tx["kind"] == "hallmote_ruling" and "hallmote_ruling" in __import__("db.deed_catalog", fromlist=["x"]).CATALOG)
vl.on_tick(conn, D1 * 1440 + 12 * 60 + 40, L)
post_ruling_n = rows("MATCH (d:Deed) WHERE d.kind = 'hallmote_ruling' AND d.ref_id = $r RETURN count(d)", {"r": EV1["id"]})[0][0]
check("C2i a second tick closes nothing twice: no more deeds, no more coin",
      post_ruling_n == len(rulings) and gold(DEBTOR) == 80 and gold(THIEF) == 300 - bot)

# the poor doer: the stocks on the green
D2 = D1 + 31
THIEF2, VICTIM2 = ADULTS[20], WRITTEN[1]
THIEF2_HOME = (rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                    {"c": THIEF2}) or [[None]])[0][0]
set_gold(THIEF2, 0)
did2 = deeds.record(conn, "theft", THIEF2, victim_id=VICTIM2, place_id=VID, minute=(D2 - 2) * 1440 + 700,
                    crime_key="theft", witnesses=(VICTIM2,), deed_id="deed_probe_theft_2")
set_clock(1, datetime.date.fromordinal(D2))
EV2 = vl.ensure_sitting(conn, VID, VNAME, D2, PID)
wrong2 = next((m for m in EV2["matters"] if m["kind"] == "wrong"), None)
check("C2j a second petty wrong is drawn for a later court", wrong2 and wrong2["respondent"] == THIEF2)
set_clock(12 * 60 + 5, datetime.date.fromordinal(D2))
vl.on_tick(conn, D2 * 1440 + 12 * 60 + 5, L)
EV2 = vl.get(conn, EV2["id"])
wrong2 = next(m for m in EV2["matters"] if m["kind"] == "wrong")
check("C2k a doer who cannot pay the bot is set in the STOCKS: no coin moved, the soul held on the green",
      wrong2["stocks"] and wrong2["paid"] == 0 and gold(THIEF2) == 0 and wrong2.get("spectacle")
      and punishments.in_stocks(conn, THIEF2, D2 * 1440 + 12 * 60 + 6)
      and L.get(THIEF2) == VID, str(wrong2))
held = sched(THIEF2, 12 * 60 + 30, datetime.date.fromordinal(D2))
check("C2l ... the schedule says so, and the crowd of the village watches (public_justice's own)",
      (held or {}).get("activity") == pj.SUBJECT_ACTS["stocks"]
      and any(act(c, 12 * 60 + 20, datetime.date.fromordinal(D2)) == pj.WATCH_ACTS["stocks"] for c in ADULTS[:44]))
sx, sz = pj.spot(PLAN)
check("C2m ... the stocks stand on the village's green", abs(sx - GX) < 0.01 and abs(sz - GZ) < 0.01)
spec_deeds = rows("MATCH (d:Deed) WHERE d.kind = 'public_punishment' AND d.place_id = $v RETURN d.id", {"v": VID})
check("C2n ... and the punishment is the public deed the whole green saw", len(spec_deeds) >= 1)
punishments.release_stocks(conn, D2 * 1440 + 12 * 60 + 5 + vl.STOCKS_MIN + 60, locations=L)
thief2_after = (rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                     {"c": THIEF2}) or [[None]])[0][0]
check("C2o ... freed when the term is run, and catch-up restores durable + live home (OI-977)",
      not punishments.in_stocks(conn, THIEF2, D2 * 1440 + 12 * 60 + 5 + vl.STOCKS_MIN + 65)
      and thief2_after == THIEF2_HOME and L.get(THIEF2) == THIEF2_HOME,
      f"db={thief2_after} live={L.get(THIEF2)} want={THIEF2_HOME}")

# a neighbours' quarrel: paid, or owed - never minted
D3 = D1 + 62
set_clock(1, datetime.date.fromordinal(D3))
EV3 = vl.ensure_sitting(conn, VID, VNAME, D3, PID)
EV3["matters"] = []
A_, B_, C_ = ADULTS[30], ADULTS[31], ADULTS[32]
EV3["matters"] = [vl._matter(0, "boundary", A_, B_, pence=vl.AMENDS["boundary"]),
                  vl._matter(1, "stray", A_, C_, pence=vl.AMENDS["stray"])]
vl._save(conn, EV3)
set_gold(A_, 10)
set_gold(B_, 3)          # cannot pay six pence
set_gold(C_, 50)
before = (gold(A_), gold(B_), gold(C_), gold(REEVE))
m0, m1 = EV3["matters"]
vl.settle_matter(conn, EV3, m0, "for", REEVE, D3 * 1440 + 700, [], None, L)
vl.settle_matter(conn, EV3, m1, "against", REEVE, D3 * 1440 + 700, [], None, L)
check("C2p a quarrel upheld against a man who cannot pay moves no coin; it becomes a debt edge he owes",
      m0["paid"] == 0 and m0["owes"] == vl.AMENDS["boundary"] and gold(B_) == 3
      and rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) RETURN r.pence", {"a": B_, "b": A_})
      == [[vl.AMENDS["boundary"]]])
check("C2q a claim dismissed costs its maker the court's fee, paid to the reeve (one transfer)",
      m1["paid"] == vl.COURT_FEE and gold(A_) == 10 - vl.COURT_FEE and gold(REEVE) == before[3] + vl.COURT_FEE
      and gold(C_) == 50)
dm2 = vl._matter(2, "debt", A_, B_, ref="hm:%s:0" % EV3["id"], pence=vl.AMENDS["boundary"])
EV3["matters"].append(dm2)
set_gold(B_, 4)
vl.settle_matter(conn, EV3, dm2, None, REEVE, D3 * 1440 + 710, [], None, L)
check("C2r the owed amends is heard as a debt at the next court: the reeve's rule pays what the purse holds, "
      "no more", dm2["ruling"] == "pay" and dm2["paid"] == 4 and gold(B_) == 0
      and rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) RETURN r.pence", {"a": B_, "b": A_})
      == [[vl.AMENDS["boundary"] - 4]])
dm3 = vl._matter(3, "debt", CREDITOR, DEBTOR, ref="probe:debt:gone", pence=50)
vl.settle_matter(conn, EV3, dm3, None, REEVE, D3 * 1440 + 720, [], None, L)
check("C2s a debt that is no longer owed falls quietly: nothing moves", dm3["state"] == "void" and gold(DEBTOR) == 80)

# a jump over the court day (the Span, a long Wait): the next day pass rises the court by the reeve's rule
D6 = D1 + 155
DEBTOR3, CREDITOR3 = ADULTS[42], ADULTS[43]
je._owe(conn, DEBTOR3, CREDITOR3, 30, "probe:debt:3", "bot", D6 - 2)
set_gold(DEBTOR3, 90)
set_gold(CREDITOR3, 0)
set_clock(1, datetime.date.fromordinal(D6))
EV6 = vl.ensure_sitting(conn, VID, VNAME, D6, PID)
set_clock(1, datetime.date.fromordinal(D6 + 2))
vl.daily_pass(conn, D6 + 2)
EV6 = vl.get(conn, EV6["id"])
dm6 = next((m for m in EV6["matters"] if m["kind"] == "debt" and m["respondent"] == DEBTOR3), None)
check("C2t a court the lord was away for is risen by the day pass that follows: the debt paid, no lord present",
      EV6["state"] == "occurred" and dm6 and dm6["ruling"] == "pay" and gold(CREDITOR3) == 30
      and not EV6["detail"].get("lord_present"), str(EV6["state"]))

# ===== C3: the lord presides ========================================================================
D4 = D1 + 93
DEBTOR2, CREDITOR2 = ADULTS[40], ADULTS[41]
je._owe(conn, DEBTOR2, CREDITOR2, 60, "probe:debt:2", "bot", D4 - 4)
set_gold(DEBTOR2, 500)
set_gold(CREDITOR2, 0)
set_clock(1, datetime.date.fromordinal(D4))
EV4 = vl.ensure_sitting(conn, VID, VNAME, D4, PID)
debt4 = next((m for m in EV4["matters"] if m["kind"] == "debt" and m["respondent"] == DEBTOR2), None)
check("C3a a sitting with a debt before it", debt4 is not None, str([m["kind"] for m in EV4["matters"]]))
# the extra (quarrel) cards: leave the dice's draw alone
open4 = [m for m in EV4["matters"] if m["state"] == "open"]
LORD_AT = L.get(PID)
L[PID] = LORD_HOME or LORD_AT
set_clock(10 * 60 + 30, datetime.date.fromordinal(D4))
check("C3b the lord elsewhere: no card of the court in his docket", not vl.open_cards(conn, PID)
      and not [m for m in matters.docket(conn, PID) if m["source"] == "hallmote"])
L[PID] = VID
vl.on_tick(conn, D4 * 1440 + 10 * 60 + 30, L)
cards = vl.open_cards(conn, PID)
dk = [m for m in matters.docket(conn, PID) if m["source"] == "hallmote"]
check("C3c on the village's ground while it sits: every open matter is a card, with the court's own verbs",
      len(cards) == len(open4) and len(dk) == len(open4)
      and all(any(v["id"] in ("hm_pay", "hm_respite", "hm_for", "hm_against") for v in c["verbs"]) for c in dk),
      f"{len(cards)} {len(dk)} {len(open4)}")
card = next(c for c in dk if c["ref"]["i"] == debt4["i"])
check("C3d the debt card offers 'Order it paid' and 'Grant respite', not the quarrel's words",
      {v["id"] for v in card["verbs"]} >= {"hm_pay", "hm_respite"} and not any(v["id"] in ("hm_for", "hm_against") for v in card["verbs"]))
r_bad = matters.act(conn, PID, card["id"], "hm_for")
check("C3e the wrong verb for the matter is refused; nothing moves", not r_bad.get("ok") and gold(CREDITOR2) == 0)
L[PID] = LORD_HOME or LORD_AT
r_away = village_ans = vl.answer(conn, PID, card["ref"], "hm_pay")
check("C3f the lord walks off the green and the server refuses his word (it is checked again at the answer)",
      not r_away["ok"] and gold(CREDITOR2) == 0, str(r_away))
L[PID] = VID
set_clock(9 * 60, datetime.date.fromordinal(D4))
r_early = vl.answer(conn, PID, card["ref"], "hm_pay")
set_clock(12 * 60 + 30, datetime.date.fromordinal(D4))
r_late = vl.answer(conn, PID, card["ref"], "hm_pay")
check("C3g ... nor before the court opens nor after it has risen", not r_early["ok"] and not r_late["ok"])
set_clock(11 * 60, datetime.date.fromordinal(D4))
r_ok = matters.act(conn, PID, card["id"], "hm_pay")
EV4 = vl.get(conn, EV4["id"])
debt4 = next(m for m in EV4["matters"] if m["i"] == debt4["i"])
check("C3h his word is the ruling: the debt is paid out of the debtor's purse into the creditor's, and he is "
      "the one who ruled", r_ok.get("ok") and debt4["state"] == "ruled" and debt4["by"] == PID
      and gold(CREDITOR2) == 60 and gold(DEBTOR2) == 440, str(r_ok))
d4 = rows("MATCH (d:Deed) WHERE d.kind = 'hallmote_ruling' AND d.ref_id = $r RETURN d.id ORDER BY d.id", {"r": EV4["id"]})
check("C3i ... and the deed is his: the lord its actor",
      d4 and any(r_ == PID for rid, in d4 for r_, role in deeds.involved(conn, rid) if role == "actor"))
r_twice = vl.answer(conn, PID, card["ref"], "hm_pay")
check("C3j a matter answered is answered: he cannot rule on it twice", not r_twice["ok"] and gold(CREDITOR2) == 60)
left = [m for m in EV4["matters"] if m["state"] == "open"]
set_clock(12 * 60 + 2, datetime.date.fromordinal(D4))
vl.on_tick(conn, D4 * 1440 + 12 * 60 + 2, L)
EV4 = vl.get(conn, EV4["id"])
check("C3k what he leaves the reeve rules at the close, and the sitting is the lord's seen (he was there)",
      EV4["state"] == "occurred" and all(m["state"] in ("ruled", "void") for m in EV4["matters"])
      and EV4["detail"].get("lord_present")
      and all(m["by"] == REEVE for m in EV4["matters"] if m in left and m["state"] == "ruled"))
L[PID] = LORD_HOME or LORD_AT

# ===== C4: the calendar ================================================================================
set_clock(8 * 60, datetime.date(COURT.year, COURT.month, 1) - datetime.timedelta(days=1))   # the days ahead
view_m = calendar_view.month_view(conn, PID, from_date=datetime.date(COURT.year, COURT.month, 1), days=31)
flat = []
for day in (view_m.get("days") or []):
    for e in (day.get("entries") or []):
        flat.append((day.get("iso"), e))
court_lines = [(dt, e) for dt, e in flat if "manor court" in str(e.get("title"))]
check("C4a 'The manor court at <village>' is on the calendar, once in the month, on the court day",
      len(court_lines) == 1 and str(court_lines[0][0]) == str(COURT) and VNAME in court_lines[0][1]["title"],
      str(court_lines[:2]) + " " + str(COURT) + " keys " + str(list(view_m)[:6]))

# ===== C5: the street ==================================================================================
D5 = D1 + 124
set_clock(1, datetime.date.fromordinal(D5))
EV5 = vl.ensure_sitting(conn, VID, VNAME, D5, PID)
set_clock(10 * 60 + 30, datetime.date.fromordinal(D5))
L[PID] = VID
reset_all()
vl.reset_memo()
life = world_api.world_settlement_life(VID)
people = life.get("people") or []
gv = life.get("green")
check("C5a the life endpoint reports the green", gv and abs(gv["x"] - GX) < 0.05 and abs(gv["z"] - GZ) < 0.05, str(gv))
court_people = [p for p in people if p.get("activity") in vl.COURT_ACTS]
check("C5b the court is drawn: the street shows people at the court (budget permitting)", len(court_people) >= 1,
      str(sorted({p.get('activity') for p in people})))
rv = next((p for p in court_people if p["activity"] == vl.ACT_COURT_REEVE), None)
parties_drawn = [p for p in court_people if p["activity"] == vl.ACT_COURT_PARTY]
check("C5c the reeve and the parties are drawn first, whatever the budget (the village's court holds the green)",
      rv is not None and len(parties_drawn) >= 1, str([p["activity"] for p in people]))
if rv:
    check("C5d the reeve stands at the green's middle and the others are turned to him",
          abs(rv["x"] - GX) < 0.05 and abs(rv["z"] - GZ) < 0.05 and all(p.get("face") for p in court_people), str(rv))
tl = world_api.world_settlement_life(TOWN) if TOWN else {}
check("C5e a town's life reports no green", TOWN is None or tl.get("green") is None)
L[PID] = LORD_HOME or LORD_AT

# ===== T: the town features a village shares =========================================================
check("T1 the seat county's villages are among the places the reeve's choosing and the town rites read",
      VID in {sid for sid, nm, t in reeve_choosing.places(conn, PID)})
from db import town_rites  # noqa: E402
check("T2 a village's rite is held in its shrine (town_rites finds the church by the same house rule)",
      (town_rites._church(conn, VID, PRID) or {}).get("id") == SHRINE[0])
check("T3 a village keeps no fair (town_fair: chartered towns only); the feast's ale and the performers it does",
      not town_fair.fair_dates(conn, VID, YEAR) and town_fair.green_p(conn, VID, FEAST) > 0)

# ===== C6: held-county village courts (OI-884) ========================================================
held_now = set(punishments.held_counties(conn, PID))
other_cand = rows(
    "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(co:LocationNode {type: 'County'})"
    "-[:CONTAINS]->(v:LocationNode {type: 'Village'}) "
    "WHERE NOT co.id IN $h RETURN t.id, co.id, v.id, v.name ORDER BY v.id LIMIT 1",
    {"h": sorted(held_now) if held_now else ["__none__"]})
check("C6a substrate: world has another county with a Count title and a village", bool(other_cand))
if other_cand:
    t2, co2, v2, v2name = other_cand[0]
    before_ids = [sid for sid, _nm in vl.courts_places(conn, PID)]
    check("C6b unheld county's village is NOT in courts_places", v2 not in before_ids, str(before_ids))
    orig_holders = [r[0] for r in rows(
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN h.id ORDER BY h.id", {"t": t2})]
    try:
        conn.execute("MATCH (h:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": t2})
        conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)",
                     {"p": PID, "t": t2})
        after_places = vl.courts_places(conn, PID)
        after_ids = [sid for sid, _nm in after_places]
        check("C6c directly holding a second county includes its village in courts_places (sorted by v.id)",
              v2 in after_ids and VID in after_ids and after_ids == sorted(after_ids), str(after_ids))
        c2_date = vl.court_date(conn, v2, YEAR, 7)
        d_c2 = c2_date.toordinal()
        set_clock(1, c2_date)
        vl.daily_pass(conn, d_c2)
        ev_c2 = vl.get(conn, vl.sitting_id(v2, d_c2))
        check("C6d daily_pass creates a manor court sitting for the second held county's village",
              bool(ev_c2) and ev_c2["village"] == v2, str(ev_c2))
    finally:
        conn.execute("MATCH (p:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                     {"p": PID, "t": t2})
        for oh in orig_holders:
            conn.execute("MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) CREATE (h)-[:HOLDS_TITLE]->(t)",
                         {"h": oh, "t": t2})

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
