"""Crowd scale probe (Towns M1, 2026-11-12, the two-layer crowd): a town's street as busy as the town is big.

The owner: a town should feel busy. The street drew 12 / 36 / 48 souls (a third more on a market day, never
above 60) however many lived in the place: a city of a thousand showed four dozen. The budget is now a share of
the place's own people (street_crowd.budget: STREET_SHARE of its residents, never under its kind's floor), the
seeding asks enough of them to fill it (street_crowd.seed_tries), /life asks each soul's schedule once per
request (street_crowd.life_memo_*), and every figure says whether it is a written soul (the client's near
layer and the street's enrichment read it). The client draws the near ones as full figures and the rest as
one instanced crowd (game/src/render/townFolk.ts); this probe holds the server half.

S1  SCALE: the most populous city's budget exceeds the most populous town's, which exceeds a village's (when
    their people are so ordered); each is its people's share, never under its kind's floor; a city of 600 or
    more draws over twice the old ceiling of 60; a village stays under 40.
S2  LIFTS: a market day lifts the budget by a third; a fair day (a chartered town) lifts it further; a feast
    of the place's faith lifts it too. Never stacked.
S3  PURE: the budget is a function of (place, date): the same at 06:00 and 18:00 of the day, the same with
    the date given as with today's clock, and an hour's clock change never moves it.
S4  WRITTEN: every /life figure carries `written`, true exactly for a non-placeholder soul.
S5  FILLED: at noon on an ordinary day the biggest town's street, swept and seeded in one /life call from
    empty, draws at least 90% of min(budget, the souls its schedule puts out of doors), and never more than
    the budget; the old 48 is exceeded where the budget is above it.
S6  ONCE: a /life call that sweeps and seeds a new quarter hour asks resolve_schedule about each soul at most
    once (the sweep's and the seeding's answers are reused), and its answers equal a fresh ask.
S7  UNDER BUDGET: the time of a warm /life on the biggest town at its full street is printed (the plan's
    ~150 ms budget); it must stay under 1.5 s on a loaded probe machine (a gross regression: per-figure
    point reads).

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe crowd_scale_probe
"""
import collections
import datetime
import os
import sys
import time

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
from db import town_fair  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, load_cached_layout  # noqa: E402

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)


def set_clock(minute, day):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": day, "t": int(minute)})


def residents_of(sid):
    out = {r[0] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"s": sid})}
    out |= {r[0] for r in rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $s}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"s": sid})}
    return sorted(out)


def clear_street(sid):
    for cid in [c for c, loc in list(L.items()) if loc == sid and c != PID]:
        L.pop(cid, None)
    sc.SEED_MEMO.clear()
    tick_engine._STREET_SWEPT.clear()


def days_of(sid):
    """(an ordinary weekday, a market day) within the fortnight."""
    o = m = None
    for k in range(14):
        d = TODAY + datetime.timedelta(days=k)
        if sm._is_market_day(sid, d):
            m = m or d
        elif d.weekday() in (1, 2) and not town_fair.fair_on(conn, sid, d):
            o = o or d
    return o, m


# ===== the substrate ============================================================
places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type ORDER BY s.id")
sized = sorted(((len(residents_of(sid)), sid) for sid, _t in places), reverse=True)
check("substrate: the world has towns or villages", bool(sized))
by_kind = {}
for n, sid in sized:
    by_kind.setdefault(sc.place_kind(conn, sid), (sid, n))
BIG, BIG_N = sized[0][1], sized[0][0]
print(f"[probe] by kind: {by_kind}; biggest {BIG} ({BIG_N} souls)")
if BIG_N < 150:
    print("SKIP: no place in this world holds 150 souls; the scale checks need a real town")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(0)

# ===== S1: scale ================================================================
plain = {}
for kind, floor in (("Village", 12), ("Town", 36), ("City", 48)):
    if kind not in by_kind:
        skip(f"S1 {kind}", "no place of that kind")
        continue
    sid, n = by_kind[kind]
    o, _m = days_of(sid)
    b = sc.budget(conn, sid, o)
    plain[kind] = (b, n)
    check(f"S1 a {kind}'s budget is its people's share (never under {floor})",
          b == int(round(max(floor, n * sc.STREET_SHARE))) and b >= floor, f"{b} for {n} souls")
ordered = [k for k in ("Village", "Town", "City") if k in plain]
if len(ordered) >= 2 and all(plain[a][1] < plain[b][1] for a, b in zip(ordered, ordered[1:])):
    check("S1 a city's crowd exceeds a town's exceeds a village's",
          all(plain[a][0] < plain[b][0] for a, b in zip(ordered, ordered[1:])), str(plain))
else:
    skip("S1 ordering", f"the kinds' people are not ordered here: {plain}")
big600 = [(sid, n) for n, sid in sized if n >= 600]
if big600:
    sid, n = big600[0]
    o, _m = days_of(sid)
    check("S1 a place of 600 souls or more draws over twice the old ceiling of 60",
          sc.budget(conn, sid, o) > 120, f"{sc.budget(conn, sid, o)} for {n}")
else:
    skip("S1 600", "no place of 600 souls")
if "Village" in by_kind:
    sid, n = by_kind["Village"]
    check("S1 a village stays small (under 40)", sc.budget(conn, sid, days_of(sid)[0]) < 40 or n > 180,
          f"{sc.budget(conn, sid, days_of(sid)[0])} for {n}")

# ===== S2: lifts ================================================================
ORD, MKT = days_of(BIG)
check("substrate: an ordinary day and a market day for the biggest place", bool(ORD and MKT))
b_o, b_m = sc.budget(conn, BIG, ORD), sc.budget(conn, BIG, MKT)
base = max(float(sc.BUDGET_BY_KIND.get(sc.place_kind(conn, BIG), 36)), BIG_N * sc.STREET_SHARE)
check("S2 a market day lifts the street by a third", b_m == int(round(base * sc.MARKET_DAY_BOOST)) and b_m > b_o,
      f"{b_o} -> {b_m}")
chartered = next((sid for n, sid in sized if n >= 150 and town_fair.chartered_kind(conn, sid)), None)
if chartered:
    fd = town_fair.fair_dates(conn, chartered, TODAY.year)
    if fd:
        f_b = sc.budget(conn, chartered, fd[1])
        c_o, c_m = days_of(chartered)
        check("S2 a fair day lifts it further than a market day (the fair's own boost, not stacked)",
              f_b > sc.budget(conn, chartered, c_m) and f_b > sc.budget(conn, chartered, c_o)
              and f_b == int(round(max(float(sc.BUDGET_BY_KIND.get(sc.place_kind(conn, chartered), 36)),
                                       len(residents_of(chartered)) * sc.STREET_SHARE) * town_fair.FAIR_BOOST)),
              f"fair {f_b} market {sc.budget(conn, chartered, c_m)}")
    else:
        skip("S2 fair", "the chartered town has no fair dates this year")
else:
    skip("S2 fair", "no chartered town of 150 souls")
feast = next((TODAY + datetime.timedelta(days=k) for k in range(366)
              if town_fair.day_kind(conn, BIG, TODAY + datetime.timedelta(days=k))["feast"]
              and town_fair.fair_index(conn, BIG, TODAY + datetime.timedelta(days=k)) is None), None)
if feast:
    boost = max(town_fair.FEAST_BOOST, sc.MARKET_DAY_BOOST if sm._is_market_day(BIG, feast) else 1.0)
    check("S2 a feast lifts it (the bigger of the feast's and the market day's, never stacked)",
          sc.budget(conn, BIG, feast) == int(round(base * boost)), f"{sc.budget(conn, BIG, feast)} {feast}")
else:
    skip("S2 feast", "no feast of the place's faith within the year")

# ===== S3: pure ================================================================
set_clock(6 * 60, ORD)
a6 = sc.budget(conn, BIG, ORD)
a_none6 = sc.budget(conn, BIG)
set_clock(18 * 60, ORD)
a18 = sc.budget(conn, BIG, ORD)
a_none18 = sc.budget(conn, BIG)
set_clock(12 * 60, MKT)
a_other = sc.budget(conn, BIG, ORD)
check("S3 the budget is a function of (place, date): the hour never moves it, today's clock answers as the date",
      a6 == a18 == a_none6 == a_none18 == a_other == b_o, f"{a6} {a18} {a_none6} {a_none18} {a_other} {b_o}")

# ===== S4/S5/S6: one /life call on an empty street at noon ======================
if not load_cached_layout(BIG):
    ensure_layout_geometry(conn, BIG)
L[PID] = BIG
NOON = 12 * 60 + 30
set_clock(NOON, ORD)
res = residents_of(BIG)
ctx = sc.street_ctx(conn, BIG, res)
out = sum(1 for c in res
          if ((sm.resolve_schedule(conn, c, ctx=ctx) or {}).get("node") or {}).get("id") == BIG
          and (sm.resolve_schedule(conn, c, ctx=ctx) or {}).get("activity") not in move_engine._INDOOR_AT_HOME)
print(f"[probe] {BIG_N} souls; {out} out of doors at 12:30 ({out / max(1, BIG_N):.2f}); budget {b_o}")

clear_street(BIG)
calls = collections.Counter()
_orig = sm.resolve_schedule


def _counting(conn_, cid, *a, **k):
    calls[cid] += 1
    return _orig(conn_, cid, *a, **k)


sm.resolve_schedule = _counting
try:
    t0 = time.perf_counter()
    got = world_api.world_settlement_life(BIG)
    first_ms = 1000 * (time.perf_counter() - t0)
finally:
    sm.resolve_schedule = _orig
ppl = got["people"]
street_ppl = [p for p in ppl if not p.get("bailey")]
bailey_ppl = [p for p in ppl if p.get("bailey")]
print(f"[probe] first /life (sweep + seed + draw): {len(ppl)} drawn ({len(street_ppl)} street, {len(bailey_ppl)} bailey) in {first_ms:.0f} ms; "
      f"{len(calls)} souls asked, the most asked {max(calls.values()) if calls else 0}x")
want = min(b_o, out)
check("S5 one /life from an empty noon street draws at least 90% of min(budget, souls out of doors)",
      len(street_ppl) >= 0.9 * want, f"{len(street_ppl)} of {want}")
check("S5 ...never more than the budget",
      len(street_ppl) <= b_o and len(bailey_ppl) <= sc.CASTLE_BUDGET,
      f"street {len(street_ppl)} > {b_o} or bailey {len(bailey_ppl)} > {sc.CASTLE_BUDGET}")
check("S5 ...past the old 48 where the budget is above it", b_o <= 48 or len(street_ppl) > 48, str(len(street_ppl)))
twice = [c for c, n in calls.items() if n > 1]
check("S6 a /life that sweeps and seeds asks each soul's schedule at most once", not twice,
      f"{len(twice)} asked twice or more, e.g. {twice[:3]}")
from db import presence_payload as _pp_cs  # noqa: E402
fresh = sc.street_ctx(conn, BIG, [p["id"] for p in ppl])
bad = [p["id"] for p in ppl if p.get("activity") not in ("waiting at the muster", "in your company",
                                                          "walking with you", "leading the way")
       and _pp_cs.visible_activity(
           (sm.resolve_schedule(conn, p["id"], ctx=fresh) or {}).get("activity"),
           p.get("met")) != p["activity"]]
check("S6 ...and the activities it drew equal a fresh ask", not bad, str(bad[:3]))

ids = [p["id"] for p in ppl]
ph_set = {r[0] for r in rows("MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_placeholder, false) = false "
                             "RETURN c.id", {"ids": ids})}
check("S4 every /life figure carries `written` (a bool)", all(isinstance(p.get("written"), bool) for p in ppl))
check("S4 ...true exactly for a written (non-placeholder) soul",
      all(p.get("written") == (p["id"] in ph_set) for p in ppl), f"{len(ph_set)} written")

# ===== S7: a warm /life at the full street ======================================
times = []
for _ in range(3):
    t0 = time.perf_counter()
    n_w = len(world_api.world_settlement_life(BIG)["people"])
    times.append(1000 * (time.perf_counter() - t0))
print(f"[probe] warm /life on {n_w} figures: {' '.join(f'{t:.0f}' for t in times)} ms (budget ~150 ms)")
check("S7 a warm /life on the full street stays under 1.5 s", min(times) < 1500, f"{min(times):.0f} ms")

# ===== S8: a crowd of strangers does not wipe where he last saw his own (F2 item 1) ========
# SEEN_CAP keeps the newest 20 sightings per observer; /life used to note EVERY figure, so a town's two
# hundred strangers pushed out the companion he had last seen. Only a soul he could recognise is noted.
from db import idle_engine  # noqa: E402

known = next((p["id"] for p in ppl if p["id"] != PID), None)
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "WHERE NOT (a)-[:HAS_MET]-(b) CREATE (a)-[:HAS_MET]->(b)", {"a": PID, "b": known})
clear_street(BIG)
idle_engine._last_seen.pop(PID, None)
got8 = world_api.world_settlement_life(BIG)
ids8 = {p["id"]: p for p in got8["people"]}
store = idle_engine._last_seen.get(PID, {})
met_now = world_api._met_set()
company = ("waiting at the muster", "in your company", "walking with you", "leading the way")
strangers = [k for k in store if k not in met_now and (ids8.get(k) or {}).get("activity") not in company]
check("S8 substrate: the street is far bigger than the sighting cap", len(ids8) > idle_engine.SEEN_CAP * 2,
      str(len(ids8)))
check("S8 a soul he has met, standing in the crowd, is noted as seen", known in ids8 and known in store,
      f"{known in ids8} {known in store}")
check("S8 ...her sighting survives the crowd (not evicted by two hundred strangers)",
      known in store and len(store) <= idle_engine.SEEN_CAP)
check("S8 ...and no stranger he cannot recognise is noted", not strangers, f"{len(strangers)} strangers")

# ===== S9: the request memo is closed whatever /life throws (F2 item 3) ==========
_real_impl = world_api._world_settlement_life_impl


def _boom(settlement_id, **_kw):   # (on-foot R1: the read passes `consume`)
    sc.life_memo_open(settlement_id, (str(ORD), 750))
    raise RuntimeError("probe: a read failed mid-request")


world_api._world_settlement_life_impl = _boom
try:
    try:
        world_api.world_settlement_life(BIG)
    except RuntimeError:
        pass
finally:
    world_api._world_settlement_life_impl = _real_impl
check("S9 a /life that throws leaves no open schedule memo on the thread",
      getattr(sc._LIFE_MEMO, "memo", None) is None)

# ===== S10: the batched ancestry equals the point reads for souls from outside (F2 item 2) ====
# a keep servant on an outing / a fair visitor: home or bed in ANOTHER place, two or more hops deep.
outsiders = []
for sid2, _t2 in places:
    if sid2 != BIG:
        outsiders += residents_of(sid2)[:6]
outsiders += [r[0] for r in rows(
    "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(b:LocationNode)"
    "<-[:CONTAINS]-(f:LocationNode) WHERE NOT 'Player' IN c.roles AND f.id <> $big "
    "RETURN DISTINCT c.id LIMIT 60", {"big": BIG})]
outsiders = list(dict.fromkeys(outsiders))
check("S10 substrate: souls whose home lies outside the town", len(outsiders) >= 5, str(len(outsiders)))
ctx10 = sc.street_ctx(conn, BIG, outsiders)


def _db_chain(lid):
    chain = [lid]
    for _hop in range(8):
        up = rows("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) RETURN p.id", {"id": chain[-1]})
        if not up:
            break
        chain.append(up[0][0])
    return chain


def _ctx_chain(lid):
    chain = [lid]
    for _hop in range(8):
        nxt = ctx10.parent.get(chain[-1])
        if not nxt:
            break
        chain.append(nxt)
    return chain


short = []
deep = 0
for cid in outsiders:
    for lid in (ctx10.located.get(cid), ctx10.sleeps.get(cid)):
        if not lid:
            continue
        deep += len(_db_chain(lid)) >= 3
        if _ctx_chain(lid) != _db_chain(lid):
            short.append((cid, lid, len(_ctx_chain(lid)), len(_db_chain(lid))))
check("S10 substrate: some outsider's home is two or more hops deep", deep >= 1, str(deep))
check("S10 street_ctx's ancestry for an outsider's home and bed equals the point reads' (whole chain)",
      not short, f"{len(short)} short, e.g. {short[:3]}")

set_clock(480, TODAY)
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed" + (f", {len(SKIPPED)} not checked" if SKIPPED else ""))
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
