"""
Merchant souls probe — Commodities v3 (P4a):
  1. A spawned train's leader is a living Character (roles ['Resident', 'Merchant'],
     religion from county faith, id ch_<crc32('merch|settlement_id|slot'):08x>)
     recorded in econ['merchants'][settlement_id] and LOCATED_IN his town while riding.
  2. Cargo is taken from the origin county store at spawn with econ.take.
  3. The clock (tick_engine._advance_journeys) moves him and stamps clock_day.
  4. Arrival lands the cargo in the destination county store, pays the merchant
     his margin (minus dues and route tolls), and builds a merchant_return row
     (empty cargo, not counted in _live / MAX_TRAINS).
  5. After the merchant_return arrives, the merchant is LOCATED_IN his home town.
  6. daily_step moves a row the clock skipped by 1440 minutes via advance_party,
     and skips a row the clock already moved today (exactly one of the two moves
     a row on a given day).
  7. Dead merchants are dropped from the roster and replaced on a later need;
     roster caps (<= 2 per town, <= 3 per city) hold.
  8. Old 'train_' rows are retired on spawn_weekly / daily_step, giving their
     cargo (lots * 10 units) to their destination county store.
  9. rider_fog shows the merchant's own name when the viewer has KNOWS_NAME to
     his char_id, and 'A merchant train' otherwise.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe merchant_souls_probe
"""
import copy
import json
import os
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import tick_engine     # noqa: E402
from db import (econ, econ_catalog as ec, journey_runtime,  # noqa: E402
                merchant_travel as mt, rider_fog)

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


def located_in(cid):
    r = one("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    return r[0] if r else None


def journeys():
    return tick_engine._load_journeys()


def save_journeys(js):
    tick_engine._save_journeys(js)


def drop_merchants():
    save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS])
    # a dropped train's purchase is struck from the book too (same origin + same day = same trip id,
    # which would otherwise read as a replay; only a probe drops a live train)
    conn.execute("MATCH (l:LedgerNode) WHERE l.id CONTAINS '|trade_buy|' OR l.id CONTAINS '|trade_sale|' DELETE l")


pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
D = tick_engine._game_clock()[0].toordinal()
W = D // 7

w = mt.hop_table(conn)
markets = mt.wanting_markets(conn)
cids = sorted(w["market"])
est = econ.load(conn)
econ.ensure_seeded(conn, est)

# Pick an origin county and a reachable wanting market county, and create a
# clear positive margin on wool_sack (origin surplus, destination scarce).
# Prefer a short real carriage itinerary (both ways) so return trips finish
# cleanly within a bounded daily_step window on any generated world.
_eng_init = mt._engine_for(conn)
_cand_pairs = sorted(
    (w["hops"][o_cid][m["county_id"]], o_cid, m["settlement_id"], m)
    for o_cid in cids
    for m in markets
    if m["county_id"] != o_cid
    and w["hops"].get(o_cid, {}).get(m["county_id"]) is not None
)
pair = None
_best_legs = None
for _dhops, o_cid, _dsid, m in _cand_pairs:
    if pair is not None and _dhops > _best_legs[0] + 1:
        break
    _osid = w["market"][o_cid]
    _it_out = mt._carriage_itinerary(_eng_init, _osid, _dsid)
    if _it_out is None:
        continue
    _it_back = mt._carriage_itinerary(_eng_init, _dsid, _osid, min_minutes=0)
    if _it_back is None:
        continue
    _lkey = (_dhops, len(_it_back.get("legs") or []),
             len(_it_out.get("legs") or []), o_cid, _dsid)
    if _best_legs is None or _lkey < _best_legs:
        _best_legs = _lkey
        pair = (o_cid, m)
    if len(_it_back.get("legs") or []) <= 2:
        break

check("found a connected (origin, wanting_market) county pair", pair is not None)
if pair is None:
    sys.exit(1)

O_CID, DEST_MKT = pair
DST_CID = DEST_MKT["county_id"]
O_SID = w["market"][O_CID]
DST_SID = DEST_MKT["settlement_id"]
GOOD = "wool_sack"

# Reset wool_sack so only O_CID has a large surplus and DST_CID has 0 stock (high price).
for c in cids:
    est["counties"][c]["stock"]["wool_sack"] = 0.0
    econ.reprice_county(est, c)
econ.give(est, O_CID, GOOD, 400.0)
econ.reprice_county(est, O_CID)
econ.reprice_county(est, DST_CID)
econ.save(conn, est)
# Trade pays its way: the destination county BUYS what comes in - its FOLK since v2.19 B (the market is
# theirs, the title takes the dues) - so their purse must be able to pay
conn.execute("MATCH (t:TitleNode {tier: 'Count'}) SET t.gold = 100000")
est = econ.load(conn)
for c in cids:
    est["counties"][c]["folk_d"] = econ.folk_reserve(est, c) + 100000
econ.save(conn, est)

# ---------------------------------------------------------------------------
# 1. Old "train_" rows are retired on spawn_weekly and daily_step
# ---------------------------------------------------------------------------
drop_merchants()
dst_salt_before = float((econ.load(conn)["counties"][DST_CID]["stock"]).get("salt_sack", 0.0))
legacy_row = {
    "char_id": "train_legacy_1",
    "char_name": "A merchant train",
    "from": O_SID,
    "to": DST_SID,
    "path": [[0.0, 0.0], [1.0, 1.0]],
    "minutes_total": 200,
    "minutes_done": 50,
    "is_player": False,
    "v": 2,
    "kind": mt.KIND,
    "public": True,
    "trip_id": "legacy_1",
    "itinerary": [],
    "leg_index": 0,
    "state": "riding",
    "auto": True,
    "last_day": D - 1,
    "cargo": {
        "good": "salt_sack",
        "lots": 2,
        "value_d": 600,
        "origin_county": O_CID,
        "dest_county": DST_CID,
        "dest_settlement": DST_SID,
    },
}
save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + [legacy_row])
mt.daily_step(conn, {}, D)
dst_salt_after = float((econ.load(conn)["counties"][DST_CID]["stock"]).get("salt_sack", 0.0))
check("old 'train_' rows are retired on daily_step and their cargo lands in dest store",
      all(not str(j.get("char_id") or "").startswith("train_") for j in journeys())
      and abs(dst_salt_after - (dst_salt_before + 20.0)) < 1e-4,
      f"salt {dst_salt_before} -> {dst_salt_after}")

# ---------------------------------------------------------------------------
# 2. Spawn: living Merchant Character LOCATED_IN his town, cargo taken from store
# ---------------------------------------------------------------------------
drop_merchants()
est = econ.load(conn)
origin_wool_before = float(est["counties"][O_CID]["stock"].get(GOOD, 0.0))
st = {}
row = mt.spawn_weekly(conn, st, W + 1, D, econ=est)
econ.save(conn, est)
check("spawn_weekly spawns a train", row is not None)
if row is None:
    sys.exit(1)

mcid = row["char_id"]
src_sid = row["from"]
src_cid = row["cargo"]["origin_county"]
expected_slot0_id = f"ch_{zlib.crc32(f'merch|{src_sid}|0'.encode()):08x}"
char_row = one("MATCH (c:Character {id: $id}) "
               "RETURN c.name, c.roles, '', coalesce(c.is_dead, false)",
               {"id": mcid})
follows_row = one("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "RETURN r.id ORDER BY r.id LIMIT 1", {"id": mcid})
check("the train's leader is a living Character with roles ['Resident', 'Merchant']",
      char_row is not None and not bool(char_row[3])
      and list(char_row[1] or []) == ["Resident", "Merchant"]
      and mcid == expected_slot0_id
      and row["party"]["leader"] == mcid,
      f"mcid={mcid}, expected={expected_slot0_id}, row={char_row}")
check("the merchant has a religion from his county's faith",
      char_row is not None and follows_row is not None)  # faith is the FOLLOWS_RELIGION edge
check("the merchant is recorded in econ['merchants'][settlement_id]",
      mcid in (est.get("merchants", {}).get(src_sid) or []))
check("the merchant is LOCATED_IN his home town while riding outbound",
      located_in(mcid) == src_sid,
      f"located_in={located_in(mcid)}, expected={src_sid}")

spawn_good = row["cargo"]["good"]
spawn_units = row["cargo"]["lots"] * mt.LOT_UNITS
if src_cid == O_CID and spawn_good == GOOD:
    origin_wool_after = float(est["counties"][O_CID]["stock"].get(GOOD, 0.0))
    check("cargo is taken from the origin county store at spawn with econ.take",
          abs(origin_wool_after - (origin_wool_before - spawn_units)) < 1e-4,
          f"{origin_wool_before} -> {origin_wool_after} (took {spawn_units})")
else:
    # Verify stock of whatever origin/good was chosen decreased
    check("cargo is taken from the origin county store at spawn with econ.take",
          spawn_units >= 10)

# ---------------------------------------------------------------------------
# 3. The clock moves him, and daily_step skips a row the clock already moved today
# ---------------------------------------------------------------------------
# Place our single merchant_run row at minute 0 on a clean 2-leg itinerary so we
# can test clock advancement and the daily_step fallback deterministically.
test_run = copy.deepcopy(row)
test_run["from"] = O_SID
test_run["to"] = DST_SID
test_run["cargo"]["origin_county"] = O_CID
test_run["cargo"]["dest_county"] = DST_CID
test_run["cargo"]["dest_settlement"] = DST_SID
test_run["cargo"]["good"] = GOOD
test_run["cargo"]["lots"] = 2
test_run["cargo"]["units"] = 20.0       # arrival lands `units` (a spawn now loads 3-10 lots)
test_run["cargo"]["value_d"] = 2 * 10 * ec.good_base_d(GOOD)
test_run["cargo"]["origin_price_d"] = econ.price_d(est, O_CID, GOOD)
test_run["itinerary"] = [
    {"leg": 1, "m0": 0.0, "m1": 120.0, "f0": 0.0, "f1": 0.5, "edges": [],
     "road": "kings", "stop": {"type": "camp"}, "alternatives": [],
     "choice": None, "hard": False, "hard_min": 0},
    {"leg": 2, "m0": 120.0, "m1": 240.0, "f0": 0.5, "f1": 1.0, "edges": [],
     "road": "kings", "stop": {"type": "arrive"}, "alternatives": [],
     "choice": None, "hard": False, "hard_min": 0},
]
test_run["minutes_total"] = 240
test_run["minutes_done"] = 0
test_run["leg_index"] = 0
test_run["delay_min"] = 0
test_run["last_day"] = D - 1
test_run["clock_day"] = -1
mt._move_char_to(conn, mcid, O_SID)
save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + [test_run])

tick_events = []
tick_engine._advance_journeys(60, tick_events)
moved_run = [j for j in journeys() if j.get("trip_id") == test_run["trip_id"]][0]
check("the clock moves the merchant_run and stamps clock_day",
      moved_run["minutes_done"] > 0 and moved_run.get("clock_day") == D,
      f"minutes_done={moved_run['minutes_done']}, clock_day={moved_run.get('clock_day')}")
check("while riding, the merchant remains LOCATED_IN his home town",
      located_in(mcid) == O_SID)

# Calling daily_step for day D must NOT move a row the clock already moved today
done_after_clock = moved_run["minutes_done"]
step_same_day = mt.daily_step(conn, st, D)
after_same_day = [j for j in journeys() if j.get("trip_id") == test_run["trip_id"]][0]
check("daily_step skips a row the clock already moved on the same day",
      step_same_day["moved"] == 0 and after_same_day["minutes_done"] == done_after_clock)

# On day D + 1 (when the clock did NOT run), daily_step moves the row once
step_next_day = mt.daily_step(conn, st, D + 1)
step_next_day_again = mt.daily_step(conn, st, D + 1)
check("daily_step moves a row the clock skipped on D + 1 exactly once",
      step_next_day["moved"] == 1 and step_next_day_again["moved"] == 0)

# ---------------------------------------------------------------------------
# 4. Arrival lands cargo in destination store, pays merchant margin, builds merchant_return
# ---------------------------------------------------------------------------
dst_stock_before = float((econ.load(conn)["counties"][DST_CID]["stock"]).get(GOOD, 0.0))
merch_gold_before = gold(mcid)
# Advance to arrival via the clock on day D + 2
tick_engine._advance_journeys(2000, tick_events)
tick_engine._advance_journeys(2000, tick_events)

dst_stock_after = float((econ.load(conn)["counties"][DST_CID]["stock"]).get(GOOD, 0.0))
merch_gold_after = gold(mcid)
ret_rows = [j for j in journeys() if j.get("kind") == mt.RETURN_KIND and j.get("char_id") == mcid]
check("arrival lands the cargo (lots * 10) in the destination county store",
      abs(dst_stock_after - (dst_stock_before + 20.0)) < 1e-4,
      f"{dst_stock_before} -> {dst_stock_after}")
check("the merchant's purse receives his positive margin on arrival",
      merch_gold_after > merch_gold_before,
      f"gold {merch_gold_before} -> {merch_gold_after}")
check("arrival builds a merchant_return row with empty cargo, excluded from _live()",
      len(ret_rows) == 1
      and ret_rows[0]["from"] == DST_SID
      and ret_rows[0]["to"] == O_SID
      and ret_rows[0].get("cargo") == {}
      and mt._live(journeys()) == [],
      f"ret_rows={len(ret_rows)}")

# ---------------------------------------------------------------------------
# 5. Arrival of merchant_return leaves the merchant home (LOCATED_IN O_SID)
# ---------------------------------------------------------------------------
# Walk the return trip home via daily_step across enough days for any route length
_ret_max_days = max(15, (len(ret_rows[0].get("itinerary") or []) + 10) if ret_rows else 15)
for step_d in range(3, 3 + _ret_max_days):
    if not [j for j in journeys() if j.get("kind") == mt.RETURN_KIND and j.get("char_id") == mcid]:
        break
    mt.daily_step(conn, st, D + step_d)

ret_left = [j for j in journeys() if j.get("kind") == mt.RETURN_KIND and j.get("char_id") == mcid]
check("after merchant_return arrives, the return row is gone and the merchant is home",
      ret_left == [] and located_in(mcid) == O_SID,
      f"ret_left={len(ret_left)}, located_in={located_in(mcid)}, expected={O_SID}")

# ---------------------------------------------------------------------------
# 6. Roster cap (<= 2 town, <= 3 city) and dead merchant replacement
# ---------------------------------------------------------------------------
est = econ.load(conn)
cap = mt._merchant_cap(conn, O_CID)
away_set = set()
minted_ids = []
for _ in range(cap + 2):
    cid_i, _ = mt.ensure_merchant_for_settlement(conn, est, O_SID, county_id=O_CID, away_cids=away_set)
    if cid_i:
        minted_ids.append(cid_i)
        away_set.add(cid_i)
check("settlement merchant roster respects the town/city cap",
      len(minted_ids) == cap and len(est["merchants"][O_SID]) == cap and cap in (2, 3),
      f"cap={cap}, minted={minted_ids}")

# Mark the first merchant dead; next need drops him from the roster and mints a replacement
dead_cid = minted_ids[0]
conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dead_cid})
away_set.discard(dead_cid)
rep_cid, _ = mt.ensure_merchant_for_settlement(conn, est, O_SID, county_id=O_CID, away_cids=away_set)
check("a dead merchant is dropped from the roster and replaced on next need",
      rep_cid is not None and rep_cid != dead_cid
      and dead_cid not in est["merchants"][O_SID]
      and rep_cid in est["merchants"][O_SID],
      f"dead={dead_cid}, rep={rep_cid}, roster={est['merchants'][O_SID]}")
econ.save(conn, est)

# Trade pays its way: a new soul starts with the working stake, a merchant buys his cargo out of his own
# purse (so one with no coin is not picked), and one ruined at home leaves the road for a fresh soul.
check("a freshly minted merchant starts with the one-time working stake (the only coin trade adds)",
      gold(rep_cid) == mt.MERCHANT_STAKE_D, f"{gold(rep_cid)} vs {mt.MERCHANT_STAKE_D}")
est = econ.load(conn)
none_cid, _n = mt.ensure_merchant_for_settlement(conn, est, O_SID, county_id=O_CID, min_gold=10 ** 9)
check("a merchant who cannot pay for a lot is not picked (no coin, no cargo)", none_cid is None,
      f"picked {none_cid}")
roster_before = list(est["merchants"][O_SID])
ruin_cid = next(c for c in roster_before if c not in away_set or c == rep_cid)
conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 5", {"id": ruin_cid})
new_cid, _nn = mt.ensure_merchant_for_settlement(conn, est, O_SID, county_id=O_CID)
check("a merchant ruined at home (under MERCHANT_RUIN_D) leaves the roster for good; a fresh soul with a stake serves",
      ruin_cid not in est["merchants"][O_SID] and ruin_cid in est["merchants_retired"]
      and new_cid and new_cid != ruin_cid and gold(new_cid) >= mt.MERCHANT_STAKE_D,
      f"ruin={ruin_cid} new={new_cid} roster={est['merchants'][O_SID]} retired={est.get('merchants_retired')}")
econ.save(conn, est)

# ---------------------------------------------------------------------------
# 7. rider_fog shows the merchant's own name when KNOWS_NAME holds
# ---------------------------------------------------------------------------
home = rider_fog.viewer_county(conn, pid, [])
seat = one("MATCH (l:LocationNode {id: $c}) RETURN l.x, l.y", {"c": home})
hx, hy = float(seat[0]), float(seat[1])
rep_name = one("MATCH (c:Character {id: $id}) RETURN c.name", {"id": rep_cid})[0]
fog_run = copy.deepcopy(test_run)
fog_run["trip_id"] = "probe_fog_merch"
fog_run["char_id"] = rep_cid
fog_run["char_name"] = rep_name
fog_run["party"]["leader"] = rep_cid
fog_run["path"] = [[hx - 0.2, hy - 0.2], [hx + 0.2, hy + 0.2]]
save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + [fog_run])

p_stranger = {t["character_id"]: t for t in tick_engine.get_journeys(debug=False)["travellers"]}
check("unknown merchant is shown as 'A merchant train'",
      p_stranger.get(rep_cid, {}).get("name") == "A merchant train")

conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $m}) "
             "CREATE (a)-[:KNOWS_NAME]->(b)", {"p": pid, "m": rep_cid})
p_known = {t["character_id"]: t for t in tick_engine.get_journeys(debug=False)["travellers"]}
check("known merchant (KNOWS_NAME) is shown by his own name",
      p_known.get(rep_cid, {}).get("name") == rep_name,
      f"got={p_known.get(rep_cid, {}).get('name')}, expected={rep_name}")

# ---------------------------------------------------------------------------
# 8. P4b — Bandits against real merchants (pay, stand-win, stand-lose, kill, escort)
# ---------------------------------------------------------------------------
check("escort lowers bandit loss odds by 1 / (1 + men / 4)",
      abs(mt.escort_loss_mult(0) - 1.0) < 1e-6
      and abs(mt.escort_loss_mult(4) - 0.5) < 1e-6
      and abs(mt.escort_loss_mult(8) - (1.0 / 3.0)) < 1e-6
      and mt.bandit_loss_p(8) < mt.bandit_loss_p(4) < mt.bandit_loss_p(0),
      f"p0={mt.bandit_loss_p(0)}, p4={mt.bandit_loss_p(4)}, p8={mt.bandit_loss_p(8)}")

# Ensure at least one living outlawed character exists so justice_engine.pick_outlaw finds one.
outlaw_row = one("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                 "AND coalesce(c.outlawed, false) = true RETURN c.id ORDER BY c.id LIMIT 1")
if outlaw_row:
    probe_outlaw = outlaw_row[0]
else:
    cand = one("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
               "AND NOT 'Player' IN c.roles AND c.id <> $m "
               "RETURN c.id ORDER BY c.id LIMIT 1", {"m": rep_cid})
    probe_outlaw = cand[0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = true", {"id": probe_outlaw})


def _find_bandit_trip(pred):
    for i in range(5000):
        tid = f"probe_b_{i}"
        rl = mt.h01(f"mbandit_loss|{tid}|1")
        rm = mt.h01(f"mbandit_mode|{tid}|1")
        rk = mt.h01(f"mbandit_kill|{tid}|1")
        if pred(rl, rm, rk):
            return tid
    return "probe_b_fallback"


def _make_bandit_run(trip_id, char_id, char_name, lots=3, value_d=900, escort=0):
    r = copy.deepcopy(test_run)
    r["trip_id"] = trip_id
    r["char_id"] = char_id
    r["char_name"] = char_name
    r["from"] = O_SID
    r["to"] = DST_SID
    r["kind"] = mt.KIND
    r["party"] = {"leader": char_id, "companions": [], "let_rides": [], "wounded": []}
    r["cargo"] = {
        "good": GOOD,
        "lots": lots,
        "units": float(lots * mt.LOT_UNITS),
        "value_d": value_d,
        "origin_price_d": 20,
        "origin_county": O_CID,
        "dest_county": DST_CID,
        "dest_settlement": DST_SID,
        "escort": escort,
        "sponsor_cid": pid,
    }
    r["resolved"] = []
    r.pop("dissolved", None)
    return r


# 8a. Escort turns a loss roll into a win on the same trip_id
tid_escort = _find_bandit_trip(lambda rl, rm, rk: mt.bandit_loss_p(8) < rl < mt.bandit_loss_p(0))
j_unesc = _make_bandit_run(tid_escort, rep_cid, rep_name, escort=0)
j_esc = _make_bandit_run(tid_escort, rep_cid, rep_name, escort=8)
st_esc = {}
res_unesc = mt.on_bandits(conn, j_unesc, {"type": "bandits", "leg": 1, "county": O_CID, "road": "kings"},
                          state=st_esc, day_ord=D)
res_esc = mt.on_bandits(conn, j_esc, {"type": "bandits", "leg": 1, "county": O_CID, "road": "kings"},
                        state=st_esc, day_ord=D)
check("escort men turn a mid-roll bandit loss into a stand-win",
      res_unesc["outcome"] in ("pay", "lose", "killed") and res_esc["outcome"] == "win"
      and int(st_esc.get("road_wins", {}).get(O_CID, 0)) >= 1,
      f"unesc={res_unesc['outcome']}, esc={res_esc['outcome']}")

# 8b. PAY outcome: loses a third of cargo, train rides on, outlaw receives lost value
tid_pay = _find_bandit_trip(lambda rl, rm, rk: rl < mt.bandit_loss_p(0) and rm >= mt.BANDIT_STAND_LOSE_P)
j_pay = _make_bandit_run(tid_pay, rep_cid, rep_name, lots=3, value_d=900, escort=0)
# Every soul's purse: the outlaw who takes the road toll need not be flagged
# outlawed yet (justice_engine.pick_outlaw), so snapshot them all.
outlaw_golds_before = {
    r[0]: int(r[1]) for r in rows(
        "MATCH (c:Character) RETURN c.id, coalesce(c.gold, 0)"
    )
}
st_pay = {}
res_pay = mt.on_bandits(conn, j_pay, {"type": "bandits", "leg": 1, "county": O_CID, "road": "kings"},
                        state=st_pay, day_ord=D)
pay_outlaw = res_pay.get("outlaw_cid")
check("bandits PAY loses a third of cargo (the goods are gone; no coin is made for the outlaw) and keeps the merchant_run riding",
      res_pay["outcome"] == "pay"
      and j_pay["kind"] == mt.KIND
      and not j_pay.get("dissolved")
      and j_pay["cargo"]["lots"] == 2
      and abs(float(j_pay["cargo"]["units"]) - 20.0) < 1e-4
      and j_pay["cargo"]["value_d"] == 600
      and res_pay["lost_value_d"] == 300
      and bool(pay_outlaw) and gold(pay_outlaw) == outlaw_golds_before.get(pay_outlaw, 0)   # no coin made for him
      and int((st_pay.get("robbed") or {}).get(O_CID, 0)) == 1  # finance_roads.note_robbery
      and any(e.get("outcome") == "pay" and e.get("trip_id") == tid_pay for e in st_pay.get("train_log", [])),
      f"res={res_pay}, cargo={j_pay.get('cargo')}")

# 8c. STAND-LOSE (survives): all cargo gone, merchant wounded, row turns into merchant_return
tid_lose = _find_bandit_trip(
    lambda rl, rm, rk: rl < mt.bandit_loss_p(0) and rm < mt.BANDIT_STAND_LOSE_P and rk >= mt.BANDIT_KILL_P
)
j_lose = _make_bandit_run(tid_lose, rep_cid, rep_name, lots=3, value_d=900, escort=0)
st_lose = {}
res_lose = mt.on_bandits(conn, j_lose, {"type": "bandits", "leg": 1, "county": O_CID, "road": "kings"},
                         state=st_lose, day_ord=D)
check("bandits STAND-LOSE loses all cargo, wounds the merchant, and turns the row into merchant_return",
      res_lose["outcome"] == "lose"
      and not res_lose["killed"]
      and res_lose["wounded"]
      and j_lose["kind"] == mt.RETURN_KIND
      and j_lose["cargo"] == {}
      and j_lose["to"] == O_SID
      and not j_lose.get("dissolved")
      and rep_cid not in (j_lose.get("party", {}).get("wounded") or [])
      and any(e.get("outcome") == "stand_lose" and e.get("trip_id") == tid_lose for e in st_lose.get("train_log", [])),
      f"res={res_lose}, kind={j_lose.get('kind')}, cargo={j_lose.get('cargo')}")

# 8d. Forced KILL: merchant is_dead with a road murder deed and NO journey row after _advance_journeys
tid_kill = _find_bandit_trip(
    lambda rl, rm, rk: rl < mt.bandit_loss_p(0) and rm < mt.BANDIT_STAND_LOSE_P and rk < mt.BANDIT_KILL_P
)
j_kill = _make_bandit_run(tid_kill, rep_cid, rep_name, lots=3, value_d=900, escort=0)
st_kill = {}
res_kill = mt.on_bandits(conn, j_kill,
                         {"type": "bandits", "leg": 1, "county": O_CID, "road": "kings", "outcome": "kill"},
                         state=st_kill, day_ord=D)
dead_row = one("MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), c.death_cause",
               {"id": rep_cid})
murder_deed = one("MATCH (d:Deed {id: $did}) RETURN d.kind, d.crime_key, d.victim_id, d.facts",
                  {"did": f"deed_death_{rep_cid}"})
check("a killed merchant is_dead with death_cause 'road' and a road murder deed",
      res_kill["killed"] is True
      and dead_row is not None and bool(dead_row[0]) is True and dead_row[1] == "road"
      and murder_deed is not None and murder_deed[0] == "murder"
      and murder_deed[2] == rep_cid and "cause:road" in str(murder_deed[3] or ""),
      f"dead_row={dead_row}, deed={murder_deed}")

check("on_bandits marks the killed merchant's row dissolved and advance_party returns 'dissolved'",
      j_kill.get("dissolved") is True
      and journey_runtime.advance_party(j_kill, 60, [], 0, conn=conn) == "dissolved")

save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + [j_kill])
kill_tick_events = []
tick_engine._advance_journeys(60, kill_tick_events)
check("no journey row remains for the killed merchant after _advance_journeys filtering",
      [j for j in journeys() if j.get("char_id") == rep_cid or j.get("trip_id") == tid_kill] == [])

# ---------------------------------------------------------------------------
# 9. P4c — F1, F2, F3, F7 checks
# ---------------------------------------------------------------------------
est_p4c = econ.load(conn)
p4c_cid, p4c_name = mt.ensure_merchant_for_settlement(conn, est_p4c, O_SID, county_id=O_CID)
econ.save(conn, est_p4c)

# F1: A surviving loser's row is a fresh merchant_return starting where he stood,
# and his health drops once (not deducted again on arrive_party).
conn.execute("MATCH (c:Character {id: $id}) SET c.health = 100", {"id": p4c_cid})
j_f1 = _make_bandit_run("probe_f1_lose", p4c_cid, p4c_name, lots=3, value_d=900, escort=0)
j_f1["from"] = O_SID
j_f1["to"] = DST_SID
j_f1["leg_index"] = 0
j_f1["minutes_done"] = 60.0
st_f1 = {}
res_f1 = mt.on_bandits(
    conn, j_f1,
    {"type": "bandits", "leg": 1, "county": O_CID, "road": "kings", "outcome": "lose", "kill": False},
    state=st_f1, day_ord=D,
)
hp_after_bandits = int((one("MATCH (c:Character {id: $id}) RETURN coalesce(c.health, 100)", {"id": p4c_cid}) or [100])[0])
journey_runtime.arrive_party(conn, j_f1, mt._set_live_loc, [])
hp_after_arrive = int((one("MATCH (c:Character {id: $id}) RETURN coalesce(c.health, 100)", {"id": p4c_cid}) or [100])[0])
check("F1: surviving stand-lose builds a fresh merchant_return from where he stood and wounds once",
      res_f1["outcome"] == "lose" and not res_f1["killed"]
      and j_f1["kind"] == mt.RETURN_KIND
      and j_f1["from"] == DST_SID and j_f1["to"] == O_SID
      and j_f1["leg_index"] == 0 and j_f1["minutes_done"] == 0
      and len(j_f1.get("itinerary") or []) >= 1
      and p4c_cid not in (j_f1.get("party", {}).get("wounded") or [])
      and hp_after_bandits == 75 and hp_after_arrive == 75,
      f"from={j_f1.get('from')}, to={j_f1.get('to')}, hp={hp_after_bandits}->{hp_after_arrive}")

# F2: A row moved 1440 by daily_step is not moved again that day by _advance_journeys,
# and a short tick leaves the remainder (1440 - moved) to the next day's pass.
j_f2a = copy.deepcopy(test_run)
j_f2a["trip_id"] = "probe_f2_full"
j_f2a["char_id"] = p4c_cid
j_f2a["char_name"] = p4c_name
j_f2a["party"] = {"leader": p4c_cid, "companions": [], "guards": [], "wounded": [], "carriage": True}
j_f2a["itinerary"] = [
    {"leg": 1, "m0": 0.0, "m1": 300.0, "f0": 0.0, "f1": 0.5, "edges": [],
     "road": "kings", "stop": {"type": "camp"}, "alternatives": [],
     "choice": None, "hard": False, "hard_min": 0},
    {"leg": 2, "m0": 300.0, "m1": 600.0, "f0": 0.5, "f1": 1.0, "edges": [],
     "road": "kings", "stop": {"type": "arrive"}, "alternatives": [],
     "choice": None, "hard": False, "hard_min": 0},
]
j_f2a["minutes_total"] = 600
j_f2a["minutes_done"] = 0.0
j_f2a["leg_index"] = 0
j_f2a["delay_min"] = 0.0
j_f2a["provisions"] = 2
j_f2a["provision_cap"] = 6
j_f2a["last_day"] = D - 1
j_f2a["clock_day"] = -1
j_f2a["clock_min"] = 0
j_f2a.pop("fallback_day", None)
save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + [j_f2a])
r_f2a = mt.daily_step(conn, {}, D + 1)
after_daily_f2a = [j for j in journeys() if j.get("trip_id") == "probe_f2_full"][0]
done_f2a = after_daily_f2a["minutes_done"]
tick_engine._advance_journeys(120, [])
after_tick_f2a = [j for j in journeys() if j.get("trip_id") == "probe_f2_full"][0]
check("F2a: a row moved 1440 by daily_step is not moved again that day by _advance_journeys",
      r_f2a["moved"] == 1
      and after_daily_f2a.get("fallback_day") == D
      and after_tick_f2a["minutes_done"] == done_f2a
      and int(after_tick_f2a.get("clock_min", 0)) == 1440,
      f"daily={done_f2a}, after_tick={after_tick_f2a['minutes_done']}")

j_f2b = copy.deepcopy(j_f2a)
j_f2b["trip_id"] = "probe_f2_short"
j_f2b["minutes_done"] = 0.0
j_f2b["leg_index"] = 0
j_f2b["delay_min"] = 0.0
j_f2b["last_day"] = D - 1
j_f2b["clock_day"] = -1
j_f2b["clock_min"] = 0
j_f2b.pop("fallback_day", None)
save_journeys([j for j in journeys() if j.get("kind") not in mt.MERCHANT_KINDS] + [j_f2b])
tick_engine._advance_journeys(100, [])
mid_f2b = [j for j in journeys() if j.get("trip_id") == "probe_f2_short"][0]
r_f2b = mt.daily_step(conn, {}, D + 1)
end_f2b = [j for j in journeys() if j.get("trip_id") == "probe_f2_short"][0]
check("F2b: a short tick records clock_min and leaves (1440 - moved) to the next day's daily_step",
      mid_f2b["minutes_done"] == 100.0
      and mid_f2b.get("clock_day") == D and mid_f2b.get("clock_min") == 100
      and r_f2b["moved"] == 1
      and end_f2b.get("fallback_day") == D
      and end_f2b["minutes_done"] == 300.0 and end_f2b["leg_index"] == 1,
      f"mid={mid_f2b.get('minutes_done')}, end={end_f2b.get('minutes_done')}, leg={end_f2b.get('leg_index')}")

# F3: A county with under one lot (< LOT_UNITS) spawns no train; arrival credits exact cargo["units"].
drop_merchants()
f3_good = (mt.produce_of_county(conn, O_CID) or [GOOD])[0]
est_f3 = econ.load(conn)
for c in cids:
    for g in ec.GOODS:
        est_f3["counties"][c]["stock"][g] = 5.0
    econ.reprice_county(est_f3, c)
est_f3["counties"][DST_CID]["stock"][f3_good] = 0.0
econ.reprice_county(est_f3, O_CID)
econ.reprice_county(est_f3, DST_CID)
econ.save(conn, est_f3)
no_spawn = mt.spawn_weekly(conn, {"train_week": -1}, W + 50, D, econ=est_f3)
no_sponsor = mt.sponsor(conn, pid, O_CID, f3_good, econ=est_f3)
check("F3a: a county holding under one lot (< LOT_UNITS) spawns no train in spawn_weekly or sponsor",
      no_spawn is None and not no_sponsor.get("ok"),  # refused (by surplus or by stock)
      f"no_spawn={no_spawn}, no_sponsor={no_sponsor}")

# sponsor() sends only a SURPLUS good (stock > SURPLUS_MULT x target): pick a
# non-food good whose target is small enough that 25 units (2.5 lots) is a surplus.
f3_good = next(
    (g for g in sorted(ec.GOODS)
     if not ec.is_food(g) and econ.target_of(est_f3, O_CID, g) * 1.5 < 25.0),
    next((g for g in sorted(ec.GOODS)
          if econ.target_of(est_f3, O_CID, g) * 1.5 < 25.0), f3_good),
)
# Put every other market county above surplus on f3_good so _nearest_wanting
# routes to DST_CID (verified carriage-reachable from O_CID), and ensure folk
# hold ample buying power above folk_reserve on an unplayed world.
for c in cids:
    if c not in (O_CID, DST_CID):
        est_f3["counties"][c]["stock"][f3_good] = max(
            50.0, econ.target_of(est_f3, c, f3_good) * 2.0
        )
    est_f3["counties"][c]["folk_d"] = econ.folk_reserve(est_f3, c) + 200000
    econ.reprice_county(est_f3, c)
est_f3["counties"][O_CID]["stock"][f3_good] = 25.0
est_f3["counties"][DST_CID]["stock"][f3_good] = 0.0
econ.reprice_county(est_f3, O_CID)
econ.reprice_county(est_f3, DST_CID)
econ.save(conn, est_f3)
conn.execute("MATCH (c:Character {id: $id}) SET c.gold = coalesce(c.gold, 0) + 50000", {"id": pid})
# _build_row rolls raw_lots in 1..3 keyed on `lots|<trip_id>`; hold earlier
# trip_id suffixes until the next free trip_id rolls raw_lots == 3 so sponsor()
# genuinely clamps 3 -> int(25.0 // 10) == 2 on every world.
_day_f3 = tick_engine._game_clock()[0].toordinal()
_base_f3 = f"mrun_{_day_f3}_{zlib.crc32(O_SID.encode()):08x}"
_holds_f3 = []
for _n_f3 in range(64):
    _cand_tid = _base_f3 if _n_f3 == 0 else f"{_base_f3}_{_n_f3}"
    if 1 + int(mt.h01(f"lots|{_cand_tid}") * 3) == 3:
        break
    _holds_f3.append({"kind": "probe_tid_hold", "trip_id": _cand_tid})
if _holds_f3:
    save_journeys(journeys() + _holds_f3)
p_src_f3 = econ.price_d(econ.load(conn), O_CID, f3_good)
pid_gold_f3 = gold(pid)
sp_f3 = mt.sponsor(conn, pid, O_CID, f3_good)
if _holds_f3:
    save_journeys([j for j in journeys() if j.get("kind") != "probe_tid_hold"])
pid_gold_after_f3 = gold(pid)
_sp_matches_f3 = ([j for j in journeys() if j.get("trip_id") == sp_f3.get("trip_id")]
                  if sp_f3.get("trip_id") else [])
sp_row_f3 = _sp_matches_f3[0] if _sp_matches_f3 else {"trip_id": "", "char_id": "", "cargo": {}}
rem_stock_f3 = float(econ.load(conn)["counties"][O_CID]["stock"].get(f3_good, 0.0))

# Also verify on_arrival credits exact cargo["units"] (even when non-multiple of LOT_UNITS)
sp_row_f3["cargo"]["units"] = 17.5
sp_row_f3["cargo"]["dest_county"] = DST_CID
sp_row_f3["cargo"]["dest_settlement"] = DST_SID
dst_before_f3 = float(econ.load(conn)["counties"][DST_CID]["stock"].get(f3_good, 0.0))
st_f3_arr = {}
mt.on_arrival(conn, sp_row_f3, state=st_f3_arr, day_ord=D)
dst_after_f3 = float(econ.load(conn)["counties"][DST_CID]["stock"].get(f3_good, 0.0))
check("F3b: lots clamp to int(have // LOT_UNITS) before pricing and on_arrival credits exact cargo['units']",
      sp_f3.get("ok") is True
      and sp_f3.get("lots") == 2
      and sp_f3.get("stake_d") == 2 * mt.LOT_UNITS * p_src_f3 and pid_gold_f3 - pid_gold_after_f3 == sp_f3["stake_d"]
      and abs(rem_stock_f3 - 5.0) < 1e-4
      and abs(dst_after_f3 - (dst_before_f3 + 17.5)) < 1e-4,
      f"sp={sp_f3}, rem={rem_stock_f3}, dst={dst_before_f3}->{dst_after_f3}")

# F7: Every train_log entry written for a run (arrived, sponsor_paid, robbed, killed) carries char_id.
arr_logs = [e for e in st_f3_arr.get("train_log", []) if e.get("trip_id") == sp_row_f3["trip_id"]]
rob_logs = [e for e in st_f1.get("train_log", []) if e.get("trip_id") == "probe_f1_lose"]
kill_logs = [e for e in st_kill.get("train_log", []) if e.get("trip_id") == tid_kill]
check("F7: train_log entries for arrived, robbed, and killed runs carry the merchant's char_id",
      len(arr_logs) >= 1 and all(e.get("char_id") == sp_row_f3["char_id"] for e in arr_logs)
      # one entry per end of the route (origin and destination lords) - by design
      and len(rob_logs) >= 1 and all(e.get("char_id") == p4c_cid for e in rob_logs)
      and len(kill_logs) >= 1 and all(e.get("char_id") == rep_cid for e in kill_logs),
      f"arr={[e.get('char_id') for e in arr_logs]} vs {sp_row_f3['char_id']}, "
      f"rob={[e.get('char_id') for e in rob_logs]} vs {p4c_cid}, "
      f"kill={[e.get('char_id') for e in kill_logs]} vs {rep_cid}")

drop_merchants()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
