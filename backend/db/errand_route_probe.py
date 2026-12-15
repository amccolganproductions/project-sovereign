"""Errand route probe (Towns - the missing pieces, B2): townsfolk go on real errands, on the road.

Pins schedule_model's commoner errands (`_errand`) and street_crowd's placement of them
(`errand_phase`, `StreetPlan.errand_route`, kind "errand" in `place`):
  ER1 a morning queue forms at a baker's door: souls "At the baker's" stand within 6 m of that
      bakery's door, at least three at one door at the busiest minute, and every bread errand's
      `door_of` is (her own house, a Bakery structure of this town)
  ER2 a water-errand figure is BETWEEN home and the water: walking out she stands on the road route
      from her own door to the well (a city's Wellhouse; in a town or village None = the square or
      the green), not at either end in the middle of her walk; her position moves from her door
      toward the water minute by minute and back again
  ER3 no errand names a structure the town lacks: with the town's Bakery, mill and seller shops
      taken out of the structure list no soul is sent to the baker's, the mill or a delivery; and
      every `door_of` pair the real town gives names a structure it has (or None, the square)
  ER4 a village (or, failing one, a town) with no mill sends nobody to one
  ER5 a storm clears every errand (no errand act at any hour 06-20); rain thins them
  ER6 the schedule keeps its shape: `node` is the settlement (never a Structure) for every errand,
      the activity is one of street_crowd.ERRAND_ACTS, and the answer is the same asked twice
  ER7 through street_ctx the answers are exactly the point reads' (errands included)
  ER8 nobody on an errand stands inside a building's footprint; `place` given an unusable pair
      still answers a point (the street)

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe errand_route_probe
"""
import datetime
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED, SKIPPED = [], [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def skip(name, why):
    SKIPPED.append(name)
    print(f"NOTE {name} not checked here: {why}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import probe_harness as ph  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import weather  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, load_cached_layout  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)


def set_clock(minute, day):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day, "t": int(minute)})


def residents_of(sid):
    out = [r[0] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"s": sid})]
    return sorted(set(out))


def structs_of(sid):
    """{subcategory: [structure ids]} straight from the graph, the reference the schedule is held to."""
    import json
    out = {}
    for bid, blob in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                          "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id", {"s": sid}):
        try:
            sub = (json.loads(blob or "{}") or {}).get("charter_subcategory")
        except (TypeError, ValueError):
            sub = None
        if sub:
            out.setdefault(sub, []).append(bid)
    return out


# ===== the substrate: a town with a baker, linked doors, and a crowd of households ==============
places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type ORDER BY s.id")
check("substrate: the world has a town or village", bool(places))


def plan_of(sid):
    if not load_cached_layout(sid):
        try:
            ensure_layout_geometry(conn, sid)
        except Exception as exc:
            print(f"[probe] layout of {sid}: {exc}")
    return sc.StreetPlan(load_cached_layout(sid) or {})


cands = []
for sid, st in places:
    subs = structs_of(sid)
    if not subs.get("Bakery"):
        continue
    plan = plan_of(sid)
    linked_bakers = [b for b in subs["Bakery"] if b in plan.doors]
    houses = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                                 "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id", {"s": sid})]
    linked_houses = [h for h in houses if h in plan.doors]
    if linked_bakers and len(linked_houses) >= 60 and plan.roads:
        cands.append((len(linked_houses), sid, st, plan, subs, linked_houses))
cands.sort(key=lambda c: (c[2] != "Settlement", -c[0]))
check("substrate: a place with a linked bakery, 60+ linked houses and roads", bool(cands),
      f"{len(places)} places")
if not cands:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
_n, TOWN, KIND, PLAN, SUBS, LINKED = cands[0]
print(f"[errand_route_probe] {TOWN} ({KIND}): bakeries {len(SUBS['Bakery'])}, wells {len(SUBS.get('Wellhouse', []))}, "
      f"mills {len(SUBS.get('Watermill', [])) + len(SUBS.get('Windmill', []))}, linked houses {len(LINKED)}")

# A crowd of households: re-home placeholder commoners into the LINKED houses of this town (on the copy).
special = sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME} | set(sm.REEVE_ROLE_NAMES)
free = [cid for cid, roles, noble in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
    if not noble and not (set(roles or []) & special)][:700]
TRADES = ["Weaver", "Blacksmith", "Cooper", "Craftsman", "Tailor", "Potter", "Brewer", "Merchant"]
SOULS = []
for i, cid in enumerate(free):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": LINKED[i % len(LINKED)]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = [$r], c.is_noble = false, c.is_placeholder = true",
                 {"c": cid, "r": TRADES[i % len(TRADES)]})
    SOULS.append(cid)
HOME_OF = {cid: LINKED[i % len(LINKED)] for i, cid in enumerate(SOULS)}
check("substrate: a crowd of households in the linked houses", len(SOULS) >= 150, str(len(SOULS)))

ORDINARY = None
for k in range(14):
    d = TODAY + datetime.timedelta(days=k)
    if not sm._is_market_day(TOWN, d) and d.weekday() in (1, 2):
        ORDINARY = ORDINARY or d      # a Tuesday or Wednesday: no faith keeps a weekly day then
check("substrate: an ordinary working day", ORDINARY is not None)

# dry weather for everything but ER5
_orig_weather = weather.weather_at


def stub(sky="clear", storm=False):
    def _w(conn_, node_id=None, minute=None, county_id=None):
        return {"county": county_id, "sky": sky, "storm": bool(storm), "strength": 0.9 if storm else 0.0,
                "cover": 0.1, "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
    return _w


def reset_memos():
    sm._WET_MEMO.clear()
    sm._ERRAND_STRUCTS.clear()


def sweep(minutes, wet_stub=None, day=None):
    """{cid: schedule} for every soul at each of `minutes` (absolute minute of the day), through the
    bulk context (ER7 proves it equals the point reads)."""
    weather.weather_at = wet_stub or stub()
    reset_memos()
    out = {}
    d = day or ORDINARY
    set_clock(minutes[0], d)
    ctx = sc.street_ctx(conn, TOWN, SOULS)
    for m in minutes:
        ctx.clock = (d, m)
        sm._WET_MEMO.clear()
        out[m] = {cid: sm.resolve_schedule(conn, cid, ctx=ctx) for cid in SOULS}
    return out


def errand_of(s):
    return s if s and s.get("activity") in sc.ERRAND_ACTS else None


MORNING = list(range(7 * 60, 9 * 60, 5))
SNAP = sweep(MORNING)
seen = [(m, cid, s) for m in MORNING for cid, s in SNAP[m].items() if errand_of(s)]
check("substrate: the morning has errands at all", len(seen) >= 10, str(len(seen)))

# ===== ER1: the baker's queue =====================================================================
at_baker = [(m, cid, s) for m, cid, s in seen if s["activity"] == sc.ERRAND_KINDS["bread"][1]]
best = {}
for m, cid, s in at_baker:
    best.setdefault((m, s["door_of"][1]), []).append(cid)
peak = max(best.values(), key=len) if best else []
bad_dest = [(cid, s["door_of"]) for _m, cid, s in seen
            if s["activity"] in sc.ERRAND_KINDS["bread"]
            and (s["door_of"][1] not in SUBS["Bakery"] or s["door_of"][0] != HOME_OF[cid])]
check("ER1 bread errands name her own house and a Bakery of this town", not bad_dest and any(
    s["activity"] in sc.ERRAND_KINDS["bread"] for _m, _c, s in seen), str(bad_dest[:3]))
check("ER1 a queue forms: three or more souls 'At the baker's' at one door in one minute", len(peak) >= 3,
      f"peak {len(peak)}")
far = []
for m, cid, s in at_baker:
    door = PLAN.doors.get(s["door_of"][1])
    x, z = PLAN.place(cid, s["activity"], m // 60, m % 60, door_of=s["door_of"])
    if door is None or math.hypot(x - door[0], z - door[1]) > 6.5:
        far.append((cid, round(x), round(z)))
check("ER1 every soul 'At the baker's' stands within 6 m of that bakery's door", at_baker and not far, str(far[:3]))

# ===== ER2: the water, and the walk to it ===========================================================
water = {}
for m in MORNING:
    for cid, s in SNAP[m].items():
        if s and s["activity"] in sc.ERRAND_KINDS["water"]:
            water.setdefault(cid, []).append((m, s))
check("ER2 substrate: souls fetch water this morning", len(water) >= 5, str(len(water)))
wells = SUBS.get("Wellhouse", [])
bad_water = [(cid, s["door_of"][1]) for cid, ms in water.items() for _m, s in ms
             if s["door_of"][1] is not None and s["door_of"][1] not in wells]
check("ER2 water goes to the town's Wellhouse, else to the square (None)", not bad_water
      and all((s["door_of"][1] is None) == (not wells) for ms in water.values() for _m, s in ms), str(bad_water[:3]))
between, ends_wrong, moved = 0, [], 0
for cid, ms in water.items():
    first = ms[0][1]["door_of"]
    route = PLAN.errand_route(*first)
    if not route:
        continue
    rlen = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(route, route[1:]))
    home_pt, water_pt = route[0], route[-1]
    track = []
    for m, s in ms:
        x, z = PLAN.place(cid, s["activity"], m // 60, m % 60, door_of=s["door_of"])
        track.append((m, s["activity"], x, z))
    walking = [t for t in track if t[1] == sc.ERRAND_KINDS["water"][0]]
    for _m, _a, x, z in walking:
        dh = math.hypot(x - home_pt[0], z - home_pt[1])
        dw = math.hypot(x - water_pt[0], z - water_pt[1])
        if dh + dw <= rlen + 3.0:
            between += 1
        else:
            ends_wrong.append((cid, round(dh), round(dw), round(rlen)))
    if len(walking) >= 3:
        xs = [math.hypot(x - home_pt[0], z - home_pt[1]) for _m, _a, x, z in walking]
        if max(xs) - min(xs) > 1.0:
            moved += 1
check("ER2 every water walker stands on the way between her door and the water", between >= 10 and not ends_wrong,
      f"between {between} wrong {ends_wrong[:3]}")
check("ER2 she moves from her door toward the water minute by minute", moved >= 3, str(moved))
# a precise one: halfway out she is on the polyline's middle, nowhere near either end
if not water:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed\nFAILED:")
    for f in FAILED:
        print(f"  {f}")
    sys.exit(1)       # nobody went for water: the rest cannot be judged
cid0, ms0 = next(iter(water.items()))
pair0 = ms0[0][1]["door_of"]
route0 = PLAN.errand_route(*pair0)
off0 = sc._h(f"{cid0}|errand_off") % sc.ERRAND_OFFSET_SPREAD
x0, z0 = PLAN.place(cid0, sc.ERRAND_KINDS["water"][0], 7, off0 + sc.ERRAND_OUT_MIN // 2, door_of=pair0)
xh, zh = PLAN.place(cid0, sc.ERRAND_KINDS["water"][0], 7, off0 + sc.ERRAND_LEN - 1, door_of=pair0)
if route0:
    mid = sc.StreetPlan._along(route0, 0.5)
    rlen0 = sum(math.hypot(b_[0] - a_[0], b_[1] - a_[1]) for a_, b_ in zip(route0, route0[1:]))
    dh_end = math.hypot(xh - route0[0][0], zh - route0[0][1])
    dw_end = math.hypot(xh - route0[-1][0], zh - route0[-1][1])
    check("ER2 halfway through the walk out she is at the middle of her route",
          math.hypot(x0 - mid[0], z0 - mid[1]) < 1.0, f"({x0:.1f},{z0:.1f}) vs ({mid[0]:.1f},{mid[1]:.1f})")
    check("ER2 on the last minute of the walk back she is nearly at her own door, far from the water",
          dh_end < dw_end and dh_end <= 0.15 * max(40.0, rlen0),
          f"home {dh_end:.1f} water {dw_end:.1f} route {rlen0:.0f}")
else:
    check("ER2 the water errand has a road route", False, str(pair0))

# ===== ER3 / ER4: no errand names a structure the town lacks =========================================
ALLSUBS = set(SUBS)
sellers = {sub for subs_ in sm.ERRAND_SELLERS.values() for sub in subs_}
bad_pairs = []
all_ids = {b for lst in SUBS.values() for b in lst}
for m, cid, s in seen:
    home, dest = s["door_of"]
    if home != HOME_OF[cid] or (dest is not None and dest not in all_ids):
        bad_pairs.append((cid, s["door_of"]))
check("ER3 every errand's pair is (her own house, a structure of the town or None for the square)",
      not bad_pairs, str(bad_pairs[:3]))

_orig_structs = sm._town_structs


def without(*subs):
    def _f(conn_, ctx, settlement, day_key):
        got = _orig_structs(conn_, ctx, settlement, day_key)
        return {k: v for k, v in got.items() if k not in subs}
    return _f


MIDDAY = [7 * 60 + 20, 7 * 60 + 40, 8 * 60 + 10, 9 * 60 + 20, 9 * 60 + 40, 10 * 60 + 15, 10 * 60 + 40,
          11 * 60 + 15, 14 * 60 + 20, 14 * 60 + 40, 16 * 60 + 10, 16 * 60 + 30]
sm._town_structs = without("Bakery", "Watermill", "Windmill", *sellers)
try:
    bare = sweep(MIDDAY)
finally:
    sm._town_structs = _orig_structs
bare_acts = {s["activity"] for m in MIDDAY for s in bare[m].values() if errand_of(s)}
check("ER3 with no baker, mill or seller shop in the town nobody is sent to one",
      not (bare_acts & {sc.ERRAND_KINDS["bread"][0], sc.ERRAND_KINDS["bread"][1], sc.ERRAND_KINDS["mill"][0],
                        sc.ERRAND_KINDS["mill"][1], sc.ERRAND_KINDS["wares"][0], sc.ERRAND_KINDS["wares"][1]}),
      str(bare_acts))
check("ER3 ...while the water errand, which needs no building, still goes on",
      sc.ERRAND_KINDS["water"][0] in bare_acts or sc.ERRAND_KINDS["water"][1] in bare_acts, str(bare_acts))
full = sweep(MIDDAY)
full_acts = {s["activity"] for m in MIDDAY for s in full[m].values() if errand_of(s)}
mill_here = bool(SUBS.get("Watermill") or SUBS.get("Windmill"))
if mill_here:
    check("ER4 substrate: a town WITH a mill sends someone to it (the control for the next check)",
          bool(full_acts & set(sc.ERRAND_KINDS["mill"])), str(full_acts))
check("ER4 a place with no mill sends nobody to one (the real structure list, minus its mill)",
      not (bare_acts & set(sc.ERRAND_KINDS["mill"])), str(bare_acts))
# the control: give the town a windmill (one of its linked houses stands in) and its brewers go to it
_mill_id = next(h for h in LINKED if h not in SUBS.get("Bakery", []))


def with_mill(conn_, ctx, settlement, day_key):
    got = dict(_orig_structs(conn_, ctx, settlement, day_key))
    got["Windmill"] = [(_mill_id, "Test Windmill")]
    return got


sm._town_structs = with_mill
try:
    milled = sweep(MIDDAY)
finally:
    sm._town_structs = _orig_structs
mill_pairs = [s["door_of"] for m in MIDDAY for s in milled[m].values()
              if s and s["activity"] in sc.ERRAND_KINDS["mill"]]
check("ER4 control: a town WITH a mill sends its brewers to it, and only to it",
      mill_pairs and all(p[1] == _mill_id for p in mill_pairs), f"{len(mill_pairs)} {mill_pairs[:2]}")
village = next((sid for sid, st in places if st == "Village" and not (
    structs_of(sid).get("Watermill") or structs_of(sid).get("Windmill"))), None)
if village:
    res_v = residents_of(village)
    got_v = 0
    for m in (9 * 60 + 20, 9 * 60 + 40, 10 * 60 + 10, 10 * 60 + 30):
        set_clock(m, ORDINARY)
        for cid in res_v[:200]:
            s = sm.resolve_schedule(conn, cid)
            if s and s["activity"] in sc.ERRAND_KINDS["mill"]:
                got_v += 1
    check("ER4 a real village with no mill: nobody is on the mill errand", got_v == 0, str(got_v))
else:
    skip("ER4 real village", "every village of this world has a mill (or none exists)")

# ===== ER5: weather =================================================================================
WHOLE_DAY = list(range(6 * 60, 20 * 60, 20))
dry = sweep(WHOLE_DAY)
storm = sweep(WHOLE_DAY, stub(storm=True))
rain = sweep(WHOLE_DAY, stub(sky="rain"))
n_dry = sum(1 for m in WHOLE_DAY for s in dry[m].values() if errand_of(s))
n_storm = sum(1 for m in WHOLE_DAY for s in storm[m].values() if errand_of(s))
n_rain = sum(1 for m in WHOLE_DAY for s in rain[m].values() if errand_of(s))
check("ER5 substrate: a dry day has errands", n_dry >= 30, str(n_dry))
check("ER5 a storm clears every errand (06-20)", n_storm == 0, str(n_storm))
check("ER5 rain thins them to under half", n_rain < n_dry * 0.5, f"{n_rain} vs {n_dry}")

# ===== ER6: the shape of the answer ===================================================================
errs = [s for m in WHOLE_DAY for s in dry[m].values() if errand_of(s)]
check("ER6 an errand's node is the SETTLEMENT, never a Structure (it would strip her from the street)",
      all((s["node"] or {}).get("id") == TOWN and s["node"].get("type") != "Structure" for s in errs), "")
set_clock(7 * 60 + 40, ORDINARY)
sm._WET_MEMO.clear()
weather.weather_at = stub()
a = [sm.resolve_schedule(conn, cid) for cid in SOULS[:120]]
b = [sm.resolve_schedule(conn, cid) for cid in SOULS[:120]]
check("ER6 the same (soul, clock) asked twice gives the same answer", a == b)
kinds_seen = {k for k, (w, at) in sc.ERRAND_KINDS.items()
              if any(s["activity"] in (w, at) for s in errs)}
print(f"[errand_route_probe] kinds seen over the dry day: {sorted(kinds_seen)}; errand-minutes {len(errs)}")
check("ER6 bread, water and deliveries all occur on a dry day", {"bread", "water", "wares"} <= kinds_seen,
      str(kinds_seen))

# ===== ER7: the bulk context answers as the point reads do ============================================
diffs = []
weather.weather_at = stub()
for m in (7 * 60 + 20, 7 * 60 + 40, 8 * 60 + 15, 10 * 60 + 15, 14 * 60 + 25, 16 * 60 + 20):
    set_clock(m, ORDINARY)
    sm._WET_MEMO.clear()
    sm._ERRAND_STRUCTS.clear()
    ctx = sc.street_ctx(conn, TOWN, SOULS[:160])
    for cid in SOULS[:160]:
        if sm.resolve_schedule(conn, cid) != sm.resolve_schedule(conn, cid, ctx=ctx):
            diffs.append((m, cid))
check("ER7 resolve_schedule through street_ctx answers exactly as the point reads (6 hours x 160 souls)",
      not diffs, str(diffs[:3]))

# ===== ER8: nobody inside a wall; an unusable pair still answers =======================================
inside = []
for m in WHOLE_DAY:
    for cid, s in dry[m].items():
        if errand_of(s):
            x, z = PLAN.place(cid, s["activity"], m // 60, m % 60, door_of=s["door_of"])
            if PLAN.in_footprint(x, z, 0.0):
                inside.append((m, cid, s["activity"]))
check("ER8 nobody on an errand stands inside a building's footprint", not inside,
      f"{len(inside)} {inside[:3]}")
okp = all(isinstance(v, float) for v in PLAN.place(SOULS[0], sc.ERRAND_KINDS["bread"][0], 7, 30,
                                                 door_of=("no-such-house", "no-such-shop")))
okp = okp and all(isinstance(v, float) for v in PLAN.place(SOULS[0], sc.ERRAND_KINDS["bread"][0], 7, 30, door_of=None))
check("ER8 place with an unusable pair falls back to a street point, never raises", okp)

# ===== ER9: a toddler runs no errand (F2 item 4) ======================================================
# the same age floor as village_life.child_at_play; asked through the point read AND the bulk context
from db import village_life  # noqa: E402

m9, c9, s9 = next(((m, cid, s) for m, cid, s in seen if s["activity"] in sc.ERRAND_KINDS["bread"]), seen[0])
weather.weather_at = stub()
set_clock(m9, ORDINARY)
sm._WET_MEMO.clear()
reset_memos()
old_dob = rows("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": c9})[0][0]
adult_a = sm.resolve_schedule(conn, c9)
check("ER9 substrate: the soul runs an errand as she is", errand_of(adult_a) is not None, str(adult_a))
young = {}
for label, yrs in (("a babe of one", 1), ("a toddler of three", 3), ("a child of four", village_life.CHILD_FROM - 1)):
    dob = datetime.date(ORDINARY.year - yrs, max(1, ORDINARY.month - 1) if ORDINARY.month > 1 else 1, 1)
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"d": dob, "c": c9})
    sm._WET_MEMO.clear()
    reset_memos()
    point = sm.resolve_schedule(conn, c9)
    ctx9 = sc.street_ctx(conn, TOWN, [c9])
    ctx9.clock = (ORDINARY, m9)
    bulk = sm.resolve_schedule(conn, c9, ctx=ctx9)
    young[label] = (errand_of(point), errand_of(bulk))
check("ER9 a babe of one, a toddler of three and a child of four are sent on no errand (point read and bulk)",
      all(a is None and b is None for a, b in young.values()), str(young))
conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"d": datetime.date(ORDINARY.year - village_life.CHILD_FROM, 1, 1),
                                                          "c": c9})
sm._WET_MEMO.clear()
reset_memos()
five = sm.resolve_schedule(conn, c9)
check("ER9 a child of five is old enough: the floor is the play floor, not higher", errand_of(five) is not None,
      str(five))
conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"d": old_dob, "c": c9})

# ===== ER10: no empty structure answer is cached; a new world forgets the cache (F2 item 5) ==============
reset_memos()
ghost = {"id": "no-such-town-f2", "type": "Settlement"}
got_empty = sm._town_structs(conn, None, ghost, ORDINARY)
check("ER10 a town with no structures yet answers {} and does NOT cache it for the day",
      got_empty == {} and (ghost["id"], str(ORDINARY)) not in sm._ERRAND_STRUCTS, str(sm._ERRAND_STRUCTS.keys()))
sm._ERRAND_STRUCTS[("stale", "day")] = {"Bakery": [("x", "y")]}
from db import idle_engine  # noqa: E402
idle_engine.reset_town_memos()
check("ER10 a world switch (idle_engine.reset_town_memos) clears the ctx-less structure cache",
      not sm._ERRAND_STRUCTS, str(sm._ERRAND_STRUCTS.keys()))

# ===== ER11: a soul seated mid-errand stays on her errand route (F2 item 6) =============================
import world_api  # noqa: E402
from db import drama_engine, pose_book  # noqa: E402

L = main.character_locations
weather.weather_at = stub()
cands = [(m, cid, s) for m, cid, s in seen if sc.errand_phase(cid, 0) is None
         and s["activity"] in sc.ERRAND_KINDS["bread"] and s["door_of"][1] is not None]
if not cands:
    skip("ER11", "no bread-errand soul with a nonzero phase")
else:
    m9, c11, s11 = cands[len(cands) // 2]
    set_clock(m9, ORDINARY)
    sm._WET_MEMO.clear()
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
    L[pid] = TOWN
    L[c11] = TOWN
    sc.SEED_MEMO.clear()
    import tick_engine  # noqa: E402
    tick_engine._STREET_SWEPT.clear()
    now_abs = drama_engine.now_abs(conn)
    pose_book.hold_floor(conn, c11, TOWN, "sit", now_abs)
    got11 = world_api.world_settlement_life(TOWN)
    fig = next((p for p in got11["people"] if p["id"] == c11), None)
    if fig is None or fig.get("posture") is None:
        skip("ER11", "the seated soul was not drawn this call")
    else:
        sched11 = sm.resolve_schedule(conn, c11)
        want = PLAN.place(c11, sched11["activity"], m9 // 60, now_abs % 60, key=f"sat|{now_abs}", drift=False,
                          door_of=sched11.get("door_of"))
        wrong = PLAN.place(c11, sched11["activity"], m9 // 60, 0, key=f"sat|{now_abs}", drift=False,
                           door_of=sched11.get("door_of"))
        print(f"[errand_route_probe] seated at {fig['x']:.1f},{fig['z']:.1f}; on-route {want}; minute-0 {wrong}")
        check("ER11 substrate: the minute-0 answer would have been somewhere else",
              math.hypot(wrong[0] - want[0], wrong[1] - want[1]) > 1.0)
        check("ER11 a soul seated mid-errand is drawn where her errand is, not teleported off the route",
              math.hypot(fig["x"] - want[0], fig["z"] - want[1]) < 0.5,
              f"({fig['x']:.1f},{fig['z']:.1f}) vs ({want[0]:.1f},{want[1]:.1f})")

weather.weather_at = _orig_weather
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed" + (f", {len(SKIPPED)} not checked" if SKIPPED else ""))
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
