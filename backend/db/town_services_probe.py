"""Offline probe for Living Towns WP-S2 - TOWN SERVICES (`db/town_services.py`): healing for coin
(`fight_api.post_physician_tend`), the bath (`player_api.player_bath`), alms seen
(`player_api.player_alms` -> `religion_mechanics.alms` -> the public `alms` deed).

Fixtures are minted on the world copy (a Bathhouse with its keeper, a Church, a Poorhouse, a
surgeon's house with its healers, a castle with a Chapel); every STRING column is written
(probe_fixtures.create_full / insert_placeholder_char).

Checks
  H. HEALING  H1 a town surgeon charges 6d (light), lord -> healer exactly; H2 a second tend the
     same day costs nothing and rolls nothing; H3 a serious condition costs 12d; H4 no coin -> no
     roll, nothing moves; H5 the clicked healer is the one used (his own house physician beside
     the surgeon: free), and with none clicked the house healer is preferred; H6 an apprentice
     does not heal; H7 a stranger cannot be tended, a company member can (the lord pays); H8 a
     castle's house physician is free; H9 no role synonym was added; H10 summon never fetches a
     town healer.
  B. THE BATH  refused outside a Bathing Hall / without a keeper / in a castle's own Bathhouse
     room / in a talk / in a fight / with no coin (no clock spent); 2d a head to the KEEPER's
     purse (he is not in the hall); one hour passes; ease and energy up AFTER the advance; once a
     day per soul.
  A. ALMS  refused outside a holy place or poorhouse (a street, a surgery, a castle hall); twelve
     1d gifts make 1 piety; the deed at the floor and not below; its witnesses are the written
     souls in the room (not a thin soul, not one elsewhere); the severity bands; the piety day cap;
     alone at a poorhouse the deed is still recorded; the castle's Chapel is a holy place.
  C. COIN  each phase conserves the parties' coin; the negative test (no fee transfer) fails H1.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_services_probe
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
import fight_api  # noqa: E402
import player_api  # noqa: E402
import move_engine  # noqa: E402
from db import (  # noqa: E402
    conditions,
    deeds,
    drama_engine,
    econ,
    household_generator,
    needs,
    probe_fixtures,
    purse,
    religion_mechanics as rm,
    town_services as ts,
    word,
)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
fight_api.configure(conn)
deeds.ensure_schema(conn)
rm.ensure_schema(conn)

fails = []
TOTAL = 0
# The negative test: `NEGATIVE=1` skips the fee transfer inside the endpoint (see _patched_transfer)
NEGATIVE = os.environ.get("TOWN_SERVICES_NEGATIVE") == "1"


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


def piety(cid):
    return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 0)", {"c": cid})[0])


def now_abs():
    return int(drama_engine.now_abs(conn))


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
conn.execute("MATCH (g:GameState) SET g.current_time = 720, g.fight_state = ''")
conn.execute("MATCH (c:Character {id: $c}) SET c.needs_live = true, c.health = 100, "
             "c.temp_traits = '[]'", {"c": pid})

TOWN = COUNTY = None
for (_sid,) in q("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                 "RETURN l.id ORDER BY l.id"):
    _k = one("MATCH (k:LocationNode {type: 'County'})-[:CONTAINS*1..3]->(l:LocationNode {id: $t}) "
             "RETURN k.id ORDER BY k.id LIMIT 1", {"t": _sid})
    if _k:                      # a set difference in Python, never a correlated EXISTS (Kuzu law 1)
        TOWN, COUNTY = _sid, _k[0]
        break
assert TOWN, "the world has no settlement under a county"


def node(nid, name, ntype, parent, blob=None):
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": nid, "name": name, "type": ntype, "blob": json.dumps(blob or {})})
    conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
                 "CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": nid})


def soul(cid, name, roles, g=0, written=False, serves=""):
    insert_placeholder_char(conn, cid, name, datetime.date(1030, 1, 1), "Male", roles=roles)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_placeholder = $p, "
                 "c.serves_cid = $s", {"c": cid, "g": g, "p": not written, "s": serves})
    return cid


# the town: a bathhouse (+ one with no keeper), a surgery, a church, a poorhouse, a plain house
node("tsp_bath", "Public Bathhouse", "Structure", TOWN, {"charter_subcategory": "Bathhouse"})
node("tsp_bath_hall", "Bathing Hall", "Room", "tsp_bath")
node("tsp_bath2", "Empty Bathhouse", "Structure", TOWN, {"charter_subcategory": "Bathhouse"})
node("tsp_bath2_hall", "Bathing Hall", "Room", "tsp_bath2")
node("tsp_surg", "Barber-Surgeon's House", "Structure", TOWN, {"charter_subcategory": "Infirmary"})
node("tsp_surg_room", "Surgery", "Room", "tsp_surg")
node("tsp_church", "Church of St Probe", "Structure", TOWN, {"charter_subcategory": "Church"})
node("tsp_nave", "Nave", "Room", "tsp_church")
node("tsp_poor", "Poorhouse", "Structure", TOWN, {"charter_subcategory": "Poorhouse"})
node("tsp_poor_room", "Workshop", "Room", "tsp_poor")
node("tsp_house", "A Plain House", "Structure", TOWN, {"charter_subcategory": "House"})
node("tsp_house_room", "Hall", "Room", "tsp_house")
# a castle: its own Bathhouse room, a Chapel, a Hall
node("tsp_fort", "Probe Castle", "Fortification", COUNTY)
node("tsp_keep", "Keep", "Structure", "tsp_fort", {"charter_subcategory": "Keep"})
node("tsp_fhall", "Great Hall", "Room", "tsp_keep", {"room_role": "great_hall"})
node("tsp_fchapel", "Chapel", "Room", "tsp_keep", {"room_role": "chapel"})
node("tsp_fbath", "Bathhouse", "Room", "tsp_keep", {"room_role": "bathhouse"})

KEEPER = soul("tsp_keeper", "Bartram Keeper", ["Resident", "Bathhouse Keeper"], g=5)
SURG = soul("tsp_surg_m", "Sewal Surgeon", ["Resident", "Barber-Surgeon"], g=0)
PHYS = soul("tsp_phys", "Pell Physician", ["Resident", "Physician"], g=0)
APPR = soul("tsp_appr", "Ansel Apprentice", ["Resident", "Physician's Apprentice"], g=0)
HOUSE = soul("tsp_house_phys", "Hugh Housephysician", ["Resident", "Physician"], g=0, serves=pid)
FPHYS = soul("tsp_fort_phys", "Fulk Fortphysician", ["Resident", "Physician"], g=0)
STRANGER = soul("tsp_stranger", "Sten Stranger", ["Commoner"], g=0)
COMP = soul("tsp_comp", "Cadoc Companion", ["Commoner"], g=10, serves=pid)
W1 = soul("tsp_wit1", "Wilf Witness", ["Commoner"], g=0, written=True)
W2 = soul("tsp_wit2", "Thin Townsman", ["Townsman"], g=0)
W3 = soul("tsp_wit3", "Wend Elsewhere", ["Commoner"], g=0, written=True)
move_engine._write_both(KEEPER, "tsp_bath")            # on the Structure, NOT in the hall

# a day on which the keeper is not at his holy day
d0 = one("MATCH (g:GameState) RETURN g.current_date")[0]
for off in range(8):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": d0 + datetime.timedelta(days=off)})
    if not ts._keeper_closed(conn, KEEPER, "tsp_bath"):
        break
check("setup: the keeper's baths are open on the probe's day", not ts._keeper_closed(conn, KEEPER, "tsp_bath"))


def put(cid, where):
    move_engine._write_both(cid, where)


def wound(cid, sev):
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '[]', c.health = 100", {"c": cid})
    conditions.add(conn, cid, "wound", sev, now_abs(), source="fight", detail="a cut")


# count the rolls: a patched treat_patient (the endpoint calls it per untended condition)
ROLLS = []
_orig_treat = fight_api.physician_engine.treat_patient


def _counting_treat(c, healer, patient, cname, now):
    ROLLS.append((healer, patient, cname))
    return _orig_treat(c, healer, patient, cname, now)


fight_api.physician_engine.treat_patient = _counting_treat

if NEGATIVE:
    # the negative test: the endpoint's fee transfer goes nowhere
    _orig_transfer = purse.transfer

    def _no_fee_transfer(c, src, dst, pence, why, **k):
        if why == "surgeon's fee":
            return pence            # claims to have paid; no coin moves
        return _orig_transfer(c, src, dst, pence, why, **k)

    purse.transfer = _no_fee_transfer


def tend(patient=pid, healer=""):
    return fight_api.post_physician_tend(fight_api.PhysicianRequest(patient_cid=patient,
                                                                    physician_cid=healer))


# ---------------------------------------------------------------------------
print("\n=== H. healing for coin ===")
put(pid, "tsp_surg_room")
put(SURG, "tsp_surg_room")
set_gold(pid, 100)
set_gold(SURG, 0)
wound(pid, 2)
ROLLS.clear()
r = tend()
check("H1 a town surgeon tends the lord for 6d: lord -> surgeon exactly",
      r.get("ok") and r.get("fee") == 6 and gold(pid) == 94 and gold(SURG) == 6
      and r.get("physician_cid") == SURG and r.get("coin") == 94 and len(ROLLS) == 1, str(r)[:300])
r2 = tend()
check("H2 a second tend the same day: refused, no coin, no roll",
      (not r2.get("ok")) and "already tended" in str(r2.get("reason")) and gold(pid) == 94
      and gold(SURG) == 6 and len(ROLLS) == 1, str(r2))

wound(pid, 3)
ROLLS.clear()
r = tend()
check("H3 a serious condition costs 12d", r.get("ok") and r.get("fee") == 12 and gold(pid) == 82
      and gold(SURG) == 18, str(r)[:300])

wound(pid, 2)
set_gold(pid, 3)
ROLLS.clear()
g_s = gold(SURG)
r = tend()
check("H4 no coin: refused with a reason, no roll, nothing moves",
      (not r.get("ok")) and "purse" in str(r.get("reason")) and not ROLLS
      and gold(pid) == 3 and gold(SURG) == g_s, str(r))

# the clicked healer; his own house physician beside the surgeon
put(HOUSE, "tsp_surg_room")
set_gold(pid, 100)
wound(pid, 2)
ROLLS.clear()
r = tend(healer=SURG)
check("H5a the clicked surgeon is the one used and paid (his house physician stood beside him)",
      r.get("ok") and r.get("physician_cid") == SURG and r.get("fee") == 6 and gold(pid) == 94
      and ROLLS and ROLLS[0][0] == SURG, str(r)[:300])
wound(pid, 2)
ROLLS.clear()
set_gold(pid, 100)
r = tend(healer=HOUSE)
check("H5b the clicked house physician is the one used - free",
      r.get("ok") and r.get("physician_cid") == HOUSE and r.get("fee") == 0 and gold(pid) == 100
      and ROLLS and ROLLS[0][0] == HOUSE, str(r)[:300])
wound(pid, 2)
ROLLS.clear()
r = tend()
check("H5c nobody clicked: his own house physician before the surgeon, free",
      r.get("ok") and r.get("physician_cid") == HOUSE and r.get("fee") == 0 and gold(pid) == 100,
      str(r)[:300])
r = tend(healer=STRANGER)
check("H5d a healer who is not in the room cannot be named",
      (not r.get("ok")) and "not here" in str(r.get("reason")), str(r))

# an apprentice does not heal; the room with only him has no physician
put(HOUSE, "tsp_house_room")
put(SURG, "tsp_house_room")
put(APPR, "tsp_surg_room")
wound(pid, 2)
ROLLS.clear()
r = tend()
check("H6 a Physician's Apprentice does not heal", (not r.get("ok")) and "no physician" in str(r.get("reason"))
      and not ROLLS and gold(pid) == 100, str(r))

# a stranger in the room cannot be tended; a company member can (the lord pays)
put(SURG, "tsp_surg_room")
put(STRANGER, "tsp_surg_room")
put(COMP, "tsp_surg_room")
wound(STRANGER, 2)
ROLLS.clear()
r = tend(patient=STRANGER)
check("H7a a stranger in the room cannot be tended", (not r.get("ok")) and not ROLLS and gold(pid) == 100,
      str(r))
wound(COMP, 2)
set_gold(SURG, 0)
r = tend(patient=COMP)
check("H7b a member of his company can: the LORD pays the surgeon",
      r.get("ok") and r.get("patient_cid") == COMP and gold(pid) == 94 and gold(SURG) == 6
      and gold(COMP) == 10, str(r)[:300])
put(COMP, "tsp_house_room")
wound(COMP, 2)
r = tend(patient=COMP)
check("H7c a company member NOT in the room cannot be tended", not r.get("ok"), str(r))

# the castle's house physician: free, as before
put(pid, "tsp_fhall")
put(FPHYS, "tsp_fhall")
set_gold(pid, 100)
wound(pid, 3)
ROLLS.clear()
r = tend()
check("H8 the castle's house physician tends FREE", r.get("ok") and r.get("fee") == 0
      and gold(pid) == 100 and gold(FPHYS) == 0 and r.get("physician_cid") == FPHYS, str(r)[:300])

check("H9 no role synonym was added for the Barber-Surgeon",
      "barber-surgeon" not in {k.lower() for k in household_generator.ROLE_SYNONYMS}
      and not household_generator.role_key_of(["Resident", "Barber-Surgeon"]), "")
put(pid, "tsp_surg_room")
fp = fight_api._find_house_physician("tsp_surg_room", pid)
conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = ''", {"c": HOUSE})
fp2 = fight_api._find_house_physician("tsp_surg_room", pid)
conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $p", {"c": HOUSE, "p": pid})
check("H10 summon finds the lord's own physician, never a town healer",
      fp == HOUSE and fp2 is None, f"{fp} {fp2}")

# ---------------------------------------------------------------------------
print("\n=== B. the bath ===")
put(pid, "tsp_surg_room")
set_gold(pid, 50)
c0 = now_abs()
r = player_api.player_bath(player_api.BathBody())
check("B1 refused outside a Bathing Hall, no clock", (not r["ok"]) and now_abs() == c0 and gold(pid) == 50,
      str(r))
put(pid, "tsp_bath2_hall")
r = player_api.player_bath(player_api.BathBody())
check("B2a refused: a bathhouse with no keeper", (not r["ok"]) and "keeper" in r["reason"] and now_abs() == c0, str(r))
# B7 (FIXES-1): a keeper standing in a room under the bathhouse is found by CONTAINS (Kuzu law 3)
node("tsp_bath3", "Back-room Bathhouse", "Structure", TOWN, {"charter_subcategory": "Bathhouse"})
node("tsp_bath3_hall", "Bathing Hall", "Room", "tsp_bath3")
node("tsp_bath3_back", "Boiler Room", "Room", "tsp_bath3")
KEEPER3 = soul("tsp_keeper3", "Osric Backroom", ["Resident", "Bathhouse Keeper"], g=5)
move_engine._write_both(KEEPER3, "tsp_bath3_back")
got3, why3 = ts.bathhouse_of(conn, "tsp_bath3_hall")
check("B2c a keeper whose place is a ROOM under the bathhouse is found (CONTAINS, not LOCATED_IN alone)",
      got3 == ("tsp_bath3", KEEPER3) and not why3, f"{got3} {why3}")
put(pid, "tsp_fbath")
r = player_api.player_bath(player_api.BathBody())
check("B2b refused: a castle's own Bathhouse room is no bath", (not r["ok"]) and now_abs() == c0, str(r))
put(pid, "tsp_bath_hall")
mode0 = one("MATCH (g:GameState) RETURN coalesce(g.current_mode, '')")[0]
conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
r = player_api.player_bath(player_api.BathBody())
conn.execute("MATCH (g:GameState) SET g.current_mode = $m", {"m": mode0})
check("B3a refused in a talk", (not r["ok"]) and "talk" in r["reason"] and now_abs() == c0 and gold(pid) == 50,
      str(r))
conn.execute("MATCH (g:GameState) SET g.fight_state = $f", {"f": json.dumps({"fight_id": "tsp_fight"})})
r = player_api.player_bath(player_api.BathBody())
conn.execute("MATCH (g:GameState) SET g.fight_state = ''")
check("B3b refused in a fight", (not r["ok"]) and "fight" in r["reason"] and now_abs() == c0, str(r))
set_gold(pid, 1)
r = player_api.player_bath(player_api.BathBody())
check("B4 no coin: refused, no clock", (not r["ok"]) and now_abs() == c0 and gold(pid) == 1, str(r))

from db import affect as _aff_b5
set_gold(pid, 50)
set_gold(KEEPER, 5)
put(COMP, "tsp_bath_hall")
# M1 vitals (2026-12-07): ease bar retired; take_bath fills energy (+BATH_ENERGY) and relieves stress (-BATH_STRESS + comfort).
_aff_b5.reset_memo()
conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 45", {"c": pid})
needs.set_level(conn, pid, now_abs(), energy=20)
c0 = now_abs()
r = player_api.player_bath(player_api.BathBody(with_cids=[COMP]))
c1 = now_abs()
lv = needs.read(conn, pid, c1) or {}
s_after_bath = _aff_b5.get_stress(conn, pid)
check("B5a the bath succeeds: 2d a head, two heads, paid to the KEEPER (he is not in the hall)",
      r.get("ok") and r.get("paid") == 4 and gold(pid) == 46 and gold(KEEPER) == 9 and gold(COMP) == 10
      and {b["cid"] for b in r.get("bathers", [])} == {pid, COMP}, str(r)[:300])
check("B5b one hour passed", c1 - c0 == 60 and r.get("minutes") == 60, f"{c1 - c0}")
check("B5c stress eased and energy rose AFTER the advance (not eaten by the hour)",
      s_after_bath <= 45 - ts.BATH_STRESS and lv.get("energy", 0) >= 20 + ts.BATH_ENERGY - 6,
      f"stress={s_after_bath} {lv}")
check("B5d the reply carries the clock, the coin and the bars key",
      bool(r.get("time")) and bool(r.get("date")) and r.get("coin") == 46 and "needs" in r,
      str(sorted(r)))
r = player_api.player_bath(player_api.BathBody())
check("B6 once a day per soul: the lord's second bath is refused, no coin",
      (not r["ok"]) and gold(pid) == 46 and gold(KEEPER) == 9, str(r))

# ---------------------------------------------------------------------------
print("\n=== A. alms seen ===")
set_gold(pid, 400)
conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 0", {"c": pid})
for cid_, where in ((W1, "tsp_nave"), (W2, "tsp_nave"), (W3, "tsp_surg_room")):
    put(cid_, where)
folk_exists = purse._read(conn, (purse.FOLK, COUNTY), econ.load(conn))[0]


def give(n):
    return player_api.player_alms(player_api.AlmsBody(gold=n))


put(pid, TOWN)
g0 = gold(pid)
r = give(12)
check("A1a refused in the street", (not r["ok"]) and gold(pid) == g0, str(r))
put(pid, "tsp_surg_room")
r = give(12)
check("A1b refused in a surgery", (not r["ok"]) and gold(pid) == g0, str(r))
put(pid, "tsp_fhall")
r = give(12)
check("A1c refused in a castle's Great Hall", (not r["ok"]) and gold(pid) == g0, str(r))

put(pid, "tsp_nave")
f0 = purse.balance(conn, (purse.FOLK, COUNTY))
p0 = piety(pid)
# B4 spy: the severity a witness's reaction READS (it was the catalogue default, 4, before the
# gift's own band was written)
_REACT_SEV = []
_orig_react = deeds.react


def _spy_react(conn_, knower, deed_id, *a, **k):
    row_ = one("MATCH (d:Deed {id: $d}) RETURN d.kind, d.severity", {"d": deed_id})
    if row_ and row_[0] == "alms":
        _REACT_SEV.append((knower, int(row_[1])))
    return _orig_react(conn_, knower, deed_id, *a, **k)


deeds.react = _spy_react
for _ in range(11):
    r = give(1)
d_rows = q("MATCH (d:Deed) WHERE d.kind = 'alms' RETURN d.id")
check("A2a eleven 1d gifts: 0 piety yet, no deed below the floor",
      r["ok"] and piety(pid) == p0 and not d_rows and gold(pid) == g0 - 11, f"{piety(pid) - p0} {d_rows}")
r = give(1)
d_rows = q("MATCH (d:Deed) WHERE d.kind = 'alms' RETURN d.id, d.severity, d.place_id")
check("A2b the twelfth: 1 piety (per whole shilling of the day's total)", r["ok"] and piety(pid) - p0 == 1,
      str(piety(pid) - p0))
check("A2c the deed lands at the floor, severity 1, at the Nave",
      len(d_rows) == 1 and d_rows[0][1] == 1 and d_rows[0][2] == "tsp_nave", str(d_rows))
did = d_rows[0][0] if d_rows else ""
know = {r_[0]: r_[1] for r_ in q("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id, k.via",
                                 {"d": did})}
check("A3 witnesses: the written soul in the room saw it; a thin soul and one elsewhere did not",
      know.get(W1) == "saw" and W2 not in know and W3 not in know, str(know))
deeds.react = _orig_react
check("A3b the witness's reaction read the gift's own severity band (1), never the default 4",
      [sv for (c_, sv) in _REACT_SEV if c_ == W1] == [1], str(_REACT_SEV))
if folk_exists:
    check("A4 the coin reached the county's folk purse (conserved)",
          purse.balance(conn, (purse.FOLK, COUNTY)) - f0 == 12 and gold(pid) == g0 - 12,
          f"{purse.balance(conn, (purse.FOLK, COUNTY)) - f0}")
r = give(1)
check("A5 one deed a day per giver", len(q("MATCH (d:Deed) WHERE d.kind = 'alms' RETURN d.id")) == 1, "")
give(47)     # 60 total: a crown
sev2 = one("MATCH (d:Deed {id: $d}) RETURN d.severity", {"d": did})[0]
give(180)    # 240 total: a pound
sev3 = one("MATCH (d:Deed {id: $d}) RETURN d.severity", {"d": did})[0]
check("A6 severity by the day's sum: a crown 2, a pound 3", sev2 == 2 and sev3 == 3, f"{sev2} {sev3}")
check("A7 the piety day cap holds (10)", piety(pid) - p0 == 10, str(piety(pid) - p0))
# B4: a second gift the same day, in another room, is seen by the souls standing THERE
put(W3, "tsp_nave")
give(1)
know2 = {r_[0]: r_[1] for r_ in q("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id, k.via",
                                  {"d": did})}
check("A7b a later gift the same day is seen by the written soul now standing there",
      know2.get(W3) == "saw", str(know2))

# nobody watching, a poorhouse, the next day
d1 = one("MATCH (g:GameState) RETURN g.current_date")[0]
conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d1 + datetime.timedelta(days=1)})
put(pid, "tsp_poor_room")
for cid_ in (W1, W2):
    put(cid_, "tsp_nave")
r = give(12)
d2 = q("MATCH (d:Deed) WHERE d.kind = 'alms' AND d.place_id = 'tsp_poor_room' RETURN d.id")
k2 = q("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id",
       {"d": d2[0][0]}) if d2 else []
check("A8 a poorhouse is a holy place; with nobody watching the deed is still recorded (the giver only)",
      r["ok"] and len(d2) == 1 and {x[0] for x in k2} == {pid}, f"{r} {d2} {k2}")
put(pid, "tsp_fchapel")
r = give(1)
check("A9 a castle's Chapel is a holy place", r["ok"], str(r))

# ---------------------------------------------------------------------------
print("\n=== C. the catalogue ===")
from db import deed_catalog, virtues  # noqa: E402
check("C1 `alms` is a public rite with its record line, reaction row and virtue entry",
      deed_catalog.CATALOG["alms"].publicity == "public" and "alms" in deed_catalog.REACTIONS
      and set(virtues.DEED_VIRTUES["alms"][0]) == {"Generous", "Compassionate", "Zealous"}
      and "Pious" not in virtues.DEED_VIRTUES["alms"][0], "")
_held = next((d for d in deeds.known_by(conn, W1, limit=None) if d["id"] == did), None)
_line = deeds.render_known(conn, W1, _held, _held["via"], now_abs()) if _held else ""
check("C2 the witness's own record reads the alms", "give alms to the poor" in _line or "gave alms" in _line,
      _line)
_rec = deed_catalog.CATALOG["alms"].render_line
check("C3 the record line is the approved wording",
      _rec == "{year} · {actor} gave alms to the poor · {place} || {year} · {actor} gave alms to the poor",
      _rec)

print(f"\n{TOTAL - len(fails)}/{TOTAL} checks passed")
if fails:
    print("FAILED:", "; ".join(fails))
    sys.exit(1)
print("ALL PASS")
