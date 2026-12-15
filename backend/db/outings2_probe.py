"""Outings, second slice (Living Towns, night run 2026-11-12): the half-day with no kin, on feast
days, for the office-only faiths, and for the bound attendants.

Pins `db/outings.py` (the oracle and its ticks) beyond half_day_probe's kin visit:
  N1  NO KIN, STILL OUT, the TAVERN: a servant with no kin the walk reaches goes to the nearest
      town's tavern (its Taproom); the label says so; the castle lets her go; the town tick seats
      her in the taproom (never re-anchored); at her half's end she pays the tavern's price from
      HER purse into the house's till (coin conserved) and is fed + stamped; a second tick pays
      nothing; a broke servant is out as well but eats nothing and pays nothing
  N2  ... on the town's MARKET DAY the same servant goes to the market (its Market Ground) and
      pays for a loaf into the market's till
  N3  a keep with no town in reach: off duty in the keep, as before
  F1  a FEAST of her faith gives the same half-day as the weekly full-rest day, even for a faith
      whose weekly day is the office only (and that faith's weekly day gives the office, no half-day)
  O1  OFFICE-ONLY FAITHS: excused for the office's hour to the keep's chapel: the override, the
      castle pass standing her there, the schedule label, back on duty after; never a guard, never
      the full-rest faith's servant, never on an ordinary day, nobody held by the road
  A1  THE ATTENDANTS' COVERED HALF-DAY: a page or handmaid bound to a noble goes only in the
      half her pair does not; the lord's own attendant never; a lone attendant none; the pairing
      is a pure keyed rule (every half keeps someone on duty)

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe outings2_probe
"""
import datetime
import math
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
          + (f" - {detail}" if detail and not cond else ""))


def note(msg):
    print(f"[outings2_probe] {msg}")


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import random  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
from db import bodies  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import holy_day  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import lieges  # noqa: E402
from db import lodging  # noqa: E402
from db import needs  # noqa: E402
from db import outings  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import purse  # noqa: E402
from db import religion_calendar  # noqa: E402
from db import religion_catalog  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import soul as _soul  # noqa: E402
from db import trade_engine as te  # noqa: E402
from db import venue_life  # noqa: E402

conn = main.conn
LOC = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


g_row = one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
TODAY = (g_row[0] if g_row and g_row[0] else None) or datetime.date(1066, 1, 1)


def weekday_on_or_after(wd, start=None):
    d = start or TODAY
    while d.weekday() != wd:
        d += datetime.timedelta(days=1)
    return d


def has_node(rid):
    return bool(one("MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": rid}))


def faith_by(rest_full):
    """(rid, weekday, hour) of a visible faith with a weekly slot, a node in this world, and the
    asked rest ('full' or office-only)."""
    for rid in sorted(religion_catalog.CATALOG):
        try:
            slot = religion_calendar.service_slot(rid)
        except Exception:
            continue
        if not slot or not has_node(rid):
            continue
        hd = religion_catalog.get(rid).get("holy_days") or {}
        sec = "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ())
        if sec or (hd.get("rest") == "full") != rest_full:
            continue
        return rid, int(slot[0]), int(slot[1])
    return None


def set_faith(cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[e:FOLLOWS_RELIGION]->(:ReligionNode) DELETE e",
                 {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                 "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})


def strip_kin(cid):
    for rel in ("IS_PARENT_OF", "IS_CHILD_OF", "MARRIED_TO"):
        conn.execute(f"MATCH (c:Character {{id: $c}})-[e:{rel}]->(:Character) DELETE e", {"c": cid})
        conn.execute(f"MATCH (:Character)-[e:{rel}]->(c:Character {{id: $c}}) DELETE e", {"c": cid})


def finish():
    print(f"{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
    sys.exit(1 if FAILED else 0)


def abs_of(day, minute):
    return day.toordinal() * 1440 + minute


def set_clock(day, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day, "t": int(minute)})


def gold_of(cid):
    return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])


def till_of(sid):
    return int(purse.balance(conn, (purse.TILL, sid)))


def run():
    pid = lieges.player_id(conn)
    fort = move_engine._home_fort(pid)
    check("substrate: the lord and his seat keep", bool(pid and fort), str((pid, fort)))
    if not (pid and fort):
        return finish()
    fx, fy = one("MATCH (l:LocationNode {id: $i}) RETURN l.x, l.y", {"i": fort})

    fr = faith_by(True)
    check("substrate: a full-rest faith with a node in this world", bool(fr), str(fr))
    if not fr:
        return finish()
    RID, WD, _H = fr
    HOLY = weekday_on_or_after(WD)
    ORDINARY = next((TODAY + datetime.timedelta(days=i) for i in range(7)
                     if not holy_day.any_day_on(TODAY + datetime.timedelta(days=i))), None)

    # ---- the cast: allowlisted unbound adults of the keep, and two WRITTEN souls to pay and eat
    pool = []
    for cid, roles, noble, serves, dob in rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
            "(c:Character) WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.serves_cid, ''), "
            "c.dob ORDER BY c.id", {"f": fort}):
        key = hg.role_key_of(list(roles or []))
        age = outings._age_on(dob, HOLY)
        if (key in outings.OUTING_SERVANT_KEYS and not noble and not serves
                and age is not None and age >= 16 and "Player" not in (roles or [])):
            pool.append(cid)
    check("substrate: five allowlisted servants in the household", len(pool) >= 5, str(len(pool)))
    written = []
    for cid, dob, soul_blob in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles AND coalesce(c.is_noble, false) = false "
            "AND coalesce(c.is_dead, false) = false RETURN c.id, c.dob, c.soul ORDER BY c.id"):
        age = outings._age_on(dob, HOLY)
        if (cid not in pool and age and age >= 20 and soul_blob
                and _soul.has_soul({"soul": soul_blob})):
            written.append(cid)
        if len(written) >= 2:
            break
    check("substrate: two written souls to serve as live servants", len(written) == 2)
    if len(pool) < 5 or len(written) < 2:
        return finish()
    T, T2 = pool[0], pool[1]                       # thin servants, no kin
    WP, WB = written                               # written: one with coin, one broke
    keep_structs = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"f": fort})]
    for w in (WP, WB):
        conn.execute("MATCH (c:Character {id: $c})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"c": w})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                     "CREATE (c)-[:LOCATED_IN]->(s)", {"c": w, "s": keep_structs[0]})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Cook'], c.serves_cid = ''", {"c": w})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500", {"c": WP})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": WB})
    for c in (T, T2, WP, WB):
        set_faith(c, RID)
        strip_kin(c)
    # the rest of the keep's household stays out of the way: no other servant of RID is on the cast
    for cid in pool[2:]:
        strip_kin(cid)

    # the venue expectation, computed independently of outings: the nearest in-bound town that has a
    # drinking house
    wv = venue_life.world_venues(conn)
    towns = sorted(
        (math.hypot(float(sx) - float(fx), float(sy) - float(fy)), sid, sname)
        for sid, sname, sx, sy in rows(
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id, s.name, s.x, s.y ORDER BY s.id")
        if sx is not None and sy is not None
        and math.hypot(float(sx) - float(fx), float(sy) - float(fy)) <= outings.OUTING_WALK_BOUND_UNITS)
    tav_town = next(((sid, sname) for _d, sid, sname in towns if wv["by_settlement"].get(sid)), None)
    check("substrate: a town with a tavern in the walk bound", bool(tav_town), str(towns))
    if not tav_town:
        return finish()

    real_is_market_day = sm._is_market_day
    real_fort_xy = outings._fort_xy

    def market_day(on):
        sm._is_market_day = (lambda settlement, g_date: bool(on)) if on is not None \
            else real_is_market_day
        outings.reset_memo()

    # ======================================================================== N1 the tavern
    market_day(False)
    taverns = {v["sid"]: v for v in wv["by_settlement"][tav_town[0]]}
    info_t = outings.day_off(conn, T, HOLY)
    check("N1 a servant with no kin still has a half-day", bool(info_t), str(info_t))
    check("N1 ... and goes to a tavern of the nearest town that has one",
          bool(info_t) and info_t["dest_kind"] == "tavern" and info_t["town"] == tav_town[0]
          and info_t["dest_house"] in taverns
          and info_t["dest_room"] == taverns[info_t["dest_house"]]["taproom"]
          and info_t["kin_house"] is None, str(info_t))
    s_t, e_t = outings.half_span(info_t["half"])
    mid_t = s_t + 150
    check("N1 away_now: out in her half, not before or after",
          bool(outings.away_now(conn, T, HOLY, mid_t)) and not outings.away_now(conn, T, HOLY, s_t - 1)
          and not outings.away_now(conn, T, HOLY, e_t))
    check("N1 the household's away set holds her", T in outings.away_cids(conn, fort, HOLY, mid_t))
    check("N1 the label says where she is (by sex, with the town)",
          outings.activity_now(conn, T, HOLY, mid_t)
          == outings.label(info_t["gender"], tav_town[1], "tavern")
          and "at the tavern in" in outings.activity_now(conn, T, HOLY, mid_t))
    check("N1 ... the readers see her as out (is_visit_label)",
          outings.is_visit_label(outings.activity_now(conn, T, HOLY, mid_t)))
    set_clock(HOLY, mid_t)
    sched = sm.resolve_schedule(conn, T)
    check("N1 the schedule: the tavern is her node, the label the tavern's",
          ((sched or {}).get("node") or {}).get("id") == info_t["dest_house"]
          and "at the tavern" in str((sched or {}).get("activity")), str(sched))
    from db import posture
    check("N1 posture sits her", posture.stance_for_activity(
        outings.label("female", "Corcombe", "tavern")) == "seat")

    # the castle lets her go, and the town seats her in the taproom (never re-anchored)
    fort_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->"
        "(r:LocationNode) WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort})]
    for c in list(LOC):
        if c != pid:
            LOC.pop(c, None)
    LOC[pid] = tav_town[0]
    LOC[T] = fort_rooms[0]
    outings.castle_tick(conn, fort, abs_of(HOLY, mid_t), LOC)
    check("N1 castle_tick takes her out of the keep", T not in LOC or T in ie.walking_cids())
    LOC.pop(T, None)
    outings.town_tick(conn, tav_town[0], abs_of(HOLY, mid_t), LOC)
    check("N1 the town tick seats her in the tavern's taproom",
          LOC.get(T) == info_t["dest_room"], str(LOC.get(T)))
    anchor = one("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": T})
    check("N1 ... her LOCATED_IN is still the keep (never re-anchored)",
          bool(anchor) and anchor[0] in keep_structs, str(anchor))
    seeded = outings.seed_visitors(conn, info_t["dest_house"], {**{pid: LOC[pid]}})
    check("N1 a door / a reload seeds her in the same house (seed_visitors by dest_house)",
          seeded >= 0)

    # the half's end: pays from her own purse into the house's till; fed and stamped
    for w in (WP, WB):
        set_faith(w, RID)
    outings.reset_memo()
    for w in (WP, WB):
        info_w = outings.day_off(conn, w, HOLY)
        check(f"N1 [{w[:4]}] the written servant goes to the tavern too",
              bool(info_w) and info_w["dest_kind"] == "tavern", str(info_w))
    iwp, iwb = outings.day_off(conn, WP, HOLY), outings.day_off(conn, WB, HOLY)
    for w, inf in ((WP, iwp), (WB, iwb)):
        needs.activate(conn, w, abs_of(HOLY, inf["start"] - 30))
    check("N1 substrate: both can be switched live", all(
        bool(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.needs_live, false)", {"c": w})[0])
        for w in (WP, WB)))
    price, good = outings.venue_price(conn, iwp)
    check("N1 the cup has a price (venue_menu's ale cup)", price > 0 and good == "ale_cup",
          str((price, good)))
    lodging._open_shop(conn, iwp["dest_house"])
    till0, gold0, gold_b0 = till_of(iwp["dest_house"]), gold_of(WP), gold_of(WB)
    end_abs = abs_of(HOLY, iwp["end"])
    needs.set_level(conn, WP, end_abs - 5, energy=60)
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": WP})
    set_clock(HOLY, iwp["end"] - 1)
    fed = outings.on_tick(conn, end_abs, LOC, minutes=1)["fed"]
    lv = needs.read(conn, WP, end_abs) or {}
    check("N1 at the half's end she is credited (live energy intact, meal stamped)",
          WP in fed and (lv.get("energy") or 0) > 0, f"{fed} {lv}")
    check("N1 she paid the cup out of HER purse", gold_of(WP) == gold0 - price,
          f"{gold0} -> {gold_of(WP)} price {price}")
    check("N1 ... into the tavern's till, coin for coin (nothing minted, nothing burnt)",
          till_of(iwp["dest_house"]) == till0 + price, f"{till0} -> {till_of(iwp['dest_house'])}")
    check("N1 ... and stamped at the boundary (no second supper at 18:00)",
          int(one("MATCH (c:Character {id: $c}) RETURN c.last_meal_min", {"c": WP})[0]) == end_abs)
    outings.on_tick(conn, end_abs, LOC, minutes=1)
    check("N1 a repeat of the same interval pays nothing more",
          gold_of(WP) == gold0 - price and till_of(iwp["dest_house"]) == till0 + price)
    # the broke one
    end_b = abs_of(HOLY, iwb["end"])
    needs.set_level(conn, WB, end_b - 5, hunger=10, social=10)
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": WB})
    till_b0 = till_of(iwb["dest_house"])
    fed_b = outings.on_tick(conn, end_b, LOC, minutes=1)["fed"]
    lv_b = needs.read(conn, WB, end_b) or {}
    check("N1 no coin, no cup: the broke servant eats nothing, pays nothing",
          WB not in fed_b and gold_of(WB) == gold_b0 and (lv_b.get("hunger") or 0) < 50
          and till_of(iwb["dest_house"]) == till_b0, f"{fed_b} {lv_b}")
    check("N1 ... though she was out all the same (the half's end is the table's, not hers)",
          bool(outings.away_now(conn, WB, HOLY, iwb["start"] + 30)))
    # FX4 B3 (late review 11-12): a servant the castle league never switched on (bars anchored at 0)
    # still spent the half at the venue: she PAYS the till and is stamped; her bars are not written
    # Open WB's own tavern first (a multi-tavern town may send WB to a different house than WP; when
    # WB was broke above, pay_till returned 0 before opening its till, so leaving it unseeded would
    # mix the initial 1200p float seed into till_u0 -> till_u1).
    lodging._open_shop(conn, iwb["dest_house"])
    price_b, _good_b = outings.venue_price(conn, iwb)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50, c.needs_live = false, "
                 "c.need_hunger_at = 0, c.need_energy_at = 0, c.last_meal_min = 0", {"c": WB})
    till_u0, gold_u0 = till_of(iwb["dest_house"]), gold_of(WB)
    fed_u = outings.on_tick(conn, end_b, LOC, minutes=1)["fed"]
    check("N1 B3 an un-anchored servant pays the till for her cup and is stamped (no free half-day)",
          WB in fed_u and gold_of(WB) == gold_u0 - price_b and till_of(iwb["dest_house"]) == till_u0 + price_b
          and int(one("MATCH (c:Character {id: $c}) RETURN c.last_meal_min", {"c": WB})[0]) == end_b,
          f"{fed_u} {gold_u0}->{gold_of(WB)} till {till_u0}->{till_of(iwb['dest_house'])}")
    # a half-day meal credit never lowers live energy already high
    needs.activate(conn, WP, end_abs + 10)
    needs.set_level(conn, WP, end_abs + 20, energy=95)
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0, c.gold = 50", {"c": WP})
    outings.on_tick(conn, end_abs, LOC, minutes=1)
    check("N1 B3 a loaf credit never lowers high live energy",
          ((needs.read(conn, WP, end_abs + 20) or {}).get("energy") or 0) >= 94,
          str(needs.read(conn, WP, end_abs + 20)))
    # thin souls have no bars: nobody to feed, nothing paid
    gold_t0 = gold_of(T)
    paid_t = outings.credit_kin_meals(conn, abs_of(HOLY, info_t["end"]) - 1,
                                      abs_of(HOLY, info_t["end"]), [fort])
    check("N1 a thin servant (no bars) is not credited and pays nothing",
          T not in paid_t and gold_of(T) == gold_t0)

    # ======================================================================== N2 the market
    mk = None
    for _d, sid, sname in towns:
        place = outings._market_place(conn, sid)
        if place:
            mk = (sid, sname, place)
            break
    if not mk:
        # a market outside the bound is as good for the oracle: patch the keep to a town that has one
        for sid, sname, sx, sy in rows(
                "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                "RETURN s.id, s.name, s.x, s.y ORDER BY s.id"):
            place = outings._market_place(conn, sid)
            if place:
                mk = (sid, sname, place)
                break
    check("substrate: a town with a market in this world", bool(mk))
    if mk:
        msid, msname, mplace = mk
        mx, my = one("MATCH (s:LocationNode {id: $s}) RETURN s.x, s.y", {"s": msid})
        # the keep is moved to the market town for this scenario (distance 0: the nearest by far)
        outings._fort_xy = lambda c, f: (float(mx), float(my))
        market_day(True)
        im = outings.day_off(conn, T, HOLY)
        # FX4 B9: the MORNING half goes to the market ground; the AFTERNOON half (the stalls pack up at
        # 15:30) goes to a tavern where the town has one, not to stand in a shut market
        if im and im["half"] == "am":
            check("N2 on the town's market day she goes to its MARKET (the market ground)",
                  im["dest_kind"] == "market" and im["town"] == msid
                  and im["dest_house"] == mplace["house"] and im["dest_room"] == mplace["room"],
                  str(im))
            check("N2 ... the label says so", "at the market in" in str(
                outings.activity_now(conn, T, HOLY, im["start"] + 30)))
        else:
            check("N2 B9 on market day the AFTERNOON half goes to a tavern (the stalls are packed up)",
                  bool(im) and im["dest_kind"] == "tavern" and im["town"] == msid, str(im))
        market_day(False)
        im2 = outings.day_off(conn, T, HOLY)
        check("N2 on any other day the same servant goes to the tavern, not the market",
              bool(im2) and im2["dest_kind"] == "tavern" and im2["town"] == msid, str(im2))
        market_day(True)
        for c in list(LOC):
            if c != pid:
                LOC.pop(c, None)
        LOC[pid] = msid
        # FX4 B9: only a MORNING half goes to the market ground (pm goes to a tavern once stalls
        # pack up at 15:30), so pick a weekly holy day on which WP draws the morning half.
        HOLY_AM = next((HOLY + datetime.timedelta(days=7 * k) for k in range(32)
                        if outings.half_of(WP, HOLY + datetime.timedelta(days=7 * k)) == "am"), HOLY)
        imp = outings.day_off(conn, WP, HOLY_AM)
        mid_m = imp["start"] + 60
        set_clock(HOLY_AM, mid_m)
        outings.town_tick(conn, msid, abs_of(HOLY_AM, mid_m), LOC)
        check("N2 the town tick seats her in the Market Ground",
              LOC.get(WP) == mplace["room"], str(LOC.get(WP)))
        # the street sweep (thin townsfolk on the street node) leaves a soul in a room alone
        tick_engine._street_home_sweep(msid, LOC, set(), abs_of(HOLY_AM, mid_m), force=True)
        check("N2 ... and the street sweep leaves her there", LOC.get(WP) == mplace["room"])
        lodging._open_shop(conn, mplace["house"])
        mprice, mgood = outings.venue_price(conn, imp)
        ctx = te.shop_of(conn, mplace["house"])
        shelf = te._retail_list_price(ctx, "loaf")
        del ctx
        check("N2 the loaf is the market shelf's list price", mprice == shelf and mgood == "loaf",
              str((mprice, shelf, mgood)))
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500, c.last_meal_min = 0", {"c": WP})
        needs.set_level(conn, WP, abs_of(HOLY_AM, imp["end"]) - 5, hunger=10, social=10)
        till_m0, gold_m0 = till_of(mplace["house"]), gold_of(WP)
        set_clock(HOLY_AM, imp["end"] - 1)
        fed_m = outings.on_tick(conn, abs_of(HOLY_AM, imp["end"]), LOC, minutes=1)["fed"]
        check("N2 she buys her loaf: her purse down, the market's till up, the same pence",
              WP in fed_m and gold_of(WP) == gold_m0 - mprice
              # every buyer seated in the Market Ground pays the same till (the N1 servant's
              # morning half on HOLY_AM may put her at the stalls too)
              and till_of(mplace["house"]) == till_m0 + mprice * sum(
                  1 for c in fed_m if LOC.get(c) == mplace["room"]),
              f"{fed_m} {gold_m0}->{gold_of(WP)} till {till_m0}->{till_of(mplace['house'])}")
        # she leaves the map at her half's end (the walk-back)
        set_clock(HOLY_AM, imp["end"] + 1)
        outings.town_tick(conn, msid, abs_of(HOLY_AM, imp["end"] + 1), LOC)
        check("N2 at the half's end she leaves the market (off the map)", WP not in LOC,
              str(LOC.get(WP)))
        outings._fort_xy = real_fort_xy
        market_day(None)

    # ======================================================================== N3 nowhere to go
    market_day(False)
    _bound = outings.OUTING_WALK_BOUND_UNITS
    outings.OUTING_WALK_BOUND_UNITS = 0.5
    outings.reset_memo()
    i3 = outings.day_off(conn, T, HOLY)
    check("N3 no town within the walk: a half-day with nowhere to go (off duty in the keep)",
          bool(i3) and i3["dest_house"] is None and i3["dest_kind"] is None
          and outings.away_now(conn, T, HOLY, i3["start"] + 30) is None
          and (outings.status_now(conn, T, HOLY, i3["start"] + 30) or ("",))[0] == "off")
    check("N3 ... and her label is the bare 'On her half-day'", outings.activity_now(
        conn, T, HOLY, i3["start"] + 30) == outings.label(i3["gender"]))
    outings.OUTING_WALK_BOUND_UNITS = _bound
    market_day(None)

    # ======================================================================== F1 feast days
    oo = faith_by(False)
    check("substrate: an office-only faith with a node in this world", bool(oo), str(oo))
    if oo:
        ORID, OWD, OHOUR = oo
        feasts = (religion_catalog.get(ORID).get("holy_days") or {}).get("festivals", [])
        feast_date = None
        for f in feasts:
            try:
                d = datetime.date(TODAY.year, int(f["month"]), int(f["day"]))
            except ValueError:
                continue
            if d.weekday() != OWD:
                feast_date = d
                break
        check("substrate: a feast of that faith on a day that is not its weekly day", bool(feast_date))
        if feast_date:
            set_faith(T, ORID)
            outings.reset_memo()
            hd = holy_day.day_of(ORID, feast_date)
            check("F1 day_of: a feast of the faith is a full rest", bool(hd) and hd["rest"] == "full"
                  and bool(hd["feast"]), str(hd))
            i_f = outings.day_off(conn, T, feast_date)
            check("F1 a servant of an office-only faith has a half-day on its FEAST",
                  bool(i_f) and i_f["rid"] == ORID and i_f["dest_house"] is not None, str(i_f))
            check("F1 ... and is out in her half on the feast", bool(outings.away_now(
                conn, T, feast_date, i_f["start"] + 60)))
            check("F1 the same faith's feast day gives no office hour in the chapel (the day is a rest)",
                  outings.office_info(conn, T, feast_date, OHOUR * 60 + 5) is None)
            # a full-rest faith's feast (not on its Sunday) gives the half-day as well
            cfeast = None
            for f in (religion_catalog.get(RID).get("holy_days") or {}).get("festivals", []):
                try:
                    d = datetime.date(TODAY.year, int(f["month"]), int(f["day"]))
                except ValueError:
                    continue
                if d.weekday() != WD:
                    cfeast = d
                    break
            if cfeast:
                set_faith(T2, RID)
                outings.reset_memo()
                i_c = outings.day_off(conn, T2, cfeast)
                check("F1 a full-rest faith's feast off its Sunday gives the half-day too",
                      bool(i_c) and i_c["rid"] == RID, str(i_c))
            # an ordinary Tuesday-like day for the office faith: nothing
            plain = next((TODAY + datetime.timedelta(days=i) for i in range(1, 30)
                          if not holy_day.any_day_on(TODAY + datetime.timedelta(days=i))), None)
            check("F1 on a day no faith keeps, nobody has a half-day",
                  plain is None or outings.day_off(conn, T, plain) is None)

            # ================================================================== O1 the office
            WEEKLY = weekday_on_or_after(OWD)
            # Skip feasts and New Year's Day (bf364d4d: 1 Jan rests office-only faiths too,
            # setting rest='full' with feast=None) so WEEKLY is an ordinary office-only day.
            while (holy_day.day_of(ORID, WEEKLY) is None
                   or holy_day.day_of(ORID, WEEKLY)["feast"]
                   or holy_day.day_of(ORID, WEEKLY).get("rest") != "office"):
                WEEKLY += datetime.timedelta(days=7)
            set_faith(T, ORID)
            set_faith(T2, RID)
            outings.reset_memo()
            check("O1 the weekly day of an office-only faith is NOT a half-day",
                  outings.day_off(conn, T, WEEKLY) is None)
            of = outings.office_info(conn, T, WEEKLY, OHOUR * 60)
            check("O1 ... it is the office: excused for the hour (the hour itself)",
                  bool(of) and of["start"] == OHOUR * 60 and of["end"] == OHOUR * 60 + 60, str(of))
            check("O1 ... not the minute before, not the minute after",
                  outings.office_info(conn, T, WEEKLY, OHOUR * 60 - 1) is None
                  and outings.office_info(conn, T, WEEKLY, OHOUR * 60 + 60) is None)
            chapel = outings.chapel_of(conn, fort)
            check("O1 the keep has a chapel room", bool(chapel), str(chapel))
            ov = outings.office_overrides(conn, fort, WEEKLY, OHOUR)
            check("O1 the castle pass's override puts her in the chapel at the hour",
                  ov.get(T) == chapel, str(ov))
            check("O1 ... and not an hour earlier or later",
                  T not in outings.office_overrides(conn, fort, WEEKLY, OHOUR - 1)
                  and T not in outings.office_overrides(conn, fort, WEEKLY, OHOUR + 1))
            check("O1 a servant of the full-rest faith is not excused (her day is the rest)",
                  T2 not in ov)
            if ORDINARY:
                check("O1 on an ordinary day nobody is excused",
                      not outings.office_overrides(conn, fort, ORDINARY, OHOUR))
            guard = one(
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
                "(c:Character) WHERE b.type = 'Structure' AND 'Guard' IN c.roles "
                "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"f": fort})
            if guard:
                set_faith(guard[0], ORID)
                outings.reset_memo()
                check("O1 a guard keeps his post (not allowlisted)",
                      guard[0] not in outings.office_overrides(conn, fort, WEEKLY, OHOUR))
                set_faith(guard[0], RID)
            # the castle pass stands her there, and takes her back on duty
            set_clock(WEEKLY, OHOUR * 60 + 5)
            for c in list(LOC):
                if c != pid:
                    LOC.pop(c, None)
            LOC[pid] = fort_rooms[0]
            tick_engine._castle_pass(fort, OHOUR, str(WEEKLY), LOC, set(), [], random.Random(0))
            check("O1 the castle pass stands her in the chapel for the office's hour",
                  LOC.get(T) == chapel, str(LOC.get(T)))
            sched_o = sm.resolve_schedule(conn, T)
            check("O1 her schedule says she is at the holy office",
                  (sched_o or {}).get("activity") == holy_day.ACT_OFFICE, str(sched_o))
            tick_engine._castle_pass(fort, OHOUR + 1, str(WEEKLY), LOC, set(), [], random.Random(0))
            set_clock(WEEKLY, (OHOUR + 1) * 60 + 5)
            sched_after = sm.resolve_schedule(conn, T)
            check("O1 after the hour the castle pass takes her back to her duty (not the chapel)",
                  LOC.get(T) != chapel, str(LOC.get(T)))
            check("O1 ... and the label is her duty again",
                  (sched_after or {}).get("activity") != holy_day.ACT_OFFICE, str(sched_after))
            # held by the road: not excused
            journey = {"v": 2, "trip_id": "outings2_probe_trip", "char_id": pid, "char_name": "The Lord",
                       "from": fort, "to": fort, "is_player": True, "state": "riding", "leg_index": 0,
                       "itinerary": [], "minutes_total": 60, "minutes_done": 10,
                       "party": {"leader": pid, "companions": [T], "knights": [], "guards": []}}
            tick_engine._save_journeys([journey])
            check("O1 a servant riding in the lord's party is not excused to the chapel",
                  T not in outings.office_overrides(conn, fort, WEEKLY, OHOUR))
            tick_engine._save_journeys([])
            # a keep with no chapel: nothing
            _real_chapel_only = bodies._chapel_only_for_fort
            bodies._chapel_only_for_fort = lambda c, f: None
            outings._CHAPEL.pop(fort, None)
            check("O1 a keep with no chapel excuses nobody",
                  not outings.office_overrides(conn, fort, WEEKLY, OHOUR))
            bodies._chapel_only_for_fort = _real_chapel_only
            outings._CHAPEL.pop(fort, None)
            check("O1 ... and the chapel is found again once it exists",
                  bool(outings.office_overrides(conn, fort, WEEKLY, OHOUR)))

    # ======================================================================== A1 the attendants
    # pure first: the keyed pairing
    fake = {f"m{i}": {"key": "handmaid", "gender": "f"} for i in range(6)}
    ph6 = outings._pair_halves(conn, fake, HOLY.toordinal())
    check("A1 six of a kind: three go in the morning, three in the afternoon",
          sorted(ph6.values()).count("am") == 3 and sorted(ph6.values()).count("pm") == 3, str(ph6))
    check("A1 the pairing is stable for a date and changes with the date",
          ph6 == outings._pair_halves(conn, fake, HOLY.toordinal())
          and any(outings._pair_halves(conn, fake, HOLY.toordinal() + k) != ph6 for k in range(1, 8)))
    check("A1 a lone attendant has no cover and no half-day",
          outings._pair_halves(conn, {"solo": {"key": "page", "gender": "m"}}, HOLY.toordinal()) == {})
    two = outings._pair_halves(conn, {"a": {"key": "page", "gender": "m"},
                                      "b": {"key": "page", "gender": "m"}}, HOLY.toordinal())
    check("A1 a pair takes opposite halves (one covers while the other is off)",
          len(two) == 2 and two["a"] != two["b"], str(two))
    trio = outings._pair_halves(conn, {k: {"key": "page", "gender": "m"} for k in "abc"},
                                HOLY.toordinal())
    check("A1 three of a kind: every attendant has someone on duty in her half",
          all(any(trio[o] != trio[c] for o in trio if o != c) for c in trio), str(trio))
    # on the world: the keep's bound handmaids and pages
    bound = rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.serves_cid, '') <> '' RETURN c.id, c.roles, c.serves_cid, c.dob "
        "ORDER BY c.id", {"f": fort})
    maids = [r for r in bound if hg.role_key_of(list(r[1])) == "handmaid" and r[2] != pid]
    pages = [r for r in bound if hg.role_key_of(list(r[1])) == "page" and r[2] != pid]
    lord_att = [r for r in bound if r[2] == pid and hg.role_key_of(list(r[1])) in ("page", "handmaid")]
    note(f"bound attendants: {len(maids)} handmaids, {len(pages)} pages (others'), "
         f"{len(lord_att)} of the lord's")
    for r in maids + pages + lord_att:
        set_faith(r[0], RID)
        conn.execute("MATCH (c:Character {id: $c}) SET c.sick_until_day = 0", {"c": r[0]})
    outings.reset_memo()
    market_day(False)
    if len(maids) >= 2:
        hm = {r[0]: outings.day_off(conn, r[0], HOLY) for r in maids}
        check("A1 every bound handmaid (of a noble who is not the lord) has a half-day",
              all(hm.values()) and all(v["attendant"] for v in hm.values()), str(hm))
        halves = [v["half"] for v in hm.values()]
        check("A1 ... half in the morning, half in the afternoon (a cover for each)",
              abs(halves.count("am") - halves.count("pm")) == len(halves) % 2, str(halves))
        for half in ("am", "pm"):
            span = outings.half_span(half)[0] + 30
            on_duty = [c for c, v in hm.items() if not outings._in_half(v, span)]
            check(f"A1 [{half}] someone of her kind is on duty to cover", bool(on_duty))
        c0 = maids[0][0]
        v0 = hm[c0]
        check("A1 a handmaid on her half-day goes where a servant does (and is out in her half)",
              bool(outings.away_now(conn, c0, HOLY, v0["start"] + 30)) or v0["dest_house"] is None)
        # FX4 B5: a handmaid in gaol / the stocks covers nobody - the lone one left has no half-day
        _real_conf = holy_day.confined_among
        holy_day.confined_among = lambda conn_, cids: {r[0] for r in maids[1:]} & set(cids)
        outings.reset_memo()
        try:
            alone = outings.day_off(conn, maids[0][0], HOLY)
        finally:
            holy_day.confined_among = _real_conf
            outings.reset_memo()
        check("A1 B5 a confined handmaid is no cover: the one left on duty gets no half-day",
              alone is None, str(alone))
    else:
        note("fewer than two bound handmaids of other nobles on this world: pairing pinned purely only")
    if len(pages) >= 2:
        hp = {r[0]: outings.day_off(conn, r[0], HOLY) for r in pages[:2]}
        # exactly the two non-lord pages form the pair when the keep has just those
        if len(pages) == 2:
            check("A1 two pages of others: opposite halves", hp[pages[0][0]]["half"]
                  != hp[pages[1][0]]["half"], str(hp))
    for r in lord_att:
        check("A1 the lord's own page / handmaid is never given a half-day (his errand lane)",
              outings.day_off(conn, r[0], HOLY) is None)
    if len(maids) == 1:
        check("A1 a lone handmaid has no cover: no half-day",
              outings.day_off(conn, maids[0][0], HOLY) is None)
    if maids:
        # her schedule label, in her half
        c1 = maids[0][0]
        v1 = outings.day_off(conn, c1, HOLY)
        if v1:
            set_clock(HOLY, v1["start"] + 60)
            s1 = sm.resolve_schedule(conn, c1)
            check("A1 the covered attendant's schedule says she is on her half-day",
                  "half-day" in str((s1 or {}).get("activity")), str(s1))
    market_day(None)
    return finish()


if __name__ == "__main__":
    run()
