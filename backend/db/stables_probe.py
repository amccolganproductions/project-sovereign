"""Offline probe for Living Towns THE STABLES AS A PLACE (`db/stables.py`, `trade_api` /api/stables/*).

Fixtures on the world copy: a Stables structure with its Stablemaster in a real town, a second
Stables elsewhere, an Inn with its innkeeper in a town that keeps no stables, an Inn in a town that
does. Every STRING column is written (probe_fixtures.create_full / insert_placeholder_char).

Checks
  B. COUNTER  B1 a horse is BOUGHT at the stables counter (the ordinary trade, inside the shop) and
              is the lord's own ItemNode (good_key riding_horse); B2 and SOLD back to the till.
  S. STABLE   S1 4d from the lord to the stablemaster's own purse, exactly; the horse passes to his
              keeping, stamped livery, no longer the lord's; S2 a short purse refuses and moves
              nothing; S3 outside a stabling refuses; S4 shut for the night refuses; S5 a thing that
              is not a horse refuses; S6 a horse already kept cannot be stabled again.
  C. COLLECT  C1 the next morning it comes back for nothing more; C2 left four nights it owes the
              nights beyond the first, paid to the stablemaster; C3 a short purse refuses, the
              horse stays; C4 a horse left at one stabling is refused at another; C5 no stablemaster
              at the door refuses stabling while collecting falls back to county folk (OI-933).
  I. OSTLER   I1 in a town with no stables the Inn's keeper takes the horse (and returns it); I2 an
              Inn in a town that has stables is not a stabling.
  V. VIEW     V1 state shows what is his, what is kept here with the nights owed, and what is kept
              elsewhere.
  K. COIN     every phase conserves the parties' coin; NEGATIVE=1 (STABLES_NEGATIVE) skips the
              stabling fee and S1 fails.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe stables_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import trade_api  # noqa: E402
from db import (  # noqa: E402
    probe_fixtures,
    purse,
    stables as st,
    trade_engine,
)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
trade_api.configure(conn)
NEGATIVE = os.environ.get("STABLES_NEGATIVE") == "1"
fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(label)


def q(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(query, params=None):
    r = q(query, params)
    return r[0] if r else None


def gold(cid):
    return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})


def node(nid, name, ntype, parent, blob=None):
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": nid, "name": name, "type": ntype, "blob": json.dumps(blob or {})})
    conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
                 "CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": nid})


def soul(cid, name, roles, g=0):
    insert_placeholder_char(conn, cid, name, datetime.date(1030, 1, 1), "Male", roles=roles)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_placeholder = false",
                 {"c": cid, "g": g})
    return cid


def put(cid, where):
    move_engine._write_both(cid, where)
    main.character_locations[cid] = where


def mint_horse(owner, name="A riding horse"):
    iid = f"item_sph_{len(q('MATCH (i:ItemNode) WHERE i.id STARTS WITH $p RETURN i.id', {'p': 'item_sph_'}))}"
    probe_fixtures.create_full(conn, "ItemNode", {
        "id": iid, "name": name, "value": 240, "bonus": "",
        "blob": json.dumps({"good_key": "riding_horse", "prov": {}})})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": owner, "i": iid})
    return iid


def owner_of(iid):
    r = one("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": iid})
    return r[0] if r else None


def set_day(delta):
    d = one("MATCH (g:GameState) RETURN g.current_date")[0]
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d + datetime.timedelta(days=delta)})


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
conn.execute("MATCH (g:GameState) SET g.current_time = 720")

TOWN = TOWN2 = VILLAGE = None
for (sid_, typ) in q("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                     "RETURN l.id, l.type ORDER BY l.id"):
    has = st._town_has_stables(conn, sid_)
    if typ == "Settlement" and TOWN is None:
        TOWN = sid_
    elif typ == "Settlement" and TOWN2 is None:
        TOWN2 = sid_
    if typ == "Village" and not has and VILLAGE is None:
        VILLAGE = sid_
assert TOWN and TOWN2 and VILLAGE, (TOWN, TOWN2, VILLAGE)

node("-stb_a", "Probe Stables", "Structure", TOWN, {"charter_subcategory": "Stables"})
node("-stb_a_room", "Stables Corridor", "Room", "-stb_a")
node("-stb_b", "Other Stables", "Structure", TOWN2, {"charter_subcategory": "Stables"})
node("-stb_b_room", "Stables Corridor", "Room", "-stb_b")
node("-stb_inn_v", "The Probe Arms", "Structure", VILLAGE, {"charter_subcategory": "Inn"})
node("-stb_inn_v_room", "Common Room", "Room", "-stb_inn_v")
node("-stb_inn_t", "The Town Arms", "Structure", TOWN, {"charter_subcategory": "Inn"})
node("-stb_inn_t_room", "Common Room", "Room", "-stb_inn_t")
node("-stb_street", "A House", "Structure", TOWN, {"charter_subcategory": "House"})
node("-stb_street_room", "Hall", "Room", "-stb_street")
MASTER = soul("stb_master", "Stan Stablemaster", ["Resident", "Stablemaster"], g=2)
MASTER_B = soul("stb_master_b", "Bart Stablemaster", ["Resident", "Stablemaster"], g=0)
INNKEEP = soul("stb_innkeep", "Ivo Innkeeper", ["Resident", "Innkeeper"], g=0)
INNKEEP_T = soul("stb_innkeep_t", "Tam Innkeeper", ["Resident", "Innkeeper"], g=0)
put(MASTER, "-stb_a_room")
put(MASTER_B, "-stb_b_room")
put(INNKEEP, "-stb_inn_v_room")
put(INNKEEP_T, "-stb_inn_t_room")

d0 = one("MATCH (g:GameState) RETURN g.current_date")[0]
for off in range(8):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d0 + datetime.timedelta(days=off)})
    pl = st.place_at(conn, "-stb_a_room")
    if pl and not st._closed_word(conn, pl):
        break
check("setup: the probe's stables are open on its day", st.open_place(conn, "-stb_a_room")[0] is not None,
      str(st.open_place(conn, "-stb_a_room")))
check("setup: the world's own stables are not the probe's (-stb_a is a stabling)",
      (st.place_at(conn, "-stb_a_room") or {}).get("keeper") == MASTER)


def total():
    return sum(gold(c) for c in (pid, MASTER, MASTER_B, INNKEEP, INNKEEP_T))


set_gold(pid, 1000)

# ---------------------------------------------------------------------------
print("\n=== B. the counter: buying and selling a horse ===")
put(pid, "-stb_a_room")
ctxt = trade_engine.shop_of(conn, "-stb_a")
check("B0 a Stables structure keeps a counter that stocks riding horses",
      ctxt is not None and any(g == "riding_horse" for g, _n in
                               __import__("db.trade_catalog", fromlist=["x"]).SHOP_STOCK["Stables"]))
ctxt["shop"].setdefault("stock", {})["riding_horse"] = 2
ctxt["shop"]["till"] = 5000
ctxt["blob"]["shop"] = ctxt["shop"]
trade_engine._save_blob(conn, "-stb_a", ctxt["blob"])
g0 = gold(pid)
r = trade_api.post_buy(trade_api.BuyBody(structure_id="-stb_a", good_key="riding_horse"))
bought = r.get("item_id")
check("B1 a horse is bought at the counter, inside the stables: the lord's own ItemNode",
      r.get("ok") and bought and owner_of(bought) == pid and gold(pid) < g0
      and any(h["item_id"] == bought for h in st.horses_of(conn, pid)), str(r)[:200])
put(pid, "-stb_street_room")
r2 = trade_api.post_sell(trade_api.SellBody(structure_id="-stb_a", item_id=bought))
check("B1b the same counter refuses him from the street", not r2.get("ok") and r2.get("not_here"), str(r2)[:200])
put(pid, "-stb_a_room")
r2 = trade_api.post_sell(trade_api.SellBody(structure_id="-stb_a", item_id=bought))
check("B2 and a horse is sold back to the till", r2.get("ok") and owner_of(bought) is None, str(r2)[:200])

# ---------------------------------------------------------------------------
print("\n=== S. stable a horse for the night ===")
_orig_transfer = purse.transfer
if NEGATIVE:
    def _no_fee(c, src, dst, pence, why, **k):
        if why == "a horse stabled for the night":
            return pence
        return _orig_transfer(c, src, dst, pence, why, **k)
    purse.transfer = _no_fee

H1 = mint_horse(pid)
set_gold(pid, 100)
set_gold(MASTER, 2)
c0 = total()
r = st.stable_horse(conn, pid, "-stb_a_room", H1)
check("S1 4d lord -> stablemaster exactly; the horse passes into his keeping, stamped livery",
      r["ok"] and r["paid"] == 4 and gold(pid) == 96 and gold(MASTER) == 6 and owner_of(H1) == MASTER
      and not any(h["item_id"] == H1 for h in st.horses_of(conn, pid))
      and any(h["item_id"] == H1 for h in st.livery_of(conn, pid)), str(r))
check("S1b coin is conserved", total() == c0, f"{total()} vs {c0}")
check("S6 a horse already kept cannot be stabled again", not st.stable_horse(conn, pid, "-stb_a_room", H1)["ok"]
      and gold(pid) == 96)

H2 = mint_horse(pid)
set_gold(pid, 3)
r = st.stable_horse(conn, pid, "-stb_a_room", H2)
check("S2 a short purse refuses; nothing moves", not r["ok"] and "purse" in r["reason"] and gold(pid) == 3
      and owner_of(H2) == pid, str(r))
set_gold(pid, 96)
put(pid, "-stb_street_room")
r = st.stable_horse(conn, pid, "-stb_street_room", H2)
check("S3 away from any stabling refuses", not r["ok"] and owner_of(H2) == pid, str(r))
put(pid, "-stb_a_room")
conn.execute("MATCH (g:GameState) SET g.current_time = 60")
r = st.stable_horse(conn, pid, "-stb_a_room", H2)
conn.execute("MATCH (g:GameState) SET g.current_time = 720")
check("S4 shut for the night refuses", not r["ok"] and "shut" in r["reason"] and gold(pid) == 96, str(r))
probe_fixtures.create_full(conn, "ItemNode", {"id": "item_sph_cheese", "name": "A cheese", "value": 4,
                                              "bonus": "", "blob": json.dumps({"good_key": "cheese_wheel"})})
conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'item_sph_cheese'}) CREATE (c)-[:OWNS_ITEM]->(i)",
             {"c": pid})
r = st.stable_horse(conn, pid, "-stb_a_room", "item_sph_cheese")
check("S5 a thing that is not a horse refuses", not r["ok"] and gold(pid) == 96, str(r))

# ---------------------------------------------------------------------------
print("\n=== C. collect it ===")
set_day(1)
c0 = total()
r = st.collect_horse(conn, pid, "-stb_a_room", H1)
check("C1 the next morning it comes back for nothing more",
      r["ok"] and r["paid"] == 0 and r["nights"] == 0 and owner_of(H1) == pid and gold(pid) == 96, str(r))
check("C1b the livery stamp is cleared; it is the lord's horse again",
      any(h["item_id"] == H1 for h in st.horses_of(conn, pid)) and not st.livery_of(conn, pid))
r = st.stable_horse(conn, pid, "-stb_a_room", H1)
set_gold(MASTER, 0)
set_day(5)                       # left on day D, back on D+5: nights D+1 .. D+4 owed = 4
r = st.collect_horse(conn, pid, "-stb_a_room", H1)
check("C2 left five days it owes the four nights beyond the first: 16d to the stablemaster",
      r["ok"] and r["nights"] == 4 and r["paid"] == 16 and gold(MASTER) == 16 and owner_of(H1) == pid
      and gold(pid) == 96 - 4 - 16, str(r) + f" master={gold(MASTER)} pid={gold(pid)}")
r = st.stable_horse(conn, pid, "-stb_a_room", H1)
set_day(10)
set_gold(pid, 10)
r = st.collect_horse(conn, pid, "-stb_a_room", H1)
check("C3 a short purse refuses; the horse stays in his keeping", not r["ok"] and "owed" in r["reason"]
      and owner_of(H1) == MASTER and gold(pid) == 10, str(r))
put(pid, "-stb_b_room")
set_gold(pid, 100)
r = st.collect_horse(conn, pid, "-stb_b_room", H1)
check("C4 a horse left at one stabling is refused at another", not r["ok"] and "another" in r["reason"]
      and owner_of(H1) == MASTER, str(r))
put(pid, "-stb_a_room")
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": MASTER})
set_gold(MASTER, 0)
g_dead0 = gold(pid)
H3 = mint_horse(pid)
r2 = st.stable_horse(conn, pid, "-stb_a_room", H3)
r1 = st.collect_horse(conn, pid, "-stb_a_room", H1)
check("C5 no stablemaster at the door: stabling refused, collecting succeeds via county-folk fallback (OI-933)",
      not r2["ok"] and "stablemaster" in r2["reason"] and owner_of(H3) == pid
      and r1["ok"] and r1["nights"] == 9 and r1["paid"] == 4 * 9 and gold(pid) == g_dead0 - 36
      and gold(MASTER) == 0 and owner_of(H1) == pid, f"{r1} {r2}")
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": MASTER})
set_gold(MASTER, 0)
set_gold(pid, 100)
st.stable_horse(conn, pid, "-stb_a_room", H1)
set_day(3)
r = st.collect_horse(conn, pid, "-stb_a_room", H1)
check("C5b with the stablemaster back, the nights are paid to him and the horse returns",
      r["ok"] and r["nights"] == 2 and r["paid"] == 8 and owner_of(H1) == pid and gold(MASTER) == 4 + 8,
      str(r))

# ---------------------------------------------------------------------------
print("\n=== I. the inn's ostler ===")
check("I2 an Inn in a town that keeps stables is not a stabling", st.place_at(conn, "-stb_inn_t_room") is None)
put(pid, "-stb_inn_v_room")
set_gold(pid, 50)
c0 = total()
r = st.stable_horse(conn, pid, "-stb_inn_v_room", H1)
check("I1 in a town with no stables the innkeeper takes the horse: 4d to him", r["ok"]
      and gold(INNKEEP) == 4 and owner_of(H1) == INNKEEP and gold(pid) == 46, str(r))
conn.execute("MATCH (g:GameState) SET g.current_time = 60")   # an inn keeps its door at night
r = st.collect_horse(conn, pid, "-stb_inn_v_room", H1)
conn.execute("MATCH (g:GameState) SET g.current_time = 720")
check("I1b and gives it back (an inn is not shut for the night)", r["ok"] and owner_of(H1) == pid, str(r))
check("I1c coin conserved", total() == c0)

# ---------------------------------------------------------------------------
print("\n=== V. the view ===")
put(pid, "-stb_a_room")
set_gold(pid, 100)
HK = mint_horse(pid)
HA = mint_horse(pid)
st.stable_horse(conn, pid, "-stb_a_room", HK)
put(pid, "-stb_b_room")
st.stable_horse(conn, pid, "-stb_b_room", HA)
put(pid, "-stb_a_room")
set_day(3)
v = st.state_for(conn, pid, "-stb_a_room")
check("V1 the view lists his own horses, the one kept here with its nights, the one kept elsewhere",
      v["here"] and v["open"] and any(h["item_id"] == H1 for h in v["horses"])
      and [k["item_id"] for k in v["kept"]] == [HK] and v["kept"][0]["nights"] == 2
      and v["kept"][0]["owed"] == 8 and [e["item_id"] for e in v["elsewhere"]] == [HA]
      and v["fee"] == 4, str(v)[:400])
check("V2 away from a stabling the view is empty", st.state_for(conn, pid, "-stb_street_room") == {"here": False})

# ---------------------------------------------------------------------------
print("\n=== D. death (review 2026-11-12): a horse in livery follows its OWNER, never the keeper's estate ===")
from db import death_engine as dth  # noqa: E402
raw_hk = one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": HK})[0]
check("D1 a stabled horse is in livery of someone other than its keeper; not so for its owner",
      st.in_livery_of_other(raw_hk, MASTER) and not st.in_livery_of_other(raw_hk, pid)
      and not st.in_livery_of_other(json.dumps({"good_key": "riding_horse"}), MASTER))
# the stablemaster dies leaving a child: the child inherits his goods, NOT the lord's horse in his keeping
HEIR_K = soul("stb_keeper_child", "Kit Keeperson", ["Resident"], g=0)
conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $k}) CREATE (a)-[:IS_PARENT_OF]->(b)",
             {"p": MASTER, "k": HEIR_K})
own_before = owner_of(HK)
dth.kill(conn, MASTER, "illness")
check("D2 the dead keeper's horse in livery did not pass to his heir (nor was it lost)",
      own_before == MASTER and owner_of(HK) == MASTER
      and (one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": HK}) or [""])[0].find("livery") >= 0,
      f"owner now {owner_of(HK)}")
# the lord dies: his heir's claim on every horse of his in livery
HEIR_L = soul("stb_lord_heir", "Lowen Heir", ["Resident"], g=0)
n_kept = len(st.livery_of(conn, pid))
moved = st.on_owner_death(conn, pid, HEIR_L)
check("D3 the lord's heir takes up the lord's horses in livery (and the lord's own list is empty)",
      n_kept >= 1 and moved == n_kept and len(st.livery_of(conn, HEIR_L)) == n_kept
      and not st.livery_of(conn, pid), f"{n_kept} {moved}")

# FX4 B2 (late review 11-12): a keeper whose body lies UNBURIED (will_lay) and one BURIED keep other
# men's horses off the corpse, the loot list, the satchel and the heir; an heirless owner's claim lapses
from db import arms as _arms  # noqa: E402
from db import bodies as _bodies  # noqa: E402
import inventory_api as _inv  # noqa: E402
KEEP2 = soul("stb_keeper2", "Kell Keeper", ["Resident"], g=0)
KID2 = soul("stb_keeper2_kid", "Kid Keeperson", ["Resident"], g=0)
conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $k}) CREATE (a)-[:IS_PARENT_OF]->(b)",
             {"p": KEEP2, "k": KID2})
HK2 = mint_horse(KEEP2)
conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
             {"i": HK2, "b": json.dumps({"good_key": "riding_horse", "prov": {},
                                         "livery": {"owner": pid, "sid": "-stb_a", "since_day": 1}})})
raw_hk2 = one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": HK2})[0]
check("D4 loot and satchel readers see a stabled horse as the keeper's no-go (arms filter)",
      _arms._livery_of_other(raw_hk2, KEEP2) and not _arms._livery_of_other(raw_hk2, pid))
_bodies.bury(conn, KEEP2, 1440 * 5)
check("D5 BURIAL: the keeper's heir does not take another man's stabled horse",
      owner_of(HK2) != KID2, f"owner {owner_of(HK2)}")
DEADL = soul("stb_dead_lord", "Dead Lord", ["Resident"], g=0)
HK3 = mint_horse(KEEP2)
conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
             {"i": HK3, "b": json.dumps({"good_key": "riding_horse", "prov": {},
                                         "livery": {"owner": DEADL, "sid": "-stb_a", "since_day": 1}})})
st.on_owner_death(conn, DEADL, None)
check("D6 an heirless owner's claim lapses: the livery stamp is struck",
      "livery" not in (one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": HK3})[0] or ""))

purse.transfer = _orig_transfer
print(f"\n{TOTAL - len(fails)}/{TOTAL} checks passed")
if fails:
    print("FAILED:", *fails, sep="\n  ")
    sys.exit(1)
