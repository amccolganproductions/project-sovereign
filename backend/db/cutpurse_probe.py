"""Cutpurse probe (Living Towns, night run 2026-11-12): the cut purse on a market or fair day.

Pins `db/cutpurse.py` (its one call site is idle_engine._pump_town).

C1  COIN IS CONSERVED: the sum of every purse in the crowd before == after, through a cut, a caught
    thief (coin back by purse.transfer) and an uncaught one; the victim loses at most what he held
    and the sum taken is between TAKE_MIN and TAKE_MAX unless his purse was smaller.
C2  ONLY ON A MARKET OR FAIR DAY: a day that is neither never has a cut (the die forced to 1); a
    storm stops it; a thin crowd stops it; the market day has one.
C3  THE THIEF IS A STRANGER: never a townsman (place_of_char == the town), never a noble/ruler; the
    victim is a townsman.
C4  CAUGHT: a seen thief with the warden in the street (die forced) -> the coin is back with the
    victim, the stocks are staged on the green (public_justice spectacle) and the case settled.
    Not caught: the thief keeps the coin and no spectacle exists.
C5  THE LORD: not in the street -> no event line, however it was seen; in the street and the die
    forced to see -> one fixed line in events_out and he knows the deed; in the street but the die
    forced to look away -> no line and he does not know it.
C6  THE VICTIM'S FACT: he does not know at once; after the notice delay he holds the deed (saw /
    saw_unknown) - the store the talk prompts read.
C7  THE COURT: a victim who saw the face presses it: a case against the thief that belongs to the
    town's docket (town_court._of_town).
C8  IDEMPOTENT: stepping the same slot again (or after a restart: memo cleared) cuts nothing new.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe cutpurse_probe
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
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import cutpurse  # noqa: E402
from db import deeds  # noqa: E402
from db import outfit_store  # noqa: E402
from db import post_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import public_justice  # noqa: E402
from db import purse  # noqa: E402
from db import reeves  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import town_court  # noqa: E402
from db import town_fair  # noqa: E402
from db import weather  # noqa: E402
from db import justice_engine as je  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
g_row = rows("MATCH (g:GameState) RETURN g.current_date")
TODAY = (g_row[0][0] if g_row and g_row[0][0] else None) or datetime.date(1066, 3, 1)

towns = sorted(((rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                      "WHERE b.type = 'Structure' RETURN count(b)", {"s": sid})[0][0], sid)
                for (sid,) in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                   "RETURN s.id ORDER BY s.id")), reverse=True)
TOWN = next((sid for n, sid in towns if town_fair.chartered_kind(conn, sid)), None)
check("substrate: a chartered town", bool(TOWN))
if not TOWN:
    sys.exit(1)

# a market day and a day that is no market and no fair
MARKET = NONMARKET = None
for i in range(0, 40):
    d = TODAY + datetime.timedelta(days=i)
    town_fair.reset_memo()
    dk = town_fair.day_kind(conn, TOWN, d)
    if dk["market"] and dk["fair"] is None and MARKET is None:
        MARKET = d
    if not dk["market"] and dk["fair"] is None and not dk["feast"] and NONMARKET is None:
        NONMARKET = d
check("substrate: a market day and a plain day found", bool(MARKET and NONMARKET), f"{MARKET} {NONMARKET}")

SPECIAL = (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
           | set(sm.REEVE_ROLE_NAMES))
HOUSES = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                             "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id", {"s": TOWN})]
cands = [cid for cid, roles, noble in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
    if not noble and not (set(roles or []) & SPECIAL) and not outfit_store.is_martial(roles or [])]
TOWNSFOLK = cands[:24]
STRANGERS = cands[24:30]
check("substrate: souls enough", len(TOWNSFOLK) == 24 and len(STRANGERS) == 6)
for i, cid in enumerate(TOWNSFOLK):
    hs = HOUSES[i % len(HOUSES)]
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": hs})
    # a bed elsewhere outranks LOCATED_IN in post_engine.place_of_char (SLEEPS_AT first, f468b61b):
    # a keep household soul re-homed here still called her keep home, and was picked as the stranger
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
for cid in TOWNSFOLK + STRANGERS:
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Craftsman'], c.is_noble = false, "
                 "c.is_placeholder = true, c.gold = 120", {"c": cid})
# the strangers' homes: another place (their own world homes stand; make sure they are not the town's)
OTHER = rows("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE s.type = 'Settlement' AND s.id <> $t "
             "AND b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1", {"t": TOWN})
for cid in STRANGERS:
    if OTHER:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                     {"c": cid, "s": OTHER[0][0]})
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
check("substrate: the townsfolk call the town home",
      all(post_engine.place_of_char(conn, c) == TOWN for c in TOWNSFOLK))
check("substrate: the strangers call another place home",
      all(post_engine.place_of_char(conn, c) != TOWN for c in STRANGERS))
WARDEN = reeves.reeve_of(conn, TOWN, create=True)
check("substrate: the town has a warden (its reeve)", bool(WARDEN))

CROWD = TOWNSFOLK + STRANGERS
LOC = {c: TOWN for c in CROWD}
if WARDEN:
    LOC[WARDEN] = TOWN
LOC[PID] = "somewhere_else"


def purses():
    return {c: purse.balance(conn, ("char", c)) for c in CROWD + ([WARDEN] if WARDEN else [])}


def total():
    return sum(purses().values())


_real_weather = weather.weather_at


def weather_clear(storm=False):
    def _stub(conn_, node_id=None, minute=None, county_id=None):
        return {"county": county_id, "sky": "clear", "storm": storm, "strength": 0.0, "cover": 0.1,
                "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
    weather.weather_at = _stub
    sm._WET_MEMO.clear()


def force(**kw):
    for k, v in kw.items():
        setattr(cutpurse, k, v)


DEFAULTS = {k: getattr(cutpurse, k) for k in ("P_SLOT", "P_EYE", "P_WARDEN_EYE", "P_LORD_EYE", "P_FACE",
                                              "P_CATCH", "NOTICE_MIN", "NOTICE_SPREAD", "CROWD_MIN")}


def reset():
    force(**DEFAULTS)
    cutpurse.reset_memo()
    town_fair.reset_memo()


def at(day, hour, minute=0):
    return day.toordinal() * 1440 + hour * 60 + minute


def step(day, hour, minute=0, locs=None, ev=None):
    return cutpurse.step(conn, TOWN, locs if locs is not None else LOC, PID,
                         at(day, hour, minute), ev if ev is not None else [])


weather_clear()

# ===== C2: the day gate, the storm, the thin crowd ===============================================
reset()
force(P_SLOT=1.0)
none_plain = [step(NONMARKET, h, m) for h in range(8, 19) for m in (0, 30)]
check("C2a no cut on a day that is neither market nor fair (die forced to 1)", not any(none_plain))
reset()
force(P_SLOT=1.0)
weather_clear(storm=True)
check("C2b no cut in a storm on a market day", step(MARKET, 10) is None)
weather_clear()
reset()
force(P_SLOT=1.0)
check("C2c no cut before 09:00 or after 17:00 of a market day",
      step(MARKET, 7) is None and step(MARKET, 17, 30) is None)
reset()
force(P_SLOT=1.0, CROWD_MIN=999)
check("C2d no cut where the crowd is thin", step(MARKET, 10) is None)
reset()
force(P_SLOT=1.0)
reset()
_day_cuts = [step(MARKET - datetime.timedelta(days=7 * k), h, m) for k in range(1, 6)
             for h in range(9, 17) for m in (0, 30)]
_n_cuts = sum(1 for r in _day_cuts if r)
check("C2e rare by default: five market days of the default die hold a few cuts a day, not a flood",
      _n_cuts <= 5 * 6, str(_n_cuts))
check("C2f the default die is rare (<= 0.25 a half hour, ~2-3 a market day)", DEFAULTS["P_SLOT"] <= 0.25)

# ===== C1/C3/C4/C5/C6/C7: one cut, uncaught, lord in the street and seeing =========================
reset()
force(P_SLOT=1.0, P_EYE=0.0, P_WARDEN_EYE=0.0, P_LORD_EYE=1.0, P_FACE=1.0, NOTICE_MIN=20, NOTICE_SPREAD=1)
LOC2 = dict(LOC)
LOC2[PID] = TOWN
before, tot0 = purses(), total()
ev = []
SP_Q = "MATCH (e:EventNode) WHERE e.type = $t RETURN e.id"
sp_before = len(rows(SP_Q, {"t": public_justice.SPECTACLE_TYPE}))
res = step(MARKET, 10, 0, locs=LOC2, ev=ev)
check("C1a a cut happened on a market day (forced die)", bool(res), str(res))
if res:
    after = purses()
    d = deeds.get(conn, res["deed"])
    thief = [c for c in CROWD if after[c] > before[c]]
    victim = [c for c in CROWD if after[c] < before[c]]
    check("C1b coin is conserved (sum of purses before == after)", total() == tot0, f"{tot0} {total()}")
    check("C1c exactly one thief gained and one victim lost, the same sum",
          len(thief) == 1 and len(victim) == 1
          and after[thief[0]] - before[thief[0]] == before[victim[0]] - after[victim[0]] == res["took"])
    check("C1d the sum is a few pence to a shilling",
          cutpurse.TAKE_MIN <= res["took"] <= cutpurse.TAKE_MAX, str(res["took"]))
    check("C3a the thief is a stranger, the victim a townsman",
          thief and victim and thief[0] in STRANGERS and victim[0] in TOWNSFOLK, f"{thief} {victim}")
    check("C3b the deed is the existing 'theft' deed, done at the town, victim named",
          d and d["kind"] == "theft" and d["place_id"] == TOWN and d["victim_id"] == (victim[0] if victim else ""))
    check("C5a the lord stood in the street and looked: one fixed line and he knows the deed",
          res["lord_saw"] and len(ev) == 1 and bool(deeds.via_of(conn, PID, res["deed"])), str(ev))
    check("C4a not caught (no warden eye): the thief keeps the coin, no spectacle staged",
          not res["caught"] and after[thief[0]] > before[thief[0]]
          and len(rows(SP_Q, {"t": public_justice.SPECTACLE_TYPE})) == sp_before)
    check("C6a the victim does not know at once",
          not deeds.via_of(conn, victim[0], res["deed"]))
    # a restart-like second step in the same slot: nothing new
    cutpurse.reset_memo()
    check("C8 stepping the slot again cuts nothing new", step(MARKET, 10, 0, locs=LOC2, ev=[]) is None
          and total() == tot0)
    cutpurse._DONE.clear()
    step(MARKET, 10, 40, locs=LOC2, ev=[])        # notice delay passed
    via = deeds.via_of(conn, victim[0], res["deed"])
    check("C6b after the delay the victim holds the deed (he saw the face)", via == "saw", via)
    pressed = rows("MATCH (k:CaseNode) WHERE k.accused_id = $a AND k.accuser_id = $v RETURN k.id",
                   {"a": thief[0], "v": victim[0]})
    check("C7a the victim who saw the face pressed it: a case against the thief", bool(pressed))
    if pressed:
        case = je.case_of(conn, pressed[0][0])
        check("C7b the case belongs to the town's docket (town_court)", town_court._of_town(conn, case, TOWN))

# ===== C5b: lord in the street but looks away; C5c lord away =====================================
reset()
force(P_SLOT=1.0, P_EYE=0.0, P_WARDEN_EYE=0.0, P_LORD_EYE=0.0)
ev = []
res = step(MARKET, 11, 0, locs=LOC2, ev=ev)
check("C5b the lord in the street looked away: no line, and he does not know the deed",
      bool(res) and not ev and not deeds.via_of(conn, PID, res["deed"]))
reset()
force(P_SLOT=1.0, P_EYE=1.0, P_WARDEN_EYE=1.0, P_LORD_EYE=1.0, P_CATCH=0.0)
ev = []
res = step(MARKET, 12, 0, locs=LOC, ev=ev)      # lord at "somewhere_else"
check("C5c the lord away: crowd saw it, still no line and he does not know it",
      bool(res) and res["seen_by"] and not ev and not deeds.via_of(conn, PID, res["deed"]))

# ===== C4: caught ================================================================================
reset()
force(P_SLOT=1.0, P_EYE=0.0, P_WARDEN_EYE=1.0, P_LORD_EYE=0.0, P_CATCH=1.0)
before, tot0 = purses(), total()
res = step(MARKET, 13, 0, locs=LOC, ev=[])
if WARDEN and res:
    after = purses()
    victim = res and [c for c in CROWD if after[c] != before[c] and c in TOWNSFOLK]
    check("C4b caught: the coin is back with the victim and the sum is conserved",
          res["caught"] and not victim and total() == tot0, f"{res} {victim}")
    sp = rows("MATCH (e:EventNode) WHERE e.type = $t RETURN e.id, e.state", {"t": public_justice.SPECTACLE_TYPE})
    check("C4c the stocks are staged on the green (public_justice spectacle)", bool(sp))
    case = rows("MATCH (k:CaseNode) WHERE k.event_id <> '' OR true RETURN k.id, k.state, k.accused_id ORDER BY k.id")
    mine = [r for r in case if r[2] in STRANGERS and r[1] == "settled"]
    check("C4d the case the warden minted is settled (no second hearing)", bool(mine))
    vic = [c for c in TOWNSFOLK if rows("MATCH (d:Deed {id: $d}) RETURN d.victim_id", {"d": res["deed"]})[0][0] == c]
    check("C4e the victim knows what befell him (told at once by the warden)",
          bool(vic) and deeds.via_of(conn, vic[0], res["deed"]) == "told")
    # FX3 A4: the warden is the JUDGE of the stocks he staged (not the county lord, the player)
    if mine:
        _cs = je.case_of(conn, mine[-1][0])
        check("C4f the warden's catch is the WARDEN's doom: judged_by is the warden, not the lord",
              ((_cs or {}).get("detail_obj") or {}).get("judged_by") == WARDEN,
              str(((_cs or {}).get("detail_obj") or {})))
        check("C4g the warden knows the deed he pressed (learned before he pressed it)",
              bool(deeds.via_of(conn, WARDEN, res["deed"])))
else:
    check("C4b a warden stood in the street and the cut happened", False, str(res))

# ===== FX3 A5: the town court hears its own town's case whatever its severity =======================
_fake = {"id": "case_fx3", "crime": "theft", "detail_obj": {"chancellor_took": True}}
check("C7c the moot's split would leave a chancellor-taken theft to be READ (the sitting would not sit)",
      je.moot_split([_fake])[0] == [])
check("C7d the town court's own split hears it before the lord",
      town_court._town_split([_fake])[0] == [_fake])

# ===== FX3 A1: the village folk come in to market (plain market day), and a cut can follow =========
reset()
town_fair.VISITING.clear()
import world_clock as _wc_m1
_mkt_after_cl = _wc_m1.market_hours(MARKET, is_fair=False)[1] + 5
check("M1a a plain market day opens the village folk's hours; a plain day and a closed hour do not",
      town_fair.market_visit_open(conn, TOWN, MARKET, 11 * 60)
      and not town_fair.market_visit_open(conn, TOWN, MARKET, 8 * 60)
      and not town_fair.market_visit_open(conn, TOWN, MARKET, _mkt_after_cl)
      and not town_fair.market_visit_open(conn, TOWN, NONMARKET, 11 * 60))
_roll = town_fair.visitors(conn, TOWN, MARKET)
check("M1b the roll is the county's OTHER places' thin souls (never a townsman), no longer than the market cap",
      bool(_roll) and len(_roll) <= town_fair.MARKET_STRANGERS_MAX
      and all(post_engine.place_of_char(conn, c) != TOWN for c in _roll), str(len(_roll)))
check("M1c no roll on a plain day", town_fair.visitors(conn, TOWN, NONMARKET) == [])
if _roll:
    for c in _roll[:4]:
        town_fair.note_visiting(conn, c, TOWN, MARKET)
    _v = _roll[0]
    _vis = town_fair.visiting_now(_v, MARKET, 12 * 60)
    check("M1d a village visitor 'comes in to market' at noon", (_vis or {}).get("activity") == town_fair.ACT_MARKET_VISIT)
    check("M1e ...and the stranger is the cutpurse's stranger",
          cutpurse._is_stranger(conn, _v, TOWN, ["Craftsman"], False))
    check("M1f ...sent home at the close (no more visiting past seasonal market close)",
          town_fair.visiting_now(_v, MARKET, _mkt_after_cl) is None and _v not in town_fair.VISITING)
    # a cut with a village visitor in the crowd and the townsfolk about
    for c in _roll[:4]:
        town_fair.note_visiting(conn, c, TOWN, MARKET)
    reset()
    town_fair.VISITING.clear()
    for c in _roll[:4]:
        town_fair.note_visiting(conn, c, TOWN, MARKET)
    force(P_SLOT=1.0, P_EYE=0.0, P_WARDEN_EYE=0.0, P_LORD_EYE=0.0)
    _loc = {c: TOWN for c in TOWNSFOLK + _roll[:4]}
    _loc[PID] = "somewhere_else"
    _r = cutpurse.step(conn, TOWN, _loc, PID, at(MARKET, 12, 30), [])
    check("M1g on a plain market day a cut can happen with only the village folk as strangers",
          bool(_r), str(_r))
    town_fair.VISITING.clear()

weather.weather_at = _real_weather
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
