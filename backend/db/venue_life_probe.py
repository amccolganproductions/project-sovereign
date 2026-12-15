"""
The one tavern habit, residents as patrons, the venue bubble, performer nights
(Living Inn C1-C3 + E).

  H1  tavern_habit is ONE keyed roll per soul per evening: the same soul and
      date always answer the same; across dates the answer varies
  H2  rate bands over a synthetic population of plain adults (~8%)
  H3  multipliers: Drunkard x3, Gregarious x1.5, Temperate x0.3, Shy x0.5;
      elders x0.5; clergy x0.2; market x1.5; own-faith feast x2 (another
      faith's feast counts for nothing); the eve of the service day x1.3
  H4  the cap; no children; no gentlefolk; nobody on duty
  H5  arrival 17:00-19:00, leaving no earlier than arrival + 45 and no later
      than 23:30; a Drunkard leaves later
  H6  seat_patrons: capacity, first come first seated, a seat freed by a
      leaver is taken again; deterministic
  P1  performer nights: the roll is keyed and deterministic, the base rate
      holds, the boost caps at 0.9, the set is an hour inside 18:30-22:00
  T1  the town pass: a sheeted resident placed in the Taproom STAYS across
      consecutive ticks of their window (no flicker) and is home outside it;
      a thin patron is seated by placement and leaves on time; resolve_schedule
      tells the same story
  T2  the rng draw rule: the hoisted home rooms equal the old per-structure
      query, order included; a daytime pass and an evening pass match a
      replica of the old loop draw for draw and room for room
  C1  a county inn: its catchment is the settlements within an evening's walk
      with no nearer tavern; its patrons live there; the venue bubble seats
      them for their span (BUBBLE_FORT cleared), the house's people stand in
      the taproom, and a performer night reaches /api/room
  S1  the King's Road draw, pure: goes_to_inn is ONE keyed roll per soul per
      evening, INN_SHARE of a population, a roll of its own
  SH  the King's Road draw on the world (the walk widened for the block only):
      a tavern-keeping town shares the nearest raised inn and a tavernless
      settlement does not; CONSERVATION (nobody in the town's taverns AND the
      inn the same night; the town's count drops by exactly the road-goers on
      evenings without overflow; ~INN_SHARE of goers take the road);
      deterministic across a cache reset; the SEAT CAP stressed (everyone takes
      the road: the inn never holds more than its seats, overflow stays home);
      tonight_for_settlement / evening_cup / the town's tick seat a road-goer
      in the INN's taproom and send them home on time

Runs on a COPY of the world (the runner hands one):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe venue_life_probe
"""
import datetime
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


from db import venue_life as vl  # noqa: E402

# ---------------------------------------------------------------------------
# Pure (no world)
# ---------------------------------------------------------------------------

ORD_DAY = datetime.date(1066, 3, 10)   # no feast of anyone's below; faith None


def soul(i, **kw):
    s = {"id": f"probe_soul_{i}", "age": 30, "traits": [], "roles": ["Resident"],
         "faith": None, "noble": False, "titled": False, "staff": False}
    s.update(kw)
    return s


def share(pop, day, **kw):
    return sum(1 for s in pop if vl.tavern_habit(s, day, **kw)) / float(len(pop))


# H1
s0 = soul(7)
a = [vl.tavern_habit(s0, ORD_DAY + datetime.timedelta(days=k)) for k in range(400)]
b = [vl.tavern_habit(s0, ORD_DAY + datetime.timedelta(days=k)) for k in range(400)]
check("H1 same soul + date -> same answer (400 dates, twice)", a == b)
check("H1 the answer varies across dates", 0 < sum(1 for x in a if x) < 400,
      f"went {sum(1 for x in a if x)}/400")
check("H1 the same night gives the same arrival and leaving",
      all(x == y for x, y in zip(a, b) if x))

# H2
POP = [soul(i) for i in range(6000)]
r_plain = share(POP, ORD_DAY)
check("H2 plain adults on an ordinary evening: 6-10%", 0.06 <= r_plain <= 0.10,
      f"{r_plain:.3f}")

# H3
base = vl.habit_p(soul(1), ORD_DAY)
check("H3 base p is TAVERN_BASE_P", abs(base - vl.TAVERN_BASE_P) < 1e-9, f"{base}")
for t, m in (("Drunkard", 3.0), ("Gregarious", 1.5), ("Temperate", 0.3), ("Shy", 0.5)):
    p = vl.habit_p(soul(1, traits=[t]), ORD_DAY)
    check(f"H3 {t} x{m}", abs(p - base * m) < 1e-9, f"{p}")
r_drunk = share([soul(i, traits=["Drunkard"]) for i in range(6000)], ORD_DAY)
check("H3 a Drunkard population drinks ~3x as often", 0.20 <= r_drunk <= 0.28, f"{r_drunk:.3f}")
check("H3 elder (55+, needs.py's band) x0.5",
      abs(vl.habit_p(soul(1, age=61), ORD_DAY) - base * 0.5) < 1e-9
      and abs(vl.habit_p(soul(1, age=54), ORD_DAY) - base) < 1e-9)
try:
    from db.schedule_model import CLERGY_ROLES
    _clergy_role = sorted(CLERGY_ROLES)[0]
except Exception:
    _clergy_role = "Priest"
check("H3 clergy x0.2",
      abs(vl.habit_p(soul(1, roles=[_clergy_role]), ORD_DAY) - base * 0.2) < 1e-9,
      _clergy_role)
check("H3 market day x1.5",
      abs(vl.habit_p(soul(1), ORD_DAY, market_day=True) - base * 1.5) < 1e-9)
from db import religion_calendar as _rc  # noqa: E402
_xmas = datetime.date(1066, 12, 25)
_feast_faith = next((f for f in ("rel_catholic", "rel_orthodox")
                     if _rc.feasts_for(f, _xmas)), None)
_other = next((f for f in ("rel_norse", "rel_sunni", "rel_jewish", "rel_tengri")
               if not _rc.feasts_for(f, _xmas) and not vl._service_eve(f, _xmas)), None)
if _feast_faith and not vl._service_eve(_feast_faith, _xmas):
    check("H3 a feast of the soul's own faith x2",
          abs(vl.habit_p(soul(1, faith=_feast_faith), _xmas) - base * 2.0) < 1e-9)
else:
    _p = vl.habit_p(soul(1, faith=_feast_faith), _xmas)
    check("H3 a feast of the soul's own faith x2 (x1.3 eve too)",
          abs(_p - base * 2.0 * 1.3) < 1e-9, f"{_p}")
if _other:
    check("H3 another faith's feast counts for nothing",
          abs(vl.habit_p(soul(1, faith=_other), _xmas) - base) < 1e-9, _other)
_slot = _rc.service_slot("rel_catholic")
_eve = next(ORD_DAY + datetime.timedelta(days=k) for k in range(7)
            if (ORD_DAY + datetime.timedelta(days=k + 1)).weekday() == _slot[0])
check("H3 the eve of the faith's service day x1.3",
      abs(vl.habit_p(soul(1, faith="rel_catholic"), _eve) - base * 1.3) < 1e-9
      or bool(_rc.feasts_for("rel_catholic", _eve)))

# H4
check("H4 the cap holds (a Gregarious Drunkard, market, own feast)",
      vl.habit_p(soul(1, traits=["Drunkard", "Gregarious"], faith=_feast_faith or "rel_catholic"),
                 _xmas, market_day=True) == vl.TAVERN_P_CAP)
check("H4 no children: 10, 15 -> 0; 16 -> base",
      vl.habit_p(soul(1, age=10), ORD_DAY) == 0.0
      and vl.habit_p(soul(1, age=15), ORD_DAY) == 0.0
      and vl.habit_p(soul(1, age=16), ORD_DAY) > 0.0)
check("H4 an unknown age never drinks", vl.habit_p(soul(1, age=None), ORD_DAY) == 0.0)
check("H4 no nobles, no title-holders",
      vl.habit_p(soul(1, noble=True), ORD_DAY) == 0.0
      and vl.habit_p(soul(1, titled=True), ORD_DAY) == 0.0)
check("H4 a tavern's own keeper serves, not drinks",
      vl.habit_p(soul(1, roles=["Resident", "Innkeeper"]), ORD_DAY) == 0.0
      and vl.habit_p(soul(1, roles=["Tavern Keeper"]), ORD_DAY) == 0.0
      and vl.habit_p(soul(1, staff=True), ORD_DAY) == 0.0)
check("H4 a cook (castle day to 20:00) is on duty; a laundress (to 16) is not",
      vl.on_duty(["Cook"]) and not vl.on_duty(["Laundress"]))
check("H4 no child is ever handed an evening",
      not any(vl.tavern_habit(soul(i, age=12, traits=["Drunkard"]), ORD_DAY
                              + datetime.timedelta(days=i % 30)) for i in range(3000)))

# H5
spans = [vl.tavern_habit(soul(i, traits=["Gregarious"]), ORD_DAY) for i in range(6000)]
spans = [x for x in spans if x]
check("H5 arrival in 17:00-19:00",
      all(vl.ARRIVE_LO <= x["arrive"] <= vl.ARRIVE_HI for x in spans))
check("H5 arrival + 45 <= leaving <= 23:30",
      all(x["arrive"] + vl.MIN_STAY <= x["leave"] <= vl.LATEST_LEAVE for x in spans))
check("H5 ordinary leaving by 22:00", all(x["leave"] <= vl.LEAVE_HI for x in spans))
dspans = [vl.tavern_habit(soul(i, traits=["Drunkard"]), ORD_DAY) for i in range(6000)]
dspans = [x for x in dspans if x]
check("H5 a Drunkard leaves later on average",
      sum(x["leave"] for x in dspans) / len(dspans) > sum(x["leave"] for x in spans) / len(spans) + 30)

# H6
g = {"a": {"arrive": 1020, "leave": 1200}, "b": {"arrive": 1030, "leave": 1100},
     "c": {"arrive": 1040, "leave": 1300}, "d": {"arrive": 1100, "leave": 1250},
     "e": {"arrive": 1105, "leave": 1250}}
seated = vl.seat_patrons(g, 2)
check("H6 two seats: a, b seated; c turned away; b's seat goes to d; e turned away",
      sorted(seated) == ["a", "b", "d"], f"{sorted(seated)}")
check("H6 deterministic", vl.seat_patrons(dict(reversed(list(g.items()))), 2) == seated)
check("H6 nobody seated with no seats", vl.seat_patrons(g, 0) == {})

# P1
pats = {f"p{i}": {"arrive": 1050, "leave": 1300} for i in range(5)}
r1 = [vl.pick_performer("probe_inn", ORD_DAY + datetime.timedelta(days=k), pats, 0.4)
      for k in range(500)]
r2 = [vl.pick_performer("probe_inn", ORD_DAY + datetime.timedelta(days=k), pats, 0.4)
      for k in range(500)]
hit = sum(1 for x in r1 if x) / 500.0
check("P1 the performer roll is keyed and deterministic", r1 == r2)
check("P1 the base rate holds (0.4 -> 0.33-0.47)", 0.33 <= hit <= 0.47, f"{hit:.3f}")
check("P1 x1.5 on a market day or a feast, capped at 0.9",
      abs(vl.performer_p(0.4, market_day=True) - 0.6) < 1e-9
      and vl.performer_p(0.7, feast=True) == 0.9 and vl.performer_p(0.4) == 0.4)
check("P1 the instrument is one of lute, fiddle, pipe, tabor",
      all(x["instrument"] in vl.INSTRUMENTS for x in r1 if x))
check("P1 the set is >= an hour inside 18:30-22:00",
      all(vl.PERFORMER_START <= x["start"] and x["end"] <= vl.PERFORMER_END
          and x["end"] - x["start"] >= 60 for x in r1 if x))
short = {"q": {"arrive": 1080, "leave": 1130}}
check("P1 a patron in the house for less than an hour of the set never plays",
      not any(vl.pick_performer("probe_inn", ORD_DAY + datetime.timedelta(days=k), short, 0.9)
              for k in range(200)))

# S1 — the King's Road draw, pure: ONE keyed roll per soul per evening
s_a = [vl.goes_to_inn(f"probe_soul_{i}", ORD_DAY) for i in range(6000)]
s_b = [vl.goes_to_inn(f"probe_soul_{i}", ORD_DAY) for i in range(6000)]
check("S1 goes_to_inn: the same soul and date always answer the same", s_a == s_b)
check("S1 ...the share of a population is INN_SHARE (+-3 points)",
      abs(sum(s_a) / 6000.0 - vl.INN_SHARE) < 0.03, f"{sum(s_a) / 6000.0:.3f}")
_sd = [vl.goes_to_inn("probe_soul_7", ORD_DAY + datetime.timedelta(days=k)) for k in range(400)]
check("S1 ...and one soul's answer varies across dates (not always the road)",
      0 < sum(_sd) < 400, f"{sum(_sd)}/400")
check("S1 ...keyed apart from the tavern habit itself (a roll of its own)",
      abs(sum(1 for i in range(6000) if s_a[i] and vl.tavern_habit(soul(i), ORD_DAY))
          / max(1, sum(1 for i in range(6000) if vl.tavern_habit(soul(i), ORD_DAY)))
          - vl.INN_SHARE) < 0.08)
check("S1 no soul, or no date, is never the road",
      not vl.goes_to_inn(None, ORD_DAY) and not vl.goes_to_inn("probe_soul_1", None))

# ---------------------------------------------------------------------------
# The world
# ---------------------------------------------------------------------------

# ---- NOON CUSTOM (11-12 night): a smaller, separate dinner-hour habit -----------
noon = [vl.noon_habit(soul(i), ORD_DAY) for i in range(6000)]
eve = [vl.tavern_habit(soul(i), ORD_DAY) for i in range(6000)]
n_noon = sum(1 for h in noon if h)
n_eve = sum(1 for h in eve if h)
check("N1 some souls take their dinner at the tavern", n_noon > 0, f"{n_noon}")
check("N2 the noon custom is the smaller one (about a third of the evening's)",
      0.15 * n_eve <= n_noon <= 0.6 * n_eve, f"noon {n_noon} eve {n_eve}")
check("N3 every noon span lies in 12:00-14:30",
      all(vl.NOON_ARRIVE_LO <= h["arrive"] < h["leave"] <= vl.NOON_LATEST_LEAVE
          for h in noon if h))
check("N4 the noon roll is stable", noon == [vl.noon_habit(soul(i), ORD_DAY) for i in range(6000)])
d_noon = sum(1 for i in range(6000) if vl.noon_habit(soul(i, traits=["Drunkard"]), ORD_DAY))
check("N5 a drunkard is no likelier at noon than anyone", d_noon <= n_noon * 1.15, f"{d_noon} vs {n_noon}")
check("N6 a child keeps no noon custom",
      not any(vl.noon_habit(soul(i, age=12), ORD_DAY) for i in range(2000)))
# N7 (review 2026-11-12, both reviewers): the town's head, the sheriff, the council, the clergy and
# the fighting men keep their POST at noon - the dinner-hour custom is the commoner's
_posted_ok = True
for _role in ("Reeve", "Mayor", "Sheriff", _clergy_role):
    _hits = sum(1 for i in range(3000) if vl.noon_habit(soul(i, roles=["Resident", _role]), ORD_DAY))
    if _hits:
        _posted_ok = False
        print(f"   (a {_role} kept a noon habit {_hits} times)")
check("N7 the Reeve, the Mayor, the Sheriff and the clergy keep no noon tavern custom (their post is their noon)",
      _posted_ok)
check("N7b ...while a plain townsman does (the same souls, no post)",
      sum(1 for i in range(3000) if vl.noon_habit(soul(i, roles=["Resident"]), ORD_DAY)) > 50)
_src_main = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
check("N8 the ad-hoc noon activity patches are gone: main.py asks the schedule, not venue_life.noon_patron_in",
      "noon_patron_in" not in _src_main and not hasattr(vl, "noon_patron_in"))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING the world half: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import tick_engine  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock(day, minute):
    main.conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                      {"d": day, "t": int(minute)})


def run_pass():
    tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False,
                               lanes_timeout_s=None)


L = main.character_locations
conn = main.conn
from db import probe_fixtures as _pf_vl  # noqa: E402
_pf_vl.step_to_ordinary_day(conn, "venue_life")   # keepers rest on a holy day (New Year)
PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)

vl.reset_caches()
wv = vl.world_venues(conn)
towns = []
for sid, vs in wv["by_settlement"].items():
    n = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
             "WHERE b.type = 'Structure' RETURN count(c)", {"s": sid})[0][0]
    towns.append((n, sid))
towns.sort(reverse=True)
check("substrate: a materialised settlement with a tavern", bool(towns))
if not towns:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
TOWN = towns[0][1]
TOWN_VENUES = {v["sid"] for v in wv["by_settlement"][TOWN]}
TAPROOMS = {v["taproom"] for v in wv["by_settlement"][TOWN]}

# A house of the town to stand the lord in (never a venue).
house_rooms = rows("""
    MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)
    WHERE b.type = 'Structure' AND r.type = 'Room' AND NOT b.id IN $v
    RETURN r.id ORDER BY r.id""", {"s": TOWN, "v": sorted(TOWN_VENUES)})
main.dev_teleport(house_rooms[0][0])
L[PID] = house_rooms[0][0]

# Find an evening with enough goers, then turn a few of them (and a few who stay
# home) into sheeted residents so the resident loop — not the placement path —
# carries them.
DAY = None
for k in range(40):
    d = TODAY + datetime.timedelta(days=k)
    tn = vl.tonight_for_settlement(conn, TOWN, d)
    if len(tn) >= 6:
        DAY, TN = d, tn
        break
check("substrate: an evening with six goers in the town", DAY is not None)
patrons_ages = []
for cid, dob in rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
                     {"ids": sorted(TN)}):
    patrons_ages.append(vl._age_on(dob, DAY))
check("T1 every patron tonight is grown (16+)",
      all(a is not None and a >= 16 for a in patrons_ages), f"{patrons_ages}")
check("T1 every patron sits in one of the town's own taprooms",
      all(e["taproom"] in TAPROOMS for e in TN.values()))

house_of = {r[0]: r[1] for r in rows("""
    MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
    WHERE b.type = 'Structure' RETURN c.id, b.id""", {"s": TOWN})}
goers = [c for c in sorted(TN) if house_of.get(c) and house_of[c] not in TOWN_VENUES]
stayers = [c for c in sorted(house_of) if c not in TN and house_of[c] not in TOWN_VENUES][:6]
SHEET = goers[:3] + stayers
THIN_PATRON = goers[3] if len(goers) > 3 else None
for c in SHEET:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": c})
vl.reset_caches()
TN = vl.tonight_for_settlement(conn, TOWN, DAY)
from db.schedule_model import resolve_schedule  # noqa: E402
from db import holy_day as _hd_t1  # noqa: E402
import move_engine as _me_t1  # noqa: E402
import world_clock as _wc_t1  # noqa: E402
_heads_t1 = {r[0] for r in rows(
    "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $sid}) RETURN c.id", {"sid": TOWN})}
G = next((c for c in goers[:3] if c not in _heads_t1), goers[0])
GE = TN[G]
home_rooms_G = {r[0] for r in rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                                    "WHERE r.type = 'Room' RETURN r.id", {"b": house_of[G]})}


def _out_of_win_ok(m, loc, rs):
    if loc == GE["taproom"]:
        return False
    node_id = (rs.get("node") or {}).get("id")
    if rs.get("activity") == _hd_t1.ACT_OFFICE and node_id and node_id != house_of[G]:
        return loc == _me_t1.entrance_room_of(node_id)
    if not _wc_t1.household_night_hour(DAY, (m // 60) % 24) and node_id == TOWN:
        return loc == TOWN
    return loc in home_rooms_G or loc == house_of[G]


timeline = []
for m in range(GE["arrive"] - 30, GE["leave"] + 40, 5):
    set_clock(DAY, m)
    run_pass()
    rs_m = resolve_schedule(conn, G) or {}
    timeline.append((m, L.get(G), L.get(THIN_PATRON) if THIN_PATRON else None, rs_m))
in_win = [(m, loc) for m, loc, _t, _rs in timeline if GE["arrive"] <= m < GE["leave"]]
before = [(m, loc, rs_m) for m, loc, _t, rs_m in timeline if m < GE["arrive"]]
after = [(m, loc, rs_m) for m, loc, _t, rs_m in timeline if m >= GE["leave"]]
check("T1 a sheeted patron is in their taproom at EVERY tick of their window (no flicker)",
      bool(in_win) and all(loc == GE["taproom"] for _m, loc in in_win),
      f"{[(m, loc == GE['taproom']) for m, loc in in_win]}")
check("T1 ...and at home before it",
      bool(before) and all(_out_of_win_ok(m, loc, rs_m) for m, loc, rs_m in before),
      f"{[(m, loc, (rs_m.get('node') or {}).get('id'), rs_m.get('activity')) for m, loc, rs_m in before[:3]]}")
check("T1 ...and at home after it",
      bool(after) and all(_out_of_win_ok(m, loc, rs_m) for m, loc, rs_m in after),
      f"{[(m, loc, (rs_m.get('node') or {}).get('id'), rs_m.get('activity')) for m, loc, rs_m in after[:3]]}")
if THIN_PATRON:
    TE = TN[THIN_PATRON]
    tw = [(m, t) for m, _l, t, _rs in timeline if TE["arrive"] <= m < TE["leave"]]
    ta = [(m, t) for m, _l, t, _rs in timeline if m >= TE["leave"] + 5]
    check("T1 a thin patron is seated by placement for their window",
          bool(tw) and all(t == TE["taproom"] for _m, t in tw), f"{tw[:4]}")
    check("T1 ...and gone from the taproom once their evening is over",
          all(t != TE["taproom"] for _m, t in ta), f"{ta[:3]}")
    check("T1 the thin patron is still thin (no enrichment, no sheet)",
          rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.is_placeholder, false)",
               {"c": THIN_PATRON})[0][0] is True)
    met = rows("MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character {id: $c}) RETURN count(*)",
               {"p": PID, "c": THIN_PATRON})[0][0]
    check("T1 no HAS_MET minted by seating a patron", met == 0)

set_clock(DAY, GE["arrive"] + 5)
rs = resolve_schedule(conn, G)
vname = wv["by_sid"][GE["venue"]]["name"]
check("T1 resolve_schedule tells the same story in the window",
      bool(rs) and rs["activity"] == f"An evening cup at {vname}"
      and rs["node"]["id"] == GE["venue"], f"{rs}")
set_clock(DAY, GE["leave"] + 5)
rs2 = resolve_schedule(conn, G)
check("T1 ...and no cup once they have left",
      not (rs2 or {}).get("activity", "").startswith("An evening cup"), f"{rs2}")
S = stayers[0]
set_clock(DAY, 18 * 60 + 30)
rs3 = resolve_schedule(conn, S)
check("T1 a soul who stays home tonight has no cup at 18:30",
      not (rs3 or {}).get("activity", "").startswith("An evening cup"), f"{rs3}")

# T2 ------------------------------------------------------------------------
residents = rows("""
    MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
    WHERE b.type = 'Structure' AND coalesce(c.is_placeholder, false) = false
    OPTIONAL MATCH (c)-[:SLEEPS_AT]->(bed:LocationNode)
    RETURN c.id, c.name, b.id, bed.id""", {"sid": TOWN})
all_structs = sorted({r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
    "RETURN b.id", {"s": TOWN})})
hoisted = {}
for b_id, rm, off in rows("MATCH (b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
                          "WHERE b.id IN $bids AND rm.type = 'Room' "
                          "RETURN b.id, rm.id, offset(id(rm))", {"bids": all_structs}):
    hoisted.setdefault(b_id, []).append((off, rm))
hoisted = {b: [rid for _o, rid in sorted(v)] for b, v in hoisted.items()}
old_lists = {b: [r[0] for r in rows("MATCH (b:LocationNode {id: $bid})-[:CONTAINS]->(rm:LocationNode) "
                                    "WHERE rm.type = 'Room' RETURN rm.id", {"bid": b})]
             for b in all_structs}
check(f"T2 hoisted home rooms == the old per-structure query, order included "
      f"({len(all_structs)} structures)",
      all(hoisted.get(b, []) == old_lists[b] for b in all_structs))


class CountingRandom(random.Random):
    calls = 0

    def random(self):
        CountingRandom.calls += 1
        return super().random()

    def choice(self, seq):
        CountingRandom.calls += 1
        return super().choice(seq)


def replica(minute, tonight, town_taverns, locs):
    """The OLD loop, room for room and draw for draw, with only the 0.35 test's
    VERDICT swapped for the keyed habit (the draw itself is still taken).

    And one later rule, mirrored here so this stays a draw-for-draw check
    (Living Towns, 2026-11-10): by day a written resident whose schedule puts
    her in the STREET (its node is the town itself) stands in the street and
    is not pulled home; the pottering draw the old loop took for a soul out of
    her house is still taken (the town's own head takes none)."""
    import world_clock
    hour = (minute // 60) % 24
    town_night = world_clock.household_night_hour(DAY, hour)
    evening_hour = 20 if (hour >= 21 and not town_night) else hour
    # Infants are carried, never scheduled (tick_engine._schedule_pass skips
    # town_infants) - the replica must skip them the same way.
    from db.ages import is_infant
    _inf = {r_cid for r_cid, dob in rows(
        "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
        {"ids": [r[0] for r in residents]})
        if dob and is_infant(vl._age_on(dob, DAY))}
    held = tick_engine._feet_held() | _inf
    rng = CountingRandom(minute * 7919 + len(residents))
    CountingRandom.calls = 0
    try:
        _heads = {r[0] for r in rows(
            "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $sid}) RETURN c.id", {"sid": TOWN})}
    except Exception:
        _heads = set()
    for cid, _n, home, bed in residents:
        if cid in held:
            continue
        home_rooms = old_lists.get(home) or [r[0] for r in rows(
            "MATCH (b:LocationNode {id: $bid})-[:CONTAINS]->(rm:LocationNode) "
            "WHERE rm.type = 'Room' RETURN rm.id", {"bid": home})]
        if not home_rooms:
            continue
        current = locs.get(cid)
        e = tonight.get(cid)
        seat = e["taproom"] if e and e["arrive"] <= minute < e["leave"] else None
        target, why = None, False
        if town_night:
            target, why = seat or bed or home_rooms[0], True
        elif 17 <= evening_hour < 21 and town_taverns and (rng.random() >= 0 and seat):
            target, why = seat, True
        else:
            if not seat:
                try:
                    from db.schedule_model import resolve_schedule as _rs
                    _node = ((_rs(conn, cid) or {}).get("node") or {})
                except Exception:
                    _node = {}
                if _node.get("id") == TOWN:
                    if cid not in _heads and current not in home_rooms:
                        rng.choice(home_rooms)
                    locs[cid] = TOWN
                    continue
            if current not in home_rooms:
                target, why = rng.choice(home_rooms), True
            if seat:
                target, why = seat, True
        if target and current != target:
            locs[cid] = target
            if why:
                rng.random()
    return CountingRandom.calls


def compare_pass(minute, label):
    set_clock(DAY, minute)
    start = dict(L)
    rep = dict(start)
    town_taverns, tonight = tick_engine._town_tonight(TOWN, DAY, minute)
    rep_calls = replica(minute, tonight, town_taverns, rep)
    orig_random = tick_engine.random.Random
    tick_engine.random.Random = CountingRandom
    CountingRandom.calls = 0
    try:
        run_pass()
    finally:
        tick_engine.random.Random = orig_random
    new_calls = CountingRandom.calls
    res_ids = [r[0] for r in residents]
    same = all(L.get(c) == rep.get(c) for c in res_ids)
    check(f"T2 {label}: the pass and the old-loop replica draw the same count "
          f"({new_calls} vs {rep_calls}) and land every resident alike",
          same and new_calls == rep_calls,
          f"draws {new_calls}/{rep_calls}, diff "
          f"{[(c, L.get(c), rep.get(c)) for c in res_ids if L.get(c) != rep.get(c)][:3]}")


compare_pass(10 * 60, "daytime 10:00")
compare_pass(GE["arrive"] + 1, "evening (a goer just arrived)")
compare_pass(18 * 60 + 47, "evening 18:47")

# N9 ------------------------------------------------------------------------
# THE NOON CUSTOM IN THE SCHEDULE (review 2026-11-12): resolve_schedule knows a noon patron
# ("At table at <house>"), the tick seats a written patron only where her schedule agrees, and the
# town's head stays at his post.
NDAY, NTN, NCAND = None, None, []
for k in range(1, 90):
    d = TODAY + datetime.timedelta(days=k)
    tn = vl.tonight_for_settlement(conn, TOWN, d, meal="noon")
    cand = [c for c in sorted(tn) if house_of.get(c) and house_of[c] not in TOWN_VENUES]
    if len(cand) >= 3:
        NDAY, NTN, NCAND = d, tn, cand
        break
check("substrate: a noon with three diners in the town", NDAY is not None)
if NDAY is not None:
    for c in NCAND[:6]:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": c})
    vl.reset_caches()
    NTN = vl.tonight_for_settlement(conn, TOWN, NDAY, meal="noon")
    heads = {r[0] for r in rows("MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $s}) RETURN c.id",
                                {"s": TOWN})}
    cups = []
    for c in NCAND[:6]:
        e = NTN[c]
        set_clock(NDAY, e["arrive"] + 3)
        rs = resolve_schedule(conn, c)
        vname_n = wv["by_sid"][e["venue"]]["name"]
        if (rs or {}).get("activity") == f"At table at {vname_n}" and rs["node"]["id"] == e["venue"]:
            cups.append(c)
    check("N9 resolve_schedule tells the noon story: 'At table at <house>', the venue node",
          bool(cups), f"{[(c, (resolve_schedule(conn, c) or {}).get('activity')) for c in NCAND[:3]]}")
    # a soul who dines at the tavern today has no staggered dinner at home before or after
    if cups:
        c0 = cups[0]
        e0 = NTN[c0]
        outside = []
        for m in range(11 * 60, 14 * 60 + 1, 5):
            if e0["arrive"] <= m < e0["leave"]:
                continue
            set_clock(NDAY, m)
            a = (resolve_schedule(conn, c0) or {}).get("activity")
            if a in ("At table", "Dinner at the market", "At a cookshop"):
                outside.append((m, a))
        check("N9b ...and that IS her dinner: no second dinner at home or in the street", not outside,
              str(outside[:3]))
        set_clock(NDAY, e0["leave"] + 5)
        a_after = (resolve_schedule(conn, c0) or {}).get("activity") or ""
        check("N9c ...and no cup once she has left", not a_after.startswith("At table at"), a_after)
    # the tick: the sheeted diner is in the taproom for her window, and is not for the soul whose
    # schedule says otherwise (a post of the day)
    if cups:
        c0 = cups[0]
        e0 = NTN[c0]
        home0 = sorted(r[0] for r in rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                                         "WHERE r.type = 'Room' RETURN r.id", {"b": house_of[c0]}))
        L[c0] = home0[0]
        set_clock(NDAY, e0["arrive"] + 3)
        run_pass()
        check("N10 the tick seats a sheeted noon diner in the taproom when her schedule says the tavern",
              L.get(c0) == e0["taproom"], f"{L.get(c0)} vs {e0['taproom']}")
        # a post: her schedule (patched) says the street; the tick leaves her out of the taproom
        import db.schedule_model as _sm_n
        _real_rs = _sm_n.resolve_schedule
        _home_node = {"id": TOWN, "name": "the town", "type": "Settlement", "x": 0, "y": 0}
        _sm_n.resolve_schedule = lambda conn_, cid_, roles=None, ctx=None: (
            {"activity": "Keeping the stocks", "node": _home_node} if cid_ == c0
            else _real_rs(conn_, cid_, roles=roles, ctx=ctx))
        try:
            L[c0] = home0[0]
            set_clock(NDAY, e0["arrive"] + 4)
            run_pass()
            posted_at = L.get(c0)
        finally:
            _sm_n.resolve_schedule = _real_rs
        check("N10b a soul whose schedule holds her to a post is NOT pulled into the taproom at noon",
              posted_at != e0["taproom"], f"{posted_at}")
    # the town's head: no noon seat for him on any of 120 days, and his noon is his post
    if heads:
        h0 = sorted(heads)[0]
        seen_head = False
        for k in range(1, 120):
            d = TODAY + datetime.timedelta(days=k)
            if h0 in vl.tonight_for_settlement(conn, TOWN, d, meal="noon"):
                seen_head = True
                break
        check("N11 the town's head is never a noon patron (his Market and Hall come first)", not seen_head)

# C1 ------------------------------------------------------------------------
from db.generate_on_demand import ensure_poi_structures  # noqa: E402
pts = {sid: (x, y) for sid, x, y in vl._settlement_points(conn)}
inn_pois = rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
                "RETURN p.id, p.name, p.x, p.y ORDER BY p.id")
import math  # noqa: E402
choice = None
for pid_, pname, px, py in inn_pois:
    near = sorted((math.hypot(x - px, y - py), sid) for sid, (x, y) in pts.items())
    near = [(d, s) for d, s in near if d <= vl.WALK_BOUND_UNITS and s not in wv["by_settlement"]]
    if near:
        choice = (pid_, pname, near[0][1])
        break
check("substrate: a county inn with a tavernless settlement within an evening's walk",
      choice is not None)
if choice:
    INN_POI, INN_NAME, NEAR = choice
    structs = ensure_poi_structures(conn, INN_POI)
    vl.reset_caches()
    wv = vl.world_venues(conn)
    INN = next((s["id"] for s in structs if s["id"] in wv["by_sid"]), None)
    check("C1 the inn materialises as a venue with a Taproom", INN is not None, f"{structs}")
    # Stage a population in the catchment: thin adults of the big town move to the
    # tavernless settlement (staging, as tow_scenario stages opinions).
    movers = [r[0] for r in rows("""
        MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
        WHERE b.type = 'Structure' AND coalesce(c.is_placeholder, false) = true
              AND NOT b.id IN $v
        RETURN c.id ORDER BY c.id""", {"s": TOWN, "v": sorted(TOWN_VENUES)})
              if r[0] not in TN][:120]
    for c in movers:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": c})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                     "CREATE (c)-[:LOCATED_IN]->(s)", {"c": c, "s": NEAR})
    vl.reset_caches()
    catch = vl.catchment(conn, INN)
    ix, iy = wv["by_sid"][INN]["x"], wv["by_sid"][INN]["y"]
    check("C1 the catchment holds the tavernless settlement within the walk", NEAR in catch,
          f"{catch}")
    check("C1 every catchment settlement is within the walk and keeps no tavern",
          all(math.hypot(pts[s][0] - ix, pts[s][1] - iy) <= vl.WALK_BOUND_UNITS
              and s not in wv["by_settlement"] for s in catch))
    check("C1 the big town (its own taverns) is never in an inn's catchment", TOWN not in catch)
    INN_DAY, INN_TN, PERF_DAY = None, None, None
    for k in range(60):
        d = TODAY + datetime.timedelta(days=k)
        t = vl.tonight_for_venue(conn, INN, d)
        if INN_DAY is None and len(t["patrons"]) >= 2:
            INN_DAY, INN_TN = d, t
        if PERF_DAY is None and t["performer"]:
            PERF_DAY = (d, t)
        if INN_DAY and PERF_DAY:
            break
    check("substrate: an evening at the inn with two patrons", INN_DAY is not None)
    if INN_DAY:
        souls_there = {s["id"] for s in vl._souls_of(conn, catch)}
        check("C1 every inn patron lives in the catchment (nobody minted)",
              set(INN_TN["patrons"]) <= souls_there)
        TAP = INN_TN["taproom"]
        main.dev_teleport(TAP)
        L[PID] = TAP
        P = sorted(INN_TN["patrons"], key=lambda c: INN_TN["patrons"][c]["arrive"])[0]
        PE = INN_TN["patrons"][P]
        line = []
        from db import drama_engine  # noqa: E402
        drama_engine.BUBBLE_FORT["id"] = "probe_fort_marker"
        for m in range(PE["arrive"] - 20, PE["leave"] + 30, 5):
            set_clock(INN_DAY, m)
            run_pass()
            line.append((m, L.get(P)))
        check("C1 the venue bubble clears BUBBLE_FORT (a town bubble, not a fort)",
              drama_engine.BUBBLE_FORT["id"] is None)
        w = [loc for m, loc in line if PE["arrive"] <= m < PE["leave"]]
        check("C1 an inn patron is in the taproom at every tick of their span",
              bool(w) and all(loc == TAP for loc in w), f"{line[:6]}")
        check("C1 ...and gone once their evening is over",
              all(loc != TAP for m, loc in line if m >= PE["leave"] + 5), f"{line[-3:]}")
        # HARNESS (northwatchmoor, 2026-10-27): the keeper stands in the taproom
        # while the house is open, i.e. by day or while anyone is drinking
        # (venue_pass: open_house). 19:00 is "evening" on the first world only
        # because a patron happened to be in; here the minute is chosen so that
        # one is (19:00 when someone is, else the first patron's arrival).
        _m_c1 = 19 * 60
        if not any(vl.in_window(e, _m_c1) for e in INN_TN["patrons"].values()):
            _m_c1 = min(e["arrive"] for e in INN_TN["patrons"].values()) + 1
        set_clock(INN_DAY, _m_c1)
        run_pass()
        # HARNESS (northwatchmoor, 2026-10-27): the house's people include a babe
        # (carried, not rota'd: venue_life._house skips infants and the player),
        # and the keeper is the first GROWN soul by id, as the rota counts them.
        from db.ages import is_infant as _inf_c1  # noqa: E402
        staff = [r[0] for r in rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                                    "WHERE coalesce(c.is_dead, false) = false "
                                    "AND NOT 'Player' IN c.roles "
                                    "RETURN c.id, c.dob ORDER BY c.id", {"b": INN})
                 if not _inf_c1(vl._age_on(r[1], INN_DAY))]
        # The player stands in this inn, so the house's people WALK to their
        # stations room by room (walk-only movement; one room a game minute)
        # rather than being set down: step the walks before reading the floor.
        if staff and L.get(staff[0]) != TAP:
            from db import idle_engine as _ie_c1  # noqa: E402
            _fort_c1 = _ie_c1.fort_of_room(conn, TAP)
            from db import drama_engine as _de_c1  # noqa: E402
            _t0_c1 = _de_c1.now_abs(conn)
            for _i in range(1, 40):
                _ie_c1._advance_gotos(conn, _fort_c1, L, [], None, [],
                                      _t0_c1 + _i)
                if L.get(staff[0]) == TAP:
                    break
        check("C1 the house's keeper stands in the taproom at 19:00",
              bool(staff) and L.get(staff[0]) == TAP, f"{[(s, L.get(s)) for s in staff]}")
    if PERF_DAY:
        d, t = PERF_DAY
        perf = t["performer"]
        set_clock(d, perf["start"] + 10)
        main.dev_teleport(t["taproom"])
        L[PID] = t["taproom"]
        run_pass()
        rp = vl.room_performer(conn, t["taproom"], L)
        check("C1 room_performer names tonight's performer in their set",
              rp == {"cid": perf["cid"], "instrument": perf["instrument"]}, f"{rp} vs {perf}")
        room = main.get_room_details()
        check("C1 /api/room carries the performer field",
              room.get("performer") == {"cid": perf["cid"], "instrument": perf["instrument"]},
              f"{room.get('performer')}")
        mine = [n for n in room.get("npcs") or [] if n.get("id") == perf["cid"]]
        check("C1 ...and the performer is in the roster, on a Stage Stool",
              bool(mine) and "Stage Stool" in str((mine[0].get("pose") or {}).get("furniture_name")),
              f"{mine[0].get('pose') if mine else None}")
        set_clock(d, perf["end"] + 5)
        check("C1 no performer once the set is over",
              vl.room_performer(conn, t["taproom"], L) is None)
    else:
        check("substrate: a performer night at the inn within 60 days", False)

# E2 — the castle's own musician gets the same field (instrument keyed per soul).
from db.post_engine import place_of_char  # noqa: E402
FORT = place_of_char(conn, PID)
fort_rooms = rows("""
    MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)
    WHERE b.type = 'Structure' AND r.type = 'Room' RETURN r.id ORDER BY r.id""", {"f": FORT}) \
    if FORT else []
mus = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
           "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")
check("substrate: a castle room and a soul to make its musician", bool(fort_rooms) and bool(mus))
if fort_rooms and mus:
    MUS, HALL = mus[0][0], fort_rooms[0][0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Household', 'Court Musician']",
                 {"c": MUS})
    for _c in [c for c, r in list(L.items()) if r == HALL]:
        L.pop(_c, None)
    L[MUS] = HALL
    set_clock(TODAY, 15 * 60)
    rp = vl.room_performer(conn, HALL, L)
    check("E2 a castle musician at the strings is the room's performer, instrument keyed per soul",
          rp == {"cid": MUS, "instrument": vl.instrument_for(MUS)}, f"{rp}")
    set_clock(TODAY, 23 * 60 + 30)
    check("E2 ...and no performer at 23:30 (off duty)", vl.room_performer(conn, HALL, L) is None)

# SH — THE KING'S ROAD DRAW on the world ------------------------------------
# A settlement that keeps taverns of its own sends INN_SHARE of its goers to the
# nearest county inn in reach. The test world's towns stand far from every inn,
# so the evening's walk is widened for this block ONLY (staging, restored below);
# nothing else about the world changes.
if choice and INN:
    _saved_bound, _saved_share = vl.WALK_BOUND_UNITS, vl.INN_SHARE
    SH_DAYS = [TODAY + datetime.timedelta(days=k) for k in range(1, 31)]
    try:
        vl.WALK_BOUND_UNITS = 1e9
        vl.reset_caches()
        wv_sh = vl.world_venues(conn)
        inn_v = wv_sh["by_sid"][INN]
        staff_homes = set(wv_sh["by_sid"])
        check("SH the town keeps its taverns and shares the (only) raised inn",
              (vl.share_inn(conn, TOWN) or {}).get("sid") == INN
              and TOWN in vl.sharers(conn, INN) and TOWN not in vl.catchment(conn, INN),
              f"{vl.share_inn(conn, TOWN)} {vl.sharers(conn, INN)}")
        check("SH a tavernless settlement shares nothing (it sends ALL its goers: catchment)",
              vl.share_inn(conn, NEAR) is None and NEAR in vl.catchment(conn, INN)
              and NEAR not in vl.sharers(conn, INN))
        check("SH candidate_venues is unchanged (the town's own houses); walk_venues adds the inn",
              {v["sid"] for v in vl.candidate_venues(conn, TOWN)} == TOWN_VENUES
              and [v["sid"] for v in vl.walk_venues(conn, TOWN)][-1] == INN
              and {v["sid"] for v in vl.walk_venues(conn, TOWN)} == TOWN_VENUES | {INN})
        souls_sh = vl._souls_of(conn, [TOWN])
        TOWN_NODE = {"id": TOWN, "type": "Settlement"}   # what schedule_model._settlement_of hands over
        home_of = {s["id"]: s["home"] for s in souls_sh}

        def goers_of(d):
            mk = vl._is_market(TOWN, d)
            out = set()
            for s in souls_sh:
                s = dict(s)
                s["age"] = vl._age_on(s["dob"], d)
                s["staff"] = s["home"] in staff_homes
                if vl.tavern_habit(s, d, market_day=mk):
                    out.add(s["id"])
            return out

        def town_patrons(d):
            out = {}
            for tv in sorted(TOWN_VENUES):
                out.update(vl.tonight_for_venue(conn, tv, d)["patrons"])
            return out

        def inn_patrons(d):
            return vl.tonight_for_venue(conn, INN, d)["patrons"]

        G = {d: goers_of(d) for d in SH_DAYS}
        D = {d: {c for c in G[d] if vl.goes_to_inn(c, d)} for d in SH_DAYS}

        # share ON (INN_SHARE as shipped)
        vl.reset_caches()
        T_on = {d: town_patrons(d) for d in SH_DAYS}
        I_on = {d: inn_patrons(d) for d in SH_DAYS}
        from_town = {d: {c for c, e in I_on[d].items() if e["settlement"] == TOWN}
                     for d in SH_DAYS}
        # share OFF (the town as before this change)
        vl.INN_SHARE = 0.0
        vl.reset_caches()
        T_off = {d: town_patrons(d) for d in SH_DAYS}
        vl.INN_SHARE = _saved_share
        check("SH substrate: the town sends somebody to the road on some evening",
              any(from_town.values()) and sum(len(x) for x in D.values()) > 0,
              f"goers {sum(len(x) for x in G.values())} road {sum(len(x) for x in D.values())}")
        check("SH CONSERVATION: nobody drinks in the town AND at the inn the same night",
              all(not (set(T_on[d]) & set(I_on[d])) for d in SH_DAYS))
        check("SH no road-goer is counted in the town's taverns",
              all(not (set(T_on[d]) & D[d]) for d in SH_DAYS))
        check("SH every town soul at the inn is one the road took (a keyed road-goer)",
              all(from_town[d] <= D[d] for d in SH_DAYS))
        free_days = [d for d in SH_DAYS if len(T_off[d]) == len(G[d])]   # no overflow at home
        check("SH substrate: evenings with no overflow in the town's own houses",
              len(free_days) >= 5, f"{len(free_days)} of {len(SH_DAYS)}")
        check("SH the town's count drops by exactly the road-goers (no overflow evenings)",
              all(set(T_off[d]) - set(T_on[d]) == D[d] and set(T_on[d]) == G[d] - D[d]
                  for d in free_days),
              f"{[(str(d), len(T_off[d]), len(T_on[d]), len(D[d])) for d in free_days[:4]]}")
        tot_g = sum(len(x) for x in G.values())
        tot_d = sum(len(x) for x in D.values())
        check("SH the road takes about INN_SHARE of the town's goers (+-6 points)",
              tot_g > 0 and abs(tot_d / float(tot_g) - vl.INN_SHARE) < 0.06,
              f"{tot_d}/{tot_g}")
        # determinism across a cache reset and a second computation
        vl.reset_caches()
        check("SH deterministic: the same evenings, the same people, after the caches are dropped",
              all(inn_patrons(d) == I_on[d] and town_patrons(d) == T_on[d] for d in SH_DAYS[:8]))

        # the SEAT CAP, stressed: the whole town takes the road
        vl.INN_SHARE = 1.0
        vl.reset_caches()
        seats = max(0, min(inn_v["seats"], vl._room_cap() - vl.STAFF_RESERVE))
        T_all = {d: town_patrons(d) for d in SH_DAYS}
        I_all = {d: inn_patrons(d) for d in SH_DAYS}
        check("SH (everyone takes the road) the town's taverns are empty and nobody is twice",
              all(not T_all[d] and not (set(T_all[d]) & set(I_all[d])) for d in SH_DAYS))
        peak = max((sum(1 for e in I_all[d].values() if vl.in_window(e, m))
                    for d in SH_DAYS for m in range(17 * 60, vl.LATEST_LEAVE + 1, 5)), default=0)
        check(f"SH the inn never holds more than its seats ({seats}) at any minute",
              peak <= seats, f"peak {peak}")
        over = [d for d in SH_DAYS if len({c for c in I_all[d] if I_all[d][c]['settlement'] == TOWN})
                < len(G[d])]
        check("SH overflow stays home: some evening more took the road than the inn could seat",
              bool(over) and all(not (set(T_all[d]) & (G[d] - set(I_all[d]))) for d in over),
              f"{len(over)} such evenings, seats {seats}")
        check("SH ...and every seated road-goer is a real goer of that evening",
              all({c for c, e in I_all[d].items() if e["settlement"] == TOWN} <= G[d]
                  for d in SH_DAYS))
        vl.INN_SHARE = _saved_share
        vl.reset_caches()

        # the tick and the schedule read the same answer
        d_t = next((d for d in SH_DAYS if from_town[d]), None)
        if d_t:
            c_t = sorted(from_town[d_t], key=lambda c: (I_on[d_t][c]["arrive"], c))[0]
            e_t = vl.tonight_for_settlement(conn, TOWN, d_t).get(c_t)
            check("SH tonight_for_settlement lists the road-goer with the INN's taproom",
                  bool(e_t) and e_t["taproom"] == inn_v["taproom"], f"{e_t}")
            cup = vl.evening_cup(conn, c_t, home_of[c_t], d_t, e_t["arrive"] + 5,
                                settlement=TOWN_NODE) if e_t else None
            check("SH evening_cup (resolve_schedule's door) names the inn for a road-goer",
                  bool(cup) and cup["id"] == INN, f"{cup}")
            stay = next((c for c, e in T_on[d_t].items()
                         if c in vl.tonight_for_settlement(conn, TOWN, d_t)), None)
            if stay:
                cup2 = vl.evening_cup(conn, stay, home_of[stay], d_t, T_on[d_t][stay]["arrive"] + 5,
                                       settlement=TOWN_NODE)
                check("SH ...and the town's own house for a soul who stays in town",
                      bool(cup2) and cup2["id"] in TOWN_VENUES, f"{cup2}")
            main.dev_teleport(house_rooms[0][0])
            L[PID] = house_rooms[0][0]
            for _c in list(L):
                if L.get(_c) == inn_v["taproom"]:
                    L.pop(_c, None)
            set_clock(d_t, e_t["arrive"] + 5)
            run_pass()
            check("SH the TOWN's tick seats the road-goer in the INN's taproom (not the town's)",
                  L.get(c_t) == inn_v["taproom"], f"{L.get(c_t)} vs {inn_v['taproom']}")
            set_clock(d_t, e_t["leave"] + 5)
            run_pass()
            check("SH ...and sends them home when their evening is over",
                  L.get(c_t) != inn_v["taproom"], f"{L.get(c_t)}")
        else:
            check("substrate: an evening with a road-goer", False)
    finally:
        vl.WALK_BOUND_UNITS, vl.INN_SHARE = _saved_bound, _saved_share
        vl.reset_caches()
else:
    check("substrate: an inn raised for the King's Road draw", False)

# FX4 B8 (late review 11-12): the noon table follows the schedule on EVERY placement path
from db import schedule_model as _sm_b8  # noqa: E402
_pat = {"free": {"arrive": 12 * 60, "leave": 13 * 60, "venue": "tv"},
        "held": {"arrive": 12 * 60, "leave": 13 * 60, "venue": "tv"},
        "later": {"arrive": 13 * 60, "leave": 14 * 60, "venue": "tv"}}
_real_rs = _sm_b8.resolve_schedule
_sm_b8.resolve_schedule = lambda c, cid, ctx=None: {"node": {"id": "tv" if cid == "free" else "church"}}
try:
    _kept = vl.noon_by_schedule(conn, _pat, ORD_DAY, 12 * 60 + 30)
finally:
    _sm_b8.resolve_schedule = _real_rs
check("B8 a town's noon patron whose schedule says a post is not seated; a free one is; "
      "one not yet in her window is left to the caller",
      "free" in _kept and "held" not in _kept and "later" in _kept, str(sorted(_kept)))
_real_pj = _sm_b8._public_justice_held
_sm_b8._public_justice_held = lambda c, cid, d, m, ctx=None: ({"activity": "In the stocks"} if cid == "held" else None)
try:
    _holds = (vl.noon_post_holds(conn, "held", ORD_DAY, 12 * 60 + 30),
              vl.noon_post_holds(conn, "free", ORD_DAY, 12 * 60 + 30))
finally:
    _sm_b8._public_justice_held = _real_pj
check("B8 a county inn asks only whether a post holds the soul (the stocks do; a free one is not held)",
      _holds == (True, False), str(_holds))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
sys.exit(1 if FAILED else 0)
