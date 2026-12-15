"""Town crowd probe (Living Towns WP-M): a town's streets as busy as its schedule says.

The owner (2026-11-09): "There was no-one walking around outside. I'd expect the town to be bustling." The
street drew at most 20 souls in any place (`/life` broke at 20, seed_street's cap was 20), always from the
first 60 residents by id, each dropped by crc32(cid|hour) onto ANY road segment of the town, so nobody stood
at the market the schedule sent them to. This probe holds the repair (db/street_crowd.py,
move_engine.seed_street, world_api.world_settlement_life).

C1  THE BUDGET BY KIND (recast for the two-layer crowd, Towns M1 2026-11-12): a place draws a share of its
    own people (street_crowd.STREET_SHARE), never under its kind's floor (a village 12, a town 36, a city
    48), a third more on its market day (schedule_model._is_market_day); a city's crowd exceeds a town's
    exceeds a village's; castle grounds keep 20.
C2  WHO: seed_street's pool is the WHOLE town in an order keyed by (soul, day, hour): seeded from an empty
    street at one hour it is not the first 60 residents by id (the old pool); the same hour seeds the same
    faces; another hour, other faces.
C3  THE CONTEXT: resolve_schedule through street_crowd.street_ctx answers exactly what the point reads do,
    for a town's residents at morning, noon and evening.
C4  WHERE: on a city at 15:00 every soul drawn "At the market" stands on the Market lot or on a street
    touching it; at 12:30 every "At a cookshop" stands by a tavern's, an inn's or a bakery's door; no soul
    drawn in the town stands inside a building's footprint, and the street draws MORE than the old 20.
    Positions are the same on a refetch and drift (never jump) within the hour.
C5  CASTLE GROUNDS UNCHANGED: a fort's budget is 20; with 30 souls stood on its grounds /life draws 20, each
    at the grounds road hash (crc32(cid|e{epoch}) onto the served roads, drifting with the minute); its
    seed_street still takes the first 60 by id.
C6  BOUNDED OVER A DAY: 06:00-22:00 every 10 minutes (the street sweep, then /life), ordinary day and market
    day: what is drawn never exceeds the day's budget, the live street never exceeds it by more than the
    souls homed on the street node itself, the noon street is fuller than the old 20, and after dark the
    seeded townsfolk have all gone home.

Headless (NO_LLM), deterministic, on a world COPY (the town's people are found by shape; a world whose largest
town has under 150 residents gets placeholder residents re-homed into its houses on the copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_crowd_probe
"""
import datetime
import math
import os
import sys
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED, SKIPPED = [], [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def skip(name, why):
    SKIPPED.append(name)
    print(f"NOTE {name} not checked here: {why}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import world_api  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_fair, town_liberties  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, ensure_poi_grounds_layout, load_cached_layout  # noqa: E402

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})


def residents_of(sid):
    out = [r[0] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"s": sid})]
    out += [r[0] for r in rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $s}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"s": sid})]
    return sorted(set(out))


def on_node_residents(sid):
    return {r[0] for r in rows("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $s}) RETURN c.id",
                               {"s": sid})}


def clear_street(sid):
    for cid in [c for c, loc in list(L.items()) if loc == sid and c != PID]:
        L.pop(cid, None)
    sc.SEED_MEMO.clear()


# ===== the substrate: the largest town, and the places by kind =======================
places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type ORDER BY s.id")
sized = sorted(((len(residents_of(sid)), sid, st) for sid, st in places), reverse=True)
check("substrate: the world has a town or village", bool(sized))
TOWN = next((sid for n, sid, st in sized if st == "Settlement"), sized[0][1] if sized else None)
houses = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
    "RETURN b.id ORDER BY b.id", {"s": TOWN})]
check("substrate: the town has houses", len(houses) >= 2, str(len(houses)))
if len(residents_of(TOWN)) < 150:
    # A world whose town is thin: re-home living commoners into its houses as placeholders (on the copy)
    special = sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
    cands = [cid for cid, roles, noble in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
        if not noble and not (set(roles or []) & special)][:200]
    for i, cid in enumerate(cands):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                     {"c": cid, "s": houses[i % len(houses)]})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Craftsman'], c.is_noble = false, "
                     "c.is_placeholder = true", {"c": cid})
        L[cid] = houses[i % len(houses)]
RES = residents_of(TOWN)
check("substrate: the town has at least 150 residents", len(RES) >= 150, str(len(RES)))
if not load_cached_layout(TOWN):
    ensure_layout_geometry(conn, TOWN)
LAYOUT = load_cached_layout(TOWN) or {}
PLAN = sc.StreetPlan(LAYOUT)
check("substrate: the town's layout has roads and a Market lot", bool(PLAN.roads) and PLAN.market is not None,
      f"roads {len(PLAN.roads)} market {PLAN.market is not None}")
KIND = sc.place_kind(conn, TOWN)

town_liberties.ensure_synced(conn)
ORDINARY = MARKET = None
for k in range(28):
    d = TODAY + datetime.timedelta(days=k)
    dk = town_fair.day_kind(conn, TOWN, d)
    if dk["feast"] or dk["fair"] is not None:
        continue
    if dk["market"]:
        MARKET = MARKET or d
    elif d.weekday() in (1, 2):
        # a Tuesday or Wednesday: no faith keeps a weekly day then (db/holy_day.py)
        ORDINARY = ORDINARY or d
    if ORDINARY and MARKET:
        break
check("substrate: an ordinary day and a market day for the town", bool(ORDINARY and MARKET))
L[PID] = TOWN   # the lord stands in the street he is shown

# ===== C1: the budget by kind ========================================================
by_kind = {}
for _n, sid, st in sized:
    k = sc.place_kind(conn, sid)
    if k not in by_kind or (town_liberties.market_lacking(by_kind[k]) and not town_liberties.market_lacking(sid)):
        by_kind[k] = sid   # the most populous place of each kind (preferring one with a market charter)
# (Towns M1, the two-layer crowd: the budget is a share of the place's own people, never under its
# kind's floor - a village 12, a town 36, a city 48 - and a third more on its market day; no ceiling.
# Feasts and fairs lift the budget on top (db/town_fair.py; New Year is a feast), so pick non-feast,
# non-fair days when measuring the plain and market-day budgets.)
plain = {}
for kind, floor in (("Village", 12), ("Town", 36), ("City", 48)):
    sid = by_kind.get(kind)
    if not sid:
        skip(f"C1 {kind}", "no place of that kind in this world")
        continue
    o = m = None
    for k in range(28):
        d = TODAY + datetime.timedelta(days=k)
        dk = town_fair.day_kind(conn, sid, d)
        if dk["feast"] or dk["fair"] is not None:
            continue
        if dk["market"]:
            m = m or d
        elif d.weekday() in (1, 2):
            o = o or d
        if o and m:
            break
    got_o = sc.budget(conn, sid, o)
    want = max(floor, len(residents_of(sid)) * sc.STREET_SHARE)
    plain[kind] = (got_o, len(residents_of(sid)))
    if m is not None:
        got_m = sc.budget(conn, sid, m)
        check(f"C1 a {kind}'s budget is its people's share, never under {floor}; a third more on its market day",
              got_o == int(round(want)) and got_o >= floor and got_m == int(round(want * 4 / 3)) and got_m > got_o,
              f"{got_o} {got_m} want {want:.1f}")
    else:
        check(f"C1 a {kind}'s budget is its people's share, never under {floor} (no {kind} holds a market charter)",
              got_o == int(round(want)) and got_o >= floor,
              f"{got_o} want {want:.1f}")
ordered = [k for k in ("Village", "Town", "City") if k in plain]
pop_ordered = all(plain[a][1] <= plain[b][1] for a, b in zip(ordered, ordered[1:]))
check("C1 a city's crowd exceeds a town's exceeds a village's (the most populous of each kind)",
      len(ordered) < 2 or not pop_ordered
      or all(plain[a][0] < plain[b][0] for a, b in zip(ordered, ordered[1:])), str(plain))
FORT = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")
FORT = FORT[0][0] if FORT else None
check("C1 castle grounds keep 20", FORT is None or sc.budget(conn, FORT, MARKET) == 20)

# ===== C3: the bulk context answers as the point reads do ============================
sample = RES[:120]
diffs = []
for minute in (10 * 60, 12 * 60 + 30, 19 * 60 + 30):
    set_clock(minute, MARKET)
    ctx = sc.street_ctx(conn, TOWN, sample)
    for cid in sample:
        a = sm.resolve_schedule(conn, cid)
        b = sm.resolve_schedule(conn, cid, ctx=ctx)
        if a != b:
            diffs.append((minute, cid, a, b))
check("C3 resolve_schedule through street_ctx answers exactly as the point reads (3 hours x 120 souls)",
      not diffs, str(diffs[:2]))

# ===== C2: the whole town takes its turn =============================================
FIRST60 = set(sorted(RES)[:60])   # the old pool (its two queries, sorted by id, first 60)


def seed_at(minute, day):
    clear_street(TOWN)
    set_clock(minute, day)
    move_engine.seed_street(TOWN)
    return {c for c, loc in L.items() if loc == TOWN and c != PID} - on_node_residents(TOWN)


A = seed_at(10 * 60 + 5, ORDINARY)
A2 = seed_at(10 * 60 + 5, ORDINARY)
B = seed_at(11 * 60 + 5, ORDINARY)
check("C2 substrate: a morning street seeds someone", len(A) >= 5, str(len(A)))
check("C2 the seeded street is NOT drawn from the first 60 residents by id (the old pool)",
      len(A - FIRST60) >= max(1, len(A) // 2), f"{len(A - FIRST60)} of {len(A)} outside")
check("C2 the same hour seeds the same faces", A == A2, f"{len(A ^ A2)} differ")
check("C2 another hour seeds other faces", len(A ^ B) >= max(2, len(A) // 3), f"{len(A & B)} shared of {len(A)}")
check("C2 ...and never more than the day's budget", len(A) <= sc.budget(conn, TOWN, ORDINARY), str(len(A)))
# idempotent within the quarter hour once the bucket's SEED_CALL_TRIES slices have run:
# a further call stands nobody new (Towns M1: seed_tries(cap) = 4*cap, asked in slices of SEED_CALL_TRIES)
set_clock(11 * 60 + 9, ORDINARY)
_slices_left = max(0, (sc.seed_tries(sc.budget(conn, TOWN, ORDINARY)) - 1) // sc.SEED_CALL_TRIES)
for _ in range(_slices_left):
    move_engine.seed_street(TOWN)
check("C2 seed_street is idempotent (a further call in the quarter hour seeds 0)",
      move_engine.seed_street(TOWN) == 0)

# ===== C4: where they stand =========================================================


def life(minute, day):
    set_clock(minute, day)
    return world_api.world_settlement_life(TOWN)["people"]


def inside_any(x, z):
    return any(r.contains(x, z, 0.0) for r in PLAN.rects)


def near_door(x, z, reach=6.0):
    return any(math.hypot(x - d[0], z - d[1]) <= reach for d in PLAN.cookshops)


clear_street(TOWN)
for minute in range(12 * 60, 15 * 60 + 1, 15):
    tick_engine._street_home_sweep(TOWN, L, set(), MARKET.toordinal() * 1440 + minute, force=True)
    life(minute, MARKET)
p15 = life(15 * 60, MARKET)
mk = [p for p in p15 if p["activity"] in sc.MARKET_ACTS]
check("C4 substrate: souls at the market at 15:00 on market day", len(mk) >= 5, str(len(mk)))
off = [(p["id"], round(p["x"]), round(p["z"])) for p in mk if not PLAN.on_market(p["x"], p["z"], 8.0)]
check("C4 every soul at the market stands on the Market lot or a street touching it", not off, str(off[:3]))
on_lot = [p for p in mk if PLAN.market.contains(p["x"], p["z"])]
check("C4 ...most of them on the lot's open ground", len(on_lot) >= len(mk) // 2, f"{len(on_lot)}/{len(mk)}")
check("C4 the street draws more than the old 20 on a city or town's busy afternoon",
      len(p15) > 20 or KIND == "Village", str(len(p15)))
inw = [(p["id"], p["activity"]) for p in p15 if inside_any(p["x"], p["z"])]
check("C4 nobody drawn stands inside a building's footprint (15:00)", not inw, str(inw[:3]))
p15b = life(15 * 60, MARKET)
check("C4 a refetch at the same minute puts everyone where they were",
      {p["id"]: (p["x"], p["z"]) for p in p15} == {p["id"]: (p["x"], p["z"]) for p in p15b})
p20 = {p["id"]: p for p in life(15 * 60 + 20, MARKET)}
same_epoch = [p for p in p15
              if p["id"] in p20 and p20[p["id"]]["activity"] == p["activity"]
              and not p.get("patrol")
              and sc._soul_epoch(p["id"], 15 * 60, 90) == sc._soul_epoch(p["id"], 15 * 60 + 20, 90)]
jumps = [(p["id"], round(math.hypot(p["x"] - p20[p["id"]]["x"], p["z"] - p20[p["id"]]["z"]), 1))
         for p in same_epoch
         if math.hypot(p["x"] - p20[p["id"]]["x"], p["z"] - p20[p["id"]]["z"]) > 30.0]
check("C4 within the epoch a soul drifts, never jumps (20 minutes on, same activity & epoch, < 30 m)",
      bool(same_epoch) and not jumps,
      f"same_ep={len(same_epoch)} jumps={jumps[:3]}")
# noon: the cookshops
clear_street(TOWN)
for minute in range(11 * 60 + 30, 12 * 60 + 31, 15):
    tick_engine._street_home_sweep(TOWN, L, set(), ORDINARY.toordinal() * 1440 + minute, force=True)
    life(minute, ORDINARY)
p1230 = life(12 * 60 + 30, ORDINARY)
cook = [p for p in p1230 if p["activity"] in sc.COOKSHOP_ACTS]
if PLAN.cookshops and cook:
    far = [(p["id"], round(p["x"]), round(p["z"])) for p in cook if not near_door(p["x"], p["z"])]
    check("C4 every soul at a cookshop stands by a tavern's, an inn's or a bakery's door", not far, str(far[:3]))
else:
    skip("C4 cookshops", f"doors {len(PLAN.cookshops)}, souls {len(cook)}")
inw = [(p["id"], p["activity"]) for p in p1230 if inside_any(p["x"], p["z"])]
check("C4 nobody drawn stands inside a building's footprint (12:30)", not inw, str(inw[:3]))
# a morning street: the main streets, toward the middle
clear_street(TOWN)
for minute in range(9 * 60, 10 * 60 + 1, 15):
    tick_engine._street_home_sweep(TOWN, L, set(), ORDINARY.toordinal() * 1440 + minute, force=True)
    life(minute, ORDINARY)
p10 = life(10 * 60, ORDINARY)
about = [p for p in p10 if p["activity"] == "About the streets"]
inner = [p for p in about if math.hypot(p["x"] - PLAN.cx, p["z"] - PLAN.cz) <= 2 * PLAN.mid]
# (a hash over every road segment put ~47% of them there on the testbed's three towns; the weighting ~80%)
check("C4 'About the streets' stand mostly in the middle of the town (within twice its middle radius)",
      about and len(inner) >= 0.65 * len(about), f"{len(inner)}/{len(about)} within {2 * PLAN.mid:.0f} m")
inw = [(p["id"], p["activity"]) for p in p10 if inside_any(p["x"], p["z"])]
check("C4 nobody drawn stands inside a building's footprint (10:00)", not inw, str(inw[:3]))

# ===== C5: castle grounds unchanged =================================================
if FORT:
    try:
        ensure_poi_grounds_layout(conn, FORT)
    except Exception as exc:
        print(f"[probe] grounds layout: {exc}")
    flay = world_api._serve_castle_grounds(FORT, load_cached_layout(FORT) or {})
    froads = flay.get("roads") or []
    fsize = flay.get("size", 100)
    from db.ages import is_infant as _is_inf_c5
    _dob_c5 = dict(rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id, c.dob"))

    def _age_c5(cid):
        dob = _dob_c5.get(cid)
        if not dob:
            return 30
        return ORDINARY.year - dob.year - ((ORDINARY.month, ORDINARY.day) < (dob.month, dob.day))

    _non_inf_res = [c for c in RES if not _is_inf_c5(_age_c5(c))]
    stood = [c for c in _non_inf_res[200:230]] if len(_non_inf_res) >= 230 else _non_inf_res[-30:]
    saved = {c: L.get(c) for c in stood}
    for c in stood:
        L[c] = FORT
    set_clock(10 * 60 + 17, ORDINARY)
    fp = world_api.world_settlement_life(FORT)["people"]
    check("C5 a fort's /life draws at most 20 with 30 souls on its grounds", len(fp) == 20, str(len(fp)))
    hour, minute = 10, 17
    bad = []
    for p in fp:
        if p.get("posture") or p["activity"] in ("waiting at the muster", "in your company"):
            continue
        h = zlib.crc32(f"{p['id']}|e{sc._soul_epoch(p['id'], hour * 60 + minute, 90)}".encode())
        if froads:
            seg = froads[h % len(froads)]
            t0 = ((h >> 8) % 100) / 100.0
            direction = 1.0 if (h >> 16) & 1 else -1.0
            t = min(1.0, max(0.0, t0 + direction * (minute / 60.0) * 0.6))
            x, z = seg["x1"] + (seg["x2"] - seg["x1"]) * t, seg["z1"] + (seg["z2"] - seg["z1"]) * t
        else:
            x, z = fsize / 2 + (h % 20) - 10, fsize / 2 + ((h >> 5) % 20) - 10
        if abs(x - p["x"]) > 1e-6 or abs(z - p["z"]) > 1e-6:
            bad.append(p["id"])
    check("C5 ...each at the grounds road hash (crc32(cid|e{epoch}) onto the served roads, drifting with the minute)",
          not bad, str(bad[:3]))
    drawn_ids = [p["id"] for p in fp]
    on_g = sorted(c for c, loc in L.items() if move_engine.on_grounds(loc, FORT) and c != PID)
    alive = {r[0] for r in rows("MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                                "AND NOT 'Player' IN c.roles RETURN c.id", {"ids": on_g})}
    first20 = [c for c in on_g if c in alive and not _is_inf_c5(_age_c5(c))][:20]
    check("C5 ...and they are the first 20 non-infants on the grounds by id (the old order)",
          sorted(drawn_ids) == first20, f"{len(set(drawn_ids) ^ set(first20))} differ")
    for c, v in saved.items():
        if v is None:
            L.pop(c, None)
        else:
            L[c] = v
    # its seed_street: the old pool (first 60 by id of the fort's anchored souls)
    for c in [c for c, loc in list(L.items()) if move_engine.on_grounds(loc, FORT)]:
        L.pop(c, None)
    fpool = sorted({r[0] for r in rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $s}) WHERE NOT 'Player' IN c.roles RETURN c.id",
        {"s": FORT})} | {r[0] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles RETURN c.id", {"s": FORT})})[:60]
    seeded_f = set()
    for minute in (9 * 60 + 30, 11 * 60, 14 * 60, 16 * 60 + 30):
        set_clock(minute, ORDINARY)
        before = {c for c, loc in L.items() if loc == FORT}
        move_engine.seed_street(FORT)
        seeded_f |= {c for c, loc in L.items() if loc == FORT} - before
    check("C5 a fort's seed_street still draws from its first 60 souls by id (and at most 20)",
          seeded_f <= set(fpool) and len({c for c, loc in L.items() if move_engine.on_grounds(loc, FORT)}) <= 20,
          f"{len(seeded_f - set(fpool))} outside, {len(seeded_f)} seeded")
else:
    skip("C5", "no Fortification in this world")

# ===== C6: bounded over a simulated day ============================================
homed_on_node = on_node_residents(TOWN)
for label, day in (("ordinary", ORDINARY), ("market", MARKET)):
    clear_street(TOWN)
    tick_engine._STREET_SWEPT.clear()
    cap = sc.budget(conn, TOWN, day)
    worst_drawn = worst_bailey = worst_live = 0
    noon = 0
    over = []
    late = None
    for minute in range(6 * 60, 22 * 60 + 1, 10):
        tick_engine._street_home_sweep(TOWN, L, set(), day.toordinal() * 1440 + minute)
        ppl = life(minute, day)
        # (PLAN_CT2 T4b) a town that draws its fitted castle appends up to CASTLE_BUDGET bailey figures
        # tagged bailey=True on top of the town's own street budget; check each against its own budget
        town_ppl = [p for p in ppl if not p.get("bailey")]
        bailey_n = len(ppl) - len(town_ppl)
        live = sum(1 for c, loc in L.items() if loc == TOWN and c != PID)
        worst_drawn = max(worst_drawn, len(town_ppl))
        worst_bailey = max(worst_bailey, bailey_n)
        worst_live = max(worst_live, live)
        if len(town_ppl) > cap or bailey_n > sc.CASTLE_BUDGET or live > cap + len(homed_on_node):
            over.append((minute, len(town_ppl), bailey_n, live))
        if minute == 12 * 60 + 30:
            noon = len(town_ppl)
        if minute == 21 * 60 + 30:
            patrol_out = {p["id"] for p in ppl if p.get("patrol")}
            late = {c for c, loc in L.items() if loc == TOWN and c != PID} - homed_on_node - patrol_out
    print(f"[probe] C6 {label}: budget {cap}, most drawn {worst_drawn}, most bailey {worst_bailey}, "
          f"most live {worst_live}, 12:30 drawn {noon}, after dark {len(late or ())} seeded still out")
    check(f"C6 {label}: the drawn street never exceeds the budget (and bailey <= {sc.CASTLE_BUDGET}), "
          f"the live street never exceeds it by more than the souls homed on the street itself",
          not over, str(over[:3]))
    check(f"C6 {label}: the noon street is fuller than the old 20 (a town or city)",
          noon > 20 or KIND == "Village", str(noon))
    check(f"C6 {label}: after dark every seeded townsperson has gone home", late is not None and not late,
          str(sorted(late or ())[:3]))

# ===== RV: review 2026-11-10 fixes =================================================
# RV1: a stale street left full at noon is swept by seed_street on the first call of
# a night quarter hour, without clear_street or any tick/schedule pass.
struct_residents = {r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
    "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles "
    "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"s": TOWN})}
clear_street(TOWN)
set_clock(12 * 60 + 30, ORDINARY)
rv1_cap = sc.budget(conn, TOWN, ORDINARY)
while sum(1 for c, loc in L.items() if loc == TOWN and c != PID) < rv1_cap:
    if move_engine.seed_street(TOWN) == 0:
        break
noon_struct_seeded = {c for c, loc in L.items() if loc == TOWN and c != PID and c in struct_residents}
set_clock(2 * 60, ORDINARY)
move_engine.seed_street(TOWN)
rv1_still_live = {c for c in noon_struct_seeded if L.get(c) == TOWN}
rv1_ppl_02 = life(2 * 60, ORDINARY)
rv1_still_drawn = {p["id"] for p in rv1_ppl_02} & noon_struct_seeded
check("RV1 a noon street is swept on a fresh 02:00 seed_street call without clear_street or a tick",
      bool(noon_struct_seeded) and not rv1_still_live and not rv1_still_drawn,
      f"noon={len(noon_struct_seeded)} live_02={len(rv1_still_live)} drawn_02={len(rv1_still_drawn)}")

# RV2: forget_player() and configure(...) clear street_crowd.SEED_MEMO and _PLAN_CACHE.
clear_street(TOWN)
set_clock(10 * 60 + 15, ORDINARY)
move_engine.seed_street(TOWN)
sc.plan_for(TOWN, LAYOUT)
rv2_seeded_1 = TOWN in sc.SEED_MEMO and bool(sc._PLAN_CACHE)
move_engine.forget_player()
rv2_empty_1 = not sc.SEED_MEMO and not sc._PLAN_CACHE
set_clock(10 * 60 + 30, ORDINARY)
move_engine.seed_street(TOWN)
sc.plan_for(TOWN, LAYOUT)
rv2_seeded_2 = TOWN in sc.SEED_MEMO and bool(sc._PLAN_CACHE)
move_engine.configure(
    move_engine._conn,
    move_engine._get_locations,
    parley_hook=move_engine._parley_hook,
    get_parley=move_engine._get_parley,
)
rv2_empty_2 = not sc.SEED_MEMO and not sc._PLAN_CACHE
check("RV2 forget_player() and configure(...) clear street_crowd.SEED_MEMO and _PLAN_CACHE",
      rv2_seeded_1 and rv2_empty_1 and rv2_seeded_2 and rv2_empty_2,
      f"before1={rv2_seeded_1} after_forget={rv2_empty_1} before2={rv2_seeded_2} after_cfg={rv2_empty_2}")

# RV3: a written (is_placeholder=false) resident of a house of the town whose
# schedule says the street is seeded onto the town node.
rv3_written_cands = [cid for cid, roles in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
    "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles "
    "AND coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false "
    "RETURN c.id, c.roles ORDER BY c.id", {"s": TOWN})
    if not ({"Shadow", "Contact"} & set(roles or []))]
rv3_cid = None
rv3_min, rv3_day = 12 * 60 + 30, ORDINARY
rv3_promoted = False
for _m, _d in ((10 * 60 + 5, MARKET), (12 * 60 + 30, MARKET), (15 * 60, MARKET),
               (12 * 60 + 30, ORDINARY), (10 * 60 + 5, ORDINARY), (15 * 60, ORDINARY)):
    set_clock(_m, _d)
    for _cid in rv3_written_cands:
        _sch = sm.resolve_schedule(conn, _cid)
        if _sch and (_sch.get("node") or {}).get("id") == TOWN:
            rv3_cid, rv3_min, rv3_day = _cid, _m, _d
            break
    if rv3_cid:
        break
if not rv3_cid and noon_struct_seeded:
    rv3_cid = sorted(noon_struct_seeded)[0]
    rv3_min, rv3_day = 12 * 60 + 30, ORDINARY
    rv3_promoted = True
if rv3_cid:
    try:
        if rv3_promoted:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": rv3_cid})
        clear_street(TOWN)
        set_clock(rv3_min, rv3_day)
        while move_engine.seed_street(TOWN) > 0:
            pass
        rv3_note = "within default budget"
        if L.get(rv3_cid) != TOWN:
            rv3_note = "budget filled before her turn; seeded with cap raised to pool size"
            clear_street(TOWN)
            set_clock(rv3_min, rv3_day)
            while move_engine.seed_street(TOWN, cap=len(RES) + 10) > 0:
                pass
        check("RV3 a written resident of a town house whose schedule says the street is seeded",
              L.get(rv3_cid) == TOWN, f"cid={rv3_cid} promoted={rv3_promoted} ({rv3_note})")
    finally:
        if rv3_promoted:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": rv3_cid})
else:
    check("RV3 a written resident of a town house whose schedule says the street is seeded",
          False, "no candidate resident found")

# RV4: a soul anchored on the bare town node itself is not seeded at 02:00 for an
# at-home activity (_INDOOR_AT_HOME), and 10:00 seed_street does not raise.
rv4_ph_rows = [
    (cid, bid) for cid, bid, roles in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = true "
        "RETURN c.id, b.id, c.roles ORDER BY c.id", {"s": TOWN})
    if not ({"Shadow", "Contact"} & set(roles or []))
]
if rv4_ph_rows:
    # Pick the placeholder with the smallest 02:00 order_key so she sits inside
    # the first SEED_TRIES window at 02:00 even in a large town.
    rv4_cid, rv4_orig_home = min(
        rv4_ph_rows, key=lambda r: (sc.order_key(r[0], str(ORDINARY), 2), r[0]))
    rv4_orig_loc = L.get(rv4_cid)
    # (orchestrator: the builder filtered on a BED_IN table that does not exist.)
    # The case the fix is for is a soul with NO bed, whose "home" is the bare
    # town node in every answer: her bed is taken away for the test and put back.
    rv4_beds = [r[0] for r in rows(
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id",
        {"c": rv4_cid})]
    try:
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                     {"c": rv4_cid})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"c": rv4_cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": rv4_cid, "s": TOWN})
        clear_street(TOWN)
        L.pop(rv4_cid, None)
        set_clock(2 * 60, ORDINARY)
        rv4_sched_02 = sm.resolve_schedule(conn, rv4_cid)
        move_engine.seed_street(TOWN)
        rv4_not_seeded_02 = L.get(rv4_cid) != TOWN
        clear_street(TOWN)
        L.pop(rv4_cid, None)
        set_clock(10 * 60, ORDINARY)
        rv4_10_ok = True
        rv4_10_err = ""
        try:
            rv4_sched_10 = sm.resolve_schedule(conn, rv4_cid)
            move_engine.seed_street(TOWN)
        except Exception as _exc:
            rv4_10_ok = False
            rv4_10_err = str(_exc)
            rv4_sched_10 = None
        _node_02 = ((rv4_sched_02 or {}).get("node") or {}).get("id")
        check("RV4 a soul anchored on the bare town node is not seeded at 02:00 (and 10:00 does not raise)",
              rv4_not_seeded_02 and rv4_10_ok and _node_02 == TOWN,
              f"cid={rv4_cid} act_02={(rv4_sched_02 or {}).get('activity')} "
              f"seeded_02={not rv4_not_seeded_02} act_10={(rv4_sched_10 or {}).get('activity')} "
              f"seeded_10={L.get(rv4_cid) == TOWN} err_10={rv4_10_err}")
    finally:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"c": rv4_cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $b}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": rv4_cid, "b": rv4_orig_home})
        for _bed in rv4_beds:
            conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $b}) CREATE (c)-[:SLEEPS_AT]->(r)",
                         {"c": rv4_cid, "b": _bed})
        if rv4_orig_loc is None:
            L.pop(rv4_cid, None)
        else:
            L[rv4_cid] = rv4_orig_loc
else:
    check("RV4 a soul anchored on the bare town node is not seeded at 02:00 (and 10:00 does not raise)",
          False, "no placeholder resident found")

# ===== F3-CROWD: market-kind greens, camp off the market, no snap across a scarp =====
from shapely.geometry import LineString as _F3Line, Point as _F3Point, Polygon as _F3Poly  # noqa: E402

_f3_mkt_pts = [[170.0, 180.0], [230.0, 180.0], [230.0, 220.0], [170.0, 220.0]]
_f3_close_pts = [[170.0, 130.0], [230.0, 130.0], [230.0, 168.0], [170.0, 168.0]]
_f3_mkt_poly = _F3Poly(_f3_mkt_pts)
_f3_close_poly = _F3Poly(_f3_close_pts)
_f3_mkt_lay = {
    "version": 2,
    "kind": "City",
    "size": 400,
    "greens": [
        {"kind": "market", "poly": _f3_mkt_pts},
        {"kind": "close", "poly": _f3_close_pts},
    ],
    "ground": {"patches": []},
    "roads": [
        {"x1": 166.0, "z1": 176.0, "x2": 234.0, "z2": 176.0, "type": "street"},
        {"x1": 234.0, "z1": 176.0, "x2": 234.0, "z2": 224.0, "type": "street"},
        {"x1": 234.0, "z1": 224.0, "x2": 166.0, "z2": 224.0, "type": "street"},
        {"x1": 166.0, "z1": 224.0, "x2": 166.0, "z2": 176.0, "type": "street"},
        {"x1": 40.0, "z1": 200.0, "x2": 166.0, "z2": 200.0, "type": "arterial"},
        {"x1": 234.0, "z1": 200.0, "x2": 360.0, "z2": 200.0, "type": "arterial"},
    ],
    "buildings": [
        {"name": "Small House", "x": 150.0, "z": 185.0, "w": 12.0, "l": 14.0, "angle": 0.0,
         "plot_state": "built", "structure_id": "f3_h1", "door_x": 156.0, "door_z": 185.0},
        {"name": "Small House", "x": 250.0, "z": 215.0, "w": 12.0, "l": 14.0, "angle": 0.0,
         "plot_state": "built", "structure_id": "f3_h2", "door_x": 244.0, "door_z": 215.0},
        {"name": "City Hall", "x": 200.0, "z": 242.0, "w": 28.0, "l": 20.0, "angle": 0.0,
         "plot_state": "built", "structure_id": "f3_hall", "door_x": 200.0, "door_z": 232.0},
        {"name": "Tavern", "x": 150.0, "z": 215.0, "w": 14.0, "l": 16.0, "angle": 0.0,
         "plot_state": "built", "structure_id": "f3_tav", "door_x": 157.0, "door_z": 215.0},
    ],
}
_f3_mp = sc.StreetPlan(_f3_mkt_lay)
_f3_mkt_spots = [_f3_mp.place(f"f3_mkt_{i}", "At the market", 15, 0) for i in range(20)]
_f3_ca, _f3_sa = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
_f3_rot_mp = sc.StreetPlan({
    "version": 2,
    "kind": "Town",
    "size": 400,
    "greens": [{"kind": "market", "poly": [
        [200.0 + u * _f3_ca - v * _f3_sa, 200.0 + u * _f3_sa + v * _f3_ca]
        for u, v in ((-30.0, -20.0), (30.0, -20.0), (30.0, 20.0), (-30.0, 20.0))
    ]}],
    "roads": [{"x1": 80.0, "z1": 200.0, "x2": 320.0, "z2": 200.0, "type": "street"}],
    "buildings": [],
})
check("F3.1 v2 layout with market-kind green and no Market building finds self.market and places market crowd on it",
      _f3_mp.market is not None
      and abs(_f3_mp.market.x - 200.0) < 0.5 and abs(_f3_mp.market.z - 200.0) < 0.5
      and bool(_f3_mp.by_market)
      and all(_f3_mp.on_market(x, z, 8.0) for x, z in _f3_mkt_spots)
      and sum(1 for x, z in _f3_mkt_spots if _f3_mkt_poly.buffer(0.5).contains(_F3Point(x, z))) >= 10
      and _f3_rot_mp.market is not None
      and _f3_rot_mp.market.contains(200.0 + 22.0 * _f3_ca, 200.0 + 22.0 * _f3_sa)
      and not _f3_rot_mp.market.contains(200.0 - 25.0 * _f3_sa, 200.0 + 25.0 * _f3_ca),
      f"market={_f3_mp.market} spots={_f3_mkt_spots[:3]}")

_f3_gx, _f3_gz, _f3_gr = _f3_mp.green()
_f3_camp_poly = _F3Point(_f3_gx, _f3_gz).buffer(_f3_gr)
_f3_mp.camp_cids = frozenset(f"f3_camp_{i}" for i in range(16))
_f3_camp_pts = [_f3_mp.place(c, "walking the street", h_, m_)
                for c in sorted(_f3_mp.camp_cids) for h_, m_ in ((9, 0), (15, 20))]
_f3_mp_neg = sc.StreetPlan(_f3_mkt_lay)
_f3_mp_neg._no_camp = None
_f3_mp_neg._green = None
_f3_ngx, _f3_ngz, _f3_ngr = _f3_mp_neg.green()
check("F3.2 v2 layout with market-kind green and no green-kind green keeps the camp polygon off the market place",
      _f3_mp._layout_green() is None
      and not _f3_camp_poly.intersects(_f3_mkt_poly)
      and not _f3_camp_poly.intersects(_f3_close_poly)
      and all(not _f3_mkt_poly.contains(_F3Point(x, z)) and not _f3_close_poly.contains(_F3Point(x, z))
              for x, z in _f3_camp_pts)
      and _F3Point(_f3_ngx, _f3_ngz).buffer(_f3_ngr).intersects(_f3_mkt_poly),
      f"green=({_f3_gx:.1f},{_f3_gz:.1f},r={_f3_gr:.1f}) neg=({_f3_ngx:.1f},{_f3_ngz:.1f})")

_f3_scarp_pts = [[40.0, 142.0], [220.0, 142.0], [220.0, 152.0], [40.0, 152.0]]
_f3_scarp_poly = _F3Poly(_f3_scarp_pts)
_f3_climb_seg = {"x1": 50.0, "z1": 120.0, "x2": 50.0, "z2": 150.0, "type": "track"}
_f3_scarp_lay = {
    "version": 2,
    "kind": "Settlement",
    "size": 300,
    "greens": [],
    "ground": {"patches": [{"kind": "scarp", "poly": _f3_scarp_pts}]},
    "roads": [
        {"x1": 60.0, "z1": 138.0, "x2": 140.0, "z2": 138.0, "type": "street"},
        {"x1": 140.0, "z1": 138.0, "x2": 240.0, "z2": 138.0, "type": "street"},
        {"x1": 240.0, "z1": 138.0, "x2": 240.0, "z2": 180.0, "type": "street"},
        {"x1": 240.0, "z1": 180.0, "x2": 140.0, "z2": 180.0, "type": "street"},
        {"x1": 140.0, "z1": 180.0, "x2": 60.0, "z2": 180.0, "type": "street"},
        _f3_climb_seg,
    ],
    "buildings": [
        {"name": "Small House", "x": 152.0, "z": 158.0, "w": 10.0, "l": 10.0, "angle": 0.0,
         "plot_state": "built", "structure_id": "f3_brow", "door_x": 147.0, "door_z": 158.0},
        {"name": "Small House", "x": 140.0, "z": 126.0, "w": 10.0, "l": 10.0, "angle": 0.0,
         "plot_state": "built", "structure_id": "f3_low", "door_x": 140.0, "door_z": 131.0},
    ],
}
_f3_sp = sc.StreetPlan(_f3_scarp_lay)
_f3_pts_rg, _ = _f3_sp._road_graph()
_f3_spot = (140.0, 156.0)
_f3_snap = _f3_pts_rg[_f3_sp._nearest_node(*_f3_spot)]
_f3_route = _f3_sp.errand_route("f3_brow", "f3_low")
_f3_on_seg_pt = _f3_sp._on_seg(_f3_climb_seg, 90 << 8, 0, False)
_f3_street_pts = [_f3_sp.place(f"f3_st_{i}", "Out and about", 10, 15) for i in range(30)]
_f3_saved_scarp = _f3_sp._scarp
_f3_sp._scarp = None
_f3_snap_neg = _f3_pts_rg[_f3_sp._nearest_node(*_f3_spot)]
_f3_sp._scarp = _f3_saved_scarp
check("F3.3 a spot or door with a scarp between it and the nearest road node never snaps across the scarp",
      _f3_sp._water is None
      and not _F3Line([_f3_spot, _f3_snap]).intersects(_f3_scarp_poly)
      and bool(_f3_route) and not _F3Line(_f3_route).intersects(_f3_scarp_poly)
      and not _f3_sp._on_scarp(*_f3_on_seg_pt)
      and not any(_f3_sp._on_scarp(x, z) for x, z in _f3_street_pts)
      and _F3Line([_f3_spot, _f3_snap_neg]).intersects(_f3_scarp_poly),
      f"snap={_f3_snap} snap_neg={_f3_snap_neg} route={_f3_route} on_seg={_f3_on_seg_pt}")

_f3_grn_pts = [[105.0, 108.0], [135.0, 108.0], [135.0, 132.0], [105.0, 132.0]]
_f3_grn_poly = _F3Poly(_f3_grn_pts)
_f3_base_vil = {
    "version": 2,
    "kind": "Village",
    "size": 240,
    "roads": [
        {"x1": 60.0, "z1": 104.0, "x2": 180.0, "z2": 104.0, "type": "street"},
        {"x1": 60.0, "z1": 136.0, "x2": 180.0, "z2": 136.0, "type": "street"},
    ],
    "buildings": [
        {"name": "Small House", "x": 90.0, "z": 94.0, "w": 12.0, "l": 12.0, "angle": 0.0, "plot_state": "built"},
        {"name": "Small House", "x": 150.0, "z": 146.0, "w": 12.0, "l": 12.0, "angle": 0.0, "plot_state": "built"},
    ],
}
_f3_p_nokind = sc.StreetPlan({**_f3_base_vil, "greens": [{"poly": _f3_grn_pts}]})
_f3_p_tagged = sc.StreetPlan({**_f3_base_vil, "greens": [{"kind": "green", "poly": _f3_grn_pts}],
                              "ground": {"patches": []}})
_f3_v1_lay = {
    "size": 240,
    "greens": [{"kind": "market", "poly": _f3_mkt_pts}],
    "ground": {"patches": [{"kind": "scarp", "poly": _f3_scarp_pts}]},
    "roads": [{"x1": 60.0, "z1": 120.0, "x2": 180.0, "z2": 120.0, "type": "street"}],
    "buildings": [{"name": "Small House", "x": 120.0, "z": 100.0, "w": 12.0, "l": 12.0, "angle": 0.0}],
}
_f3_p_v1 = sc.StreetPlan(_f3_v1_lay)
check("F3.4 a layout with no kind on its greens and no patches (and v1 layouts) behaves exactly as before",
      _f3_p_nokind.market is None
      and _f3_p_nokind._scarp is None and _f3_p_nokind._no_camp is None
      and _f3_p_nokind._layout_green() is not None
      and _f3_grn_poly.contains(_F3Point(_f3_p_nokind.green()[0], _f3_p_nokind.green()[1]))
      and _f3_p_nokind.green() == _f3_p_tagged.green()
      and [_f3_p_nokind.place(f"f3_v_{i}", act, 11, 20)
           for i in range(6) for act in ("Out and about", "At the market")]
      == [_f3_p_tagged.place(f"f3_v_{i}", act, 11, 20)
          for i in range(6) for act in ("Out and about", "At the market")]
      and not _f3_p_v1.v2 and _f3_p_v1.market is None
      and _f3_p_v1._scarp is None and _f3_p_v1._no_camp is None,
      f"nokind_green={_f3_p_nokind.green()} tagged_green={_f3_p_tagged.green()} v1_mkt={_f3_p_v1.market}")

# ===== P2.1d: townsfolk at work through the streets ==================================
import json as _json_p21d  # noqa: E402
from db import holy_day as _hd_p21d  # noqa: E402
from db import religion as _rel_p21d  # noqa: E402
from db import generate_on_demand as _god_p21d  # noqa: E402
from db import outfit_store as _os_p21d  # noqa: E402
from db import trade_engine as _te_p21d  # noqa: E402
from db import weather as _wx_p21d  # noqa: E402

_p21d_orig_wx = _wx_p21d.weather_at


def _p21d_wx_stub(storm=False):
    def _stub(conn_, node_id=None, minute=None, county_id=None):
        return {
            "county": county_id, "sky": "rain" if storm else "clear",
            "storm": bool(storm), "strength": 0.95 if storm else 0.0,
            "cover": 0.9 if storm else 0.1, "fog": 0.0, "lying": 0.0,
            "temp": 12.0, "wind": [1.0, 0.0],
        }
    return _stub


_p21d_rehomed = []  # [(cid, orig_struct_id)] restored in finally
try:
    _wx_p21d.weather_at = _p21d_wx_stub(storm=False)
    sm._WET_MEMO.clear()
    _p21d_sinfo = {}
    for _bid, _bname, _bblob in rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob ORDER BY b.id", {"s": TOWN}):
        try:
            _bsub = (_json_p21d.loads(_bblob or "{}") or {}).get("charter_subcategory") or ""
        except Exception:
            _bsub = ""
        _p21d_sinfo[_bid] = (_bname or "", _bsub)

    # Fresh world-gen populates only Residential structures (population_engine.py); non-residential
    # yard-trade shops stay occupant-less until raised/backfilled, which left P2.1d (c) vacuous
    # (n=0). Populate up to 6 door-bearing yard shops via the real backfill path (minting real
    # trade masters + apprentices) and ensure enough non-master commoners live in them on the copy
    # that yard labours must fire through /life on ORDINARY without altering any assertion.
    _yard_door_bids = [
        _bid for _bid, (_bn, _bs) in sorted(_p21d_sinfo.items())
        if _bid in PLAN.doors and sm._YARD_TRADE_RE.search(_bn)
    ]
    if _yard_door_bids:
        _occ_by_s = {}
        for _cid, _bid in rows(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, b.id ORDER BY c.id", {"s": TOWN}):
            _occ_by_s.setdefault(_bid, []).append(_cid)
        _staged_yards = _yard_door_bids[:6]
        for _ybid in _staged_yards:
            if not _occ_by_s.get(_ybid):
                _god_p21d.backfill_structure_occupants(conn, _ybid)
        sm._ERRAND_STRUCTS.clear()
        _master_cids = set()
        for _ybid in _staged_yards:
            _m = _te_p21d._master_of(conn, _ybid, _p21d_sinfo[_ybid][1])
            if _m and _m.get("cid"):
                _master_cids.add(_m["cid"])
        _yard_non_masters = [
            _cid for _cid, _bid in rows(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE b.id IN $bids AND NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, b.id ORDER BY c.id", {"s": TOWN, "bids": _staged_yards})
            if _cid not in _master_cids
        ]
        _need_yw = max(0, 24 - len(_yard_non_masters))
        if _need_yw > 0:
            _skip_roles = (
                sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | sm.FIELD_ROLES
                | {sm.SHERIFF_ROLE_NAME, sm.CLERK_ROLE_NAME} | set(sm.REEVE_ROLE_NAMES)
            )
            from db.placeholder_generator import OCCUPATIONS as _OCC_P21D
            _master_titles = {
                _OCC_P21D.get(_p21d_sinfo[_yb][1], ("Keeper", 1))[0].lower()
                for _yb in _staged_yards
            }
            _yard_set = set(_yard_door_bids)
            _donors = []
            for _cid, _bid, _rls, _nob, _ph in rows(
                    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                    "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, b.id, c.roles, coalesce(c.is_noble, false), "
                    "coalesce(c.is_placeholder, false) ORDER BY c.id", {"s": TOWN}):
                if not _ph or _nob or _bid in _yard_set or _cid in _master_cids:
                    continue
                _rs = set(_rls or [])
                if (_rs & _skip_roles) or _os_p21d.is_martial(_rls or []) or _hd_p21d.watch_role(_rls or []):
                    continue
                if any(str(r).strip().lower() in _master_titles for r in _rs):
                    continue
                if _hd_p21d.manned_home(conn, TOWN, _bid):
                    continue
                _donors.append((_cid, _bid))
                if len(_donors) >= _need_yw:
                    break
            for _idx, (_cid, _orig_bid) in enumerate(_donors):
                _dst_bid = _staged_yards[_idx % len(_staged_yards)]
                conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": _cid})
                conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                             "CREATE (c)-[:LOCATED_IN]->(b)", {"c": _cid, "b": _dst_bid})
                L.pop(_cid, None)
                _p21d_rehomed.append((_cid, _orig_bid))

    from db import workplace as _wp_p21d
    _p21d_homes = dict(rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, b.id ORDER BY c.id", {"s": TOWN}))
    for _cid_r, _bid_r in rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode)<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND rm.type = 'Room' AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, b.id ORDER BY c.id", {"s": TOWN}):
        _p21d_homes.setdefault(_cid_r, _bid_r)
    _p21d_wps = _wp_p21d.bulk_workplaces(conn)

    # classify: "At their labours" only routes to "door" when a single-structure door_of is given
    check("P2.1d classify: 'At their labours' is 'door' with a structure door_of and 'streets' without",
          sc.StreetPlan.classify("At their labours") == "streets"
          and sc.StreetPlan.classify("At their labours", door_of="loc_x") == "door"
          and sc.StreetPlan.classify("At their labours", door_of=("a", "b")) == "streets")

    # (a), (c), (e), (f) at 10:00 on an ordinary day: fresh Call 1 (_memo_life) vs Call 2 (_ctx_life)
    clear_street(TOWN)
    _p21d_10a = life(10 * 60, ORDINARY)
    _p21d_10b = life(10 * 60, ORDINARY)
    _map_10a = {p["id"]: (p["x"], p["z"]) for p in _p21d_10a}
    _map_10b = {p["id"]: (p["x"], p["z"]) for p in _p21d_10b}
    _p21d_town_10 = [p for p in _p21d_10a if not p.get("bailey")]
    check("P2.1d (e) two /life reads in the same minute give identical x/z (memo vs ctx parity)",
          bool(_map_10a) and all(_map_10b.get(cid) == xy for cid, xy in _map_10a.items()),
          f"n1={len(_map_10a)} n2={len(_map_10b)}")
    check("P2.1d (f) drawn town count at 10:00 obeys the unchanged budget",
          len(_p21d_town_10) <= sc.budget(conn, TOWN, ORDINARY),
          f"{len(_p21d_town_10)}/{sc.budget(conn, TOWN, ORDINARY)}")

    # (a) at least one "About the streets" soul whose home door is > 60 m from the market stands within ~30 m of it
    _p21d_far_about = []
    _p21d_far_near_home = []
    for _p in _p21d_town_10:
        if _p["activity"] != "About the streets":
            continue
        _hid = _p21d_homes.get(_p["id"])
        _d = PLAN.doors.get(_hid) if _hid else None
        if _d and math.hypot(_d[0] - PLAN.cx, _d[1] - PLAN.cz) > 60.0:
            _p21d_far_about.append((_p["id"], _hid))
            if math.hypot(_p["x"] - _d[0], _p["z"] - _d[1]) <= PLAN.QUARTER_RADIUS + 0.5:
                _p21d_far_near_home.append(_p["id"])
    _far_doors = [sid for sid, d in PLAN.doors.items() if math.hypot(d[0] - PLAN.cx, d[1] - PLAN.cz) > 60.0]
    if _far_doors:
        check("P2.1d (a) at 10:00 at least one outer 'About the streets' soul (home > 60 m from market) stands within ~30 m of her door",
              bool(_p21d_far_near_home),
              f"near_home={len(_p21d_far_near_home)} of {len(_p21d_far_about)} outer about-souls")
    else:
        skip("P2.1d (a) outer home door", "town has no building door > 60 m from market")

    # (b) market square still holds the largest group on a market day (10:00 middle + 15:00 market)
    clear_street(TOWN)
    for _mm in range(9 * 60, 10 * 60 + 1, 15):
        tick_engine._street_home_sweep(TOWN, L, set(), MARKET.toordinal() * 1440 + _mm, force=True)
        life(_mm, MARKET)
    _p21d_m10 = [p for p in life(10 * 60, MARKET) if not p.get("bailey")]
    _m10_mid = [p for p in _p21d_m10 if math.hypot(p["x"] - PLAN.cx, p["z"] - PLAN.cz) <= 2 * PLAN.mid]
    _m10_yard = [p for p in _p21d_m10 if p["activity"] == "At their labours"]
    clear_street(TOWN)
    for _mm in range(12 * 60, 15 * 60 + 1, 15):
        tick_engine._street_home_sweep(TOWN, L, set(), MARKET.toordinal() * 1440 + _mm, force=True)
        life(_mm, MARKET)
    _p21d_m15 = [p for p in life(15 * 60, MARKET) if not p.get("bailey")]
    _m15_mkt = [p for p in _p21d_m15 if PLAN.on_market(p["x"], p["z"], 8.0)]
    _m15_yard = [p for p in _p21d_m15 if p["activity"] == "At their labours"]
    _m15_outer_st = [p for p in _p21d_m15
                     if p["activity"] == "About the streets"
                     and math.hypot(p["x"] - PLAN.cx, p["z"] - PLAN.cz) > 2 * PLAN.mid]
    check("P2.1d (b) the market square still holds the largest group on a market day",
          len(_m10_mid) > len(_m10_yard)
          and len(_m15_mkt) > len(_m15_yard) and len(_m15_mkt) > len(_m15_outer_st)
          and len(_p21d_m15) <= sc.budget(conn, TOWN, MARKET),
          f"10:00 mid={len(_m10_mid)} yard={len(_m10_yard)}; "
          f"15:00 mkt={len(_m15_mkt)} yard={len(_m15_yard)} outer_st={len(_m15_outer_st)}")

    # (c) every "At their labours" soul drawn on the street stands within 5 m of her own door,
    # is NOT that structure's _master_of, and the master is still LOCATED_IN the Structure
    _p21d_lab = [p for p in _p21d_town_10 if p["activity"] == "At their labours"]
    # If 10:00 happened to draw none (small town), scan daytime working hours 9..17
    if not _p21d_lab:
        for _hh in (9, 11, 14, 15, 16, 17):
            clear_street(TOWN)
            _cand = [p for p in life(_hh * 60, ORDINARY) if not p.get("bailey") and p["activity"] == "At their labours"]
            if _cand:
                _p21d_lab = _cand
                break
    _c_bad = []
    for _p in _p21d_lab:
        _hid = _p21d_wps.get(_p["id"]) or _p21d_homes.get(_p["id"])
        _door = PLAN.doors.get(_hid) if _hid else None
        if not _door:
            _c_bad.append((_p["id"], "no_door", _hid))
            continue
        _dist = math.hypot(_p["x"] - _door[0], _p["z"] - _door[1])
        if _dist > 5.0:
            _c_bad.append((_p["id"], "far", round(_dist, 2)))
        _bname, _bsub = _p21d_sinfo.get(_hid, ("", ""))
        _m = _te_p21d._master_of(conn, _hid, _bsub)
        if _m is not None:
            if _m["cid"] == _p["id"]:
                _c_bad.append((_p["id"], "is_master", _hid))
            else:
                _mloc = rows(
                    "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                    {"c": _m["cid"]})
                _m_ok = bool(_mloc and (
                    _mloc[0][0] == _hid
                    or bool(rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode {id: $r}) RETURN r.id",
                                 {"s": _hid, "r": _mloc[0][0]}))))
                if not _m_ok and _bsub in _wp_p21d.COMMUTER_SUBCATS:
                    _m_ok = (_p21d_wps.get(_m["cid"]) == _hid)
                if not _m_ok:
                    _c_bad.append((_p["id"], "master_moved", _m["cid"], _mloc))
    _has_yard_shops = any(sm._YARD_TRADE_RE.search(nm) for nm, _s in _p21d_sinfo.values())
    if _has_yard_shops:
        check("P2.1d (c) every street 'At their labours' soul stands <= 5 m from her door, is not _master_of, master stays LOCATED_IN Structure",
              bool(_p21d_lab) and not _c_bad, f"n={len(_p21d_lab)} bad={_c_bad[:3]}")
    else:
        skip("P2.1d (c) yard workers", "town has no yard-trade structure")

    # (d) none in a storm, at 20:00, or on a rest day (for souls whose faith keeps full rest)
    _wx_p21d.weather_at = _p21d_wx_stub(storm=True)
    sm._WET_MEMO.clear()
    clear_street(TOWN)
    _storm_lab = [p["id"] for p in life(10 * 60, ORDINARY)
                  if not p.get("bailey") and p["activity"] == "At their labours"]
    _wx_p21d.weather_at = _p21d_wx_stub(storm=False)
    sm._WET_MEMO.clear()
    clear_street(TOWN)
    _eve_lab = [p["id"] for p in life(20 * 60, ORDINARY)
                if not p.get("bailey") and p["activity"] == "At their labours"]
    _sun = ORDINARY + datetime.timedelta(days=(6 - ORDINARY.weekday()) % 7)
    clear_street(TOWN)
    _sun_ppl = [p for p in life(11 * 60, _sun) if not p.get("bailey") and p["activity"] == "At their labours"]
    _rest_lab = []
    for _p in _sun_ppl:
        _rid = _rel_p21d.religion_of(conn, _p["id"])[0]
        _hd = _hd_p21d.day_of(_rid, _sun) if _rid else None
        if _hd and not _hd.get("secret") and _hd.get("rest") == "full":
            _hid = _p21d_homes.get(_p["id"])
            if not _hd_p21d.manned_home(conn, TOWN, _hid, (str(_sun), 11 * 60)):
                _rest_lab.append(_p["id"])
    check("P2.1d (d) no street 'At their labours' in a storm, at 20:00, or on a faith's full rest day",
          not _storm_lab and not _eve_lab and not _rest_lab,
          f"storm={len(_storm_lab)} eve20={len(_eve_lab)} rest={len(_rest_lab)}")
finally:
    for _cid, _orig_bid in _p21d_rehomed:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": _cid})
        conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                     "CREATE (c)-[:LOCATED_IN]->(b)", {"c": _cid, "b": _orig_bid})
    _wx_p21d.weather_at = _p21d_orig_wx
    sm._WET_MEMO.clear()

set_clock(480, TODAY)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed" + (f", {len(SKIPPED)} not checked" if SKIPPED else ""))
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
