"""Holy day probe (Living Towns WP-H, H1): a townsman keeps his own faith's weekly day.

Pins `db/holy_day.py` and its reader, the commoner branch of `db/schedule_model.resolve_schedule`:
  HD1  a Catholic townsman's Sunday: gather at the door 08:30 (door_of his faith's house), the office
       09:00-09:59 AT that house, after-talk 10:00-10:29, NEVER "At their labours"/"In the fields"
       at any time 05:00-17:59, "Keeping the day at the hearth" at home at least once
  HD2  the same soul on a Monday is as before the change (day_of patched to None gives the same dicts)
  HD3  a Jewish soul's Saturday (skipped with a note if the world has no such faith node)
  HD4  a Sunni Friday: the noon office only; labour at 15:00 still happens, no hearth-keeping
  HD5  a Norse and a Slavic Thursday 17:00: the office, BEFORE the evening cup
  HD6  a Sisters' Monday 21:00 (and 21:30): the office, not "Asleep"
  HD7  a Bogomil (secret office) Sunday: nothing changed, at any hour
  HD8  a Tengri and an atheist: nothing changed on any day of the week
  HD9  a soul whose faith has no house in his town: "At prayer" at home for the office hour
  HD10 a storm: no gathering or after-talk (straight in for the office)
  HD11 a market day that is also a full day of rest: "At the market" still occurs, nobody labours
  HD12 the real house rule on this world: each town's house of a faith is a house of THAT faith
  HD13 ctx == ctx=None (through street_crowd.street_ctx) for 120 souls x 6 hours, on every holy weekday
  HD14 a castle servant and a priest are unchanged on a Sunday
  HD15 THE INVARIANT: 60 town souls x every hour of a Tuesday and a Wednesday, and every soul whose
       faith's day is not today on a Sunday, answer exactly as with day_of patched to None
  F1   (review fixes) WHO KEEPS THE DAY (the innkeeper, the watch, a soul in the stocks or the gaol
       keep their post), the ordinary-day cost (any_day_on), one schedule resolve a soul a pass, the
       office decided ahead of the night's bed and a rolled tavern seat (the Sisters 21:30, the
       Norse 17:30), the tavern clipped out of a soul's own rite, entering a townsman's house at
       09:15 Sunday leaves him in church, a thin soul whose day is the office is not painted in the
       street, the street sweep on a phase boundary, and a town raised after the first ask (forget)

Every house of worship here is REAL: the probe writes church blobs on the copy's own structures
(`charter_subcategory` + `faith`) and the real `holy_day.house_of` reads them; nothing pre-stuffs
`_HOUSE_MEMO`.

Headless (NO_LLM), deterministic, on a world COPY (the cast is minted on the copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe holy_day_probe
"""
import datetime
import json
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


def note(msg):
    print(f"[holy_day_probe] {msg}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
from db import holy_day  # noqa: E402
from db import household_generator  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import religion  # noqa: E402
from db import religion_catalog  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import weather  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


g_row = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0][0] if g_row and g_row[0][0] else None) or datetime.date(1066, 3, 1)
ORIG_TIME = int(g_row[0][1]) if g_row and g_row[0][1] is not None else 480


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})


def weekday_on_or_after(wd):
    # calm-tide: 1 January is a secular feast for every soul, and faith festivals
    # fire day_of() on their date — skip past both for "an ordinary <weekday>".
    d = TODAY
    feasts = holy_day._feast_dates()
    while d.weekday() != wd or holy_day.is_new_year(d) or (d.month, d.day) in feasts:
        d += datetime.timedelta(days=1)
    return d


MON, TUE, WED, THU, FRI, SAT, SUN = (weekday_on_or_after(i) for i in range(7))


def sched(cid, minute, day):
    set_clock(minute, day)
    return sm.resolve_schedule(conn, cid)


def act(cid, minute, day):
    s = sched(cid, minute, day)
    return (s or {}).get("activity")


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


_real_day_of = holy_day.day_of
_real_market = sm._is_market_day
_real_weather_at = weather.weather_at


def _no_day(rid, g_date):
    return None


def baseline(fn):
    """fn() with the day of rest switched off (holy_day.day_of -> None)."""
    holy_day.day_of = _no_day
    try:
        return fn()
    finally:
        holy_day.day_of = _real_day_of


def _stub_weather(storm=False):
    def _stub(conn_, node_id=None, minute=None, county_id=None):
        return {"county": county_id, "sky": "rain" if storm else "clear", "storm": bool(storm),
                "strength": 0.95 if storm else 0.0, "cover": 0.9 if storm else 0.1,
                "fog": 0.0, "lying": 0.0, "temp": 12.0, "wind": [1.0, 0.0]}
    return _stub


def set_weather(storm=False):
    weather.weather_at = _stub_weather(storm)
    sm._WET_MEMO.clear()


# ===== the cast: a town of commoners of every faith, minted on the copy ==================
towns = sorted(((rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                      "WHERE b.type = 'Structure' RETURN count(b)", {"s": sid})[0][0], sid)
                for (sid,) in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                   "RETURN s.id ORDER BY s.id")), reverse=True)
TOWN = towns[0][1] if towns else None
check("substrate: the world has a Settlement with structures", bool(TOWN) and towns[0][0] >= 3,
      str(towns[:3]))
HOUSES = [r for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
    "RETURN b.id, b.name, b.type, b.x, b.y ORDER BY b.id", {"s": TOWN})]


def blob_of(bid):
    r = rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob", {"b": bid})
    try:
        return json.loads(r[0][0]) if r and r[0][0] else {}
    except (TypeError, ValueError):
        return {}


def set_sub(bid, sub, faith=None):
    """Write a structure's charter subcategory (and open faith) on the copy; forget the memo so
    the REAL house rule re-reads it."""
    b = blob_of(bid)
    b["charter_subcategory"] = sub
    if faith:
        b["faith"] = faith
    else:
        b.pop("faith", None)
    conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v", {"b": bid, "v": json.dumps(b)})
    holy_day.forget(TOWN)


# The copy's own houses of worship are stripped (a Church becomes a plain house) so the ones this
# probe mints are the only ones the real rule can find; the keepers' houses (Market, Inn, Tavern,
# Fish Market, gaol and watch posts) are left as they are and kept out of the cast's homes.
for _h in HOUSES:
    if blob_of(_h[0]).get("charter_subcategory") in religion.RELIGIOUS_SUBCATS:
        set_sub(_h[0], "Small House")
HOMES = [h for h in HOUSES if blob_of(h[0]).get("charter_subcategory") not in holy_day.KEEPER_SUBCATS]
check("substrate: the town has plain houses enough for a church of every faith, a cast, and an inn",
      len(HOMES) >= 14, str(len(HOMES)))
INN_ID = HOMES.pop()[0]            # the last plain house is made the town's inn, below
set_sub(INN_ID, "Inn")
SPECIAL =(sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
           | set(sm.REEVE_ROLE_NAMES))
from db import ages as _ages  # noqa: E402
from db import drama_engine as _drama_engine  # noqa: E402
from db import dungeon as _dungeon  # noqa: E402
from db import journey_runtime as _journey_runtime  # noqa: E402
from db import memory_gen as _memory_gen  # noqa: E402
from db import outfit_store  # noqa: E402
from db import render_day as _render_day  # noqa: E402
import tick_engine as _tick_engine  # noqa: E402

# Exclude souls deliberately exempt from town schedule / holy-day movement:
# infants (928674a4: tick_engine skips town_infants), settlement heads by HEADS
# edge (tick_engine._town_heads), title holders (schedule_model._holds_rule),
# bound attendants (SERVES), confined/banished, travelling/away, and drama pins.
_skip_cids = set()
for _q in (
    "MATCH (c:Character)-[:HEADS]->(:LocationNode) RETURN c.id",
    "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id",
    "MATCH (c:Character)-[:SERVES]->(:Character) RETURN c.id",
):
    try:
        _skip_cids |= {r[0] for r in rows(_q)}
    except Exception:
        pass
try:
    _skip_cids |= set(_journey_runtime.travelling_cids(_tick_engine._load_journeys()))
except Exception:
    pass
try:
    _skip_cids |= set(_journey_runtime.last_trip_company(conn)[1])
except Exception:
    pass
try:
    _skip_cids |= set(_render_day.away_cids(conn))
except Exception:
    pass
try:
    _skip_cids |= set((_drama_engine.live_overrides(conn, TOWN) or {}).keys())
except Exception:
    pass
try:
    _skip_cids |= set(((_dungeon.load_state(conn) or {}).get("banished") or {}).keys())
except Exception:
    pass
_raw_cands = [
    cid for cid, roles, noble, dob in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob ORDER BY c.id")
    if cid not in _skip_cids
    and not noble
    and not (set(roles or []) & SPECIAL)
    and not outfit_store.is_martial(roles or [])
    and not _ages.is_infant(_memory_gen._age_on(dob, TODAY))
]
_confined_cids = holy_day.confined_among(conn, _raw_cands)
cands = [cid for cid in _raw_cands if cid not in _confined_cids]
CAST = cands[:260]
EXTRA = cands[260:266]             # an innkeeper, a watchman, two held souls: outside the cast
check("substrate: enough souls to stand a town of every faith", len(CAST) >= 200, str(len(CAST)))
check("substrate: six spare souls for the keepers and the held", len(EXTRA) == 6, str(len(EXTRA)))

FAITHS = ["rel_catholic", "rel_orthodox", "rel_sunni", "rel_jewish", "rel_norse", "rel_slavic",
          "rel_matriarchal", "rel_cathar", "rel_tengri", "rel_atheism"]
have_node = {r[0] for r in rows("MATCH (r:ReligionNode) RETURN r.id")}
FAITHS = [f for f in FAITHS if f in have_node]
for f in ("rel_catholic", "rel_sunni", "rel_norse", "rel_matriarchal", "rel_cathar", "rel_tengri"):
    if f not in FAITHS:
        note(f"{f} has no ReligionNode in this world: its checks are skipped")
check("substrate: Catholic faith node exists", "rel_catholic" in FAITHS)

HOME_OF, FAITH_OF, FIELD, BY_FAITH = {}, {}, set(), {}
for i, cid in enumerate(CAST):
    hs = HOMES[i % len(HOMES)][0]
    field = (i % 4 == 3)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    # Drop any castle/prior SLEEPS_AT bed so re-homed residents sleep in TOWN,
    # never walking back into a drawn castle keep on town_night (7f14ed6b).
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": hs})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false",
                 {"c": cid, "r": ["Peasant"] if field else ["Craftsman"]})
    rid = FAITHS[i % len(FAITHS)]
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                 "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})
    HOME_OF[cid], FAITH_OF[cid] = hs, rid
    BY_FAITH.setdefault(rid, []).append(cid)
    if field:
        FIELD.add(cid)

# the town's houses of worship: REAL ones. One plain house of each faith is written as a Church
# of that faith (blob.charter_subcategory + blob.faith) and the real holy_day.house_of reads it.
HOUSE_NODE = {}
_used_homes = set()
for k, rid in enumerate(FAITHS):
    j = (k * 3 + 1) % len(HOMES)
    while HOMES[j][0] in _used_homes:
        j = (j + 1) % len(HOMES)
    h = HOMES[j]
    _used_homes.add(h[0])
    set_sub(h[0], "Church", rid)
    HOUSE_NODE[rid] = {"id": h[0], "name": h[1], "type": h[2], "x": h[3], "y": h[4]}
holy_day.reset_memo()


def check_real_houses():
    """Every faith's house, asked of the REAL rule, is the one written above."""
    return all(holy_day.house_of(conn, TOWN, rid) == node for rid, node in HOUSE_NODE.items())

# A named-faith day is a "weekday" for the ordinary-day logic: no market, clear weather.
sm._is_market_day = lambda settlement, g_date: False
set_weather(False)
LABOUR = ("At their labours", "In the fields")


def souls_of(rid, n=None):
    s = BY_FAITH.get(rid) or []
    return s[:n] if n else s


try:
    # ===== HD1: the Catholic Sunday =========================================================
    # 2026-12-07 (commit 51812e0a): holy_day.office_phase applies per-soul phase_jitter
    # (hd_g -4..+12m, hd_in -4..+3m, hd_out -2..+5m, hd_end -12..+8m), so sample strictly inside
    # each core phase window (08:45 gather, 09:05..09:55 office, 10:06..10:16 after).
    cath = souls_of("rel_catholic")
    if cath:
        house = HOUSE_NODE["rel_catholic"]
        bad = []
        for cid in cath:
            a = sched(cid, 8 * 60 + 45, SUN) or {}
            if a.get("activity") != holy_day.ACT_GATHER or a.get("door_of") != house["id"] \
                    or (a.get("node") or {}).get("id") != TOWN:
                bad.append(("gather", cid, a))
            for m in (9 * 60 + 5, 9 * 60 + 55):
                a = sched(cid, m, SUN) or {}
                if a.get("activity") != holy_day.ACT_OFFICE or (a.get("node") or {}).get("id") != house["id"]:
                    bad.append(("office", hhmm(m), cid, a))
            for m in (10 * 60 + 6, 10 * 60 + 16):
                a = sched(cid, m, SUN) or {}
                if a.get("activity") != holy_day.ACT_AFTER or a.get("door_of") != house["id"]:
                    bad.append(("after", hhmm(m), cid, a))
        check("HD1 Catholic Sunday: gather 08:45 at the door, office 09:05-09:55 in the house, after 10:06-10:16",
              not bad, str(bad[:3]))
        check("HD1 the office house is the town's Catholic house by the house rule",
              holy_day.house_of(conn, TOWN, "rel_catholic") == house)
        labour, keeping_home = [], 0
        for cid in cath:
            for m in range(5 * 60, 18 * 60, 15):
                a = sched(cid, m, SUN) or {}
                if a.get("activity") in LABOUR:
                    labour.append((hhmm(m), cid, a.get("activity")))
                if a.get("activity") == holy_day.ACT_KEEPING and (a.get("node") or {}).get("id") == HOME_OF[cid]:
                    keeping_home += 1
        check("HD1 no Catholic ever labours or goes to the fields 05:00-17:59 on a Sunday",
              not labour, str(labour[:3]))
        check("HD1 the day is kept at the hearth at home (seen at least once)", keeping_home > 0, str(keeping_home))
        # HD2: the Monday
        mon_bad, mon_lab = [], 0
        for cid in cath:
            for h in range(5, 23):
                m = h * 60 + 10
                a = sched(cid, m, MON)
                b = baseline(lambda: sched(cid, m, MON))
                if a != b:
                    mon_bad.append((hhmm(m), cid, a, b))
                if m == 10 * 60 + 10 and (a or {}).get("activity") in LABOUR:
                    mon_lab += 1
        check("HD2 the same Catholic soul on a Monday answers as before", not mon_bad, str(mon_bad[:2]))
        check("HD2 ...and on that Monday the souls do labour at ten", mon_lab > 0, str(mon_lab))
    else:
        check("HD1 Catholic cast present", False, "no Catholic soul")

    # ===== HD3: the Jewish Saturday ==========================================================
    jew = souls_of("rel_jewish")
    if jew:
        house = HOUSE_NODE["rel_jewish"]
        bad = [(cid, a) for cid in jew
               for a in [sched(cid, 9 * 60 + 15, SAT) or {}]
               if a.get("activity") != holy_day.ACT_OFFICE or (a.get("node") or {}).get("id") != house["id"]]
        lab = [(hhmm(m), cid) for cid in jew for m in range(5 * 60, 18 * 60, 30)
               if act(cid, m, SAT) in LABOUR]
        check("HD3 Jewish Saturday: the office at 09:15 in the house and no labour all day",
              not bad and not lab, str((bad[:2], lab[:2])))
    else:
        note("HD3 skipped: this world has no Jewish faith node")

    # ===== HD4: the Sunni Friday =============================================================
    sun = souls_of("rel_sunni")
    if sun:
        house = HOUSE_NODE["rel_sunni"]
        bad = [(cid, a) for cid in sun for m in (12 * 60 + 5, 12 * 60 + 40)
               for a in [sched(cid, m, FRI) or {}]
               if a.get("activity") != holy_day.ACT_OFFICE or (a.get("node") or {}).get("id") != house["id"]]
        at15 = [act(cid, 15 * 60, FRI) for cid in sun]
        keeping = [a for a in at15 if a == holy_day.ACT_KEEPING]
        check("HD4 Sunni Friday: noon office in the house; labour at 15:00 still allowed (office day, no rest)",
              not bad and any(a in LABOUR for a in at15) and not keeping,
              str((bad[:2], at15[:6])))
    else:
        note("HD4 skipped: no Sunni faith node")

    # ===== HD5: the Thursday evening rite, ahead of the evening cup =========================
    for rid in ("rel_norse", "rel_slavic"):
        ss = souls_of(rid)
        if not ss:
            note(f"HD5 {rid} skipped: no faith node")
            continue
        house = HOUSE_NODE[rid]
        bad = [(cid, m, a) for cid in ss for m in (17 * 60 + 5, 17 * 60 + 40)
               for a in [sched(cid, m, THU) or {}]
               if a.get("activity") != holy_day.ACT_OFFICE or (a.get("node") or {}).get("id") != house["id"]]
        check(f"HD5 {rid} Thursday 17:05-17:40: the office in the house, not an evening cup", not bad,
              str(bad[:2]))

    # ===== HD6: the Sisters' Monday night ====================================================
    sis = souls_of("rel_matriarchal")
    if sis:
        house = HOUSE_NODE["rel_matriarchal"]
        bad = [(cid, m, a) for cid in sis for m in (21 * 60 + 5, 21 * 60 + 30)
               for a in [sched(cid, m, MON) or {}]
               if a.get("activity") != holy_day.ACT_OFFICE or (a.get("node") or {}).get("id") != house["id"]]
        check("HD6 the Sisters' Monday 21:05 and 21:30: the office in the house, not Asleep", not bad,
              str(bad[:2]))
    else:
        note("HD6 skipped: no Sisters of the Moon faith node")

    # ===== HD7: the Bogomil, nothing visible =================================================
    cat = souls_of("rel_cathar")
    if cat:
        bad = []
        for cid in cat:
            for h in range(5, 23):
                m = h * 60 + 20
                a, b = sched(cid, m, SUN), baseline(lambda: sched(cid, m, SUN))
                if a != b:
                    bad.append((hhmm(m), cid, a, b))
        check("HD7 a Bogomil's Sunday (20:00 office is behind shut doors): nothing changed at any hour",
              not bad, str(bad[:2]))
    else:
        note("HD7 skipped: no Bogomil faith node")

    # ===== HD8: Tengri and atheism, never a day ==============================================
    bad = []
    for rid in ("rel_tengri", "rel_atheism"):
        for cid in souls_of(rid, 8):
            for day in (MON, TUE, WED, THU, FRI, SAT, SUN):
                if holy_day.is_new_year(day):
                    continue    # calm-tide: 1 Jan is a secular feast for every soul
                for m in (8 * 60 + 30, 9 * 60 + 15, 12 * 60 + 10, 17 * 60 + 15, 21 * 60 + 15):
                    a, b = sched(cid, m, day), baseline(lambda: sched(cid, m, day))
                    if a != b or (a or {}).get("activity") in holy_day.HOLY_ACTS:
                        bad.append((rid, cid, day.weekday(), hhmm(m), a, b))
    check("HD8 a Tengri soul and an atheist keep no day on any weekday", not bad, str(bad[:2]))

    # ===== HD9: no house of his faith in his town ============================================
    if cath:
        set_sub(HOUSE_NODE["rel_catholic"]["id"], "Small House")     # the town loses its Catholic house
        try:
            bad = []
            if holy_day.house_of(conn, TOWN, "rel_catholic") is not None:
                bad.append("the real rule still names a Catholic house")
            for cid in cath[:12]:
                a = sched(cid, 9 * 60 + 15, SUN) or {}
                if a.get("activity") != holy_day.ACT_PRAYER or (a.get("node") or {}).get("id") != HOME_OF[cid]:
                    bad.append((cid, a))
                g = sched(cid, 8 * 60 + 40, SUN) or {}
                if g.get("activity") == holy_day.ACT_GATHER or g.get("door_of"):
                    bad.append(("gathered with no house", cid, g))
            check("HD9 a Catholic in a town with no Catholic house: 'At prayer' at home for the hour; no gathering",
                  not bad, str(bad[:2]))
        finally:
            set_sub(HOUSE_NODE["rel_catholic"]["id"], "Church", "rel_catholic")

    # ===== HD10: a storm ======================================================================
    if cath:
        set_weather(True)
        try:
            bad = []
            for cid in cath[:12]:
                for m in (8 * 60 + 40, 10 * 60 + 10):
                    a = sched(cid, m, SUN) or {}
                    if a.get("activity") in (holy_day.ACT_GATHER, holy_day.ACT_AFTER) or a.get("door_of"):
                        bad.append((hhmm(m), cid, a))
                a = sched(cid, 9 * 60 + 30, SUN) or {}
                if a.get("activity") != holy_day.ACT_OFFICE:
                    bad.append(("office", cid, a))
            check("HD10 storm: no gathering or after-talk at the door; the office itself still kept", not bad,
                  str(bad[:2]))
        finally:
            set_weather(False)

    # ===== HD11: the market keeps its day ====================================================
    if cath:
        sm._is_market_day = lambda settlement, g_date: True
        try:
            mk, lab = 0, []
            for cid in cath:
                for m in (13 * 60, 14 * 60):
                    a = act(cid, m, SUN)
                    if a == "At the market":
                        mk += 1
                for m in range(5 * 60, 18 * 60, 30):
                    if act(cid, m, SUN) in LABOUR:
                        lab.append((hhmm(m), cid))
            check("HD11 a full day that is also the market day: 'At the market' still occurs, nobody labours",
                  mk > 0 and not lab, f"market={mk} labour={lab[:2]}")
        finally:
            sm._is_market_day = lambda settlement, g_date: False

    # ===== HD12: the real house rule on this world ===========================================
    checked, bad = 0, []
    sids12 = [r[0] for r in rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                                 "RETURN s.id ORDER BY s.id")[:40]]
    if TOWN not in sids12:
        sids12.append(TOWN)
    for sid in sids12:
        holy_day.forget(sid)
        houses, _manned, _built = holy_day._read_town(conn, sid)
        for rid, node in houses.items():
            blob = blob_of(node["id"])
            faith = religion_catalog.resolve_id(blob.get("faith") or religion.county_faith(conn, sid))
            checked += 1
            if faith != rid or blob.get("charter_subcategory") not in religion.RELIGIOUS_SUBCATS:
                bad.append((sid, rid, node["id"], blob.get("faith"), blob.get("charter_subcategory")))
            if holy_day.house_of(conn, sid, rid) != node:      # the real door agrees with the read
                bad.append((sid, rid, "house_of disagrees"))
    check("HD12 every house the rule names is a house of worship of THAT faith (real read)",
          not bad and checked > 0, f"checked {checked} {bad[:3]}")
    check("HD12 the real rule finds every church this probe wrote", check_real_houses())
    note(f"HD12 checked {checked} houses of worship across the towns")
    holy_day.forget(TOWN)

    # ===== HD13: ctx == ctx=None ==============================================================
    sample = CAST[:120]
    diffs, n13, holy13 = [], 0, 0
    for day in (SUN, MON, THU, FRI, SAT):
        for minute in (8 * 60 + 30, 9 * 60 + 30, 12 * 60 + 15, 15 * 60, 17 * 60 + 15, 21 * 60 + 15):
            set_clock(minute, day)
            ctx = sc.street_ctx(conn, TOWN, sample)
            for cid in sample:
                a = sm.resolve_schedule(conn, cid)
                b = sm.resolve_schedule(conn, cid, ctx=ctx)
                n13 += 1
                holy13 += 1 if (a or {}).get("activity") in holy_day.HOLY_ACTS else 0
                if a != b:
                    diffs.append((day.weekday(), hhmm(minute), cid, a, b))
    check("HD13 resolve_schedule through street_ctx answers as the point reads (5 days x 6 hours x 120 souls)",
          not diffs and n13 == 5 * 6 * 120 and holy13 > 0, f"n={n13} holy={holy13} {diffs[:2]}")
    hits = sum(1 for cid in sample
               if (sm.resolve_schedule(conn, cid, ctx=sc.street_ctx(conn, TOWN, [cid])) or {}).get("activity") is not None)
    check("HD13 substrate: the ctx faith map is filled", hits > 0
          and bool(sc.street_ctx(conn, TOWN, sample).faith), "")

    # ===== HD14: a castle servant and a priest ===============================================
    forts = [r[0] for r in rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
    servant_role = next((r for r in ("Cook", "Servant", "Scullion", "Steward", "Groom", "Kitchen Maid")
                         if household_generator.role_key_of([r])), None)
    spare = [c for c in cands[260:]][:2]
    extra = []
    if forts and servant_role and spare:
        sv = spare[0]
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": sv})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                     {"c": sv, "s": forts[0]})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false",
                     {"c": sv, "r": [servant_role]})
        extra.append(("castle servant", sv))
    else:
        note("HD14 castle servant skipped: no Fortification or no castle role key on this world")
    pr = CAST[-1]
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false",
                 {"c": pr, "r": [sorted(sm.CLERGY_ROLES)[0]]})
    extra.append(("priest", pr))
    bad = []
    from db import outings as _outings
    for label, cid in extra:
        for day in (SUN, MON, THU, FRI, SAT):
            for h in range(5, 23):
                m = h * 60 + 15
                _outings.reset_memo()          # the half-day's table follows the patched day_of
                a = sched(cid, m, day)
                _outings.reset_memo()
                b = baseline(lambda: sched(cid, m, day))
                _outings.reset_memo()
                # WP-O (the half-day, db/outings.py) is the ONE thing a castle servant's holy day
                # may change: her own label, never a TOWN holy-day activity (HOLY_ACTS).
                half = str((a or {}).get("activity") or "").startswith(
                    ("On her half-day", "On his half-day"))
                if (a != b and not (half and label == "castle servant")) \
                        or ((a or {}).get("activity") in holy_day.HOLY_ACTS - {holy_day.ACT_PRAYER}):
                    bad.append((label, day.weekday(), hhmm(m), a, b))
    check("HD14 a castle servant and a priest are unchanged by the day of rest "
          "(but for the castle servant's own half-day label)", not bad, str(bad[:2]))

    # ===== HD15: THE INVARIANT ================================================================
    # 60 souls: a 200-soul sample took ~6 min alone and timed out under a loaded pool (11-10).
    inv = CAST[:60]
    bad = []
    for day in (TUE, WED):
        for cid in inv:
            for h in range(24):
                m = h * 60 + 30
                a, b = sched(cid, m, day), baseline(lambda: sched(cid, m, day))
                if a != b:
                    bad.append((day.weekday(), hhmm(m), cid, a, b))
    check("HD15 60 souls x 24 hours x Tuesday and Wednesday: identical to the pre-change answers",
          not bad, str(bad[:2]))
    sun15 = SUN
    while holy_day.is_new_year(sun15) or any(
            (_real_day_of(f, sun15) or {}).get("feast") for f in FAITHS):
        sun15 += datetime.timedelta(days=7)
    off_today = [c for c in CAST if _real_day_of(FAITH_OF[c], sun15) is None][:60]
    bad = []
    for cid in off_today:
        for h in range(24):
            m = h * 60 + 30
            a, b = sched(cid, m, sun15), baseline(lambda: sched(cid, m, sun15))
            if a != b:
                bad.append((hhmm(m), cid, a, b))
    check("HD15 every soul whose faith's day is not Sunday: Sunday identical to the pre-change answers",
          not bad and len(off_today) > 20, f"{len(off_today)} souls {bad[:2]}")

    # ===== H2 (Living Towns WP-H H2): the faithful at the church door, the written inside ======
    import tick_engine  # noqa: E402
    from db import door_locks as dl  # noqa: E402
    from db import door_state as ds  # noqa: E402
    from db import idle_engine  # noqa: E402
    import move_engine  # noqa: E402
    from db.generate_on_demand import ensure_layout_geometry, load_cached_layout  # noqa: E402

    L = main.character_locations
    PID2 = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
    if not load_cached_layout(TOWN):
        ensure_layout_geometry(conn, TOWN)
    LAYOUT = load_cached_layout(TOWN) or {}
    ROOMED = {}
    for sid_, rid_ in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
                           "-[:CONTAINS]->(r:LocationNode) WHERE b.type = 'Structure' AND r.type = 'Room' "
                           "RETURN b.id, r.id ORDER BY b.id, r.id", {"s": TOWN}):
        ROOMED.setdefault(sid_, []).append(rid_)
    slot_ids = {s_.get("structure_id") for s_ in (LAYOUT.get("buildings") or []) if s_.get("structure_id")}
    # the church: a roomed structure the layout knows (its door is on the plan) if there is one;
    # prefer houses whose entrance room is unsealed against an outsider (never a locked cottage).
    _free = [h[0] for h in HOMES if h[0] not in _used_homes]      # no other faith's church is taken over
    _sun_probe_abs = SUN.toordinal() * 1440 + 9 * 60 + 30

    def _open_church(h):
        er = move_engine.entrance_room_of(h)
        if not er:
            return False
        outsider = next((c_ for c_ in CAST if HOME_OF.get(c_) != h), CAST[0])
        return not dl.sealed_against(conn, outsider, er, _sun_probe_abs, L)

    church_pool = [h for h in _free if h in ROOMED and h in slot_ids and _open_church(h)] \
        or [h for h in _free if h in ROOMED and _open_church(h)] \
        or [h for h in _free if h in ROOMED and h in slot_ids] \
        or [h for h in _free if h in ROOMED]

    def move_church(rid, new_id):
        """Make `new_id` the town's house of rid's faith (a REAL blob write; the old one becomes a
        plain house) and return its node."""
        old = HOUSE_NODE[rid]["id"]
        if old != new_id:
            set_sub(old, "Small House")
        set_sub(new_id, "Church", rid)
        row = next(h for h in HOUSES if h[0] == new_id)
        HOUSE_NODE[rid] = {"id": row[0], "name": row[1], "type": row[2], "x": row[3], "y": row[4]}
        return HOUSE_NODE[rid]
    check("HD2-0 substrate: the town has a roomed structure to be the church", bool(church_pool),
          f"roomed {len(ROOMED)} of {len(HOUSES)}")
    PLAN2 = sc.StreetPlan(LAYOUT)
    check("HD2-1 StreetPlan.doors holds doors, each of a layout slot that carries a structure_id",
          bool(PLAN2.doors) and all(d_ in slot_ids for d_ in PLAN2.doors), f"{len(PLAN2.doors)} doors")
    check("HD2-1b classify: the two door labels are 'door', other labels unchanged",
          sc.StreetPlan.classify(holy_day.ACT_GATHER) == "door"
          and sc.StreetPlan.classify(holy_day.ACT_AFTER) == "door"
          and sc.StreetPlan.classify("At a cookshop") == "cookshop"
          and sc.StreetPlan.classify("At their labours") == "streets"
          and sc.StreetPlan.classify(holy_day.ACT_OFFICE) == "streets")
    _door_pool = [d_ for d_ in church_pool if d_ in PLAN2.doors]
    if _door_pool:
        CH = _door_pool[0]
        DOOR_ID = CH
        fx, fz = PLAN2.doors[DOOR_ID][0], PLAN2.doors[DOOR_ID][1]
        far, inside, n_pts = [], [], 0
        for hh, mm_ in ((8, 45), (10, 15)):
            for cid in CAST[:60]:
                x, z = PLAN2.place(cid, holy_day.ACT_GATHER if hh == 8 else holy_day.ACT_AFTER,
                                   hh, mm_, door_of=DOOR_ID)
                n_pts += 1
                if ((x - fx) ** 2 + (z - fz) ** 2) ** 0.5 > 8.0:
                    far.append((hh, cid, round(x, 1), round(z, 1)))
                if PLAN2.in_footprint(x, z):
                    inside.append((hh, cid, round(x, 1), round(z, 1)))
        check("HD2-2 08:45 gathering and 10:15 after-talk stand within 8 m of the church's door",
              n_pts == 120 and not far, f"far {far[:3]} of {n_pts}")
        check("HD2-3 none of them stands inside a building footprint the plan knows", not inside,
              str(inside[:3]))
        check("HD2-3b unknown or missing door falls back to the middle (placed, deterministic)",
              PLAN2.place(CAST[0], holy_day.ACT_GATHER, 8, 45, door_of="no-such-door")
              == PLAN2.place(CAST[0], holy_day.ACT_GATHER, 8, 45)
              and PLAN2.place(CAST[0], holy_day.ACT_GATHER, 8, 45, door_of=DOOR_ID)
              == PLAN2.place(CAST[0], holy_day.ACT_GATHER, 8, 45, door_of=DOOR_ID))
        # the real path: the schedule names the door, the plan places by it (the town's Catholic
        # church is REALLY written on the structure whose door the plan knows)
        move_church("rel_catholic", DOOR_ID)
        check("HD2-4-0 the real house rule names that church for the Catholics",
              holy_day.house_of(conn, TOWN, "rel_catholic") == HOUSE_NODE["rel_catholic"])
        cath2 = souls_of("rel_catholic")
        mon_by_door, sun_door, sun_far = 0, 0, []
        for cid in cath2:
            a = sched(cid, 8 * 60 + 45, MON) or {}
            # (an errand's door_of is her own house and the baker's: towns-missing B2, not the rule)
            if a.get("activity") in holy_day.DOOR_ACTS or (
                    a.get("door_of") and a.get("activity") not in sc.ERRAND_ACTS):
                mon_by_door += 1
            a = sched(cid, 8 * 60 + 45, SUN) or {}
            if a.get("activity") == holy_day.ACT_GATHER and a.get("door_of") == DOOR_ID:
                sun_door += 1
                x, z = PLAN2.place(cid, a["activity"], 8, 45, door_of=a.get("door_of"))
                if ((x - fx) ** 2 + (z - fz) ** 2) ** 0.5 > 8.0:
                    sun_far.append(cid)
        check("HD2-4 08:45 Monday: nobody is placed by the door rule", mon_by_door == 0, str(mon_by_door))
        check("HD2-4b 08:45 Sunday: every Catholic soul is told to gather at that door, and stands near it",
              sun_door == len(cath2) and not sun_far, f"{sun_door}/{len(cath2)} far {sun_far[:3]}")

    # ----- the written ones, inside, by one _schedule_pass -----
    def written_cast(rid, n):
        """n souls of faith rid whose home is a roomed house."""
        out = [c for c in souls_of(rid) if HOME_OF[c] in ROOMED]
        return out[:n]

    def pass_at(minute, day):
        set_clock(minute, day)
        L[PID2] = TOWN
        main.active_parley_members.clear()
        tick_engine._STREET_SWEPT.clear()
        tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False,
                                   lanes_timeout_s=None)

    if church_pool:
        CH = church_pool[0]
        move_church("rel_catholic", CH)
        CH_ROOM = move_engine.entrance_room_of(CH)
        check("HD2-5-0 the real house rule names the church the written are sent to",
              holy_day.house_of(conn, TOWN, "rel_catholic") == HOUSE_NODE["rel_catholic"])
        WRITTEN = [c for c in written_cast("rel_catholic", 40) if HOME_OF[c] != CH][:6]
        check("HD2-5 substrate: written Catholic residents in roomed houses, and a church room",
              bool(WRITTEN) and bool(CH_ROOM), f"{len(WRITTEN)} {CH_ROOM}")
        for cid in WRITTEN:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})
        if WRITTEN and CH_ROOM:
            def put_home():
                for c_ in WRITTEN:
                    idle_engine.forget(c_)
                    L[c_] = ROOMED[HOME_OF[c_]][0]
            put_home()
            pass_at(9 * 60 + 30, SUN)
            inside_ = [c for c in WRITTEN if L.get(c) == CH_ROOM]
            check("HD2-5 09:30 Sunday after one _schedule_pass: the written Catholics are in the "
                  "church's entrance room", len(inside_) == len(WRITTEN),
                  f"{len(inside_)}/{len(WRITTEN)} {[L.get(c) for c in WRITTEN][:3]} want {CH_ROOM}")
            pass_at(11 * 60, SUN)
            gone = [c for c in WRITTEN if L.get(c) != CH_ROOM]
            check("HD2-6 11:00 Sunday: back at home or in the street (not still in the church)",
                  len(gone) == len(WRITTEN), f"{len(gone)}/{len(WRITTEN)}")
            # the same Sunday 09:30 with the church door barred: she stays out (SETTLE rule)
            put_home()
            exits = dl._room_exits(conn, CH_ROOM)
            now_abs = SUN.toordinal() * 1440 + 9 * 60 + 30
            if exits:
                for other, _is_room, _lk in exits:
                    ds.set_state(conn, other, CH_ROOM, "bolted", WRITTEN[0], CH_ROOM, now_abs)
                sealed = dl.sealed_against(conn, WRITTEN[0], CH_ROOM, now_abs, L)
                pass_at(9 * 60 + 30, SUN)
                kept_out = [c for c in WRITTEN if L.get(c) != CH_ROOM]
                check("HD2-7 a bolted church door keeps her out (sealed_against true, nobody stands inside)",
                      sealed and len(kept_out) == len(WRITTEN),
                      f"sealed {sealed} {len(kept_out)}/{len(WRITTEN)}")
                for other, _is_room, _lk in exits:
                    ds.clear(conn, other, CH_ROOM)
            else:
                note("HD2-7 SKIPPED: the church's entrance room has no door to bar on this world")
            put_home()
            pass_at(9 * 60 + 30, MON)
            check("HD2-8 09:30 Monday: nobody is in the church",
                  not [c for c in WRITTEN if L.get(c) == CH_ROOM])
        # the evening branch: the Norse and Slavic rite, 17:30 Thursday
        done_eve = False
        CH2 = church_pool[1] if len(church_pool) > 1 else None
        CH2_ROOM = move_engine.entrance_room_of(CH2) if CH2 else None
        NORSE_RID, ws_norse = None, []
        for rid in ("rel_norse", "rel_slavic"):
            if rid not in HOUSE_NODE or not CH2 or not CH2_ROOM:
                continue
            ws = [c for c in written_cast(rid, 6) if HOME_OF[c] != CH2]
            if not ws:
                continue
            move_church(rid, CH2)
            for cid in ws:
                conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})
                idle_engine.forget(cid)
                L[cid] = ROOMED[HOME_OF[cid]][0]
            pass_at(17 * 60 + 30, THU)
            inn = [c for c in ws if L.get(c) == CH2_ROOM]
            check(f"HD2-9 {rid} 17:30 Thursday: the written are in the house for the evening rite",
                  len(inn) == len(ws), f"{len(inn)}/{len(ws)} {[L.get(c) for c in ws][:3]} want {CH2_ROOM}")
            done_eve = True
            NORSE_RID, ws_norse = rid, ws
            break
        if not done_eve:
            note("HD2-9 SKIPPED: no written Norse or Slavic resident with a roomed house in this world")

        # =====================================================================================
        # F1: the review fixes
        # =====================================================================================
        from db import presence_seed  # noqa: E402
        from db import venue_life as _vl_reset  # noqa: E402
        _vl_reset.reset_caches()
        from db import religion as religion_mod  # noqa: E402
        from db import street_crowd  # noqa: E402
        import world_api  # noqa: E402
        import world_clock  # noqa: E402

        def make_extra(cid, home, roles, rid="rel_catholic", thin=False):
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                         "CREATE (c)-[:LOCATED_IN]->(s)", {"c": cid, "s": home})
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = false, "
                         "c.is_placeholder = $p", {"c": cid, "r": roles, "p": bool(thin)})
            conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                         "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})

        plain_roomed = [h for h in ROOMED if h in {x[0] for x in HOMES} and h not in {n["id"] for n in HOUSE_NODE.values()}]
        check("F1-0 substrate: plain roomed houses for the extras", len(plain_roomed) >= 4, str(len(plain_roomed)))
        E_STOCKS, E_GAOL, E_INN, E_WATCH, E_PLAIN, E_THIN = EXTRA
        make_extra(E_STOCKS, plain_roomed[0], ["Craftsman"])
        make_extra(E_GAOL, plain_roomed[1], ["Craftsman"])
        make_extra(E_INN, INN_ID, ["Innkeeper"])
        make_extra(E_WATCH, plain_roomed[2], ["Watchman"])
        make_extra(E_PLAIN, plain_roomed[3], ["Craftsman"])
        EX_HOME = {E_STOCKS: plain_roomed[0], E_GAOL: plain_roomed[1], E_INN: INN_ID,
                   E_WATCH: plain_roomed[2], E_PLAIN: plain_roomed[3]}
        holy_day.forget(TOWN)

        # ----- F1-1: WHO KEEPS THE DAY ------------------------------------------------------
        check("F1-1a the town's inn is an always-manned house, a plain house is not",
              holy_day.manned_home(conn, TOWN, INN_ID) and not holy_day.manned_home(conn, TOWN, plain_roomed[0]))
        check("F1-1b a Watchman and a Jailer are the watch by role; a Craftsman is not",
              holy_day.watch_role(["Watchman"]) and holy_day.watch_role(["Jailer"])
              and holy_day.watch_role(["Gaoler"]) and not holy_day.watch_role(["Craftsman"]))
        a = sched(E_PLAIN, 9 * 60 + 30, SUN) or {}
        check("F1-1c control: an ordinary Catholic keeps the office on Sunday 09:30 (the checks below mean something)",
              a.get("activity") == holy_day.ACT_OFFICE and (a.get("node") or {}).get("id") == HOUSE_NODE["rel_catholic"]["id"],
              str(a))
        now_far = SUN.toordinal() * 1440 + 5000
        conn.execute("MATCH (c:Character {id: $c}) SET c.stocks_until_min = $u", {"c": E_STOCKS, "u": now_far})
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d", {"c": E_GAOL, "d": SUN.toordinal() + 5})
        for label, cid in (("a soul in the stocks", E_STOCKS), ("a soul in the gaol", E_GAOL),
                           ("the innkeeper", E_INN), ("a watchman", E_WATCH)):
            bad, n_seen = [], 0
            for h in range(5, 23):
                for mm_ in (10, 40):
                    m = h * 60 + mm_
                    a, b = sched(cid, m, SUN), baseline(lambda: sched(cid, m, SUN))
                    n_seen += 1
                    if a != b or (a or {}).get("activity") in holy_day.HOLY_ACTS:
                        bad.append((hhmm(m), a, b))
            check(f"F1-1d {label} keeps his post on Sunday: unchanged at every hour, never the office or the hearth",
                  not bad and n_seen == 36, str(bad[:2]))
        ctx_bad = []
        for m in (8 * 60 + 40, 9 * 60 + 30, 10 * 60 + 10, 13 * 60):
            set_clock(m, SUN)
            ctx = sc.street_ctx(conn, TOWN, list(EX_HOME))
            for cid in EX_HOME:
                if sm.resolve_schedule(conn, cid) != sm.resolve_schedule(conn, cid, ctx=ctx):
                    ctx_bad.append((hhmm(m), cid))
        check("F1-1e the keepers and the held answer through street_ctx as through the point reads",
              not ctx_bad, str(ctx_bad[:3]))
        # the held in the pass: a written soul in the stocks is not walked to church
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": E_STOCKS})
        L[E_STOCKS] = ROOMED[EX_HOME[E_STOCKS]][0]
        pass_at(9 * 60 + 30, SUN)
        check("F1-1f a written soul in the stocks is not put in the church by the town pass",
              L.get(E_STOCKS) != CH_ROOM, str(L.get(E_STOCKS)))
        conn.execute("MATCH (c:Character {id: $c}) SET c.stocks_until_min = 0", {"c": E_STOCKS})
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": E_GAOL})
        a = sched(E_STOCKS, 9 * 60 + 30, SUN) or {}
        check("F1-1g released, he keeps the day like anyone", a.get("activity") == holy_day.ACT_OFFICE, str(a))

        # ----- F1-2: the cost of an ordinary day --------------------------------------------
        check("F1-2a any_day_on: no faith holds Tuesday or Wednesday; Sunday, Thursday and Monday are held",
              not holy_day.any_day_on(TUE) and not holy_day.any_day_on(WED) and not holy_day.any_day_on(None)
              and holy_day.any_day_on(SUN) and holy_day.any_day_on(THU) and holy_day.any_day_on(MON))
        _real_ro = religion_mod.religion_of
        reads = {"n": 0}

        def _counting_ro(c_, cid_):
            reads["n"] += 1
            return _real_ro(c_, cid_)
        religion_mod.religion_of = _counting_ro
        try:
            for cid in CAST[:20]:
                sched(cid, 10 * 60 + 15, TUE)
            tue_reads = reads["n"]
            reads["n"] = 0
            for cid in CAST[:20]:
                sched(cid, 10 * 60 + 15, SUN)
            sun_reads = reads["n"]
        finally:
            religion_mod.religion_of = _real_ro
        check("F1-2b on a Tuesday the schedule hook is skipped whole: not even the faith is read; Sunday reads it",
              tue_reads == 0 and sun_reads > 0, f"tue {tue_reads} sun {sun_reads}")

        # ----- F1-3: one resolve a soul a pass; the office ahead of the night and a rolled seat
        tengri = written_cast("rel_tengri", 3)
        for cid in tengri:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})
        resolved = {}
        _real_rs = sm.resolve_schedule

        def _counting_rs(conn_, cid_, *a_, **k_):
            resolved[cid_] = resolved.get(cid_, 0) + 1
            return _real_rs(conn_, cid_, *a_, **k_)
        for day_, minute_ in ((SUN, 9 * 60 + 30), (TUE, 10 * 60 + 15), (THU, 17 * 60 + 30)):
            for c_ in WRITTEN + tengri:
                L[c_] = ROOMED[HOME_OF[c_]][0]
            resolved.clear()
            sm.resolve_schedule = _counting_rs
            try:
                pass_at(minute_, day_)
            finally:
                sm.resolve_schedule = _real_rs
            ours = {c_: resolved.get(c_, 0) for c_ in WRITTEN + tengri}
            check(f"F1-3a {day_.strftime('%a')} {hhmm(minute_)}: the pass resolves each written soul's schedule "
                  f"at most once", max(ours.values()) <= 1 and sum(ours.values()) > 0, str(ours))
        # a Sisters' written soul at 21:30 Monday, the pass `town_night`
        CH3 = church_pool[2] if len(church_pool) > 2 else None
        sis_w, CH3_ROOM = [], None
        if "rel_matriarchal" in HOUSE_NODE and CH3:
            move_church("rel_matriarchal", CH3)
            CH3_ROOM = move_engine.entrance_room_of(CH3)
            sis_w = [c for c in written_cast("rel_matriarchal", 6) if HOME_OF[c] != CH3]
        is_night = bool(world_clock.household_night_hour(MON, 21))
        if sis_w and CH3_ROOM and is_night:
            for c_ in sis_w:
                conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": c_})
                idle_engine.forget(c_)
                L[c_] = ROOMED[HOME_OF[c_]][0]
            pass_at(21 * 60 + 30, MON)
            inn3 = [c_ for c_ in sis_w if L.get(c_) == CH3_ROOM]
            check("F1-3b Sisters of the Moon written, 21:30 Monday, the pass `town_night`: in the house, not abed",
                  len(inn3) == len(sis_w), f"{len(inn3)}/{len(sis_w)} {[L.get(c_) for c_ in sis_w][:3]} want {CH3_ROOM}")
            for c_ in sis_w:
                idle_engine.forget(c_)
                L[c_] = ROOMED[HOME_OF[c_]][0]
            pass_at(21 * 60 + 30, TUE)
            check("F1-3b control: the same souls on Tuesday 21:30 are not in the Sisters' house",
                  not [c_ for c_ in sis_w if L.get(c_) == CH3_ROOM])
        else:
            note(f"F1-3b SKIPPED: no written Sisters resident with a roomed house, a third church, or 21:30 "
                 f"is not the household's night on this date (sis {len(sis_w)} night {is_night})")
        # a Norse written soul with a tavern seat ROLLED at 17:30 Thursday
        if NORSE_RID and ws_norse:
            _ch_ids = {n["id"] for n in HOUSE_NODE.values()}
            others = [h for h in ROOMED
                      if h != CH2 and h not in _ch_ids and h not in {HOME_OF[c_] for c_ in ws_norse}] \
                or [h for h in ROOMED if h != CH2 and h not in {HOME_OF[c_] for c_ in ws_norse}]
            _fri_abs = FRI.toordinal() * 1440 + 17 * 60 + 30
            _tav_cands = [move_engine.entrance_room_of(h) or ROOMED[h][0] for h in others]
            TAV_ROOM = next(
                (r_ for r_ in _tav_cands
                 if all(not dl.sealed_against(conn, c_, r_, _fri_abs, L) for c_ in ws_norse)),
                _tav_cands[0],
            )
            _real_tt, _real_ex = tick_engine._town_tonight, tick_engine._tavern_extras

            def _fake_tonight(settlement_, d_, t_):
                return ["tavern"], {c_: {"taproom": TAV_ROOM, "arrive": 16 * 60, "leave": 22 * 60,
                                         "home": HOME_OF[c_], "settlement": TOWN, "thin": False, "venue": "tav"}
                                    for c_ in ws_norse}
            tick_engine._town_tonight = _fake_tonight
            tick_engine._tavern_extras = lambda *a_, **k_: 0
            try:
                for c_ in ws_norse:
                    idle_engine.forget(c_)
                    L[c_] = ROOMED[HOME_OF[c_]][0]
                pass_at(17 * 60 + 30, FRI)
                seated = [c_ for c_ in ws_norse if L.get(c_) == TAV_ROOM]
                check("F1-3c control: on a Friday the rolled seat takes the written Norse to the taproom",
                      len(seated) == len(ws_norse), f"{len(seated)}/{len(ws_norse)}")
                for c_ in ws_norse:
                    idle_engine.forget(c_)
                    L[c_] = ROOMED[HOME_OF[c_]][0]
                pass_at(17 * 60 + 30, THU)
                in_house = [c_ for c_ in ws_norse if L.get(c_) == CH2_ROOM]
                in_tap = [c_ for c_ in ws_norse if L.get(c_) == TAV_ROOM]
                check("F1-3c a written Norse soul with a tavern seat rolled, 17:30 Thursday, is in the house of "
                      "the rite, not the taproom", len(in_house) == len(ws_norse) and not in_tap,
                      f"house {len(in_house)} taproom {len(in_tap)} of {len(ws_norse)}")
            finally:
                tick_engine._town_tonight, tick_engine._tavern_extras = _real_tt, _real_ex
        else:
            note("F1-3c SKIPPED: no written Norse or Slavic resident with a roomed house")

        # ----- F1-4: the tavern during a rite -----------------------------------------------
        from db import venue_life  # noqa: E402
        w0, w1 = holy_day.office_window({"hour": 17})
        check("F1-4a the Norse window is 16:30-18:30", (w0, w1) == (16 * 60 + 30, 18 * 60 + 30), str((w0, w1)))
        norse_soul = {"id": "x", "faith": "rel_norse"}
        hab = {"arrive": 17 * 60 + 10, "leave": 19 * 60 + 30, "p": 0.1}
        clipped = venue_life._clip_to_office(norse_soul, hab, THU)
        check("F1-4b a Norse habit overlapping the rite on a Thursday keeps only the part after the after-talk",
              clipped and clipped["arrive"] == w1 and clipped["leave"] == 19 * 60 + 30, str(clipped))
        hab2 = {"arrive": 15 * 60 + 40, "leave": 17 * 60 + 40, "p": 0.1}
        c2 = venue_life._clip_to_office(norse_soul, hab2, THU)
        check("F1-4c a habit that began before the gathering leaves for the rite",
              c2 and c2["arrive"] == 15 * 60 + 40 and c2["leave"] == w0, str(c2))
        check("F1-4d a habit wholly inside the rite is dropped",
              venue_life._clip_to_office(norse_soul, {"arrive": 17 * 60, "leave": 18 * 60, "p": 0.1}, THU) is None)
        check("F1-4e outside the window, on another day, another faith, no faith: the habit comes back untouched",
              venue_life._clip_to_office(norse_soul, hab, FRI) is hab
              and venue_life._clip_to_office({"faith": "rel_catholic"}, hab, THU) is hab
              and venue_life._clip_to_office({"faith": None}, hab, THU) is hab
              and venue_life._clip_to_office(norse_soul, {"arrive": 19 * 60, "leave": 21 * 60}, THU)["arrive"] == 19 * 60)
        tn, n_pat = 0, 0
        venue_life.reset_caches()       # a plan cached while day_of was patched off is not tonight's
        for day_, rid_ in ((THU, "rel_norse"), (THU, "rel_slavic"), (MON, "rel_matriarchal")):
            try:
                tonight = venue_life.tonight_for_settlement(conn, TOWN, day_) or {}
            except Exception as exc_:
                note(f"F1-4f tonight_for_settlement skipped: {exc_}")
                continue
            d_ = _real_day_of(rid_, day_)
            for cid_, e_ in tonight.items():
                n_pat += 1
                if d_ and religion_mod.religion_of(conn, cid_)[0] == rid_:
                    a0, a1 = holy_day.office_window(d_)
                    if e_["arrive"] < a1 and e_["leave"] > a0:
                        tn += 1
        check("F1-4f in tonight's real plan no soul of the rite's faith sits in the taproom inside her window",
              tn == 0, f"{tn} of {n_pat} patrons")

        # ----- F1-5: walking into a townsman's house at 09:15 Sunday -------------------------
        W = WRITTEN[0]
        HW = HOME_OF[W]
        set_clock(9 * 60 + 15, SUN)
        L[W] = CH_ROOM
        presence_seed.seed_structure_presence(conn, HW, L, player_id=PID2, full=False)
        check("F1-5a 09:15 Sunday: entering a townsman's house leaves him in church",
              L.get(W) == CH_ROOM, str(L.get(W)))
        set_clock(9 * 60 + 15, MON)
        L[W] = CH_ROOM
        presence_seed.seed_structure_presence(conn, HW, L, player_id=PID2, full=False)
        check("F1-5b control: on a Monday the same soul out of place is put back in his house",
              L.get(W) in ROOMED[HW], str(L.get(W)))
        set_clock(9 * 60 + 15, SUN)
        for c_ in WRITTEN:
            L[c_] = ROOMED[HOME_OF[c_]][0]
        presence_seed.seed_structure_presence(conn, CH, L, player_id=PID2, full=False)
        found = [c_ for c_ in WRITTEN if L.get(c_) == CH_ROOM]
        check("F1-5c 09:15 Sunday: walking into the church after a load finds the written faithful in it",
              len(found) == len(WRITTEN), f"{len(found)}/{len(WRITTEN)}")
        set_clock(9 * 60 + 15, MON)
        for c_ in WRITTEN:
            L[c_] = ROOMED[HOME_OF[c_]][0]
        presence_seed.seed_structure_presence(conn, CH, L, player_id=PID2, full=False)
        check("F1-5d control: on a Monday nobody is found in the church",
              not [c_ for c_ in WRITTEN if L.get(c_) == CH_ROOM])

        # ----- F1-6: the street at the office hour -------------------------------------------
        _real_seed, _real_sweep = move_engine.seed_street, tick_engine._street_home_sweep
        thin_pool = [c for c in cath if c not in WRITTEN and c not in FIELD]
        T = next((c for c in thin_pool if act(c, 9 * 60 + 30, MON) == "About the streets"), None)
        if T is None:
            note("F1-6 SKIPPED: no Catholic soul about the streets at 09:30 on the Monday")
        else:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": T})
            move_engine.seed_street = lambda *a_, **k_: 0
            tick_engine._street_home_sweep = lambda *a_, **k_: 0
            # the street holds only this soul (the drawing budget must not be what hides her)
            crowd_saved = {c_: l_ for c_, l_ in list(L.items()) if l_ == TOWN and c_ != PID2}
            for c_ in crowd_saved:
                L.pop(c_, None)
            try:
                set_clock(9 * 60 + 30, MON)
                L[T] = TOWN
                painted_mon = {p_["id"] for p_ in world_api.world_settlement_life(TOWN)["people"]}
                set_clock(9 * 60 + 30, SUN)
                L[T] = TOWN
                painted_sun = {p_["id"] for p_ in world_api.world_settlement_life(TOWN)["people"]}
            finally:
                move_engine.seed_street, tick_engine._street_home_sweep = _real_seed, _real_sweep
                L.pop(T, None)
                L.update(crowd_saved)
            check("F1-6a control: on a Monday 09:30 that soul is painted in the street", T in painted_mon)
            check("F1-6a on Sunday 09:30 a thin soul whose schedule is the office is NOT painted in the street",
                  T not in painted_sun)
            # the sweep: the 09:00 boundary empties the street without waiting out the old period
            base = SUN.toordinal() * 1440
            tick_engine._STREET_SWEPT.clear()
            set_clock(8 * 60 + 55, SUN)
            L[T] = TOWN
            tick_engine._street_home_sweep(TOWN, L, set(), base + 8 * 60 + 55)
            at_gather = L.get(T)
            set_clock(9 * 60 + 1, SUN)
            tick_engine._street_home_sweep(TOWN, L, set(), base + 9 * 60 + 1)
            at_office = L.get(T)
            check("F1-6b 08:55 the faithful stand in the street (the gathering); the 09:01 sweep, ten-minute "
                  "period not yet run out, takes them home at the phase boundary",
                  at_gather == TOWN and at_office == HOME_OF[T], f"{at_gather} {at_office} home {HOME_OF[T]}")
            L.pop(T, None)
            check("F1-6c the boundary rule: 08:55->09:01 Sunday yes, 09:01->09:05 no, a Tuesday never",
                  tick_engine._holy_boundary_since(base + 535, base + 541)
                  and not tick_engine._holy_boundary_since(base + 541, base + 545)
                  and not tick_engine._holy_boundary_since(TUE.toordinal() * 1440 + 535,
                                                           TUE.toordinal() * 1440 + 541))

        # ----- F1-7: the caches --------------------------------------------------------------
        lay = {"seed": 1, "size": 100, "roads": [], "buildings": [
            {"x": 10, "z": 10, "w": 6, "l": 6, "name": "House", "angle": 0},
            {"x": 30, "z": 10, "w": 6, "l": 6, "name": "House", "angle": 0}]}
        p1 = street_crowd.plan_for("f1-plan-probe", lay)
        lay["buildings"][0]["structure_id"] = "s-linked"
        p2 = street_crowd.plan_for("f1-plan-probe", lay)
        check("F1-7a plan_for rebuilds when a slot is LINKED to a structure (same slot count): doors appear",
              p2 is not p1 and "s-linked" in p2.doors and "s-linked" not in p1.doors)
        cid_c = HOUSE_NODE["rel_catholic"]["id"]
        set_sub(cid_c, "Small House")
        none_now = holy_day.house_of(conn, TOWN, "rel_catholic")
        b_ = blob_of(cid_c)
        b_["charter_subcategory"], b_["faith"] = "Church", "rel_catholic"
        conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v", {"b": cid_c, "v": json.dumps(b_)})
        stale = holy_day.house_of(conn, TOWN, "rel_catholic")
        holy_day.forget(TOWN)
        fresh = holy_day.house_of(conn, TOWN, "rel_catholic")
        check("F1-7b a church raised after the first ask is found once the town is forgotten (and not before)",
              none_now is None and stale is None and fresh == HOUSE_NODE["rel_catholic"],
              f"{none_now} {stale} {fresh}")
        bare = next((r[0] for r in rows(
            "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")
            if not rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                        "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1", {"s": r[0]})), None)
        if bare:
            reads_n = {"n": 0}
            _real_rt = holy_day._read_town

            def _counting_rt(c_, s_):
                reads_n["n"] += 1
                return _real_rt(c_, s_)
            holy_day._read_town = _counting_rt
            try:
                holy_day.forget(bare)
                got = [holy_day.house_of(conn, bare, "rel_catholic", stamp=("d", 1)) for _ in range(50)]
                one_minute = reads_n["n"]
                holy_day.house_of(conn, bare, "rel_catholic", stamp=("d", 2))
                two_minutes = reads_n["n"]
                not_final = holy_day._HOUSE_MEMO[bare]["stamp"] is not None
            finally:
                holy_day._read_town = _real_rt
                holy_day.forget(bare)
            check("F1-7c an unraised town is 'not yet': 50 asks in one minute cost ONE read, the next minute asks "
                  "again, and the answer is never remembered for good",
                  all(g is None for g in got) and one_minute == 1 and two_minutes == 2 and not_final,
                  f"{one_minute} {two_minutes} {not_final}")
        else:
            note("F1-7c SKIPPED: every Settlement in this world already has structures")
        import inspect
        from db import generate_on_demand as god
        missing = [fn.__name__ for fn in (god.materialize_single_lot, god.materialize_missing_slots,
                                          god._materialize_structures)
                   if "_forget_holy(" not in inspect.getsource(fn)]
        calls_f = []
        _real_forget = holy_day.forget
        holy_day.forget = lambda sid=None: calls_f.append(sid)
        try:
            god._forget_holy("zz-town")
        finally:
            holy_day.forget = _real_forget
        check("F1-7d generate_on_demand forgets the town's houses where it creates or links a structure",
              not missing and calls_f == ["zz-town"], f"missing {missing} {calls_f}")
        holy_day.forget(TOWN)
finally:
    holy_day.day_of = _real_day_of
    sm._is_market_day = _real_market
    weather.weather_at = _real_weather_at
    sm._WET_MEMO.clear()
    holy_day.reset_memo()
    set_clock(ORIG_TIME, TODAY)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
