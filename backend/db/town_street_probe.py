"""Town street probe (Living Towns WP-C): people in the streets at midday; the town's feet step on the pulse.

The owner rode into a 515-building town at 12:07 and found the streets empty. Two causes: the schedule sent
EVERY commoner home "At table" for 12:00-12:59, and the idle pulse did nothing when the lord stood in a
Settlement or Village, so no feet-lane stepped. This probe holds the repair.

T1  DINNER IS STAGGERED: at no half hour do all the commoners sit at table; each soul dines ONCE in a slot of
    about 45 minutes that lies inside 11:30-13:30, stable for the day; a share of the town dines out of
    doors (the market or a cookshop: node = the settlement), larger on a market day. CONTROL: the old
    rule (every soul at table for 12:00-12:59), emulated by the module's own constants, is 100% indoors at
    12:00 and 12:30 -- so this probe can tell the difference.
T2  A MEASURED STREET: the share of commoners whose schedule node is the settlement, at each half hour from
    06:00 to 22:00, ordinary day and market day, before (the control) and after; never zero from 09:00 to
    17:30; a market day's street is fuller than an ordinary day's. The table is printed.
T3  THE FEET STEP IN A TOWN: a bare idle pulse (it buys no time) with the lord in a Settlement steps the
    movement lanes with the SETTLEMENT as their fort_id, answers the lane shape (`needs`, idle false) and
    never reaches idle_engine.pump or drama_engine._load_roster; a pulse at a castle is not this path.
T4  THE STREET GOES HOME: a thin townsperson (placeholder) standing on the settlement node after dark is
    taken to her home in the live map; one whose schedule still has her about the streets stays; one held by
    the parley stays; the sweep is throttled per town.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_street_probe
"""
import datetime
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import tick_engine  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import schedule_model as sm  # noqa: E402

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})


# ===== the fixture: a town of commoners, minted on the copy =========================
# The most built settlement (by structures), and 160 grown, unremarkable souls housed in its houses.
towns = sorted(((rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                      "RETURN count(b)", {"s": sid})[0][0], sid)
                for (sid,) in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")),
               reverse=True)
TOWN = towns[0][1] if towns else None
check("substrate: the world has a Settlement with structures", bool(TOWN) and towns[0][0] >= 2,
      str(towns[:3]))
houses = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
    "RETURN b.id ORDER BY b.id", {"s": TOWN})]
SPECIAL = (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME})
cands = [cid for cid, roles, noble in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
    if not noble and not (set(roles or []) & SPECIAL)]
N = 120
SOULS = cands[:N]
check("substrate: enough souls to stand a town", len(SOULS) >= 100, str(len(SOULS)))
HOME_OF = {}
FIELD = set()
for i, cid in enumerate(SOULS):
    hs = houses[i % len(houses)]
    field = (i % 4 == 3)                      # a quarter are field hands, the rest tradesfolk
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": hs})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false, c.is_placeholder = false",
                 {"c": cid, "r": ["Peasant"] if field else ["Craftsman"]})
    HOME_OF[cid] = hs
    if field:
        FIELD.add(cid)
    L[cid] = hs
TRADE = [c for c in SOULS if c not in FIELD]

# an ordinary day and a market day for this town, found by the module's own oracle
ORDINARY = MARKET = None
for k in range(14):
    d = TODAY + datetime.timedelta(days=k)
    if sm._is_market_day(TOWN, d):
        MARKET = MARKET or d
    elif d.weekday() in (1, 2):
        # a Tuesday or Wednesday: no faith keeps a weekly day then (db/holy_day.py), so the
        # fixture's souls see the plain working day whatever faith they were minted with
        ORDINARY = ORDINARY or d
check("substrate: an ordinary day and a market day found", bool(ORDINARY and MARKET), str((ORDINARY, MARKET)))

# sanity: the fixture reads as commoners of the town
set_clock(8 * 60, ORDINARY)
a0 = sm.resolve_schedule(conn, TRADE[0])
check("substrate: a tradesman works at home at 08:00 (the commoner branch)",
      a0 and a0["activity"] == "At their labours" and a0["node"]["id"] == HOME_OF[TRADE[0]], str(a0))

HALVES = list(range(6 * 60, 22 * 60 + 1, 30))
OLD_CONSTS = dict(DINNER_EARLIEST=sm.DINNER_EARLIEST, DINNER_SPREAD=sm.DINNER_SPREAD,
                  DINNER_MINUTES=sm.DINNER_MINUTES, DINE_OUT=sm.DINE_OUT, DINE_OUT_MARKET=sm.DINE_OUT_MARKET)


from db import venue_life as _vl_old  # noqa: E402
_REAL_NOON_DINNER = _vl_old.noon_dinner


def old_rule(on):
    """Emulate the old single hour: everyone starts dinner at 12:00 for an hour, nobody dines out
    (and the world had no noon tavern custom: its diners are the tavern's, not this rule's)."""
    if on:
        sm.DINNER_EARLIEST, sm.DINNER_SPREAD, sm.DINNER_MINUTES = 12 * 60, 1, 60
        sm.DINE_OUT = sm.DINE_OUT_MARKET = 0.0
        _vl_old.noon_dinner = lambda *a, **k: (None, False)
    else:
        for k, v in OLD_CONSTS.items():
            setattr(sm, k, v)
        _vl_old.noon_dinner = _REAL_NOON_DINNER


def sample(day, souls, minutes):
    """{minute: {cid: schedule}} for `souls` at each of `minutes` on `day`."""
    out = {}
    for m in minutes:
        set_clock(m, day)
        out[m] = {cid: sm.resolve_schedule(conn, cid) for cid in souls}
    return out


def street_share(snap):
    return {m: sum(1 for s in per.values() if s and s["node"]["id"] == TOWN) / len(per)
            for m, per in snap.items()}


def table_row(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


# ===== T2 first: the measured street, before and after ==============================
old_rule(True)
snap_old = {"ord": sample(ORDINARY, SOULS, HALVES), "mkt": sample(MARKET, SOULS, HALVES)}
old_rule(False)
snap_new = {"ord": sample(ORDINARY, SOULS, HALVES), "mkt": sample(MARKET, SOULS, HALVES)}
sh_old = {k: street_share(v) for k, v in snap_old.items()}
sh_new = {k: street_share(v) for k, v in snap_new.items()}

print(f"\nSTREET SHARE (commoners at the settlement node), {len(SOULS)} commoners "
      f"({len(FIELD)} field hands), town {TOWN}")
print("time   ordinary: before  after    market: before  after")
for m in HALVES:
    print(f"{table_row(m)}            {sh_old['ord'][m]:6.1%} {sh_new['ord'][m]:6.1%}"
          f"            {sh_old['mkt'][m]:6.1%} {sh_new['mkt'][m]:6.1%}")
print()

# 2026-12-07 (commit 51812e0a): seasonal daylight market_hours, _day_end, and dusk-anchored
# evening air keep winter streets empty after civil dusk rather than strolling in pitch dark.
import world_clock as _wc_ts  # noqa: E402
DAYTIME_END = min(
    17 * 60 + 30,
    int(_wc_ts.sun_times(ORDINARY)["civil_dusk"]) - 35,
    int(_wc_ts.sun_times(MARKET)["civil_dusk"]) - 35,
)
DAYTIME = [m for m in HALVES if 9 * 60 <= m <= DAYTIME_END]
for kind in ("ord", "mkt"):
    zero_new = [table_row(m) for m in DAYTIME if sh_new[kind][m] <= 0]
    check(f"T2 {kind}: the street is never empty during daylight hours (09:00..{table_row(DAYTIME_END)}, after)",
          not zero_new, str(zero_new))
zero_old_noon = [m for m in (12 * 60, 12 * 60 + 30) if sh_old["ord"][m] <= 0]
# the control: the old rule left the town's TRADESFOLK indoors at noon; field hands (kept in the fields by
# their own branch outside the dinner hour) were the only street, and they too were at table from 12:00
check("T2 control: the old single dinner hour emptied the street at 12:00 and 12:30 (the owner's report)",
      sh_old["ord"][12 * 60] == 0 and sh_old["ord"][12 * 60 + 30] == 0,
      f"{sh_old['ord'][12 * 60]} {sh_old['ord'][12 * 60 + 30]}")
check("T2 the street at 12:00 and 12:30 is no longer empty on an ordinary day",
      sh_new["ord"][12 * 60] > 0 and sh_new["ord"][12 * 60 + 30] > 0)
mean = lambda sh: sum(sh[m] for m in DAYTIME) / len(DAYTIME)  # noqa: E731
check("T2 a market day's street is fuller than an ordinary day's (09:00-17:30 mean)",
      mean(sh_new["mkt"]) > mean(sh_new["ord"]), f"{mean(sh_new['mkt']):.3f} vs {mean(sh_new['ord']):.3f}")
check("T2 ...and at the dinner half hours too (12:00, 12:30, 13:00)",
      all(sh_new["mkt"][m] > sh_new["ord"][m] for m in (12 * 60, 12 * 60 + 30, 13 * 60)),
      str([(sh_new["mkt"][m], sh_new["ord"][m]) for m in (12 * 60, 12 * 60 + 30, 13 * 60)]))
check("T2 the night is unchanged: nobody is on the street at 06:00 and 22:00",
      all(sh_new[k][m] == 0 for k in ("ord", "mkt") for m in (6 * 60, 22 * 60)),
      str([(k, m, sh_new[k][m]) for k in ("ord", "mkt") for m in (6 * 60, 22 * 60)]))

# ===== T1: the stagger =========================================================
DINING = ("At table", "Dinner at the market", "At a cookshop")
STEP = 5
DAYMINS = list(range(11 * 60, 14 * 60 + 1, STEP))
fine = {}
for kind, day in (("ord", ORDINARY), ("mkt", MARKET)):
    fine[kind] = sample(day, TRADE, DAYMINS)


def dining_minutes(kind, cid):
    return [m for m in DAYMINS if fine[kind][m][cid]["activity"] in DINING]


def at_the_inn(kind, cid):
    """The noon custom (venue_life): her dinner IS the tavern's today - 'At table at <house>'."""
    return any(str(fine[kind][m][cid]["activity"]).startswith("At table at ") for m in DAYMINS)


for kind in ("ord", "mkt"):
    at_table_by_half = {m: sum(1 for s in fine[kind][m].values() if s["activity"] == "At table") / len(TRADE)
                        for m in DAYMINS if m % 30 == 0}
    check(f"T1 {kind}: at no half hour do all the tradesfolk sit at table",
          all(v < 1.0 for v in at_table_by_half.values()), str(at_table_by_half))
    bad = []
    for cid in TRADE:
        if at_the_inn(kind, cid):
            continue          # dines at the tavern today; she does not ALSO dine at home (below)
        if any(str(fine[kind][m][cid]["activity"]).endswith(" in the square") for m in DAYMINS):
            continue          # the market's performer (town_fair.cast) plays through the dinner crowd
        ms = dining_minutes(kind, cid)
        runs = 1 + sum(1 for a, b in zip(ms, ms[1:]) if b - a != STEP) if ms else 0
        if runs != 1 or not (9 <= len(ms) <= 10) or ms[0] < 11 * 60 + 30 or ms[-1] + STEP > 13 * 60 + 30:
            bad.append((cid, len(ms), runs, ms[:1], ms[-1:]))
    check(f"T1 {kind}: every soul dines ONCE, for about 45 minutes, inside 11:30-13:30",
          not bad, str(bad[:3]))
starts = sorted({dining_minutes("ord", c)[0] for c in TRADE if not at_the_inn("ord", c)})
check("T1 the dinner starts are spread (not one hour): many distinct starts across the window",
      len(starts) >= 8 and starts[0] <= 12 * 60 and starts[-1] >= 12 * 60 + 15, str(starts))
# stable per soul and day: the same answer asked twice, and a different day gives a different slot for some
again = sample(ORDINARY, TRADE[:20], [12 * 60])
check("T1 the slot is stable for a soul and day (asked again, the same activity)",
      all(again[12 * 60][c]["activity"] == fine["ord"][12 * 60][c]["activity"] for c in TRADE[:20]))
nxt = sample(ORDINARY + datetime.timedelta(days=1), TRADE, [12 * 60, 12 * 60 + 30])
check("T1 ...and varies from one day to the next",
      any(nxt[12 * 60][c]["activity"] != fine["ord"][12 * 60][c]["activity"]
          or nxt[12 * 60 + 30][c]["activity"] != fine["ord"][12 * 60 + 30][c]["activity"] for c in TRADE))


def out_share(kind):
    outs = sum(1 for c in TRADE if any(fine[kind][m][c]["activity"] in DINING[1:] for m in DAYMINS))
    return outs / len(TRADE)


o_ord, o_mkt = out_share("ord"), out_share("mkt")
print(f"share of tradesfolk dining out of doors: ordinary {o_ord:.1%}, market day {o_mkt:.1%}")
check("T1 a share of the town dines out of doors, and more of it on a market day",
      0.15 < o_ord < 0.5 and o_mkt > o_ord, f"{o_ord:.3f} {o_mkt:.3f}")
outs = [fine["ord"][m][c] for c in TRADE for m in DAYMINS if fine["ord"][m][c]["activity"] in DINING[1:]]
check("T1 dining out stands the soul on the settlement node (the street), dining in at home",
      outs and all(s["node"]["id"] == TOWN for s in outs)
      and all(fine["ord"][m][c]["node"]["id"] == HOME_OF[c] for c in TRADE for m in DAYMINS
              if fine["ord"][m][c]["activity"] == "At table"))
old_rule(True)
oldfine = sample(ORDINARY, TRADE[:30], [12 * 60, 12 * 60 + 30, 12 * 60 + 55])
old_rule(False)
check("T1 control: the old rule has every one of them at table at 12:00, 12:30 and 12:55",
      all(s["activity"] == "At table" or str(s["activity"]).startswith("At table at ")
          for per in oldfine.values() for s in per.values()))
# a soul whose dinner is the tavern's (the noon custom) has NO second dinner at home that day
inn_dined = [c for c in TRADE if at_the_inn("ord", c)]
check("T1 a tavern diner does not also dine at home (one dinner a day)",
      all(not dining_minutes("ord", c) for c in inn_dined), str(inn_dined[:3]))

# ===== T3: the feet step in a town =====================================================
pump_calls, lane_calls = [], []
_orig_pump, _orig_roster, _orig_lanes = ie.pump, de._load_roster, ie.advance_movement_lanes
ie.pump = lambda *a, **k: pump_calls.append("pump") or _orig_pump(*a, **k)
de._load_roster = lambda *a, **k: pump_calls.append("roster") or _orig_roster(*a, **k)
ie.advance_movement_lanes = lambda *a, **k: lane_calls.append(a[1]) or _orig_lanes(*a, **k)
try:
    set_clock(12 * 60, ORDINARY)
    ie._notes.clear()
    main.active_parley_members.clear()
    L[PID] = TOWN
    check("T3 substrate: the lord's bubble is the town", tick_engine._player_settlement(L) == TOWN)
    main._last_pulse["t"] = 0.0
    before = ie._pulse_tick["n"]
    t_before = rows("MATCH (g:GameState) RETURN g.current_time")[0][0]
    pr = main.idle_pulse(main.IdlePulseRequest())
    check("T3 a bare pulse in a Settlement steps the movement lanes with the SETTLEMENT as their fort_id",
          lane_calls == [TOWN], str(lane_calls))
    check("T3 ...the metronome ticked, and the answer is the lane shape (`needs`, idle false, not throttled)",
          ie._pulse_tick["n"] > before and pr.get("idle") is False and pr.get("throttled") is False
          and pr.get("dispatched") is False and "needs" in pr and isinstance(pr.get("events"), list), str(pr))
    check("T3 ...the actor loop did NOT run: no idle_engine.pump, no roster load", not pump_calls, str(pump_calls))
    check("T3 ...and the pulse bought no game time",
          rows("MATCH (g:GameState) RETURN g.current_time")[0][0] == t_before)
    # a Village is a town for this purpose too: the same test, by the bubble type
    # (asked of the live recogniser: any Settlement/Village node is a non-Fortification bubble)
    castle = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")[0][0]
    del lane_calls[:]
    L[PID] = castle
    check("T3 control: the lord on a Fortification's grounds is the castle's bubble, not the town path",
          tick_engine._player_settlement(L) == castle and tick_engine.player_lane_bubble(L) is None)
finally:
    ie.pump, de._load_roster, ie.advance_movement_lanes = _orig_pump, _orig_roster, _orig_lanes

# ===== T4: the street goes home ======================================================
L[PID] = TOWN
# make four of the fixture thin townsfolk (placeholders): they are the sweep's, not the town loop's
THIN = SOULS[:4]
for cid in THIN:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": cid})
# T4a: after dark
night_day = ORDINARY
set_clock(23 * 60, night_day)
for cid in THIN:
    L[cid] = TOWN
main.active_parley_members.clear()
main.active_parley_members.add(THIN[3])      # one is in the lord's parley: not the sweep's to move
tick_engine._STREET_SWEPT.clear()
tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False, lanes_timeout_s=None)
check("T4 after dark a thin townsperson on the street is taken to her home in the live map",
      all(L.get(c) == HOME_OF[c] for c in THIN[:3]), str([(L.get(c), HOME_OF[c]) for c in THIN[:3]]))
check("T4 ...but not one the parley holds", L.get(THIN[3]) == TOWN, str(L.get(THIN[3])))
main.active_parley_members.clear()

# T4b: the sweep honours the schedule -- someone whose day still has her about the streets stays
set_clock(10 * 60 + 30, MARKET)
about = [c for c in THIN[:3] if (sm.resolve_schedule(conn, c) or {}).get("node", {}).get("id") == TOWN]
# the four thin souls are fixed; find, among the fixture, a placeholder-to-be that is on the street by day
pool = [c for c in TRADE[4:] if (sm.resolve_schedule(conn, c) or {}).get("node", {}).get("id") == TOWN]
check("T4 substrate: someone's schedule has her about the streets on a market morning", bool(pool), str(len(pool)))
if pool:
    stayer, goer = pool[0], next((c for c in TRADE[4:] if c not in pool), None)
    for c in (stayer, goer):
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": c})
        L[c] = TOWN
    tick_engine._STREET_SWEPT.clear()
    tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False, lanes_timeout_s=None)
    check("T4 by day a soul whose schedule has her about the streets stays on them",
          L.get(stayer) == TOWN, str(L.get(stayer)))
    check("T4 ...and one whose schedule has her indoors goes home",
          goer is not None and L.get(goer) == HOME_OF[goer], str((L.get(goer), HOME_OF.get(goer))))

# T4c: the sweep is throttled per town (a second pass in the same ten minutes does not re-ask)
tick_engine._STREET_SWEPT.clear()
set_clock(23 * 60, night_day)
spy = []
_orig_rs = sm.resolve_schedule
sm.resolve_schedule = lambda *a, **k: spy.append(a[1]) or _orig_rs(*a, **k)
try:
    for cid in THIN[:3]:
        L[cid] = TOWN
    now_abs = night_day.toordinal() * 1440 + 23 * 60
    n1 = tick_engine._street_home_sweep(TOWN, L, set(), now_abs)
    for cid in THIN[:3]:
        L[cid] = TOWN
    asked = len(spy)
    n2 = tick_engine._street_home_sweep(TOWN, L, set(), now_abs + 3)
    check("T4 the sweep is throttled: a second call three minutes on does nothing; at ten minutes it runs",
          n1 >= 3 and n2 == 0 and len(spy) == asked
          and tick_engine._street_home_sweep(TOWN, L, set(), now_abs + 10) >= 3,
          str((n1, n2, asked, len(spy))))
finally:
    sm.resolve_schedule = _orig_rs

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
