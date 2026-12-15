"""Market stall probe (Living Towns WP-M2): buying at a stall, and the market day that fills them.

M1  A STALL IS A FACE ON THE MARKET'S COUNTER (one store, never a second inventory).
S1  The catalog: every key of trade_catalog.MARKET_STALL_GROUPS is a real SHOP_STOCK["Market"] key, the
    groups cover all thirteen, and MARKET_DAY_GOODS are Market keys too.
S2  The stall line (trade_catalog.stall_line) is stable within a day, differs among sellers, and turns over
    between days for some of them.
S3  GET /life stays READ-ONLY: every soul drawn "At the market" in a town carries `stall` (that day's line)
    and `pronoun` (his/her by sex); the payload carries `market_lot_index` (the layout's Market lot) and
    `market_structure_id` (the lot's linked structure, or null); and a /life call writes nothing (row
    counts of LocationNode, Character, ItemNode, EventNode; the Market's blob; the cached layout).
S4  A stall buy IS a Market counter buy: /api/trade/buy at the Market structure takes the price from the
    lord's purse into the market's till, penny for penny (purses + titles + till unchanged).
M2  MARKET DAY.
S5  On the town's market day the counter lists the extra beside the shelf for the food goods (cheese and
    hen, which no store backs, at their full weekly quantity; a store-backed good never above what the
    county store can back); an ordinary day lists the shelf alone. blob["shop"] keeps exactly
    till/stock/week/haggle; the extra lives on blob["market_day"] for that day.
S6  The extra sells first and is never sold twice: shelf + extra buys of a good, then "sold out"; a
    store-backed good bought from the extra draws the county store exactly as a shelf buy does; the next
    ordinary day lists the shelf alone, and the next market day replaces the key.
S7  Open-air market (MKT-a): a Market Ground soul is on the town's grounds and /life draws her at the
    market ring (keeping her Market Ground node and exposing `shop`); no bedrolls in Market Ground;
    resolve_target and old-save boot land the lord on the Settlement; at the market ring lord_at_counter,
    master_facts and note_haggle work from the street, and walking away mid-haggle denies them.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe market_stall_probe
"""
import datetime
import hashlib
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
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import tick_engine  # noqa: E402
import world_api  # noqa: E402
from db import econ  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import trade_catalog as tc  # noqa: E402
from db import trade_engine as te  # noqa: E402
from db.generate_on_demand import (ensure_layout_geometry, layout_path, load_cached_layout,  # noqa: E402
                                   materialize_single_lot)

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)
if hasattr(TODAY, "date"):
    TODAY = TODAY.date()


def set_clock(minute, day):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day, "t": int(minute)})


def residents_of(sid):
    out = [r[0] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"s": sid})]
    return sorted(set(out))


# ===== S1: the catalog ===============================================================
market_keys = [k for k, _q in tc.SHOP_STOCK["Market"]]
group_keys = [k for _name, keys in tc.MARKET_STALL_GROUPS for k in keys]
check("S1 every stall group key is a real SHOP_STOCK['Market'] key",
      set(group_keys) <= set(market_keys), str(set(group_keys) - set(market_keys)))
check("S1 the stall groups cover all Market goods",
      set(group_keys) == set(market_keys) and len(market_keys) == 15, str(set(market_keys) - set(group_keys)))
check("S1 MARKET_DAY_GOODS are Market keys", set(tc.MARKET_DAY_GOODS) <= set(market_keys))

# ===== S2: the stall line ============================================================
D0 = TODAY.toordinal()
ids = [f"probe_seller_{i}" for i in range(40)]
lines0 = {c: tuple(tc.stall_line(c, D0)) for c in ids}
check("S2 the stall line is stable within a day",
      all(tuple(tc.stall_line(c, D0)) == lines0[c] for c in ids))
check("S2 the stall line differs among sellers (40 sellers, at least 5 lines)",
      len(set(lines0.values())) >= 5, str(len(set(lines0.values()))))
turned = sum(1 for c in ids if tuple(tc.stall_line(c, D0 + 1)) != lines0[c])
check("S2 the stall line turns over between days for some sellers", turned >= 10, str(turned))
check("S2 every line is a non-empty list of Market keys",
      all(v and set(v) <= set(market_keys) for v in lines0.values()))

# ===== the substrate: a town with a Market lot =======================================
towns = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")
sized = sorted(((len(residents_of(t)), t) for (t,) in towns), reverse=True)
TOWN, MKT_IDX = None, None
for _n, t in sized:
    if not load_cached_layout(t):
        try:
            ensure_layout_geometry(conn, t)
        except Exception as exc:
            print(f"[probe] layout of {t}: {exc}")
            continue
    lay = load_cached_layout(t) or {}
    idx = next((i for i, b in enumerate(lay.get("buildings") or []) if b.get("name") == "Market"), None)
    if idx is not None:
        TOWN, MKT_IDX = t, idx
        break
check("substrate: a town with a Market lot in its layout", TOWN is not None)
if TOWN is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
houses = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
    "RETURN b.id ORDER BY b.id", {"s": TOWN})]
if len(residents_of(TOWN)) < 150 and houses:
    # a thin town: re-home living commoners into its houses as placeholders (on the copy), as
    # town_crowd_probe does, so the afternoon market has souls to send
    special = sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
    cands = [cid for cid, roles, noble in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id")
        if not noble and not (set(roles or []) & special)][:200]
    for i, cid in enumerate(cands):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                     {"c": cid, "s": houses[i % len(houses)]})
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Craftsman'], c.is_noble = false, "
                     "c.is_placeholder = true", {"c": cid})
        L[cid] = houses[i % len(houses)]

MARKET_DAY = ORDINARY = None
for k in range(14):
    d = TODAY + datetime.timedelta(days=k)
    if sm._is_market_day(TOWN, d):
        MARKET_DAY = MARKET_DAY or d
    elif d.weekday() in (1, 2):
        ORDINARY = ORDINARY or d      # a Tuesday or Wednesday: no faith keeps a weekly day then
check("substrate: a market day and an ordinary day for the town", bool(MARKET_DAY and ORDINARY))
L[PID] = TOWN   # the lord stands in the street he is shown

# ===== S3: /life is read-only and carries the stall ==================================
for c in [c for c, loc in list(L.items()) if loc == TOWN and c != PID]:
    L.pop(c, None)
sc.SEED_MEMO.clear()
for minute in range(12 * 60, 14 * 60 + 1, 15):
    tick_engine._street_home_sweep(TOWN, L, set(), MARKET_DAY.toordinal() * 1440 + minute, force=True)
    set_clock(minute, MARKET_DAY)
    world_api.world_settlement_life(TOWN)


def snapshot():
    lay_raw = ""
    try:
        with open(layout_path(TOWN), "rb") as f:
            lay_raw = hashlib.sha1(f.read()).hexdigest()
    except OSError:
        pass
    msid = (load_cached_layout(TOWN) or {}).get("buildings", [])[MKT_IDX].get("structure_id")
    mblob = one("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": msid})[0] if msid else None
    return (int(one("MATCH (n:LocationNode) RETURN count(n)")[0]),
            int(one("MATCH (n:Character) RETURN count(n)")[0]),
            int(one("MATCH (n:ItemNode) RETURN count(n)")[0]),
            int(one("MATCH (n:EventNode) RETURN count(n)")[0]),
            mblob, lay_raw)


set_clock(14 * 60, MARKET_DAY)
before = snapshot()
payload = world_api.world_settlement_life(TOWN)
after = snapshot()
check("S3 /life writes nothing (LocationNode, Character, ItemNode, EventNode counts; the Market's blob; "
      "the cached layout)", before == after, f"{before[:4]} -> {after[:4]}")
lay_slot = (load_cached_layout(TOWN) or {}).get("buildings", [])[MKT_IDX]
check("S3 the payload names the Market lot by its layout index",
      payload.get("market_lot_index") == MKT_IDX, str(payload.get("market_lot_index")))
check("S3 ...and its structure id exactly when the lot is linked (else null)",
      payload.get("market_structure_id") == (lay_slot.get("structure_id") or None),
      f"{payload.get('market_structure_id')} vs {lay_slot.get('structure_id')}")
people = payload["people"]
sellers = [p for p in people if p["activity"] in sc.SELLER_ACTS]
check("S3 substrate: souls 'At the market' at 14:00 on market day", len(sellers) >= 3, str(len(sellers)))
bad = [p["id"] for p in sellers
       if p.get("stall") != tc.stall_line(p["id"], MARKET_DAY.toordinal())
       or p.get("pronoun") not in ("his", "her")]
check("S3 every soul at the market carries the day's stall line and a pronoun", not bad, str(bad[:3]))
sexes = {r[0]: r[1] for r in rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender",
                                  {"ids": [p["id"] for p in sellers]})}
wrong = [p["id"] for p in sellers if p.get("pronoun") != ("her" if sexes.get(p["id"]) == "Female" else "his")]
check("S3 ...the pronoun by her sex", not wrong, str(wrong[:3]))
others = [p["id"] for p in people if p["activity"] not in sc.SELLER_ACTS and "stall" in p]
check("S3 a soul not selling carries no stall", not others, str(others[:3]))

# ===== S4: a stall buy is a Market counter buy =======================================
MSID = lay_slot.get("structure_id")
if not MSID:
    MSID, _gen = materialize_single_lot(conn, TOWN, MKT_IDX)
check("substrate: the Market lot is raised", bool(MSID))
# S4b SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): the stalls stand in the street, so the town's
# street is at the Market's counter; another building of the town is not, nor another town.
other_house = next((h for h in houses if h != MSID), None)
other_town = next((t for _n, t in sized if t != TOWN), None)
check("S4b the town's street stands at the Market's counter (its stalls)", te.lord_at_counter(conn, MSID, TOWN))
check("S4b the Market itself stands at its counter", te.lord_at_counter(conn, MSID, MSID))
check("S4b another building of the town does not",
      other_house is None or not te.lord_at_counter(conn, MSID, other_house), str(other_house))
check("S4b another town's street does not",
      other_town is None or not te.lord_at_counter(conn, MSID, other_town), str(other_town))
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": PID})
set_clock(13 * 60, ORDINARY)
v = te.counter_view(conn, PID, MSID)    # seeds the shop (its till lent by the chest) before we count
check("S4 the Market counter opens", bool(v.get("ok")), str(v.get("reason")))
seller = sellers[0] if sellers else None
line = tc.stall_line(seller["id"], ORDINARY.toordinal()) if seller else ["candles"]
rowsv = {g["key"]: g for g in v.get("goods") or [] if not g.get("bulk")}
good = next((k for k in line if rowsv.get(k, {}).get("qty", 0) > 0), None) or next(
    (k for k in market_keys if rowsv.get(k, {}).get("qty", 0) > 0), None)
check("substrate: a good of the stall line on the shelf", good is not None)


def till():
    return int(json.loads(one("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": MSID})[0])["shop"]["till"])


def realm_plus_till():
    return (int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
            + int(one("MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0]) + till())


g0 = int(one("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": PID})[0])
t0, r0 = till(), realm_plus_till()
res = te.buy(conn, PID, MSID, good)
g1 = int(one("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": PID})[0])
check("S4 the stall's good is bought over the Market counter", bool(res.get("ok")), str(res))
check("S4 the price leaves the lord's purse into the market's till, penny for penny",
      res.get("ok") and g0 - g1 == int(res["paid_d"]) == till() - t0, f"purse {g0}->{g1} till {t0}->{till()}")
check("S4 coin is conserved (purses + titles + the till)", realm_plus_till() == r0,
      f"{r0} -> {realm_plus_till()}")

# ===== S5: market day lists the extra ================================================
set_clock(10 * 60, ORDINARY)
vo = te.counter_view(conn, PID, MSID)
ctx_o = te.shop_of(conn, MSID)
shelf_o = dict(ctx_o["shop"]["stock"])
qo = {g["key"]: g["qty"] for g in vo["goods"] if not g.get("bulk")}
check("S5 an ordinary day lists the shelf alone", all(qo[k] == int(shelf_o.get(k, 0)) for k in qo),
      str({k: (qo[k], shelf_o.get(k)) for k in tc.MARKET_DAY_GOODS}))
set_clock(10 * 60, MARKET_DAY)
vm = te.counter_view(conn, PID, MSID)
ctx_m = te.shop_of(conn, MSID)
blob_m = ctx_m["blob"]
shelf_m = dict(ctx_m["shop"]["stock"])
md = blob_m.get("market_day") or {}
extra = dict(md.get("extra") or {})
qm = {g["key"]: g["qty"] for g in vm["goods"] if not g.get("bulk")}
check("S5 the extra is kept on blob['market_day'] for the market day",
      int(md.get("day", -1)) == MARKET_DAY.toordinal() and set(extra) == set(tc.MARKET_DAY_GOODS), str(md))
check("S5 blob['shop'] keeps exactly till/stock/week/haggle",
      set(blob_m["shop"].keys()) == {"till", "stock", "week", "haggle"}, str(sorted(blob_m["shop"].keys())))
base = dict(tc.SHOP_STOCK["Market"])
check("S5 cheese and hen (no store backs them) come in at their full weekly quantity",
      extra.get("cheese_wheel") == base["cheese_wheel"] and extra.get("hen") == base["hen"], str(extra))
over = []
for k in tc.MARKET_DAY_GOODS:
    cap = te._store_retail_cap(ctx_m["econ"], ctx_m["county"], k)
    if cap is not None and int(shelf_m.get(k, 0)) + int(extra.get(k, 0)) > max(cap, int(shelf_m.get(k, 0))):
        over.append((k, shelf_m.get(k), extra.get(k), cap))
    if int(extra.get(k, 0)) > base[k]:
        over.append((k, "above the weekly quantity"))
check("S5 a store-backed good's shelf + extra never exceeds what the county store backs", not over, str(over))
check("S5 market day lists shelf + extra for every food good, the rest as the shelf",
      all(qm[k] == int(shelf_m.get(k, 0)) + int(extra.get(k, 0)) for k in tc.MARKET_DAY_GOODS)
      and all(qm[k] == int(shelf_m.get(k, 0)) for k in qm if k not in tc.MARKET_DAY_GOODS),
      str({k: (qm[k], shelf_m.get(k), extra.get(k)) for k in tc.MARKET_DAY_GOODS}))
check("S5 market day lists more food than the ordinary day's shelf",
      sum(qm[k] for k in tc.MARKET_DAY_GOODS) > sum(int(shelf_m.get(k, 0)) for k in tc.MARKET_DAY_GOODS))

# ===== S6: the extra sells first, never twice ========================================
hen_shelf, hen_extra = int(shelf_m.get("hen", 0)), int(extra.get("hen", 0))
first = te.buy(conn, PID, MSID, "hen")
b1 = te.shop_of(conn, MSID)["blob"]
check("S6 the first hen of the day comes off the extra, the shelf untouched",
      first.get("ok") and int(b1["market_day"]["extra"]["hen"]) == hen_extra - 1
      and int(b1["shop"]["stock"].get("hen", 0)) == hen_shelf, str(first))
n_ok = 1
for _ in range(hen_shelf + hen_extra + 3):
    r = te.buy(conn, PID, MSID, "hen")
    if not r.get("ok"):
        break
    n_ok += 1
check("S6 exactly shelf + extra hens are sold, then 'sold out'",
      n_ok == hen_shelf + hen_extra and "sold out" in str(r.get("reason")), f"{n_ok} of {hen_shelf}+{hen_extra}: {r}")
bz = te.shop_of(conn, MSID)["blob"]
check("S6 ...the extra and the shelf both at nought, never below",
      int(bz["market_day"]["extra"]["hen"]) == 0 and int(bz["shop"]["stock"].get("hen", 0)) == 0)
backed = next((k for k in ("loaf", "ale_gallon", "salt_fish")
               if int(te._market_extra(te.shop_of(conn, MSID)).get(k, 0)) > 0), None)
if backed:
    cx = te.shop_of(conn, MSID)
    comm = te._resolve_comm(cx["econ"], cx["county"], backed)
    s_before = float((econ.county(cx["econ"], cx["county"]).get("stock") or {}).get(comm, 0.0))
    rb = te.buy(conn, PID, MSID, backed)
    cy = te.shop_of(conn, MSID)
    s_after = float((econ.county(cy["econ"], cy["county"]).get("stock") or {}).get(comm, 0.0))
    want = 1.0 / float(tc.retail_units(comm))
    check(f"S6 a {backed} from the extra draws the county store as a shelf buy does",
          # (the store keeps its units to two places: a 1/40 draw reads as 0.03)
          rb.get("ok") and s_after < s_before and abs((s_before - s_after) - want) <= 0.0051,
          f"{s_before} -> {s_after} want -{want}")
else:
    check("S6 a store-backed good has an extra on this market day (the store backs some bread, ale or fish)",
          False, str(te._market_extra(te.shop_of(conn, MSID))))
nxt_ord = next(MARKET_DAY + datetime.timedelta(days=k) for k in range(1, 7)
               if (MARKET_DAY + datetime.timedelta(days=k)).weekday() in (1, 2, 3, 4)
               and not sm._is_market_day(TOWN, MARKET_DAY + datetime.timedelta(days=k)))
set_clock(10 * 60, nxt_ord)
vn = te.counter_view(conn, PID, MSID)
cn = te.shop_of(conn, MSID)
qn = {g["key"]: g["qty"] for g in vn["goods"] if not g.get("bulk")}
check("S6 the next ordinary day lists the shelf alone (the old extra is inert)",
      all(qn[k] == int(cn["shop"]["stock"].get(k, 0)) for k in qn), str({k: qn[k] for k in tc.MARKET_DAY_GOODS}))
NEXT_MD = MARKET_DAY + datetime.timedelta(days=7)
set_clock(10 * 60, NEXT_MD)
cm2 = te.shop_of(conn, MSID)
md2 = cm2["blob"].get("market_day") or {}
check("S6 the next market day replaces the key with a fresh extra",
      int(md2.get("day", -1)) == NEXT_MD.toordinal() and int(md2["extra"].get("hen", 0)) == base["hen"], str(md2))

# ===== S7: open-air Market Ground on the town's street (MKT-a) =======================
import move_engine  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import pose_store  # noqa: E402

MG = move_engine.entrance_room_of(MSID)
check("S7 Market Ground is on the town's grounds (grounds_of / on_grounds)",
      bool(MG) and move_engine.grounds_of(MG) == TOWN and move_engine.on_grounds(MG, TOWN),
      f"mg={MG} g={move_engine.grounds_of(MG)}")
check("S7 resolve_target on Market Structure and Market Ground lands on the Settlement",
      move_engine.resolve_target(MSID) == (TOWN, "Settlement", MSID)
      and move_engine.resolve_target(MG) == (TOWN, "Settlement", MG),
      f"{move_engine.resolve_target(MSID)} / {move_engine.resolve_target(MG)}")
check("S7 ensure_enough_beds adds no bedroll to Market Ground",
      god.ensure_enough_beds(conn, MSID) == 0
      and not rows("MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                   "WHERE a.type = 'AssetPoint' AND a.name = 'Bedroll' RETURN a.id", {"r": MG}))

warden_cid = (te.shop_of(conn, MSID).get("master") or {}).get("cid")
if not warden_cid:
    # A pre-built world's Market may not have had its staff minted yet (or the thin-town re-home
    # above moved placeholders out): mint its Market Wardens via the real staff generator.
    from db.placeholder_generator import generate_placeholder_staff  # noqa: E402
    generate_placeholder_staff(conn, MSID, "Market", current_date=TODAY)
    warden_cid = (te.shop_of(conn, MSID).get("master") or {}).get("cid")
check("S7 substrate: the Market has a living Market Warden", bool(warden_cid))
if warden_cid and MG:
    plan_s7 = sc.plan_for(TOWN, load_cached_layout(TOWN) or {})
    L[warden_cid] = MG
    set_clock(13 * 60, ORDINARY)
    pay_s7 = world_api.world_settlement_life(TOWN)
    wrow = next((p for p in pay_s7["people"] if p["id"] == warden_cid), None)
    check("S7 /life draws a Market Ground occupant at the market ring without moving her live node",
          wrow is not None and L.get(warden_cid) == MG
          and (plan_s7.market is None or plan_s7.on_market(wrow["x"], wrow["z"])),
          f"wrow={wrow and (wrow['x'], wrow['z'])} loc={L.get(warden_cid)}")
    shop_s7 = pay_s7.get("shop")
    check("S7 /life carries the Market's read-only shop payload with its warden",
          isinstance(shop_s7, dict) and shop_s7.get("structure_id") == MSID
          and (shop_s7.get("keeper") or {}).get("id") == warden_cid, str(shop_s7))

    cx, cz = plan_s7.square_centre()
    pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx, "z": cz})
    check("S7 lord at the market ring counts as at the Market counter",
          te.lord_at_counter(conn, MSID, TOWN))
    mf_street = te.master_facts(conn, warden_cid, TOWN)
    mf_mg = te.master_facts(conn, warden_cid, MG)
    check("S7 master_facts returns Market shop lines at the ring (from street or Market Ground)",
          any(l.startswith("YOUR SHOP:") for l in mf_street)
          and any(l.startswith("FOR SALE:") for l in mf_street)
          and any(l.startswith("YOUR SHOP:") for l in mf_mg),
          f"street={mf_street} mg={mf_mg}")
    _cb = te._load_blob(conn, MSID)
    (_cb.get("shop") or {}).update({"haggle": {}})
    te._save_blob(conn, MSID, _cb)
    hag_ok = te.note_haggle(conn, TOWN, warden_cid, "success")
    check("S7 note_haggle succeeds at the market ring and records today's factor",
          bool(hag_ok) and int((te._load_blob(conn, MSID).get("shop") or {}).get("haggle", {}).get("day", -1)) == ORDINARY.toordinal(),
          str(hag_ok))

    if plan_s7.market is not None:
        _cb = te._load_blob(conn, MSID)
        (_cb.get("shop") or {}).update({"haggle": {}})
        te._save_blob(conn, MSID, _cb)
        pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx + 200.0, "z": cz + 200.0})
        check("S7 walking away from the market ring leaves the counter",
              not te.lord_at_counter(conn, MSID, TOWN))
        check("S7 walking away clears master_facts and refuses note_haggle",
              te.master_facts(conn, warden_cid, TOWN) == []
              and te.note_haggle(conn, TOWN, warden_cid, "success") is None
              and not (te._load_blob(conn, MSID).get("shop") or {}).get("haggle"))
    pose_store.clear_pose(conn, PID)

    # Old-save boot: player saved IN Market Ground is lifted onto the Settlement.
    prev_p = L.get(PID)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": PID})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": PID, "l": MG})
    L.pop(PID, None)
    booted = move_engine.ensure_player_placed()
    check("S7 old-save boot lifts a lord saved IN Market Ground onto the Settlement",
          booted == TOWN and L.get(PID) == TOWN, f"booted={booted} loc={L.get(PID)}")
    if prev_p:
        L[PID] = prev_p
    pose_store.clear_pose(conn, PID)

# ===== S8: F1-C bottles, MACRO_BACKING food-band scaling, and siege trade_frozen =====
from db import econ as _econ_s8, econ_catalog as _ec_s8, market_stalls as _ms_s8
_est8 = _econ_s8.load(conn)
_cty8 = ctx_m["county"]
_saved_c8 = dict(_est8["counties"][_cty8])
_saved_st8 = dict(_saved_c8["stock"])
_est8["counties"][_cty8]["stock"]["wine_cask"] = 0.0
_sh_nowine = te._seeded_shelf("Market", _est8, _cty8)
check("S8 zero wine_cask stocks 0 wine_bottle and 0 spiced_wine",
      _sh_nowine["wine_bottle"] == 0 and _sh_nowine["spiced_wine"] == 0, str(_sh_nowine))
_est8["counties"][_cty8]["stock"]["wine_cask"] = 5.0
_est8["counties"][_cty8]["stock"]["spice_box"] = 50.0
_econ_s8.reprice_county(_est8, _cty8)
_sh_wine = te._seeded_shelf("Market", _est8, _cty8)
_m_sp_plenty = te._econ_price_mult(_est8, _cty8, "spiced_wine")
_est8["counties"][_cty8]["stock"]["spice_box"] = 0.0
_est8["counties"][_cty8]["lux_wants"] = ["spice_box"]
_econ_s8.reprice_county(_est8, _cty8)
_m_sp_scarce = te._econ_price_mult(_est8, _cty8, "spiced_wine")
check("S8 stocked wine_cask stocks wine bottles and spiced_wine rises when spice_box is scarce",
      _sh_wine["wine_bottle"] == 4 and _sh_wine["spiced_wine"] == 2 and _m_sp_scarce > _m_sp_plenty,
      f"shelf={_sh_wine} mult {_m_sp_plenty}->{_m_sp_scarce}")
_est8["counties"][_cty8]["band"] = _ec_s8.BAND_LEAN
_sh_lean = te._seeded_shelf("Market", _est8, _cty8)
_est8["counties"][_cty8]["band"] = _ec_s8.BAND_DEARTH
_sh_dearth = te._seeded_shelf("Market", _est8, _cty8)
_est8["counties"][_cty8]["band"] = _ec_s8.BAND_FAMINE
_sh_fam = te._seeded_shelf("Market", _est8, _cty8)
_bin_fam = _ms_s8.stall_stock_seed(["meat_pie", "honey_cake", "fresh_fish"], "stall_1", TODAY.toordinal(), _est8, _cty8)
check("S8 MACRO_BACKING scales cheese/hen/livestock/stall foods across lean/dearth/famine",
      _sh_lean["hen"] < 8 and _sh_dearth["hen"] < _sh_lean["hen"]
      and _sh_fam["cheese_wheel"] == 0 and _sh_fam["hen"] == 0 and _sh_fam["pig"] == 0
      and all(v == 0 for v in _bin_fam.values()),
      f"lean={_sh_lean['hen']} dearth={_sh_dearth['hen']} fam={_sh_fam['cheese_wheel']} bin={_bin_fam}")
_est8["siege_cut"] = [_cty8]
_econ_s8.save(conn, _est8)
_cv_sg = te.counter_view(conn, PID, MSID)
_pk_sg = _ms_s8.resolve_market_stalls(conn, TOWN, MSID, ORDINARY, 600)
check("S8 siege_cut freezes Market counter and shuts market stalls cleanly",
      not _cv_sg["ok"] and "siege" in _cv_sg["reason"].lower() and not _pk_sg["market_open"]
      and "siege" in (_pk_sg["market_hours"].get("closed_reason") or "").lower(),
      str((_cv_sg, _pk_sg["market_hours"])))
_est8["siege_cut"] = []
_est8["counties"][_cty8] = _saved_c8
_est8["counties"][_cty8]["stock"] = _saved_st8
_econ_s8.save(conn, _est8)

set_clock(480, TODAY)
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
