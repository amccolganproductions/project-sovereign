"""
Carts probe — Commodities Wave 2 (Phase B1): the steward's carts, real Carter
souls, weekly 4-duty routing, barn runs, sale/dues accounting, forbid_export,
and bandit loss (`db/carts.py`, `db/merchant_travel.py`).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe carts_probe
"""
import datetime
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
from db import (       # noqa: E402
    carts,
    econ,
    econ_catalog as ec,
    finance_engine as fe,
    merchant_travel as mt,
    purse,
)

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


def clear_merchant_journeys():
    all_j = tick_engine._load_journeys()
    tick_engine._save_journeys([j for j in all_j if j.get("kind") not in mt.MERCHANT_KINDS])


pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
d_date = tick_engine._game_clock()[0]
D = d_date.toordinal()

# Find the player's primary title with a county seat in the road network
w = mt.hop_table(conn)
held_rows = rows(
    "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
    "RETURN t.id, t.tier ORDER BY t.id",
    {"p": pid},
)
title_id = ""
held_cid = ""
for tid, _tier in held_rows:
    cids = carts._held_counties_of(conn, pid, tid)
    for c in cids:
        if c in w["market"]:
            title_id = tid
            held_cid = c
            break
    if title_id:
        break

if not title_id:
    title_id = held_rows[0][0]
    held_cids_all = carts._held_counties_of(conn, pid, title_id)
    held_cid = held_cids_all[0] if held_cids_all else sorted(w["market"])[0]

reach_all = carts._reachable_counties(w, [held_cid])
nbr_cid = next((c for c in reach_all if c != held_cid), None)
check("player has a held county and a reachable neighbour within road hops",
      bool(title_id and held_cid and nbr_cid),
      f"title={title_id}, held={held_cid}, nbr={nbr_cid}")

clear_merchant_journeys()
est = econ.load(conn)
econ.ensure_seeded(conn, est, today_ord=D, d=d_date)
est["carts"] = {}
econ.save(conn, est)

# Ensure the player's title has ample coin for testing
conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": title_id})
bal_before = purse.balance(conn, (purse.TITLE, title_id))


def folk_sum(st):
    return sum(int((c or {}).get("folk_d") or 0) for c in (st.get("counties") or {}).values())


# ---------------------------------------------------------------------------
# 1. Buy a cart: purse falls by 480d, a living Carter soul exists at the seat
# ---------------------------------------------------------------------------
folk_pre_buy = folk_sum(econ.load(conn))
buy_res = carts.buy(conn, pid, title_id)
bal_after = purse.balance(conn, (purse.TITLE, title_id))
check("the wain's 480d reached the seat county's folk (coin-conservation, 10-25: was burned)",
      buy_res.get("ok") is True and folk_sum(econ.load(conn)) - folk_pre_buy == carts.CART_COST_D,
      f"folk {folk_pre_buy} -> {folk_sum(econ.load(conn))}")
cart_id = buy_res.get("cart_id") or ""
carter_cid = buy_res.get("carter") or ""

check("carts.buy succeeds and charges 480d from the title purse",
      buy_res.get("ok") is True and bal_before - bal_after == carts.CART_COST_D,
      f"res={buy_res}, before={bal_before}, after={bal_after}")

carter_row = one(
    "MATCH (c:Character {id: $id}) "
    "OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
    "RETURN c.name, c.roles, coalesce(c.is_dead, false), l.id",
    {"id": carter_cid},
)
est = econ.load(conn)
cart_rec = (est.get("carts") or {}).get(cart_id) or {}
expected_seat = cart_rec.get("home_fort") or cart_rec.get("home_sid")
home_sid = cart_rec.get("home_sid") or ""
from db import workplace as _wp_cp
carter_loc = carter_row[3] if carter_row else None
in_home_house = bool(
    home_sid and carter_loc and one(
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode {id: $lid}) "
        "WHERE l.type = 'Structure' RETURN l.id ORDER BY l.id LIMIT 1",
        {"sid": home_sid, "lid": carter_loc},
    )
)
carter_wp = _wp_cp.workplace_of(conn, carter_cid)
home_stables = _wp_cp.find_workplace_in(conn, home_sid, ("Stables",)) if home_sid else None
valid_wps = {x for x in (expected_seat, home_stables) if x}
check("minted carter is a living Character with role Carter housed at seat/town with WORKS_AT",
      bool(carter_row)
      and "Carter" in (carter_row[1] or [])
      and not bool(carter_row[2])
      and (carter_loc == expected_seat or in_home_house)
      and bool(carter_wp) and carter_wp in valid_wps,
      f"carter_row={carter_row}, seat={expected_seat}, home_sid={home_sid}, wp={carter_wp}, valid_wps={valid_wps}")

v0 = carts.view(conn, est, title_id)
check("carts.view lists the new cart at home",
      len(v0.get("carts") or []) == 1
      and v0["carts"][0]["id"] == cart_id
      and v0["carts"][0]["state"] == "home"
      and v0["cost_d"] == 480
      and v0["upkeep_d"] == 10,
      f"view={v0}")

# ---------------------------------------------------------------------------
# 2. A week with a Lean held county sends the cart for food from a fed county
# ---------------------------------------------------------------------------
# Set held county to Lean (30 days of food) and neighbour county to Plenty (180 days of grain)
all_held_cids = carts._held_counties_of(conn, pid, title_id)
scope_cids = sorted(set(reach_all) | set(carts._reachable_counties(w, all_held_cids)))
est["edicts"] = {}
for cid_k in scope_cids:
    c_rec = econ.county(est, cid_k)
    pop_k = max(100, int(c_rec.get("pop") or 300))
    for g in list((c_rec.get("stock") or {}).keys()):
        if ec.is_food(g):
            c_rec["stock"][g] = 0.0
    if cid_k == held_cid:
        # Lean band: between 25 and 60 days of food
        c_rec["stock"]["grain_sack"] = round((pop_k * 35.0) / ec.good_food_pd("grain_sack"), 2)
    elif cid_k == nbr_cid:
        # Plenty band: > 130 days of food
        c_rec["stock"]["grain_sack"] = round((pop_k * 180.0) / ec.good_food_pd("grain_sack") + 60.0, 2)
    else:
        # Enough band (~70 days), lower than nbr_cid
        c_rec["stock"]["grain_sack"] = round((pop_k * 70.0) / ec.good_food_pd("grain_sack"), 2)
    # band_of returns the STORED band (the weekly step recomputes it), so set
    # the band the stock above stands for.
    c_rec["band"] = (ec.BAND_LEAN if cid_k == held_cid
                     else ec.BAND_PLENTY if cid_k == nbr_cid else ec.BAND_ENOUGH)
    econ.reprice_county(est, cid_k)

check("held county is Lean and neighbour county is Plenty before weekly step",
      econ.band_of(est, held_cid) == ec.BAND_LEAN
      and econ.band_of(est, nbr_cid) == ec.BAND_PLENTY,
      f"held={econ.band_of(est, held_cid)}, nbr={econ.band_of(est, nbr_cid)}")

fin_state = fe._load_state(conn)
fin_state.setdefault("policy", {}).setdefault(title_id, {})["focus"] = "accounts"
fe._save_state(conn, fin_state)

nbr_grain_before = float(econ.county(est, nbr_cid)["stock"].get("grain_sack", 0.0))
held_grain_before = float(econ.county(est, held_cid)["stock"].get("grain_sack", 0.0))

nbr_title = mt.tolls.county_title(conn, nbr_cid)
p_nbr = max(1, int(econ.price_d(est, nbr_cid, "grain_sack")))
# v2.19 B: the held county's store is its FOLK's - they buy the cart's grain from their lord - so they must
# hold more than their reserve to be a buyer at all
econ.county(est, held_cid)["folk_d"] = econ.folk_reserve(est, held_cid) + 20000
t_before_wk, n_before_wk = purse.balance(conn, (purse.TITLE, title_id)), purse.balance(conn, (purse.TITLE, nbr_title))
folk_pre_wk = folk_sum(est)
load_d = int(round(carts.CART_UNITS * p_nbr))
dues_n = mt.market_dues(load_d, mt.dues_mult(conn, fin_state, nbr_title, nbr_cid))
carts.weekly(conn, fe, fin_state, d_date, D, econ=est)
check("the cart's 10d weekly upkeep reached its home county's folk (was burned), and the neighbour's folk "
      "were paid for the load less the market dues",
      folk_sum(est) - folk_pre_wk == carts.CART_UPKEEP_D + load_d - dues_n,
      f"folk {folk_pre_wk} -> {folk_sum(est)}")
econ.save(conn, est)
check("trade pays its way: the cart's load is BOUGHT from the neighbour county's store - the lord's chest pays "
      "its FOLK the price less the dues and ITS title the dues (v2.19 B); the coin is not burned",
      purse.balance(conn, (purse.TITLE, nbr_title)) - n_before_wk == dues_n and dues_n > 0
      and t_before_wk - purse.balance(conn, (purse.TITLE, title_id)) == load_d + carts.CART_UPKEEP_D,
      f"nbr +{purse.balance(conn, (purse.TITLE, nbr_title)) - n_before_wk} (dues {dues_n}), "
      f"lord -{t_before_wk - purse.balance(conn, (purse.TITLE, title_id))}, load {load_d}")

all_j = mt._journeys(conn)
cart_j = next((j for j in all_j if (j.get("cargo") or {}).get("cart_id") == cart_id), None)
check("carts.weekly dispatches the cart for grain from the Plenty neighbour to the Lean held county",
      cart_j is not None
      and cart_j.get("kind") == mt.KIND
      and (cart_j.get("cargo") or {}).get("origin_county") == nbr_cid
      and (cart_j.get("cargo") or {}).get("dest_county") == held_cid
      and (cart_j.get("cargo") or {}).get("good") == "grain_sack"
      and abs(float((cart_j.get("cargo") or {}).get("units") or 0.0) - carts.CART_UNITS) < 1e-6,
      f"cart_j={cart_j}")

nbr_grain_after_depart = float(econ.county(est, nbr_cid)["stock"].get("grain_sack", 0.0))
check("neighbour county store drops by 20 units on departure",
      abs((nbr_grain_before - nbr_grain_after_depart) - carts.CART_UNITS) < 0.05,
      f"before={nbr_grain_before}, after={nbr_grain_after_depart}")

check("merchant_travel._live excludes cart rows so carts never count toward MAX_TRAINS",
      all((j.get("cargo") or {}).get("cart_id") != cart_id for j in mt._live(all_j)),
      f"_live={mt._live(all_j)}")

v_out = carts.view(conn, est, title_id)
check("carts.view reports state == 'out' while on outbound leg",
      v_out["carts"][0]["state"] == "out"
      and v_out["carts"][0]["good"] == "grain_sack"
      and v_out["carts"][0]["units"] == carts.CART_UNITS,
      f"view={v_out['carts'][0]}")

# ---------------------------------------------------------------------------
# 3. Sell is refused while the cart is out on the road
# ---------------------------------------------------------------------------
sell_out = carts.sell(conn, pid, title_id, cart_id)
check("carts.sell is refused with reason 'cart_out' while the cart is on the road",
      sell_out.get("ok") is False and sell_out.get("reason") == "cart_out",
      f"sell_out={sell_out}")

# ---------------------------------------------------------------------------
# 4. Outbound arrival: destination store rises, title purse is paid, return row built
# ---------------------------------------------------------------------------
p_dst = max(1, int(econ.price_d(est, held_cid, "grain_sack")))
bal_pre_arrival = purse.balance(conn, (purse.TITLE, title_id))
held_title = mt.tolls.county_title(conn, held_cid)
held_t_pre = purse.balance(conn, (purse.TITLE, held_title)) if held_title and held_title != title_id else 0
held_folk_pre = int(econ.county(est, held_cid).get("folk_d") or 0)

# Advance the outbound journey to arrival and run mt.daily_step
all_j = mt._journeys(conn)
for j in all_j:
    if (j.get("cargo") or {}).get("cart_id") == cart_id:
        j["leg_index"] = len(j.get("itinerary") or [])
        j["minutes_done"] = j.get("minutes_total") or 0
mt._save_journeys(conn, all_j)
mt.daily_step(conn, fin_state, D + 1)

est = econ.load(conn)
held_grain_after_arr = float(econ.county(est, held_cid)["stock"].get("grain_sack", 0.0))
bal_post_arrival = purse.balance(conn, (purse.TITLE, title_id))
expected_sale_d = int(round(carts.CART_UNITS * p_dst))

check("on outbound arrival, held county store rises by the cart's 20 units",
      abs((held_grain_after_arr - held_grain_before) - carts.CART_UNITS) < 0.05,
      f"before={held_grain_before}, after={held_grain_after_arr}")

held_t_post = purse.balance(conn, (purse.TITLE, held_title)) if held_title and held_title != title_id else 0
held_folk_paid = held_folk_pre - int(econ.county(est, held_cid).get("folk_d") or 0)
check("on outbound arrival in the lord's own county its FOLK buy the grain (v2.19 B: the store is theirs): they "
      "pay the whole price, and it reaches the lord's own titles - the cart's owner the price less the dues, "
      "the county's title the dues (his own) - nothing minted, nothing burned",
      held_folk_paid == expected_sale_d
      and (bal_post_arrival - bal_pre_arrival) + (held_t_post - held_t_pre) == expected_sale_d,
      f"folk paid {held_folk_paid}, owner +{bal_post_arrival - bal_pre_arrival}, "
      f"county title +{held_t_post - held_t_pre}, want {expected_sale_d}")

all_j = mt._journeys(conn)
ret_j = next(
    (j for j in all_j
     if j.get("kind") == mt.RETURN_KIND
     and (j.get("cargo") or {}).get("cart_id") == cart_id),
    None,
)
check("outbound arrival builds a merchant_return row carrying cargo.cart_id and owner_title",
      ret_j is not None
      and (ret_j.get("cargo") or {}).get("cart_id") == cart_id
      and (ret_j.get("cargo") or {}).get("owner_title") == title_id,
      f"ret_j={ret_j}")

v_ret = carts.view(conn, est, title_id)
check("carts.view reports state == 'returning' on the return leg",
      v_ret["carts"][0]["state"] == "returning",
      f"view={v_ret['carts'][0]}")

# ---------------------------------------------------------------------------
# 5. Return row arrives home and frees the cart
# ---------------------------------------------------------------------------
for j in all_j:
    if j.get("kind") == mt.RETURN_KIND and (j.get("cargo") or {}).get("cart_id") == cart_id:
        j["leg_index"] = len(j.get("itinerary") or [])
        j["minutes_done"] = j.get("minutes_total") or 0
mt._save_journeys(conn, all_j)
mt.daily_step(conn, fin_state, D + 2)

est = econ.load(conn)
cart_rec = est["carts"][cart_id]
v_home = carts.view(conn, est, title_id)
check("return arrival clears cart['trip'] and sets state back to 'home' with runs == 1",
      cart_rec.get("trip") == ""
      and v_home["carts"][0]["state"] == "home"
      and v_home["carts"][0]["runs"] == 1,
      f"cart_rec={cart_rec}, view={v_home['carts'][0]}")

# ---------------------------------------------------------------------------
# 6. Barn run (focus == 'stores') delivers to barn and pays no sale and no dues
# ---------------------------------------------------------------------------
# Make held_cid Enough (so it doesn't trigger county-relief) and set focus to 'stores'
pop_h = max(100, int(econ.county(est, held_cid).get("pop") or 300))
econ.county(est, held_cid)["stock"]["grain_sack"] = round((pop_h * 80.0) / ec.good_food_pd("grain_sack"), 2)
econ.county(est, held_cid)["band"] = ec.BAND_ENOUGH
econ.reprice_county(est, held_cid)
econ.save(conn, est)

fin_state.setdefault("policy", {}).setdefault(title_id, {})["focus"] = "stores"
fe._save_state(conn, fin_state)

home_fort = cart_rec.get("home_fort")
barn_before = float(econ.barn(est, home_fort).get("grain_sack", 0.0))
D_barn = D + 7
carts.weekly(conn, fe, fin_state, datetime.date.fromordinal(D_barn), D_barn, econ=est)
econ.save(conn, est)

all_j = mt._journeys(conn)
barn_j = next((j for j in all_j if (j.get("cargo") or {}).get("cart_id") == cart_id), None)
check("under focus 'stores', cart sets out with to_barn == home_fort",
      barn_j is not None and (barn_j.get("cargo") or {}).get("to_barn") == home_fort,
      f"barn_j={barn_j}")

bal_pre_barn_arr = purse.balance(conn, (purse.TITLE, title_id))
for j in all_j:
    if (j.get("cargo") or {}).get("cart_id") == cart_id:
        j["leg_index"] = len(j.get("itinerary") or [])
        j["minutes_done"] = j.get("minutes_total") or 0
mt._save_journeys(conn, all_j)
mt.daily_step(conn, fin_state, D_barn + 1)

est = econ.load(conn)
barn_after = float(econ.barn(est, home_fort).get("grain_sack", 0.0))
bal_post_barn_arr = purse.balance(conn, (purse.TITLE, title_id))
check("barn run adds grain to the lord's barn and pays no sale and no dues",
      abs((barn_after - barn_before) - carts.CART_UNITS) < 0.05
      and bal_post_barn_arr == bal_pre_barn_arr,
      f"barn_before={barn_before}, barn_after={barn_after}, bal_delta={bal_post_barn_arr - bal_pre_barn_arr}")

# Finish the return leg from the barn run
all_j = mt._journeys(conn)
for j in all_j:
    if j.get("kind") == mt.RETURN_KIND and (j.get("cargo") or {}).get("cart_id") == cart_id:
        j["leg_index"] = len(j.get("itinerary") or [])
        j["minutes_done"] = j.get("minutes_total") or 0
mt._save_journeys(conn, all_j)
mt.daily_step(conn, fin_state, D_barn + 2)

# ---------------------------------------------------------------------------
# 7. `forbid_export` blocks a food run from a county under the edict
# ---------------------------------------------------------------------------
est = econ.load(conn)
fin_state.setdefault("policy", {}).setdefault(title_id, {})["focus"] = "accounts"
fe._save_state(conn, fin_state)

# Set held_cid to Lean, nbr_cid to Plenty with forbid_export active, and all other
# reachable counties to have < LOT_UNITS of food so only nbr_cid has food.
D_fe = D + 14
est["edicts"] = {}
for cid_k in scope_cids:
    c_rec = econ.county(est, cid_k)
    for g in list((c_rec.get("stock") or {}).keys()):
        c_rec["stock"][g] = 0.0
    if cid_k == held_cid:
        c_rec["stock"]["grain_sack"] = round((pop_h * 30.0) / ec.good_food_pd("grain_sack"), 2)
    elif cid_k == nbr_cid:
        c_rec["stock"]["grain_sack"] = 500.0
        econ.set_edict(est, nbr_cid, "forbid_export", D_fe + 30)
    # band_of returns the STORED band (the weekly step recomputes it), so set
    # the band the stock above stands for.
    c_rec["band"] = (ec.BAND_LEAN if cid_k == held_cid
                     else ec.BAND_PLENTY if cid_k == nbr_cid else ec.BAND_ENOUGH)
    econ.reprice_county(est, cid_k)
# Also clear barn so Duty 4 cannot export from barn
est.get("barns", {}).pop(home_fort, None)
econ.save(conn, est)

carts.weekly(conn, fe, fin_state, datetime.date.fromordinal(D_fe), D_fe, econ=est)
econ.save(conn, est)
all_j = mt._journeys(conn)
fe_j = next((j for j in all_j if (j.get("cargo") or {}).get("cart_id") == cart_id), None)
check("forbid_export blocks carts.weekly from taking food out of the county under edict",
      fe_j is None and est["carts"][cart_id].get("trip") == "",
      f"fe_j={fe_j}")

# ---------------------------------------------------------------------------
# 8. A killed carter in on_bandits loses the cart
# ---------------------------------------------------------------------------
# Lift forbid_export so the cart departs, then simulate bandit defeat killing the carter
est["edicts"] = {}
D_ban = D + 21
carts.weekly(conn, fe, fin_state, datetime.date.fromordinal(D_ban), D_ban, econ=est)
econ.save(conn, est)

all_j = mt._journeys(conn)
ban_j = next((j for j in all_j if (j.get("cargo") or {}).get("cart_id") == cart_id), None)
check("cart sets out once forbid_export is lifted", ban_j is not None)

if ban_j is not None:
    mt.on_bandits(
        conn, ban_j,
        {"type": "bandits", "leg": 1, "county": nbr_cid, "road": "kings", "outcome": "kill"},
        day_ord=D_ban,
    )
est = econ.load(conn)
fin_after_ban = fe._load_state(conn)
check("a killed carter in on_bandits removes the cart from econ['carts'] and pushes a tiding",
      cart_id not in (est.get("carts") or {})
      and any("slain on the" in t and "the cart was lost" in t for t in (fin_after_ban.get("tidings") or [])),
      f"carts={est.get('carts')}, tidings={fin_after_ban.get('tidings')}")
clear_merchant_journeys()

# ---------------------------------------------------------------------------
# 9. Review FY2 checks (F05 weekly refund, F05 signed net_d/dues, F08 ownership)
#    + Buy and sell a cart at home: refunds half cost (240d)
# ---------------------------------------------------------------------------
buy2 = carts.buy(conn, pid, title_id)
cart_id2 = buy2.get("cart_id") or ""
est = econ.load(conn)

# 9a (F05): carts.weekly takes goods first, builds row, then pays; if _build_row
# fails, goods are refunded and coin is not lost.
D_fail = D + 28
nbr_grain_pre_fail = float(econ.county(est, nbr_cid)["stock"].get("grain_sack", 0.0))
bal_pre_fail = purse.balance(conn, (purse.TITLE, title_id))
_orig_build_row = mt._build_row
try:
    mt._build_row = lambda *a, **kw: None
    carts.weekly(conn, fe, fin_state, datetime.date.fromordinal(D_fail), D_fail, econ=est)
finally:
    mt._build_row = _orig_build_row
nbr_grain_post_fail = float(econ.county(est, nbr_cid)["stock"].get("grain_sack", 0.0))
bal_post_fail = purse.balance(conn, (purse.TITLE, title_id))
check("carts.weekly refunds taken goods and loses no load coin when _build_row fails",
      abs(nbr_grain_post_fail - nbr_grain_pre_fail) < 1e-6
      and (bal_pre_fail - bal_post_fail) == carts.CART_UPKEEP_D
      and est["carts"][cart_id2].get("trip") == "",
      f"grain_pre={nbr_grain_pre_fail}, grain_post={nbr_grain_post_fail}, "
      f"bal_diff={bal_pre_fail - bal_post_fail}")

# 9b (F05): merchant_travel.on_arrival records net_d = sale_d - paid_d - dues
# (negative on a loss) and adds it (signed) to earned_d.
foreign_cid = next((c for c in reach_all if c not in all_held_cids), nbr_cid)
p_for = max(1, int(econ.price_d(est, foreign_cid, "grain_sack")))
loss_units = 10.0
loss_sale_d = int(round(loss_units * p_for))
loss_paid_d = loss_sale_d + 200
for_title = mt.tolls.county_title(conn, foreign_cid)
# v2.19 B: the county's folk buy the load - give them the purse to take all of it - and its title takes the
# market dues out of the price, unless that title IS the cart's owner (then the dues are his own)
econ.county(est, foreign_cid)["folk_d"] = econ.folk_reserve(est, foreign_cid) + 10 ** 6
expected_dues = 0 if (not for_title or for_title == title_id) else mt.market_dues(
    loss_sale_d, mt.dues_mult(conn, fin_state, for_title, foreign_cid))
expected_net_d = loss_sale_d - loss_paid_d - expected_dues

loss_j = {
    "kind": mt.KIND,
    "trip_id": f"mrun_loss_{D_fail}",
    "char_id": buy2.get("carter") or "",
    "from": w["market"].get(held_cid, ""),
    "to": w["market"].get(foreign_cid, ""),
    "itinerary": [],
    "cargo": {
        "good": "grain_sack",
        "lots": 1,
        "units": loss_units,
        "origin_county": held_cid,
        "dest_county": foreign_cid,
        "cart_id": cart_id2,
        "owner_title": title_id,
        "sponsor_cid": pid,
        "paid_d": loss_paid_d,
    },
}
mt.on_arrival(conn, loss_j, state=fin_state, day_ord=D_fail + 1, econ=est)
est["carts"][cart_id2]["trip"] = ""
econ.save(conn, est)
clear_merchant_journeys()
check("on_arrival cart branch records signed net_d = sale_d - paid_d - dues and adds it to earned_d",
      est["carts"][cart_id2]["last"].get("net_d") == expected_net_d
      and expected_net_d < 0
      and est["carts"][cart_id2].get("earned_d") == expected_net_d,
      f"last={est['carts'][cart_id2]['last']}, earned_d={est['carts'][cart_id2].get('earned_d')}, "
      f"expected={expected_net_d}")

# 9c (F08): carts.buy refuses when title has no holder; carts.sell refuses when
# pid does not currently hold cart["owner_title"].
_orig_holder_of = carts._holder_of
try:
    carts._holder_of = lambda _c, _t: ""
    buy_no_holder_anon = carts.buy(conn, "", title_id)
    buy_no_holder_pid = carts.buy(conn, pid, title_id)
finally:
    carts._holder_of = _orig_holder_of
sell_wrong_pid = carts.sell(conn, "ch_stranger_not_holder", title_id, cart_id2)
check("carts.buy refuses unheld titles and carts.sell refuses when pid does not hold owner_title",
      buy_no_holder_anon.get("ok") is False
      and buy_no_holder_anon.get("reason") == "not_yours"
      and buy_no_holder_pid.get("ok") is False
      and buy_no_holder_pid.get("reason") == "not_yours"
      and sell_wrong_pid.get("ok") is False
      and sell_wrong_pid.get("reason") == "not_yours",
      f"buy_anon={buy_no_holder_anon}, buy_pid={buy_no_holder_pid}, sell_wrong={sell_wrong_pid}")

bal_pre_sell = purse.balance(conn, (purse.TITLE, title_id))
sell_home = carts.sell(conn, pid, title_id, cart_id2)
bal_post_sell = purse.balance(conn, (purse.TITLE, title_id))
est = econ.load(conn)
check("carts.sell at home succeeds, removes the cart, and refunds 240d",
      sell_home.get("ok") is True
      and sell_home.get("refund_d") == carts.CART_COST_D // 2
      and bal_post_sell - bal_pre_sell == carts.CART_COST_D // 2
      and cart_id2 not in (est.get("carts") or {}),
      f"sell_home={sell_home}, delta={bal_post_sell - bal_pre_sell}")

print(f"\n=== carts_probe: {len(PASSED)} passed, {len(FAILED)} failed ===")
if FAILED:
    sys.exit(1)
