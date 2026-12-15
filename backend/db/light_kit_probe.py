"""The lord's carried lights (room lighting epic, WP-INV) — db/light_kit.py.

K1-K3   the kit: a fresh player gets it with the starter kit; an existing save
        gets it too (idempotently, never twice); value 0, unsellable
K4-K8   lighting and putting out: a strike lights a candle (strikes -1); a
        lit fitting in the room lights it with no strike; one lit at a time;
        putting it out banks the burn left
K9-K11  burn is derived: a candle gone after its burn with its line (also on
        the ambient queue), a lantern emptied; carried_weight's values
K12     the stores restock only inside the lord's own seat, once a day
K13     a fence refuses the unsellable
K14     act_engine._act_light: no flame refuses, a strike lights (and is
        spent), the light in hand lights with no strike, snuffing is free
K15     the sneak beacon: the player's lit light reaches the sight dice
K16     the satchel's words never carry a number

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe light_kit_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

DB_PATH = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)
from db import post_engine  # noqa: E402
post_engine.ensure_schema(conn)          # ItemNode.blob (a lazy column)
from db import probe_harness as ph  # noqa: E402
locations = ph.wire(conn)                # tick_engine sees this dict

import act_engine  # noqa: E402
import inventory_api  # noqa: E402
import tick_engine  # noqa: E402
import world_clock  # noqa: E402
from db import light_kit as lk  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import sneak_state  # noqa: E402
from db import trade_engine as te  # noqa: E402

inventory_api.configure(conn)
act_engine.configure(conn, lambda: locations)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    return ph.rows(conn, q, p)


def set_clock(date, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": date, "t": int(minute)})
    ls.clear_caches()


def kit():
    return lk._kit_rows(conn, PID)


def of(kind, light=None):
    return [r for r in kit() if r["blob"].get("kind") == kind
            and (light is None or r["blob"].get("light") == light)]


def blob_of(iid):
    r = rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    return lk._parse(r[0][0]) if r else None


def set_strikes(n):
    for r in of("tinderbox"):
        r["blob"]["strikes"] = n
        lk._save(conn, r["id"], r["blob"])


def strikes():
    t = of("tinderbox")
    return int(t[0]["blob"].get("strikes", -1)) if t else -1


def snuff_all():
    for r in kit():
        if lk._lit(r["blob"]):
            lk.set_carried(conn, PID, r["id"], False, events=[])


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id")[0][0]
SEAT = lk.home_seat(conn, PID)
print(f"  [player] {PID}  seat {SEAT}")

DAY = datetime.date(1066, 6, 21)
NOON = 12 * 60
set_clock(DAY, NOON)


# --- rooms the checks need ---------------------------------------------------
def rooms_under(place):
    return [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE b.type = 'Structure' "
        "AND r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": place})]


home_rooms = rooms_under(SEAT) if SEAT else []
# Somewhere that is NOT his seat. Other keeps materialize lazily (a booted
# testbed has rooms only in the one the lord stands in), so any room — a
# town house, an inn — whose fort is not his will do.
away_rooms = []
for (rid,) in rows("MATCH (r:LocationNode) WHERE r.type = 'Room' "
                   "RETURN r.id ORDER BY r.id"):
    if rid not in home_rooms and lk._fort_above(conn, rid) != SEAT:
        away_rooms.append(rid)
        if len(away_rooms) >= 3:
            break

dark_room = hearth_room = fit_room = fit_asset = None
for rid in home_rooms + away_rooms:
    fl = ls.room_lights(conn, rid)
    rl = ls.room_light(conn, rid)
    any_lit = any(rl["lit"].values())
    kept = [f for f in fl if ls.is_kept_fire(f[1], rl["outdoor"])]
    lightable = [f for f in fl if ls.is_lightable(f[1], rl["outdoor"])]
    if dark_room is None and not fl:
        dark_room = rid
    if hearth_room is None and kept and any_lit:
        hearth_room = rid
    if fit_room is None and lightable and not kept and not any_lit:
        fit_room, fit_asset = rid, lightable[0]
print(f"  [rooms] home {len(home_rooms)} away {len(away_rooms)} "
      f"dark {dark_room} hearth {hearth_room} fitting {fit_room}")
assert home_rooms and away_rooms and dark_room and hearth_room and fit_room, \
    "this world lacks a room the probe needs"
HOME_ROOM = home_rooms[0]
AWAY_ROOM = away_rooms[0]


def stand(room):
    locations[PID] = room


# --- K1-K3: the kit ----------------------------------------------------------
conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(:ItemNode) "
             "DELETE r", {"p": PID})
stand(HOME_ROOM)
inv = inventory_api.get_inventory("player")
names = [i["name"] for i in inv["items"]]
tb = of("tinderbox")
lan = of("light", "lantern")
cand = of("light", "candle")
rich = lk._seat_is_rich(conn, PID)
print(f"  [kit] seat rich={rich} candles={[c['name'] for c in cand]}")
check("K1 a fresh player's starter kit carries the lights",
      len(tb) == 1 and len(lan) == 1 and len(cand) == 3
      and any(n.startswith("Signet Ring") for n in names),
      f"items {names}")
check("K1b a tinderbox of 70 strikes, a lantern of ten hours of oil",
      tb and tb[0]["blob"].get("strikes") == 70
      and lan and lan[0]["blob"].get("burn_left") == 600)
want = (lk.BEESWAX, 300) if rich else (lk.TALLOW, 240)
check("K1c the candles follow the seat's wealth",
      all(c["name"] == want[0] and c["blob"].get("burn_left") == want[1]
          for c in cand), f"{[(c['name'], c['blob'].get('burn_left')) for c in cand]}")
vals = rows("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
            "WHERE i.bonus = 'tinder' OR i.bonus = 'light' "
            "RETURN i.value, i.blob", {"p": PID})
check("K1d every light is worth nothing and cannot be sold",
      len(vals) == 5 and all(v[0] == 0 and lk._parse(v[1]).get("unsellable")
                             for v in vals))
states = [i.get("light") for i in inv["items"] if i.get("light")]
check("K1e the satchel read carries each light's state in words",
      len(states) == 5 and any(s["words"] == "well stocked" for s in states)
      and any(s["words"] == "unlit" for s in states), f"{states}")

inventory_api.get_inventory("player")
check("K2 the kit is granted once (a second read adds nothing)",
      len(kit()) == 5, f"{len(kit())}")

# A rich seat's lord carries beeswax (the other branch of K1c).
_saved_kit = kit()
for r in _saved_kit:
    conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->"
                 "(i:ItemNode {id: $i}) DELETE r", {"p": PID, "i": r["id"]})
_rich = lk._seat_is_rich
lk._seat_is_rich = lambda c, p: True
try:
    lk.ensure_light_kit(conn, PID)
    bees = of("light", "candle")
finally:
    lk._seat_is_rich = _rich
check("K2b a rich seat's candles are beeswax, five hours each",
      len(bees) == 3 and all(c["name"] == lk.BEESWAX
                             and c["blob"]["burn_max"] == 300 for c in bees),
      f"{[(c['name'], c['blob'].get('burn_max')) for c in bees]}")
for r in kit():
    lk._delete(conn, r["id"])
for r in _saved_kit:
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": PID, "i": r["id"]})

for r in kit():
    lk._delete(conn, r["id"])
n_signet = sum(1 for n in [i["name"] for i in
                           inventory_api.get_inventory("player")["items"]]
               if n.startswith("Signet Ring"))
check("K3 an existing save (starter kit, no lights) gets the lights",
      len(of("tinderbox")) == 1 and len(of("light", "lantern")) == 1
      and len(of("light", "candle")) == 3 and n_signet == 1,
      f"kit {len(kit())} signets {n_signet}")

# A new lord whose lights came first (the HUD's first read grants them before
# the satchel is ever opened) must still get his starter kit.
_held = rows("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
             "RETURN i.id ORDER BY i.id", {"p": PID})
conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(:ItemNode) "
             "DELETE r", {"p": PID})
first = inventory_api.carried_light_state()
names = [i["name"] for i in inventory_api.get_inventory("player")["items"]]
check("K3b the lights granted first do not cost the lord his starter kit",
      first["carried"] is None and len(kit()) == 5
      and sum(1 for n in names if n.startswith("Signet Ring")) == 1,
      f"{names}")
for r in kit():
    lk._delete(conn, r["id"])
conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(:ItemNode) "
             "DELETE r", {"p": PID})
for (iid,) in _held:
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": PID, "i": iid})
check("K3c ...and the save is back as it was (one kit)", len(kit()) == 5)

# (code review C1) The grant is RECORDED, not inferred from what he holds: a
# lord who sells every starter item and reopens his satchel gets no second
# signet (the fence would have paid for a coin loop).
inventory_api.get_inventory("player")
check("K3d the starter kit's grant is marked on the light kit",
      any(r["blob"].get(inventory_api.STARTER_MARK) for r in kit()),
      f"{[r['blob'] for r in kit()]}")
_before = rows("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
               "RETURN i.id, i.bonus ORDER BY i.id", {"p": PID})
_sold = [iid for iid, bonus in _before
         if bonus not in (lk.BONUS_TINDER, lk.BONUS_LIGHT)]
for iid in _sold:
    conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->"
                 "(i:ItemNode {id: $i}) DELETE r", {"p": PID, "i": iid})
names = [i["name"] for i in inventory_api.get_inventory("player")["items"]]
check("K3d every starter item sold, the satchel mints no second kit",
      bool(_sold) and not any(n.startswith("Signet Ring") for n in names)
      and "Silver Denier Purse" not in names, f"{names}")
_keep = {iid for iid, _b in _before}
for iid, _b in rows("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->"
                    "(i:ItemNode) RETURN i.id, i.bonus ORDER BY i.id",
                    {"p": PID}):
    if iid not in _keep:
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
for iid in _sold:
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": PID, "i": iid})
check("K3d ...and the save is back as it was",
      len(kit()) == 5 and len(rows(
          "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
          "RETURN i.id", {"p": PID})) == len(_before))
CANDLE_MAX = of("light", "candle")[0]["blob"]["burn_max"]

# --- K4-K8: lighting and putting out ---------------------------------------
check("K4 nothing lit: carried_weight is 0.0",
      lk.carried_weight(conn, PID) == 0.0)
stand(dark_room)
c1 = of("light", "candle")[0]["id"]
s0 = strikes()
ev = []
res = lk.set_carried(conn, PID, c1, True, events=ev)
check("K5 a candle lit with a strike of the tinderbox",
      res["ok"] and strikes() == s0 - 1 and "strike" in res["narration"],
      f"{res} strikes {s0}->{strikes()}")
cl = lk.carried_light(conn, PID)
check("K5b ...it is the one carried light, and throws a candle's light",
      cl and cl["item_id"] == c1 and lk.carried_weight(conn, PID) == 1.0,
      f"{cl}")
lan_id = of("light", "lantern")[0]["id"]
res = lk.set_carried(conn, PID, lan_id, True, events=[])
check("K6 one lit at a time: a second light is refused",
      not res["ok"] and res["narration"] == lk.LINE_ALREADY, f"{res}")

set_clock(DAY, NOON + 60)
res = lk.set_carried(conn, PID, c1, False, events=[])
b = blob_of(c1)
check("K7 putting it out banks the burn left (an hour spent)",
      res["ok"] and b["lit_since"] is None
      and b["burn_left"] == CANDLE_MAX - 60, f"{b}")
check("K7b ...and puts it out of the hand",
      lk.carried_light(conn, PID) is None
      and lk.carried_weight(conn, PID) == 0.0)

stand(hearth_room)
s1 = strikes()
res = lk.set_carried(conn, PID, c1, True, events=[])
check("K8 relit from a fitting burning in the room — no strike spent",
      res["ok"] and strikes() == s1 and "flame at hand" in res["narration"],
      f"{res} strikes {s1}->{strikes()}")
res = inventory_api.carry_light(
    inventory_api.CarryRequest(item_id=c1, action="snuff"))
check("K8b the endpoint puts it out and says so",
      res["ok"] and res["carried"] is None and res["item"]["lit"] is False,
      f"{res}")

# --- K9-K11: burn is derived --------------------------------------------------
stand(dark_room)
set_clock(DAY, NOON)
c2 = [r["id"] for r in of("light", "candle") if r["id"] != c1][0]
lk.set_carried(conn, PID, c2, True, events=[])
set_clock(DAY, NOON + CANDLE_MAX)
ev = []
gone = lk.carried_light(conn, PID, events=ev)
check("K9 a candle burnt down is gone, with its line",
      gone is None and blob_of(c2) is None and lk.LINE_CANDLE_OUT in ev,
      f"{gone} {ev}")

set_clock(DAY, NOON)
c3 = [r["id"] for r in of("light", "candle") if r["id"] != c1][0]
lk.set_carried(conn, PID, c3, True, events=[])
set_clock(DAY, NOON + CANDLE_MAX + 5)
tick_engine.drain_ambient()
w = lk.carried_weight(conn, PID)
amb = tick_engine.drain_ambient()
check("K9b read with no one to hand the line to, it rides the ambient queue",
      w == 0.0 and blob_of(c3) is None and lk.LINE_CANDLE_OUT in amb,
      f"w={w} amb={amb}")

set_clock(DAY, NOON)
lk.set_carried(conn, PID, lan_id, True, events=[])
check("K10a a lit lantern throws a lantern's light",
      lk.carried_weight(conn, PID) == 2.0)
set_clock(DAY, NOON + 600)
ev = []
gone = lk.carried_light(conn, PID, events=ev)
b = blob_of(lan_id)
check("K10 a lantern burnt dry is emptied, kept, and says so",
      gone is None and b and b["burn_left"] == 0 and b["lit_since"] is None
      and lk.LINE_LANTERN_OUT in ev, f"{b} {ev}")
res = lk.set_carried(conn, PID, lan_id, True, events=[])
check("K10b an empty lantern will not light", not res["ok"], f"{res}")

set_clock(DAY, NOON)
torch = lk._create(conn, PID, "Pitch Torch", lk.BONUS_LIGHT,
                   {"kind": "light", "light": "torch", "burn_left": 60,
                    "burn_max": 60, "lit_since": world_clock.tick_index(conn),
                    "unsellable": True})
check("K11 carried_weight: a torch is 3.0",
      lk.carried_weight(conn, PID) == 3.0)
lk._delete(conn, torch)
check("K11b ...and nothing lit is 0.0 again",
      lk.carried_weight(conn, PID) == 0.0)

# (code review C5) "Put it out" on a light that burnt down in the same call:
# the burn-out line is the whole answer, said once — never "You carry no
# such light." (or "It is not burning.") after it.
set_clock(DAY, NOON)
cz = lk._create(conn, PID, lk.TALLOW, lk.BONUS_LIGHT,
                {"kind": "light", "light": "candle", "burn_left": 30,
                 "burn_max": 240, "lit_since": world_clock.tick_index(conn),
                 "unsellable": True})
set_clock(DAY, NOON + 45)
res = inventory_api.carry_light(
    inventory_api.CarryRequest(item_id=cz, action="snuff"))
check("K9c putting out a candle that guttered in the same call: its line",
      res["narration"] == lk.LINE_CANDLE_OUT and not res["refused"]
      and lk.LINE_CANDLE_OUT not in res["events"] and blob_of(cz) is None,
      f"{res}")
set_clock(DAY, NOON)
_lb = blob_of(lan_id)
_lb.update({"burn_left": 30, "lit_since": world_clock.tick_index(conn)})
lk._save(conn, lan_id, _lb)
set_clock(DAY, NOON + 45)
ev = []
res = lk.set_carried(conn, PID, lan_id, False, events=ev)
check("K10c ...and a lantern run dry in the same call: its line",
      res["narration"] == lk.LINE_LANTERN_OUT and not res["refused"]
      and lk.LINE_LANTERN_OUT not in res["events"], f"{res}")
set_clock(DAY, NOON)

# --- K12: the stores restock at home, once a day ----------------------------
DAY2 = DAY + datetime.timedelta(days=1)
set_clock(DAY2, NOON)
set_strikes(5)
n_c = len(of("light", "candle"))
stand(AWAY_ROOM)
ev = []
lk.ensure_light_kit(conn, PID, events=ev)
check("K12 away from his seat, nothing is restocked",
      len(of("light", "candle")) == n_c and strikes() == 5
      and blob_of(lan_id)["burn_left"] == 0 and not ev,
      f"candles {n_c}->{len(of('light', 'candle'))} {ev}")
stand(SEAT)
lk.ensure_light_kit(conn, PID, events=ev)
check("K12b at the gate of his own seat (not inside), nothing either",
      len(of("light", "candle")) == n_c and not ev)
stand(HOME_ROOM)
ev = []
lk.ensure_light_kit(conn, PID, events=ev)
check("K12c inside his own seat the stores see to it, with one line",
      len(of("light", "candle")) == 3 and strikes() == 70
      and blob_of(lan_id)["burn_left"] == 600 and ev == [lk.LINE_RESTOCK],
      f"candles {len(of('light', 'candle'))} strikes {strikes()} {ev}")
lk._delete(conn, of("light", "candle")[0]["id"])
set_strikes(5)
ev = []
lk.ensure_light_kit(conn, PID, events=ev)
check("K12d ...and only once that day",
      len(of("light", "candle")) == 2 and strikes() == 5 and not ev, f"{ev}")
set_clock(DAY2 + datetime.timedelta(days=1), NOON)
ev = []
lk.ensure_light_kit(conn, PID, events=ev)
check("K12e the next day, again",
      len(of("light", "candle")) == 3 and strikes() == 70 and ev, f"{ev}")
set_clock(DAY2 + datetime.timedelta(days=2), NOON)
ev = []
lk.ensure_light_kit(conn, PID, events=ev)
check("K12f a full kit is stocked in silence", not ev, f"{ev}")

# --- K13: a fence will not buy them ------------------------------------------
fence_sid = next(f"probe_tavern_{i}" for i in range(5000)
                 if te.is_fence(f"probe_tavern_{i}", "Tavern"))
ctxt = {"structure_id": fence_sid, "subcat": "Tavern", "county": None,
        "quarter_key": None, "wealth_mult": 1.0, "haggle_sell": 1.0}
tb = of("tinderbox")[0]
raw = json.dumps(tb["blob"])
got = te._offer_for(conn, ctxt, tb["id"], tb["name"], 10, raw)
plain = dict(tb["blob"])
plain.pop("unsellable", None)
ctl = te._offer_for(conn, ctxt, tb["id"], tb["name"], 10, json.dumps(plain))
check("K13 a fence refuses the unsellable, whatever it is worth",
      got == (None, None) and ctl[0] and ctl[0] > 0, f"got {got} control {ctl}")
got0 = te._offer_for(conn, ctxt, tb["id"], tb["name"], 0, raw)
check("K13b ...and the kit as it really is (worth 0)", got0 == (None, None))
mkt = dict(ctxt, structure_id="probe_market", subcat="Market", county=None)
check("K13c an honest counter will not show it either",
      te._offer_for(conn, mkt, tb["id"], tb["name"], 10, raw) == (None, None))

# --- K14: _act_light needs a flame -------------------------------------------
set_clock(DAY2 + datetime.timedelta(days=2), NOON)
snuff_all()
stand(fit_room)
aid, aname, ablob = fit_asset
target = {"id": aid, "name": aname, "blob": ablob}
actor = {"id": PID, "name": "the lord", "roles": ["Player"]}
set_strikes(0)
res = act_engine._act_light(conn, None, actor, "light", target, in_parley=True)
check("K14 no flame and a spent tinderbox: refused in fiction",
      res.get("refused") and res.get("narration") == lk.LINE_NO_FLAME
      and not ls.asset_light_state(conn, aid)[1], f"{res.get('narration')}")
set_strikes(5)
res = act_engine._act_light(conn, None, actor, "light", target, in_parley=True)
check("K14b a strike lights it, and the strike is spent",
      res.get("ok") and ls.asset_light_state(conn, aid)[1] and strikes() == 4,
      f"{res.get('narration')} strikes {strikes()}")
res = act_engine._act_light(conn, None, actor, "snuff", target, in_parley=True)
check("K14c snuffing is free",
      res.get("ok") and not ls.asset_light_state(conn, aid)[1]
      and strikes() == 4, f"{res.get('narration')}")
res = act_engine._act_light(conn, None, actor, "snuff", target, in_parley=True)
check("K14d ...and a dark light still refuses a second snuff",
      res.get("refused") and res.get("narration") == "It is already dark.")
set_strikes(1)
cx = of("light", "candle")[0]["id"]
lk.set_carried(conn, PID, cx, True, events=[])
res = act_engine._act_light(conn, None, actor, "light", target, in_parley=True)
check("K14e the light in his hand lights it — no strike",
      res.get("ok") and ls.asset_light_state(conn, aid)[1] and strikes() == 0,
      f"{res.get('narration')} strikes {strikes()}")
res = act_engine._act_light(conn, None, actor, "light", target, in_parley=True)
check("K14f a burning light still refuses a second lighting",
      res.get("refused") and res.get("narration") == "It is already burning.")

# --- K15: the sneak beacon ---------------------------------------------------
check("K15 the player's lit candle is a beacon to the sight dice",
      sneak_state._player_beacon(conn, PID) is True)
npc = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
check("K15b nobody else's hand is read", sneak_state._player_beacon(conn, npc)
      is False)
seen = []
_orig = sneak_state.sight_chance


def _spy(*a, **kw):
    seen.append(kw.get("sneaker_light"))
    return 0.0


sneak_state.sight_chance = _spy
try:
    sneak_state.clear_sneaking(conn, PID)
    now_min = world_clock.tick_index(conn)
    sneak_state.set_sneaking(conn, PID, now_min,
                             observers=[{"cid": npc, "name": "someone",
                                         "traits": set()}],
                             room_id=fit_room)
    lit_seen = list(seen)
    sneak_state.clear_sneaking(conn, PID)
    snuff_all()
    seen.clear()
    sneak_state.set_sneaking(conn, PID, now_min,
                             observers=[{"cid": npc, "name": "someone",
                                         "traits": set()}],
                             room_id=fit_room)
    dark_seen = list(seen)
    sneak_state.clear_sneaking(conn, PID)
finally:
    sneak_state.sight_chance = _orig
check("K15c slipping into a skulk with a light in hand: the dice see it",
      lit_seen == [True] and dark_seen == [False],
      f"lit {lit_seen} dark {dark_seen}")

# (code review C2) ...and the lord as the one LOOKING: walking into a dark
# room where someone skulks, the light in his own hand lights it for his eyes.
set_clock(DAY, 23 * 60 + 30)
now_min = world_clock.tick_index(conn)
levels = []


def _spy_level(*a, **kw):
    levels.append(kw.get("room_level"))
    return 0.0


sneak_state.dev_set(conn, npc, "on", now_min)
locations[npc] = dark_room
_roster = [{"cid": npc, "name": "someone", "traits": set()}]
sneak_state.sight_chance = _spy_level
try:
    _held = lk._create(conn, PID, lk.TALLOW, lk.BONUS_LIGHT,
                       {"kind": "light", "light": "candle", "burn_left": 240,
                        "burn_max": 240, "lit_since": now_min,
                        "unsellable": True})
    sneak_state.on_player_move(conn, None, locations, _roster, PID,
                               HOME_ROOM, dark_room, now_min, [])
    with_light = list(levels)
    lk._delete(conn, _held)
    levels.clear()
    sneak_state.on_player_move(conn, None, locations, _roster, PID,
                               HOME_ROOM, dark_room, now_min, [])
    without_light = list(levels)
finally:
    sneak_state.sight_chance = _orig
    sneak_state.dev_set(conn, npc, "off", now_min)
    locations.pop(npc, None)
check("K15d entering a dark room, his own candle lights it for his eyes",
      bool(with_light) and bool(without_light)
      and ls.level_rank(with_light[0]) > ls.level_rank(without_light[0]),
      f"with {with_light} without {without_light}")
set_clock(DAY, NOON)

# --- K16: words, never numbers ------------------------------------------------
now = world_clock.tick_index(conn)
samples = []
for s in (70, 30, 20, 10, 5, 1, 0):
    samples.append(lk.item_state({"blob": {"kind": "tinderbox",
                                           "strikes": s}}, now)["words"])
check("K16 the tinderbox reads well stocked / running low / nearly spent",
      samples[0] == "well stocked" and samples[2] == "running low"
      and samples[4] == "nearly spent" and samples[6] == "spent", f"{samples}")
for left, lit, light in ((240, False, "candle"), (180, True, "candle"),
                         (20, True, "candle"), (100, False, "candle"),
                         (600, False, "lantern"), (60, True, "lantern"),
                         (0, False, "lantern"), (300, True, "lantern")):
    b = {"kind": "light", "light": light, "burn_left": left,
         "burn_max": 240 if light == "candle" else 600,
         "lit_since": now if lit else None}
    samples.append(lk.item_state({"blob": b}, now)["words"])
check("K16b a lit candle burns 'about three hours more'",
      samples[8] == "burns about three hours more", f"{samples[8]}")
check("K16c a lantern low on oil says so", samples[12] == "the oil is low",
      f"{samples[12]}")
check("K16d no word the satchel says carries a digit",
      not any(ch.isdigit() for w in samples for ch in w), f"{samples}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
ph.close_world(db, conn)
sys.exit(1 if FAILED else 0)
