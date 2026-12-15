"""
Trains probe — Commodities v3 (P4a): merchant trains, real merchant souls,
county store cargo, road movement, and rider fog (db/merchant_travel.py).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe trains_probe
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import tick_engine     # noqa: E402
from db import (econ, econ_catalog as ec, journey_runtime, justice_engine,  # noqa: E402
                merchant_travel as mt, name_knowledge, rider_fog, tolls)
from db import probe_fixtures  # noqa: E402
from db import trade_catalog as tc   # noqa: E402
from db import trade_engine as te    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


conn = main.conn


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


def journeys():
    return tick_engine._load_journeys()


def trains():
    return [j for j in journeys() if j.get("kind") == mt.KIND]


def drop_trains():
    tick_engine._save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS])
    # a dropped train's purchase is struck from the book too, or the next train of the same id
    # (same origin, same day - only a probe drops a live train) would read as a replay
    conn.execute("MATCH (l:LedgerNode) WHERE l.id CONTAINS '|trade_buy|' OR l.id CONTAINS '|trade_sale|' DELETE l")


def put_trains(rows_):
    tick_engine._save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + rows_)


def make_structure(sid, settlement, subcat="Market"):
    conn.execute(
        "CREATE (n:LocationNode {id: $id, name: $nm, type: 'Structure', polygon: '', "
        "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
        {"id": sid, "nm": f"Probe {subcat}",
         "b": json.dumps({"charter_subcategory": subcat, "parent_settlement_id": settlement})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (m:LocationNode {id: $m}) "
                 "CREATE (s)-[:CONTAINS]->(m)", {"s": settlement, "m": sid})


def make_char(cid, name, roles, gold_=0, **extra):
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $n, gold: $g, roles: $r})",
                 {"id": cid, "n": name, "g": gold_, "r": roles})
    if extra.get("outlawed"):
        conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = true", {"id": cid})


pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
D = tick_engine._game_clock()[0].toordinal()
W = D // 7

# Ensure econ_state is seeded and give a few counties distinct surplus goods so
# produce_of_county (econ.surplus_goods) reflects varied surpluses across the realm.
est = econ.load(conn)
econ.ensure_seeded(conn, est)

# ---------------------------------------------------------------------------
# 1. The map: hop table, produce, wants
# ---------------------------------------------------------------------------
w1 = mt.hop_table(conn)
w2 = mt.hop_table(conn)
check("the hop table is built once and cached", w1 is w2 and w1["builds"] == 1,
      f"builds={w1['builds']}")
check("every county with a Settlement has a market settlement",
      len(w1["market"]) >= 10 and all(s in w1["settlement_county"] for s in w1["market"].values()))
reach = [(a, b, h) for a, d in w1["hops"].items() for b, h in d.items()]
check("county hop counts are positive ints between distinct counties",
      bool(reach) and all(isinstance(h, int) and h >= 1 and a != b for a, b, h in reach))
check("hops are symmetric", all(w1["hops"].get(b, {}).get(a) == h for a, b, h in reach[:200]))

bulk = sorted(ec.GOODS)
cids = sorted(w1["market"])
if len(cids) >= 3:
    econ.give(est, cids[0], "wool_sack", 200.0)
    econ.give(est, cids[1], "timber_load", 200.0)
    econ.give(est, cids[2], "salt_sack", 200.0)
    econ.save(conn, est)

prod = {c: mt.produce_of_county(conn, c) for c in cids}
check("produce is a subset of the catalog goods, sorted",
      all(set(p) <= set(bulk) and p == sorted(p) for p in prod.values()))
check("the world has surplus of more than one kind of good",
      len({g for p in prod.values() for g in p}) >= 3)

no_ore = next((c for c in cids if "ore_load" not in prod[c]), cids[0])
est = econ.load(conn)
econ.give(est, no_ore, "ore_load", 200.0)
econ.save(conn, est)
check("a county with surplus ore reports ore_load in produce_of_county",
      "ore_load" in mt.produce_of_county(conn, no_ore))

markets = mt.wanting_markets(conn)
check("wanting markets exist and are Cities or chartered Towns",
      bool(markets) and all(m["kind"] in ("City", "Town") for m in markets))
check("a City is a wealthy county's market (wealth_mult at the City line)",
      all(float(mt._county_blob(conn, m["county_id"]).get("wealth_mult") or 1.0) >= 2.0
          for m in markets if m["kind"] == "City"))
town = next((c for c in cids if c not in {m["county_id"] for m in markets}), None)
tb = mt._county_blob(conn, town)
tb["works"] = {"built": {"market_charter": {"condition": 100, "day_done": 1}}}
conn.execute("MATCH (c:LocationNode {id: $id}) SET c.blob = $b", {"id": town, "b": json.dumps(tb)})
markets = mt.wanting_markets(conn)
chartered = [m for m in markets if m["county_id"] == town]
check("a chartered Town becomes a wanting market", len(chartered) == 1 and chartered[0]["kind"] == "Town")
prod = {c: mt.produce_of_county(conn, c) for c in cids}
check("wants_of is the catalog goods the market's county does not have in surplus",
      all(set(mt.wants_of(m)) == set(bulk) - set(prod[m["county_id"]]) for m in markets))

# Trade pays its way: a destination county BUYS what comes in, so every Count's chest is full enough
# to pay for a load (the conservation probe covers the poor chest)
conn.execute("MATCH (t:TitleNode {tier: 'Count'}) SET t.gold = 100000")
# v2.19 B: the market is its county's FOLK's - they buy what comes in, their title takes the market dues -
# so every county's folk hold a purse well above their reserve
est = econ.load(conn)
for c_ in est["counties"]:
    est["counties"][c_]["folk_d"] = econ.folk_reserve(est, c_) + 100000
econ.save(conn, est)


def tgold(t):
    return int(one("MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": t})[0])


def folk(c_):
    return int((econ.load(conn)["counties"].get(c_) or {}).get("folk_d") or 0)


def dues_of(v, title, c_, div=None):
    """The county's market dues on a sale of v (merchant_travel.market_dues, the one rate)."""
    if not title:
        return 0
    return mt.market_dues(v, mt.dues_mult(conn, mt._load_state(conn), title, c_), div or mt.DUES_DIVISOR)


# ---------------------------------------------------------------------------
# 2. Spawn
# ---------------------------------------------------------------------------
drop_trains()
state = {}
row = mt.spawn_weekly(conn, state, W, D)
check("spawn_weekly sends a train", row is not None)
if row is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED) + 1} failed")
    print("  FAILED: no train could be sent — the probe's ground could not be laid")
    sys.exit(1)
live = trains()
check("at least one train row in the blob", len(live) >= 1 and live[0]["trip_id"] == row["trip_id"])
j0, cg = live[0], live[0]["cargo"]
m_row = one("MATCH (c:Character {id: $id}) RETURN c.name, c.roles, coalesce(c.is_dead, false)",
            {"id": j0["char_id"]})
check("the row has the journey shape the tick expects",
      j0["v"] == 2 and j0["is_player"] is False and j0["auto"] is True and j0["public"] is True
      and j0["mode"] == "carriage" and bool(j0["char_name"]) and j0["char_name"] != "A merchant train"
      and j0["state"] == "riding" and j0["leg_index"] == 0 and j0["minutes_done"] == 0
      and len(j0["path"]) >= 2 and j0["minutes_total"] > 60 and j0["itinerary"]
      and j0["itinerary"][-1]["stop"]["type"] == "arrive")
check("a train's leader is a living Merchant Character soul",
      j0["char_id"].startswith("ch_") and m_row is not None and not bool(m_row[2])
      and "Merchant" in (m_row[1] or [])
      and journey_runtime.travelling_cids([j0]) == {j0["char_id"]})
check("legs carry their counties", len(j0["leg_counties"]) == len(j0["itinerary"])
      and all(ids for ids in j0["leg_counties"]))
check("the cargo is 1-10 lots (3-10 by margin, fewer only when the store is thin) of a good its origin had in surplus",
      1 <= cg["lots"] <= mt.LOTS_MAX and cg["good"] in prod[cg["origin_county"]]
      and cg["origin_county"] != cg["dest_county"]
      and cg["value_d"] == int(round(cg["units"] * cg["origin_price_d"]) )   # what the merchant PAID the origin
      and cg["paid_d"] == cg["value_d"] and cg["dest_pay_d"] > 0
      and cg["escort"] == 0 and cg["sponsor_cid"] is None)
check("...the merchant bought it: he started with the stake and has paid the origin for it",
      gold(j0["char_id"]) == mt.MERCHANT_STAKE_D - cg["paid_d"] and cg["paid_d"] > 0,
      f"{gold(j0['char_id'])} vs {mt.MERCHANT_STAKE_D - cg['paid_d']}")
check("the destination is a wanting market", cg["dest_county"] in {m["county_id"] for m in markets})
check("the state survives json", bool(json.dumps(state)))
before_n = len(trains())
check("replaying the week sends nothing", mt.spawn_weekly(conn, state, W, D) is None
      and len(trains()) == before_n)

# the cursor walks the counties
drop_trains()
st_rr, origins = {}, []
for k in range(3):
    r = mt.spawn_weekly(conn, st_rr, W + 10 + k, D + 70 + 7 * k)
    if r:
        origins.append(r["cargo"]["origin_county"])
    drop_trains()
# Commodities W1: trains go where the margin is, not round-robin, so the same
# best origin may lead week after week; the check is that trains keep coming.
check("trains set out week after week (by margin, not by cursor)",
      len(origins) >= 2, str(origins))

# one past the cap is refused (scarcity v2.3: cap = max(6, counties // 3), not a flat six)
CAP = mt.train_cap(conn)
check("the cap scales with the world: max(6, counties // 3)",
      CAP == max(mt.MAX_TRAINS, len(w1["counties"]) // 3) and mt.MAX_TRAINS == 6,
      f"{CAP} of {len(w1['counties'])}")
base = copy.deepcopy(j0)
fill = []
for k in range(CAP):
    f = copy.deepcopy(base)
    f["trip_id"] = f"probe_full_{k}"
    fill.append(f)
put_trains(fill)
refused = mt.spawn_weekly(conn, {}, W + 40, D + 280)
check("a spawn with the cap live is refused", refused is None
      and len(trains()) == CAP)
drop_trains()

# ---------------------------------------------------------------------------
# 3. The wall clock carries a merchant train (P4a)
# ---------------------------------------------------------------------------
t_row = copy.deepcopy(base)
status = journey_runtime.advance_party(t_row, 60, [], 600, conn=conn)
check("advance_party moves a merchant train", status == "riding" and t_row["minutes_done"] > 0)

# ---------------------------------------------------------------------------
# 4. Daily legs — a synthetic three-leg train
# ---------------------------------------------------------------------------
O, DST = cg["origin_county"], cg["dest_county"]
DST_SETTLEMENT = cg["dest_settlement"]


def synth(trip, n_legs, **cargo_over):
    j = copy.deepcopy(base)
    j["trip_id"] = trip
    legs = []
    for i in range(n_legs):
        last = i == n_legs - 1
        legs.append({"leg": i + 1, "m0": i * 100.0, "m1": (i + 1) * 100.0,
                     "f0": i / n_legs, "f1": (i + 1) / n_legs, "edges": [],
                     "road": "kings", "stop": {"type": "arrive" if last else "camp"},
                     "alternatives": [], "choice": None, "hard": False, "hard_min": 0})
    j["itinerary"] = legs
    j["leg_counties"] = [[O] for _ in legs]
    j["minutes_total"] = n_legs * 100
    j["minutes_done"] = 0
    j["leg_index"] = 0
    j["last_day"] = D
    j["clock_day"] = -1
    j["cargo"] = {**j["cargo"], **cargo_over}
    return j


real_p = mt._robbery_p
mt._robbery_p = lambda *a, **k: 0.0          # no chance: only the legs move
st = {}
put_trains([synth("probe_walk", 3)])
r1 = mt.daily_step(conn, st, D + 1)
t = trains()[0]
check("daily_step moves a train one leg and the bead with it",
      r1["moved"] == 1 and t["leg_index"] == 1 and t["minutes_done"] == 100.0
      and t["last_day"] == D + 1)
before = json.dumps(journeys(), sort_keys=True)
r1b = mt.daily_step(conn, st, D + 1)
check("replaying the same day is a no-op",
      r1b["moved"] == 0 and json.dumps(journeys(), sort_keys=True) == before)
mt.daily_step(conn, st, D + 2)
t = trains()[0]
check("the second day, the second leg", t["leg_index"] == 2 and t["minutes_done"] == 200.0)
check("a mid-road train has delivered nothing", st["train_dues"] == [] and st["train_log"] == [])
mt._robbery_p = real_p

# forced robbery: RETIRED (Commodities P4b, 10-23). Trains are led by real merchants
# and robbed through the road events (travel_events -> merchant_travel.on_bandits:
# pay a third / stand and win / lose all, the merchant wounded or killed); daily_step
# no longer rolls robbery. merchant_souls_probe section 8 covers every outcome.

# the escort halves the odds
check("an escort halves the robbery odds",
      abs(real_p(40, "kings", True) - real_p(40, "kings", False) * 0.5) < 1e-9)
check("a lawless county is robbed more often than a quiet one",
      real_p(80, "kings", False) > real_p(5, "kings", False))

# ---------------------------------------------------------------------------
# 5. Arrival: the county store, the dues, the return journey
# ---------------------------------------------------------------------------
make_structure("probe_mkt_dest", DST_SETTLEMENT)
ctx0 = te.shop_of(conn, "probe_mkt_dest")
check("the destination market seeds a counter", bool(ctx0) and ctx0["subcat"] == "Market"
      and ctx0["county"] == DST)
good = cg["good"]
arr = synth("probe_arrive", 1)
arr["cargo"]["dest_market"] = "probe_mkt_dest"
arr["tolls"] = []
lots = arr["cargo"]["lots"]
units_a = float(arr["cargo"]["units"])
dest_title = tolls.county_title(conn, DST)
est_a = econ.load(conn)
stock0 = float((est_a["counties"].get(DST, {}).get("stock") or {}).get(good, 0.0))
p_dst_a = econ.price_d(est_a, DST, good)
val_a = int(round(units_a * p_dst_a))
dues_a = dues_of(val_a, dest_title, DST)
d_gold0, m_gold0 = tgold(dest_title), gold(arr["char_id"])
d_folk0 = folk(DST)
mt._robbery_p = lambda *a, **k: 0.0
st = {}
put_trains([arr])
r3 = mt.daily_step(conn, st, D + 1)
mt._robbery_p = real_p
check("a train that finishes its last leg arrives", r3["arrived"] == ["probe_arrive"] and trains() == [])
stock1 = float((econ.load(conn)["counties"].get(DST, {}).get("stock") or {}).get(good, 0.0))
check("the lots land in the destination county store (ten units a lot)",
      abs(stock1 - (stock0 + lots * 10)) < 1e-4,
      f"{stock1} vs {stock0 + lots * 10}")
check("the destination's FOLK paid the whole price (v2.19 B: the market is theirs), the merchant took it less "
      "the market dues and the county's title the dues - nothing minted",
      d_folk0 - folk(DST) == val_a and tgold(dest_title) == d_gold0 + dues_a and dues_a > 0
      and gold(arr["char_id"]) == m_gold0 + (val_a - dues_a),
      f"folk {d_folk0 - folk(DST)} title {tgold(dest_title) - d_gold0} merchant {gold(arr['char_id']) - m_gold0} "
      f"vs {val_a} / {dues_a}")
check("no dues are queued for the Count (he keeps them out of the price); an arrival is logged",
      st["train_dues"] == []
      # the arrival is told to the lord only when the county (or the origin's) is HIS (merchant_travel._mine:
      # his book, not a chronicle of every realm's roads) - on a world where the player holds the
      # destination county that is exactly the one arrival line, else nothing
      and len(st.get("tidings") or []) == (1 if any(
          rows("MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
               {"p": pid, "t": t_}) for t_ in (dest_title, tolls.county_title(conn, O))) else 0)
      and [e["kind"] for e in st["train_log"]] == ["arrived"]
      and "has come in at" in st["train_log"][0]["line"]
      and st["train_log"][0]["paid_d"] == val_a - dues_a and st["train_log"][0]["dues_d"] == dues_a
      and st["train_log"][0]["unsold_units"] == 0)

# the book
ttl = {"id": dest_title, "tier": "Count", "gold": 0, "holder_cid": pid}
v = mt.view(conn, st, ttl, {"day_ord": D + 1})
check("the Roads tab shows the arrival, what the county's market (its folk) paid for goods this month and the "
      "dues the title took; the title itself bought nothing",
      len(v["arrived_month"]) == 1 and v["dues_pending_d"] == 0 and v["live"] == []
      and v["market_month"]["in_d"] == val_a and v["market_month"]["in_lots"] == float(lots)
      and v["market_month"]["dues_d"] == dues_a
      and v["imports_month"]["pence"] == 0 and v["exports_month"]["pence"] == 0, str(v["market_month"]))
check("the month closes on the account once (strike_trade_month), then starts afresh",
      mt.strike_trade_month(st, dest_title)["mkt_in_d"] == val_a
      and mt.strike_trade_month(st, dest_title).get("mkt_in_d", 0) == 0
      and mt.trade_month_view(st, dest_title)["last_month"].get("mkt_in_d", 0) == 0)
check("take_dues has nothing for the Count (a legacy queue only)", mt.take_dues(st, dest_title) == 0)
put_trains([synth("probe_live", 3)])
v2 = mt.view(conn, st, {"id": "t_other", "holder_cid": pid, "county_ids": [O]}, {"day_ord": D + 1})
check("the Roads tab lists a live train touching the title's counties",
      len(v2["live"]) == 1 and v2["live"][0]["leg"] == 1 and v2["live"][0]["legs"] == 3
      and v2["live"][0]["escort"] == 0 and v2["live"][0]["sponsored"] is False)
drop_trains()

# claim_pending folds legacy settlement market_stock into the county store
spare = next(s for c, s in w1["market"].items()
             if c not in (O, DST) and mt.market_structure_of(conn, s) is None)
spare_cid = w1["settlement_county"][spare]
s_blob = te._load_blob(conn, spare)
s_blob["market_stock"] = {good: 20}
te._save_blob(conn, spare, s_blob)
spare_before = float((econ.load(conn)["counties"].get(spare_cid, {}).get("stock") or {}).get(good, 0.0))
make_structure("probe_mkt_late", spare)
moved = mt.claim_pending(conn, "probe_mkt_late")
spare_after = float((econ.load(conn)["counties"].get(spare_cid, {}).get("stock") or {}).get(good, 0.0))
check("claim_pending folds legacy settlement market_stock into the county store",
      moved == 20 and abs(spare_after - (spare_before + 20)) < 1e-4
      and "market_stock" not in te._load_blob(conn, spare))

# ---------------------------------------------------------------------------
# 6. The lord's levers: sponsor, escort, lots
# ---------------------------------------------------------------------------
ORIGIN_SETTLEMENT = w1["market"][O]
if mt.market_structure_of(conn, ORIGIN_SETTLEMENT) is None:
    make_structure("probe_mkt_origin", ORIGIN_SETTLEMENT)
origin_struct = mt.market_structure_of(conn, ORIGIN_SETTLEMENT)
make_char("probe_warden", "Probe Warden", ["Market Warden"], 0)
conn.execute("MATCH (c:Character {id: 'probe_warden'}), (n:LocationNode {id: $n}) "
             "CREATE (c)-[:LOCATED_IN]->(n)", {"n": origin_struct})
te.shop_of(conn, origin_struct)                 # opens the counter, seeds the Warden's purse
conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 500000", {"p": pid})
conn.execute("MATCH (c:Character {id: 'probe_warden'}) SET c.gold = 100")
drop_trains()
est = econ.load(conn)
econ.give(est, O, good, 500.0)      # the spawns above took up to ten lots each
econ.save(conn, est)
O_TITLE = tolls.county_title(conn, O)
O_T0 = tgold(O_TITLE)
O_F0 = folk(O)
prod_O = mt.produce_of_county(conn, O)
ungrown = next((g for g in bulk if g not in prod_O), None)
bad = mt.sponsor(conn, pid, origin_struct, ungrown)
check("a lord cannot sponsor what the county does not have in surplus",
      bool(ungrown) and not bad["ok"], str(bad))
sp = mt.sponsor(conn, pid, origin_struct, good)
check("sponsor sends a train now", sp["ok"] and len(trains()) == 1, str(sp))
srow = trains()[0]
check("...paying the stake to the ORIGIN county's folk (they sell their surplus; v2.19 B), its title the "
      "market dues, not the Warden",
      gold(pid) == 500000 - sp["stake_d"] and gold("probe_warden") == 100
      and tgold(O_TITLE) == O_T0 + dues_of(sp["stake_d"], O_TITLE, O)
      and folk(O) == O_F0 + sp["stake_d"] - dues_of(sp["stake_d"], O_TITLE, O)
      and sp["stake_d"] == srow["cargo"]["value_d"] == int(round(srow["cargo"]["units"] * srow["cargo"]["origin_price_d"])),
      f"{gold(pid)} {gold('probe_warden')} {tgold(O_TITLE) - O_T0}")
check("...and the row is his", srow["cargo"]["sponsor_cid"] == pid
      and srow["cargo"]["warden_cid"] == "probe_warden"
      and srow["char_id"] != "probe_warden")
conn.execute("MATCH (c:Character {id: 'probe_outlaw'}) SET c.gold = 0")
poor = mt.sponsor(conn, "probe_outlaw", origin_struct, good)
check("a sponsor who cannot pay sends nothing", not poor["ok"] and len(trains()) == 1, str(poor))
es = mt.escort(conn, pid, srow["trip_id"], 4)
check("escort records the men and the change", es["ok"] and es["men"] == 4 and es["delta"] == 4
      and trains()[0]["cargo"]["escort"] == 4, str(es))
check("...taking some off reports the difference", mt.escort(conn, pid, srow["trip_id"], 1)["delta"] == -3)
check("a stranger may not guard another's train",
      not mt.escort(conn, "probe_outlaw", srow["trip_id"], 2)["ok"])
check("too many men are refused", not mt.escort(conn, pid, srow["trip_id"], 99)["ok"])
fillers = [synth(f"probe_f{k}", 2) for k in range(CAP - 1)]
put_trains(trains() + fillers)
full = mt.sponsor(conn, pid, origin_struct, good)
check("sponsoring past the cap is refused", not full["ok"], str(full))
drop_trains()

# sponsor also accepts an origin county id (and any catalog good in surplus)
est = econ.load(conn)
econ.give(est, O, "flour_sack", ec.SURPLUS_MULT * econ.target_of(est, O, "flour_sack") + 500.0)
econ.save(conn, est)
sp_county = mt.sponsor(conn, pid, O, "flour_sack")
check("sponsor accepts an origin county id and any econ_catalog GOODS key",
      sp_county["ok"] and len(trains()) == 1 and trains()[0]["cargo"]["good"] == "flour_sack",
      str(sp_county))
drop_trains()

# a sponsor is PAID by the destination county's title when the train comes in: the price less its
# dues (kept), the road's tolls out of his purse; the merchant who rode it earns nothing
est = econ.load(conn)
est["counties"][DST]["stock"][good] = 0.0
econ.reprice_county(est, DST)
econ.save(conn, est)
sp2 = mt.sponsor(conn, pid, origin_struct, good)
check("a second sponsorship sends its own train", sp2["ok"] and len(trains()) == 1, str(sp2))
srow = trains()[0]
srow["cargo"]["dest_market"] = "probe_mkt_dest"
srow["cargo"]["dest_settlement"] = DST_SETTLEMENT
srow["cargo"]["dest_county"] = DST
srow["itinerary"] = synth("x", 1)["itinerary"]
srow["leg_counties"] = [[O]]
srow["leg_index"], srow["minutes_done"], srow["last_day"], srow["clock_day"] = 0, 0, D, -1
put_trains([srow])
purse_before = gold(pid)
merch_before = gold(srow["char_id"])
mt._robbery_p = lambda *a, **k: 0.0
st = {}
cg2 = srow["cargo"]
est2 = econ.load(conn)
p_dst2 = econ.price_d(est2, DST, cg2["good"])
units2 = float(cg2["units"])
val2 = int(round(units2 * p_dst2))
dues2 = dues_of(val2, dest_title, DST)
tolls2 = tolls.route_tolls_d(srow.get("tolls") or [], heads=1 + int(cg2.get("escort") or 0))
d_before2, df_before2 = tgold(dest_title), folk(DST)
mt.daily_step(conn, st, D + 1)
mt._robbery_p = real_p
check("an arrived sponsored train pays the lord what the county's folk pay: the price less the market dues "
      "(to their title), tolls off",
      gold(pid) - purse_before == (val2 - dues2) - tolls2 and tgold(dest_title) == d_before2 + dues2
      and df_before2 - folk(DST) == val2
      and p_dst2 > int(cg2["origin_price_d"]),
      f"{gold(pid) - purse_before} vs {(val2 - dues2) - tolls2} (val {val2} dues {dues2} tolls {tolls2})")
check("...and the merchant who rode it is NOT also paid (one payment a train)",
      gold(srow["char_id"]) == merch_before)
check("...no dues are queued - the county kept them out of the price", st["train_dues"] == [])
check("...and says so", any("your train has come in" in x for x in st["tidings"]))
drop_trains()

# lots in the satchel
lot = mt.mint_lot(conn, pid, good, 2, origin_struct)
irow = one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
           "RETURN i.name, i.value, i.bonus, i.blob", {"p": pid, "i": lot["item_id"]})
ib = json.loads(irow[3])
check("mint_lot makes one item, every string column written",
      lot["ok"] and irow and irow[2] == "" and irow[0] == f"{tc.good_name(good)}, 2 lots"
      and irow[1] == 2 * 10 * tc.good_price(good) and ib["lot"] == {"good": good, "n": 2}
      and ib["good_key"] == good and ib["prov"]["bought"] == origin_struct)
sold_plain = te.sell(conn, pid, "probe_mkt_dest", lot["item_id"])
check("the one-unit sell() will not take a lot", not sold_plain["ok"], str(sold_plain))

est = econ.load(conn)
est["counties"][DST]["stock"][good] = 0.0
econ.reprice_county(est, DST)
econ.save(conn, est)
ctx = te.shop_of(conn, "probe_mkt_dest")
ctx["shop"]["till"] = 100000
ctx["blob"]["shop"] = ctx["shop"]
te._save_blob(conn, "probe_mkt_dest", ctx["blob"])
ctx = te.shop_of(conn, "probe_mkt_dest")
expect = max(1, int(round(tc.LOT_UNITS * 2 * econ.price_d(ctx["econ"], ctx["county"], good)
                          * float(ctx.get("haggle_sell", 1.0)))))
expect -= dues_of(expect, dest_title, DST)          # v2.19 B: the seller takes the folk's price less the dues
p0 = gold(pid)
stock_b = float((econ.load(conn)["counties"].get(DST, {}).get("stock") or {}).get(good, 0.0))
till_b = int(ctx["shop"]["till"])
rs = te.sell_lot(conn, pid, "probe_mkt_dest", lot["item_id"])
ctx = te.shop_of(conn, "probe_mkt_dest")
stock_a = float((econ.load(conn)["counties"].get(DST, {}).get("stock") or {}).get(good, 0.0))
check("sell_lot pays n x 10 x unit price for a wanted good",
      rs["ok"] and rs["paid_d"] == expect and gold(pid) - p0 == expect, f"{rs} vs {expect}")
check("...units into county store and coin from outside (the till is unchanged)",
      int(ctx["shop"]["till"]) == till_b and abs(stock_a - (stock_b + 20)) < 1e-4)
check("...and the lot is gone", one("MATCH (i:ItemNode {id: $i}) RETURN i.id",
                                    {"i": lot["item_id"]}) is None)

lot2 = mt.mint_lot(conn, pid, good, 3, origin_struct)
ctx = te.shop_of(conn, "probe_mkt_dest")
ctx["shop"]["till"] = 7
ctx["blob"]["shop"] = ctx["shop"]
te._save_blob(conn, "probe_mkt_dest", ctx["blob"])
ctx = te.shop_of(conn, "probe_mkt_dest")
expect2 = max(1, int(round(tc.LOT_UNITS * 3 * econ.price_d(ctx["econ"], ctx["county"], good)
                           * float(ctx.get("haggle_sell", 1.0)))))
expect2 -= dues_of(expect2, dest_title, DST)
p_before = gold(pid)
rc = te.sell_lot(conn, pid, "probe_mkt_dest", lot2["item_id"])
check("a lot worth more than the till is paid in full",
      rc["ok"] and rc["paid_d"] == expect2 and gold(pid) - p_before == expect2
      and int(te.shop_of(conn, "probe_mkt_dest")["shop"]["till"]) == 7, str(rc))

lot3 = mt.mint_lot(conn, pid, good, 1, origin_struct)
est = econ.load(conn)
econ.give(est, O, good, 500.0)
econ.save(conn, est)
octx = te.shop_of(conn, origin_struct)
octx["shop"]["till"] = 100000
octx["blob"]["shop"] = octx["shop"]
te._save_blob(conn, origin_struct, octx["blob"])
octx = te.shop_of(conn, origin_struct)
o_expect = max(1, int(round(tc.LOT_UNITS * 1 * econ.price_d(octx["econ"], octx["county"], good)
                            * float(octx.get("haggle_sell", 1.0)))))
o_expect -= dues_of(o_expect, O_TITLE, O)
ru = te.sell_lot(conn, pid, origin_struct, lot3["item_id"])
check("a good the county has in surplus sells at county price",
      ru["ok"] and ru["paid_d"] == o_expect,
      f"{ru} vs {o_expect}")
make_structure("probe_smithy", DST_SETTLEMENT, "Blacksmith")
lot4 = mt.mint_lot(conn, pid, good, 1, origin_struct)
check("only a Market counter takes a lot",
      not te.sell_lot(conn, pid, "probe_smithy", lot4["item_id"])["ok"])

# ---------------------------------------------------------------------------
# 7. Rider fog: "A merchant train", known merchant by name, cargo to owner
# ---------------------------------------------------------------------------
home = rider_fog.viewer_county(conn, pid, [])
seat = one("MATCH (l:LocationNode {id: $c}) RETURN l.x, l.y", {"c": home})
ring0 = next(rings[0] for cid, rings, _bb in rider_fog._counties(conn) if cid == home)
spots = [(float(seat[0]), float(seat[1])),
         (sum(p[0] for p in ring0) / len(ring0), sum(p[1] for p in ring0) / len(ring0))]
hx, hy = next(((x, y) for x, y in spots if rider_fog.county_at(conn, x, y) == home), (None, None))
check("a point inside the lord's county was found", hx is not None)
if hx is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
named = name_knowledge.named_set(conn, pid) or set()
people = rows("MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
              "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
              "RETURN c.id, c.name ORDER BY c.id")
friend = next((c for c in people if c[0] in named and c[1] and len(c[1]) > 5), None)
stranger = next((c for c in people if c[0] not in named and c[1] and len(c[1]) > 5), None)
check("the fog ground has a friend and a stranger", bool(friend and stranger))


def on_the_road(trip, slot_idx, **cargo_over):
    mcid, mname = mt._mint_merchant(conn, ORIGIN_SETTLEMENT, O, 50 + slot_idx)
    j = synth(trip, 2, **cargo_over)
    j["char_id"] = mcid
    j["char_name"] = mname
    j["party"]["leader"] = mcid
    j["path"] = [[hx - 0.5, hy - 0.5], [hx + 0.5, hy + 0.5]]
    return j


mine = on_the_road("probe_mine", 1, sponsor_cid=pid)
fr_ = on_the_road("probe_friend", 2, warden_cid=friend[0])
strg = on_the_road("probe_stranger", 3, warden_cid=stranger[0])
nobody = on_the_road("probe_nobody", 4, warden_cid="")
put_trains([mine, fr_, strg, nobody])
payload = tick_engine.get_journeys(debug=False)["travellers"]
by = {t["character_id"]: t for t in payload}
blobtxt = json.dumps(payload)
check("every train shows in the lord's own county",
      all(r["char_id"] in by for r in (mine, fr_, strg, nobody)))
check("all four are called 'A merchant train' while their merchants are unknown",
      all(by[r["char_id"]]["name"] == "A merchant train"
          for r in (mine, fr_, strg, nobody)))
check("a stranger's train carries no cargo key at all",
      "cargo" not in by[strg["char_id"]] and "cargo" not in by[nobody["char_id"]])
check("the lord's own train shows its cargo",
      by[mine["char_id"]].get("cargo", {}).get("good") == good
      and by[mine["char_id"]]["cargo"]["sponsored"] is True
      and by[mine["char_id"]]["known"] is True)
check("a train of a Warden he knows shows its cargo too",
      by[fr_["char_id"]].get("cargo", {}).get("lots") == fr_["cargo"]["lots"])
check("only the owner's cargo is in the payload: no sponsor id, no warden id leaks",
      "sponsor_cid" not in blobtxt and "warden_cid" not in blobtxt and stranger[0] not in blobtxt)
check("the lord's own train may be asked its route; a stranger's may not",
      by[mine["char_id"]]["route"] is True and by[strg["char_id"]]["route"] is False
      and "to_name" not in by[strg["char_id"]])
dbg = {t["character_id"]: t for t in tick_engine.get_journeys(debug=True)["travellers"]}
check("debug lifts the fog: cargo for everyone", "cargo" in dbg[strg["char_id"]])
drop_trains()

# ---------------------------------------------------------------------------
# 11. Scarcity P0: the route cache and the lean train rows (one store, a light blob)
# ---------------------------------------------------------------------------
eng_ = mt._engine_for(conn)
pairs_ = [(w1["market"][a], w1["market"][b]) for a in cids[:6] for b in cids[:6]
          if a != b and b in w1["hops"].get(a, {})][:6]
mt._ROUTES["map"].clear()
cold_ = [mt._carriage_itinerary(eng_, a, b) for a, b in pairs_]
warm_ = [mt._carriage_itinerary(eng_, a, b) for a, b in pairs_]


def _uncached(a, b):
    from db.travel_model import build_itinerary
    r = eng_.get_route_between(a, b, mode="carriage")
    it = build_itinerary(eng_, r, "carriage", mt.TRAIN_DEPART_MINUTE) if r.get("success") else None
    return it if it and it.get("legs") and it["riding_minutes"] > 60 else None


def _plain(it):
    return None if it is None else json.dumps({k: v for k, v in it.items() if k != "rk"},
                                              sort_keys=True, default=str)


check("the route cache returns the same itinerary as an uncached build, cold and warm",
      bool(pairs_) and all(_plain(c) == _plain(_uncached(a, b)) == _plain(wm_)
                           for (a, b), c, wm_ in zip(pairs_, cold_, warm_)))
check("a warm itinerary shares the road but never the toll rows (mark_own stamps those)",
      all(c is None or (c["legs"] is wm_["legs"] and c["tolls"] is not wm_["tolls"]
                        and c["borders"] is not wm_["borders"])
          for c, wm_ in zip(cold_, warm_)))
mt._ROUTES["map"].clear()
mt._carriage_itinerary(eng_, *pairs_[0])
n_before = len(mt._ROUTES["map"])
mt._ROUTES["token"] = None            # what a rebuilt or reloaded engine looks like
mt._carriage_itinerary(eng_, *pairs_[1])
check("the cache drops every road when the engine's graph changes",
      n_before == 1 and len(mt._ROUTES["map"]) == 1)
good_it = next(c for c in cold_ if c)
mt._carriage_itinerary(eng_, *good_it["rk"])          # (re)warm the entry the row will hold
ent_ = mt._ROUTES["map"][tuple(good_it["rk"])]
lean_src = {"kind": mt.KIND, "trip_id": "probe_lean", "char_id": "ch_probe_lean",
            "itinerary": ent_["legs"], "path": ent_["path"], "rk": good_it["rk"], "v": 2}
written = mt.lean_rows([lean_src])[0]
check("a train row whose road is the cached one is written WITHOUT its road",
      "itinerary" not in written and "path" not in written
      and written["n_legs"] == len(good_it["legs"]) and "itinerary" in lean_src, str(sorted(written)))
back = mt.hydrate_rows(conn, [dict(written)])[0]
check("...and gets exactly that road back on the way in",
      back["itinerary"] == lean_src["itinerary"] and back["path"] == lean_src["path"])
fake = dict(lean_src, itinerary=[{"leg": 1, "m0": 0, "m1": 1, "stop": {"type": "arrive"}}])
check("a row whose legs were replaced is written whole (never loses a road it owns)",
      "itinerary" in mt.lean_rows([fake])[0])
cart_like = {"kind": mt.KIND, "trip_id": "c", "itinerary": [1], "path": [[0, 0]]}
check("a row with no rk (a cart's own road, an old save) is written whole",
      mt.lean_rows([cart_like])[0] is cart_like)
tick_engine._save_journeys([lean_src])
raw_ = one("MATCH (g:GameState) RETURN g.journeys")[0]
check("tick_engine writes the lean row and reads the road back (one store, one column)",
      '"itinerary"' not in raw_ and tick_engine._load_journeys()[0]["itinerary"] == lean_src["itinerary"])
drop_trains()

# ---------------------------------------------------------------------------
# 12. Scarcity v2.3: lots scale with the margin, NPC realms sponsor trains
# ---------------------------------------------------------------------------
check("lots run 3..10 and a fatter margin loads a bigger train",
      all(mt.LOTS_MIN <= mt._lots_for_margin(m_, 10, f"k{i}") <= mt.LOTS_MAX
          for m_ in (0.1, 1, 5, 50) for i in range(6))
      and sum(mt._lots_for_margin(8, 10, f"k{i}") for i in range(20))
      > sum(mt._lots_for_margin(1, 10, f"k{i}") for i in range(20))
      and mt._lots_for_margin(8, 10, "x") == mt._lots_for_margin(8, 10, "x"))
Ox = cids[0]
GX = "wool_sack"
est = econ.load(conn)
econ.give(est, Ox, GX, 600.0)
for m_ in mt.wanting_markets(conn):
    if m_["county_id"] != Ox:
        est["counties"][m_["county_id"]]["stock"][GX] = 0.0
        econ.reprice_county(est, m_["county_id"])
econ.reprice_county(est, Ox)
econ.save(conn, est)
titleX = tolls.county_title(conn, Ox)           # the origin county's title: it is PAID
# the sponsoring ruler's top title: it PAYS (a Duke's, so no merchant train ever pays INTO it)
topX = (one("MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King'] RETURN t.id ORDER BY t.id") or [None])[0]
conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 9000", {"t": topX})
conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": titleX})

drop_trains()
stx = {"train_mandates": {topX: {"holder": "npc_ruler", "reserve": 8995, "max_d": 100000,
                                 "counties": [Ox], "month": "x", "until": D + 500}}}
mt.spawn_weekly(conn, stx, W + 60, D + 420)
check("an NPC ruler whose chest is within a lot of his reserve sponsors nothing (never below it)",
      not [r for r in trains() if r["cargo"].get("sponsor_title")] and tgold(topX) == 9000
      and topX in stx["train_mandates"])
stx = {"train_mandates": {topX: {"holder": "npc_ruler", "reserve": 2000, "max_d": 100000,
                                 "counties": [Ox], "month": "x", "until": D + 600}}}
drop_trains()
tx0 = tgold(titleX)
mt.spawn_weekly(conn, stx, W + 61, D + 427)
spons = [r for r in trains() if r["cargo"].get("sponsor_title") == topX]
check("with room above his reserve a mandated NPC ruler sends one train from his county",
      len(spons) == 1 and spons[0]["cargo"]["origin_county"] == Ox
      and spons[0]["cargo"].get("sponsor_cid") is None
      and topX not in stx["train_mandates"])
if spons:
    sx = spons[0]
    stake_x = int(sx["cargo"]["value_d"])
    check("...the stake leaves his top title's treasury (not a penny below the reserve) and is PAID to the origin "
          "county's folk, its title taking the market dues (v2.19 B)",
          tgold(topX) == 9000 - stake_x and tgold(topX) >= 2000 and stake_x > 0
          and tgold(titleX) == tx0 + sum(dues_of(int(r["cargo"]["paid_d"]), titleX, Ox) for r in trains()
                                         if r["cargo"]["origin_county"] == Ox),
          f"{tgold(topX)} {tgold(titleX)} stake {stake_x}")
    check("...and it is logged as a 'sponsor' decision in npc_ai_log",
          any(e.get("kind") == "sponsor" and e.get("top") == topX and e.get("stake") == stake_x
              for e in stx.get("npc_ai_log", [])))
    check("...a lord's tiding is NOT cut for an NPC's train",
          not any("your train" in x for x in stx.get("tidings", [])))
    # the return: the destination's title pays him the price less its dues; the tolls come out of it
    DX = sx["cargo"]["dest_county"]
    DXT = tolls.county_title(conn, DX)
    sx["itinerary"] = synth("y", 1)["itinerary"]
    sx["leg_counties"] = [[Ox]]
    sx["leg_index"], sx["minutes_done"], sx["last_day"], sx["clock_day"] = 0, 0, D + 427, -1
    sx["minutes_total"] = 100
    put_trains([sx])
    est3 = econ.load(conn)
    p_dst3 = econ.price_d(est3, DX, GX)
    units3 = float(sx["cargo"]["units"])
    val3 = int(round(units3 * p_dst3))
    dues3 = dues_of(val3, DXT, DX)
    tolls3 = tolls.route_tolls_d(sx.get("tolls") or [], heads=1)
    t_before = tgold(topX)
    dx_before, dxf_before = tgold(DXT), folk(DX)
    merch_x = gold(sx["char_id"])
    mt._robbery_p = lambda *a, **k: 0.0
    stx2 = {"train_dues": [], "train_log": [], "tidings": []}
    mt.daily_step(conn, stx2, D + 428)
    mt._robbery_p = real_p
    got = tgold(topX) - t_before
    check("the NPC sponsor's return pays his top title what the county's folk pay less the market dues (to their "
          "title), tolls off - nothing minted",
          got == (val3 - dues3) - tolls3 and tgold(DXT) - dx_before == dues3
          and dxf_before - folk(DX) == val3 and p_dst3 > 0,
          f"{got} vs {(val3 - dues3) - tolls3} (val {val3} dues {dues3} tolls {tolls3})")
    check("...no dues are queued, and the merchant is not also paid",
          stx2["train_dues"] == [] and gold(sx["char_id"]) == merch_x)
drop_trains()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
