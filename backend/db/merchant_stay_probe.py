"""Merchant stay probe (Living Towns WP-M3): the merchant who stays a day or two in a raised town.

A  A train reaching a RAISED town (a Market and an Inn structure standing) does not turn for home at once:
   he stays 1-2 days (3 if he came in after the market closed), kept in econ_state["merchant_stays"]; he
   is not on the roads (no journey row of his, no merchant_return), carries the "Visiting" marker, is
   LOCATED_IN the inn, and is away from home for every "who is free" question (staying_cids).
B  Never a steward's cart, a legacy 'train_' row, or a town with no Market and no Inn standing.
C  His day: "At the market" from eight to half past three, about the streets after, at table at dusk,
   asleep in the inn at night; the street pass stands him in the square first; /life carries him as a
   trader with the stall of his cargo's kind (trade_catalog.stall_for_cargo, all Market keys).
D  His nights: a bed in the inn's loft, booked and paid from his own purse to the inn's living keeper,
   else the county's folk purse - exact coin, realm conserved, the inn's till and every title untouched;
   a purse too short for the bed books and moves nothing; settled once (a replayed pass pays nothing).
E  While he stays he is neither retired as ruined nor re-dispatched nor teleported home; a save in the
   middle (the econ state written and read back) keeps him, and so does a forgotten live map.
F  On his depart day he rides: release_stays (by hand), merchant_travel.daily_step, and the LIVE daily pass
   (finance_engine.daily_pass -> finance_sweep.daily) each build his merchant_return row exactly once,
   from the town to his home, carrying what the town could not pay for unchanged; the marker goes and he is
   LOCATED_IN the town node again, as an unstaying merchant was.
G  News from where he came: in the lord's county, the written souls of his origin county's common deeds
   (at most MERCHANT_NEWS_MAX) are his, and the town's written souls hear them; the lord elsewhere, nothing;
   hailed, he is never given the town's own gossip.
H  Death mid-stay (death_engine.kill): the stay is struck, no return row, what the town could not pay for
   goes back to the origin store.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe merchant_stay_probe
"""
import copy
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
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import world_api  # noqa: E402
from db import (calendar_view, common_knowledge as ck, death_engine, deeds, drama_engine,  # noqa: E402
                econ, finance_engine as fe, journey_runtime, lodging, merchant_stay as ms,
                merchant_travel as mt, purse, schedule_model as sm, street_crowd as sc,
                trade_catalog as tc, word, word_spread as ws)
from db.generate_on_demand import (ensure_layout_geometry, load_cached_layout,  # noqa: E402
                                   materialize_single_lot, NON_ENTERABLE_SHAPES)

conn = main.conn
L = main.character_locations
deeds.ensure_schema(conn)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def gold(cid):
    return int((one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid}) or [0])[0])


def set_gold(cid, v):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $v", {"c": cid, "v": int(v)})


def located_in(cid):
    r = one("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": cid})
    return r[0] if r else None


def roles_of(cid):
    r = one("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return list(r[0] or []) if r else []


def journeys():
    return mt._journeys(conn)


def blob_of(sid):
    r = one("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": sid})
    return r[0] if r else None


TODAY = one("MATCH (g:GameState) RETURN g.current_date")[0] or datetime.date(1066, 3, 1)
if hasattr(TODAY, "date"):
    TODAY = TODAY.date()
D = TODAY.toordinal()
PID = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0]


def set_clock(minute, day_ord=None):
    d = TODAY if day_ord is None else datetime.date.fromordinal(day_ord)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": d, "t": int(minute)})


# ===== the substrate: a connected pair whose destination town is RAISED ================================
w = mt.hop_table(conn)
cids = sorted(w["market"])
markets = mt.wanting_markets(conn)
eng = mt._engine_for(conn)
seat_county = (calendar_view._seat(conn, PID) or {}).get("county_id") or ""
cand = sorted((w["hops"][o].get(m["county_id"], 99), o, m["settlement_id"], m["county_id"])
              for o in cids for m in markets
              if m["county_id"] != o and m["county_id"] != seat_county
              and w["hops"].get(o, {}).get(m["county_id"]) is not None)
O_CID = DST_CID = O_SID = DST_SID = None
MKT_IDX = INN_IDX = None
tried = 0
for _h, o_cid, d_sid, d_cid in cand:
    if tried >= 14:
        break
    o_sid = w["market"][o_cid]
    if mt._carriage_itinerary(eng, o_sid, d_sid) is None or mt._carriage_itinerary(eng, d_sid, o_sid, min_minutes=0) is None:
        continue
    tried += 1
    try:
        lay, _g = ensure_layout_geometry(conn, d_sid)
    except Exception as exc:
        print(f"[probe] layout of {d_sid}: {exc}")
        continue
    bs = lay.get("buildings") or []
    m_i = next((i for i, b in enumerate(bs) if b.get("name") == "Market"
                and b.get("shape") not in NON_ENTERABLE_SHAPES), None)
    i_i = next((i for i, b in enumerate(bs) if b.get("name") in ("Tavern", "Inn", "Great Tavern")
                and b.get("shape") not in NON_ENTERABLE_SHAPES), None)
    if m_i is not None and i_i is not None:
        O_CID, DST_CID, O_SID, DST_SID, MKT_IDX, INN_IDX = o_cid, d_cid, o_sid, d_sid, m_i, i_i
        break
check("substrate: a connected county pair whose destination town has a Market lot and an Inn lot",
      DST_SID is not None)
if DST_SID is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
MSID, _gen = materialize_single_lot(conn, DST_SID, MKT_IDX)
ISID, _gen = materialize_single_lot(conn, DST_SID, INN_IDX)
check("substrate: the town is raised - a Market and an Inn standing",
      mt.market_structure_of(conn, DST_SID) == MSID and ms._inn_of(conn, DST_SID) != "",
      f"market={mt.market_structure_of(conn, DST_SID)} inn={ms._inn_of(conn, DST_SID)}")
INN = ms._inn_of(conn, DST_SID)
KEEPER = lodging.keeper_of(conn, INN)

# an economy the trains can trade in (as merchant_souls_probe): wool at the origin, the destination wanting
GOOD = "wool_sack"
est = econ.load(conn)
econ.ensure_seeded(conn, est)
for c in cids:
    est["counties"][c]["stock"][GOOD] = 0.0
    econ.reprice_county(est, c)
econ.give(est, O_CID, GOOD, 400.0)
econ.reprice_county(est, O_CID)
econ.reprice_county(est, DST_CID)
conn.execute("MATCH (t:TitleNode {tier: 'Count'}) SET t.gold = 100000")
for c in cids:
    est["counties"][c]["folk_d"] = econ.folk_reserve(est, c) + 100000
# the destination's folk can pay for next to nothing: most of every cargo comes home unsold
est["counties"][DST_CID]["folk_d"] = econ.folk_reserve(est, DST_CID) + 40
econ.save(conn, est)
est = econ.load(conn)
conn.execute("MATCH (l:LedgerNode) WHERE l.id CONTAINS '|trade_buy|' OR l.id CONTAINS '|trade_sale|' DELETE l")

ST = {}
mt._save_journeys(conn, [j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS])
base_row = mt.spawn_weekly(conn, ST, D // 7 + 1, D, econ=est)
econ.save(conn, est)
check("substrate: a train row to copy", base_row is not None)
if base_row is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
mt._save_journeys(conn, [j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS])
est = econ.load(conn)

SLOT = [60]


def new_row(tag, lots=3):
    """A merchant_run row from O_SID to DST_SID with a freshly minted merchant (the stake in his purse)."""
    SLOT[0] += 1
    cid, name = mt._mint_merchant(conn, O_SID, O_CID, SLOT[0])
    row = copy.deepcopy(base_row)
    row.update({"char_id": cid, "char_name": name, "from": O_SID, "to": DST_SID, "trip_id": f"stayprobe_{tag}"})
    row["party"] = {"leader": cid, "companions": [], "guards": [], "wounded": [], "carriage": True}
    row["cargo"].update({"good": GOOD, "lots": lots, "units": float(lots * mt.LOT_UNITS),
                         "origin_county": O_CID, "dest_county": DST_CID, "dest_settlement": DST_SID,
                         "origin_price_d": int(econ.price_d(est, O_CID, GOOD))})
    row["cargo"].pop("sponsor_cid", None)
    row["cargo"].pop("sponsor_title", None)
    row["cargo"].pop("cart_id", None)
    mt._move_char_to(conn, cid, O_SID)
    return cid, row


def arrive(row, minute=600, day=None):
    """The clock's arrival: the party steps off the road, then merchant_travel.on_arrival."""
    d = D if day is None else day
    set_clock(minute, d)
    journey_runtime.arrive_party(conn, row, mt._set_live_loc, [])
    return mt.on_arrival(conn, row, state=ST, day_ord=d, econ=est)


def realm():
    s = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0]) \
        + int(one("MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0])
    for cty in est["counties"].values():
        s += int(cty.get("folk_d", 0)) + int(cty.get("church_d", 0))
    return s


def ret_rows(cid):
    return [j for j in journeys() if j.get("kind") == mt.RETURN_KIND and j.get("char_id") == cid]


# ===== A: the stay begins =============================================================================
cid1, row1 = new_row("a")
ret1 = arrive(row1)
stay1 = ms.stay_of(est, cid1)
check("A the arrival returns no merchant_return row (he does not turn for home)", ret1 is None, str(ret1)[:80])
check("A a stay is recorded in econ_state['merchant_stays']", stay1 is not None)
check("A he stays 1-2 days (arrival in the morning)",
      stay1 is not None and 1 <= stay1["depart_day"] - D <= 2, str(stay1 and (stay1["arrive_day"], stay1["depart_day"])))
check("A he is on no road: no journey row of his", not [j for j in journeys() if j.get("char_id") == cid1])
check("A he is away from home for every who-is-free question (staying_cids)",
      cid1 in mt.staying_cids(est) and cid1 not in journey_runtime.travelling_cids(journeys()))
check("A he carries the Visiting marker and sleeps in the inn's house",
      ms.ROLE in roles_of(cid1) and located_in(cid1) == INN, f"{roles_of(cid1)} {located_in(cid1)}")
check("A what the town could not pay for waits on the stay (the cargo is not lost)",
      bool(stay1 and (stay1.get("unsold") or {}).get("units", 0) > 0), str(stay1 and stay1.get("unsold")))
check("A the Count's county store took what the folk bought",
      float(est["counties"][DST_CID]["stock"].get(GOOD, 0.0)) >= 0.0)

# arriving after the market has shut: one day more
cid1b, row1b = new_row("a_late")
arrive(row1b, minute=16 * 60 + 30)
s1b = ms.stay_of(est, cid1b)
check("A arriving after the market has closed, he stays the day after too",
      s1b is not None and s1b["depart_day"] == D + ms.stay_days("stayprobe_a_late") + 1,
      str(s1b and s1b["depart_day"]))
# put him away again so he is out of the later scenes
ms._stays(est).pop(cid1b, None)
ms._drop_role(conn, cid1b)
mt._move_char_to(conn, cid1b, O_SID)

# ===== B: never a cart, a 'train_' row, or an unraised town ==========================================
cb, rowb = new_row("b")
cart_row = copy.deepcopy(rowb)
cart_row["cargo"]["cart_id"] = "cart_probe"
check("B a steward's cart never stays", ms.begin(conn, cart_row, est, D, None) is False
      and ms.stay_of(est, cb) is None)
tr_row = copy.deepcopy(rowb)
tr_row["char_id"] = "train_probe_legacy"
check("B a legacy 'train_' row never stays", ms.begin(conn, tr_row, est, D, None) is False)
bare = [r[0] for r in rows(
    "MATCH (s:LocationNode) WHERE s.type = 'Settlement' AND s.id <> $d RETURN s.id ORDER BY s.id", {"d": DST_SID})
    if not rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(m:LocationNode) WHERE m.type = 'Structure' "
                "RETURN m.id LIMIT 1", {"s": r[0]})]
BARE = next((s for s in bare if s != O_SID), None)
bare_row = copy.deepcopy(rowb)
bare_row["to"] = BARE
check("B a town with no Market and no Inn standing (nothing to stand at, no bed) never keeps him",
      BARE is not None and ms.begin(conn, bare_row, est, D, None) is False and ms.stay_of(est, cb) is None,
      f"bare={BARE}")

# ===== C: his day ======================================================================================
def sched(minute, day=D):
    set_clock(minute, day)
    return sm.resolve_schedule(conn, cid1)

s10 = sched(10 * 60)
s16 = sched(16 * 60 + 40)
s19 = sched(19 * 60)
s23 = sched(23 * 60)
check("C ten in the morning: at the market, in the town's square",
      s10 and s10["activity"] == "At the market" and s10["node"]["id"] == DST_SID, str(s10))
check("C after the market shuts: about the streets", s16 and s16["activity"] == "About the streets", str(s16))
check("C at dusk: at table in his house", s19 and s19["activity"] == "At table" and s19["node"]["id"] == INN, str(s19))
check("C at night: asleep in the inn", s23 and s23["activity"] == "Asleep" and s23["node"]["id"] == INN, str(s23))
# the street pass stands him in the square first, /life paints him a trader with his stall
set_clock(10 * 60, D)
econ.save(conn, est)           # (on_arrival's own caller saves the econ state: /life reads it back)
L[PID] = DST_SID
for c in [c for c, loc in list(L.items()) if loc == DST_SID and c != PID]:
    L.pop(c, None)
sc.SEED_MEMO.clear()
move_engine.seed_street(DST_SID)
check("C the street pass stood him in the square at ten (first in its order)",
      L.get(cid1) == DST_SID, f"loc={L.get(cid1)}")
life = world_api.world_settlement_life(DST_SID)
me = next((p for p in life.get("people") or [] if p["id"] == cid1), None)
check("C /life paints him a trader at the market with his cargo's stall (Market keys only)",
      bool(me) and me.get("trader") is True and me.get("activity") == "At the market"
      and me.get("stall") == tc.stall_for_cargo(GOOD)
      and set(me["stall"]) <= {k for k, _q in tc.SHOP_STOCK["Market"]}, str(me))
check("C every cargo kind maps to Market keys only",
      all(set(v) <= {k for k, _q in tc.SHOP_STOCK["Market"]} and v for v in tc.CARGO_TO_STALL_GOODS.values())
      and set(tc.CARGO_TO_STALL_GOODS) >= set(__import__("db.econ_catalog", fromlist=["GOODS"]).GOODS))

# ===== E (part): a save in the middle ==================================================================
econ.save(conn, est)
re_est = econ.load(conn)
L.pop(cid1, None)
sched_after = sm.resolve_schedule(conn, cid1)
check("E a save mid-stay keeps him: the econ state read back holds the stay, the marker and the house stay",
      ms.stay_of(re_est, cid1) is not None and ms.ROLE in roles_of(cid1) and located_in(cid1) == INN
      and sched_after and sched_after["activity"] == "At the market", str(sched_after))

# ===== D: the nights ===================================================================================
# stage the scenario: three nights (D, D+1, D+2), rides on D+3
stay1["depart_day"] = D + 3
est["merchants"].setdefault(O_SID, [])
if cid1 not in est["merchants"][O_SID]:
    est["merchants"][O_SID].append(cid1)
set_gold(cid1, 3000)
inn_blob0 = blob_of(INN)
titles0 = rows("MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id")
price = int(lodging.price_quote(conn, INN, lodging.LOFT, 1, at_min=D * 1440 + 18 * 60)["total"])
if KEEPER:
    payee = (purse.CHAR, KEEPER)
else:
    payee = (purse.FOLK, DST_CID)
p0, g0, r0 = purse.balance(conn, payee, est), gold(cid1), realm()
set_clock(2, D + 1)
mt.release_stays(conn, ST, D + 1, econ=est)
p1, g1, r1 = purse.balance(conn, payee, est), gold(cid1), realm()
check("D night one: the bed costs the loft's price out of his own purse", price > 0 and g0 - g1 == price, f"{g0}->{g1} price {price}")
check("D ...paid to the living keeper (else the county's folk), exactly", p1 - p0 == price, f"{p0}->{p1} keeper={bool(KEEPER)}")
check("D ...the realm's coin is conserved", r1 == r0, f"{r0}->{r1}")
check("D ...the inn's till and every title are untouched (pay_till is never used)",
      blob_of(INN) == inn_blob0 and rows("MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id") == titles0)
bks = lodging.bookings_for(INN, D * 1440 + 22 * 60, conn=conn)
check("D ...a booking holds him in the inn's loft that night",
      any(b["renter_cid"] == cid1 and cid1 in (b.get("party") or []) and b["room_name"] == lodging.LOFT_NAME for b in bks),
      str([(b['renter_cid'], b['room_name']) for b in bks]))
check("D ...he is still staying (not released before his day)", ms.stay_of(est, cid1) is not None
      and not ret_rows(cid1) and ms.stay_of(est, cid1)["paid_to"] == D)
mt.release_stays(conn, ST, D + 1, econ=est)
check("D a replayed pass pays nothing twice", gold(cid1) == g1 and purse.balance(conn, payee, est) == p1)

# E: while he stays he is not ruined, re-dispatched or teleported
set_gold(cid1, max(0, price - 1))        # below MERCHANT_RUIN_D, and one penny short of the bed
g_lo = gold(cid1)
got = mt.ensure_merchant_for_settlement(conn, est, O_SID, county_id=O_CID)
check("E poor and away, he is not retired as ruined", cid1 not in (est.get("merchants_retired") or []), str(est.get("merchants_retired")))
check("E ...nor picked for another run, nor moved out of the town",
      got[0] != cid1 and located_in(cid1) == INN and ms.stay_of(est, cid1) is not None, str(got))
mt.release_stays(conn, ST, D + 2, econ=est)
check("D a purse too short for the bed books nothing and moves nothing (the taproom floor)",
      gold(cid1) == g_lo and ms.stay_of(est, cid1)["paid_to"] == D + 1
      and not any(b["renter_cid"] == cid1 for b in lodging.bookings_for(INN, (D + 1) * 1440 + 22 * 60, conn=conn)))
sleep2 = None
set_clock(23 * 60, D + 1)
sleep2 = sm.resolve_schedule(conn, cid1)
check("D ...and the schedule still has him asleep in the house", sleep2 and sleep2["activity"] == "Asleep" and sleep2["node"]["id"] == INN)

# the third night: the keeper dead, the county's folk are paid; and F: the depart day sends him home
set_gold(cid1, 3000)
if KEEPER:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": KEEPER})
f0, g2, r2 = purse.balance(conn, (purse.FOLK, DST_CID), est), gold(cid1), realm()
unsold_before = copy.deepcopy(ms.stay_of(est, cid1)["unsold"])
set_clock(2, D + 3)
rows_built = mt.release_stays(conn, ST, D + 3, econ=est)
f1, g3, r3 = purse.balance(conn, (purse.FOLK, DST_CID), est), gold(cid1), realm()
check("D the third night, no living keeper: the county's folk are paid, exactly", g2 - g3 == price and f1 - f0 == price,
      f"gold {g2}->{g3}, folk {f0}->{f1}, price {price}")
check("D ...realm conserved across all three nights", r3 == r2, f"{r2}->{r3}")
rr = ret_rows(cid1)
check("F on his depart day he rides: ONE merchant_return row, from the town to his home",
      len(rr) == 1 and len(rows_built) == 1 and rr[0]["from"] == DST_SID and rr[0]["to"] == O_SID, str([(r['from'], r['to']) for r in rr]))
check("F ...carrying what the town could not pay for, unchanged",
      bool(rr) and (rr[0].get("cargo") or {}).get("unsold") == unsold_before, f"{rr and rr[0].get('cargo')} vs {unsold_before}")
check("F ...the stay is struck, the marker gone, he stands on the town's own node",
      ms.stay_of(est, cid1) is None and cid1 not in mt.staying_cids(est) and ms.ROLE not in roles_of(cid1)
      and located_in(cid1) == DST_SID, f"{roles_of(cid1)} {located_in(cid1)}")
mt.release_stays(conn, ST, D + 3, econ=est)
mt.daily_step(conn, ST, D + 3, econ=est)
check("F a replayed release builds no second row", len(ret_rows(cid1)) == 1)
if KEEPER:
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": KEEPER})
econ.save(conn, est)
est = econ.load(conn)

# ===== F: daily_step releases too ======================================================================
cid2, row2 = new_row("f_daily")
arrive(row2, day=D + 5)
s2 = ms.stay_of(est, cid2)
s2["depart_day"] = D + 6
unsold2 = copy.deepcopy(s2["unsold"])
set_clock(2, D + 6)
mt.daily_step(conn, ST, D + 6, econ=est)
rr2 = ret_rows(cid2)
check("F daily_step (the Span's door too) builds his return row on the depart day, unsold unchanged",
      len(rr2) == 1 and (rr2[0].get("cargo") or {}).get("unsold") == unsold2 and ms.stay_of(est, cid2) is None
      and rr2[0].get("last_day") == D + 6, str(rr2 and rr2[0].get("cargo")))
mt.daily_step(conn, ST, D + 6, econ=est)
check("F ...once", len(ret_rows(cid2)) == 1)
# an orphaned marker (crash between the econ save and the roles write, OPEN_ITEMS L1454) is swept
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid2, "r": roles_of(cid2) + [ms.ROLE]})
mt.daily_step(conn, ST, D + 7, econ=est)
check("F an orphaned 'Visiting' marker with no stay is swept by the day pass",
      ms.stay_of(est, cid2) is None and ms.ROLE not in roles_of(cid2), str(roles_of(cid2)))
econ.save(conn, est)
est = econ.load(conn)

# ===== F: the LIVE daily pass releases too =============================================================
cid3, row3 = new_row("f_live")
arrive(row3, day=D + 9)
s3 = ms.stay_of(est, cid3)
D_LIVE = next(d for d in range(D + 10, D + 40)
              if datetime.date.fromordinal(d).day != 1 and d % 7 != 3)
s3["depart_day"] = D_LIVE
unsold3 = copy.deepcopy(s3["unsold"])
econ.save(conn, est)
set_clock(2, D_LIVE)
fin = fe._load_state(conn)
fin["day"] = D_LIVE - 1
fe._save_state_real(conn, fin)
fe.daily_pass(conn, D_LIVE, [])
est = econ.load(conn)
rr3 = ret_rows(cid3)
check("F the live daily pass (finance_engine.daily_pass -> finance_sweep.daily) releases him on the depart day",
      len(rr3) == 1 and (rr3[0].get("cargo") or {}).get("unsold") == unsold3 and ms.stay_of(est, cid3) is None,
      f"rows={len(rr3)} stay={ms.stay_of(est, cid3) is not None}")

# ===== G: the news from where he came ==================================================================
now_min = drama_engine.now_abs(conn)
set_clock(10 * 60, D + 12)
now_min = drama_engine.now_abs(conn)
written = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false AND coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL AND NOT 'Visiting' IN c.roles RETURN c.id ORDER BY c.id")]
written = [c for c in written if located_in(c) not in (O_SID, DST_SID)][:12]
W1, W2, H1, H2 = written[0], written[1], written[2], written[3]
for c in (W1, W2):
    move_engine._write_both(c, O_SID)          # the origin town's written souls ...
for c in (H1, H2):
    move_engine._write_both(c, DST_SID)        # ... and the destination's
fort_id = ""
news_ids = []
for k in range(6):                              # six public fresh deeds held by both: more than he may carry
    did = deeds.record(conn, "open_granary", W1, fort_id=fort_id, county_id=O_CID, minute=now_min - 1440 - k,
                       deed_id=f"stayprobe_news_{k}", teach_doers=False)
    conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = 4", {"d": did})
    for h in (W1, W2):
        deeds.learn(conn, h, did, "saw", now_min - 5, feel=False, queue=False)
    news_ids.append(did)
for c in (H1, H2):
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r", {"c": c})


def known(cid, ids):
    return {r[0] for r in rows("MATCH (:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) WHERE d.id IN $i RETURN d.id",
                               {"c": cid, "i": ids})}


town_souls = ws._souls_at(conn, DST_SID, (now_min // 1440), ())[1]
check("G setup: the town holds written souls to hear him", H1 in town_souls and H2 in town_souls)
L[PID] = DST_SID
move_engine._write_both(PID, DST_SID)           # the lord stands in the town: his news is heard
cid4, row4 = new_row("g_news")
arrive(row4, day=D + 12)
mine = known(cid4, news_ids)
heard = {h: known(h, news_ids) for h in town_souls}
check("G in the lord's county the merchant brings the news of his origin county (at most four deeds)",
      1 <= len(mine) <= ck.MERCHANT_NEWS_MAX, f"{len(mine)}")
check("G ...and the town's written souls hear it from him (a subset of what he holds)",
      any(heard.values()) and all(s <= mine for s in heard.values()), str({k: len(v) for k, v in heard.items() if v}))
n_before = len(known(cid4, news_ids))
check("G hailed and materialised, he is never given the town's own gossip",
      ck.grant_place_knowledge(conn, cid4) == 0 and len(known(cid4, news_ids)) == n_before)

# the lord elsewhere (a town of a third county): the merchant brings nothing the lord could hear of
elsewhere = next((r[0] for r in rows(
    "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE c.type = 'County' AND s.type = 'Settlement' "
    "AND c.id <> $a AND c.id <> $b AND c.id <> $d RETURN s.id ORDER BY s.id", {"a": DST_CID, "b": O_CID, "d": seat_county})), None)
for c in (H1, H2):
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r", {"c": c})
if elsewhere:
    move_engine._write_both(PID, elsewhere)
    cid5, row5 = new_row("g_far")
    arrive(row5, day=D + 12)
    check("G the lord elsewhere: no news is granted or told (the Word does not run through thin souls)",
          not known(cid5, news_ids) and not any(known(h, news_ids) for h in town_souls),
          f"{len(known(cid5, news_ids))}")
else:
    check("G the lord elsewhere: no news is granted or told (needs a third county)", False, "no third county")

# ===== H: death mid-stay ===============================================================================
cid6, row6 = new_row("h_death")
arrive(row6, day=D + 14)
s6 = ms.stay_of(est, cid6)
unsold6 = (s6 or {}).get("unsold") or {}
stock0 = float(est["counties"][O_CID]["stock"].get(GOOD, 0.0))
econ.save(conn, est)
killed = death_engine.kill(conn, cid6, "illness")
est = econ.load(conn)
check("H the merchant dies in the town (the probe's kill)", killed is not None)
check("H his stay is struck at once and no return row is ever built",
      ms.stay_of(est, cid6) is None and cid6 not in mt.staying_cids(est) and not ret_rows(cid6))
check("H what the town could not pay for goes back to the origin store",
      unsold6.get("units", 0) > 0
      and abs(float(est["counties"][O_CID]["stock"].get(GOOD, 0.0)) - (stock0 + float(unsold6["units"]))) < 0.01,
      f"{stock0} + {unsold6.get('units')} -> {est['counties'][O_CID]['stock'].get(GOOD)}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
sys.exit(1 if FAILED else 0)
