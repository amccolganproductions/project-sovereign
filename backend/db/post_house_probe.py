"""Offline probe for Living Towns THE POST HOUSE AS A PLACE (`db/post_house.py`, `post_api.py`).

Fixtures on the world copy: a post house in a real town (the town's own when it keeps one, else
minted) with a Sorting Hall (role post_hall) and two Postmasters; a second post house with nobody
to keep it; letters minted through post_engine.create_letter / post_api.send_letter. Every STRING
column is written (probe_fixtures.create_full / insert_placeholder_char).

Checks
  W. WRITE    W1 a letter sealed away from any post house departs from his SEAT (unchanged);
              W2 sealed inside a post house it departs from THAT TOWN and lies in the town's nook;
              W3 a post house with no rider to send leaves it at his seat; W4 the composer's travel
              days are reckoned from the post house he stands in; W5 the midnight dispatch rides it
              from the town (the postmaster's hand), not from the seat.
  C. COLLECT  C1 refused outside a post house; C2 at the counter the postmaster hands over the mail
              waiting at his seat (arrived in the nook AND lying on the desk) - to his hand,
              delivered_hand, OWNS_ITEM; C3 a second visit finds nothing; C4 a letter still to ride,
              a letter for someone else, a letter already on the road are NOT handed over; C5 shut
              (night) and unkept counters refuse and move nothing.
  H. HIRE     H1 the fee goes lord -> postmaster exactly and the letter leaves AT ONCE (no waiting
              for the midnight round); H2 a short purse refuses, nothing moves; H3 not in the post
              house refuses; H4 another's letter / a letter not lying in this nook refuses; H5 a
              rider already out of this town refuses; H6 the road shut (leaguer) refuses with no
              coin moved.
  K. COIN     every phase conserves the parties' coin; NEGATIVE=1 (POST_HOUSE_NEGATIVE) skips the fee
              transfer and H1 fails.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe post_house_probe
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
import post_api  # noqa: E402
from db import (  # noqa: E402
    drama_engine,
    post_engine as pe,
    post_house as ph,
    probe_fixtures,
    purse,
)
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
NEGATIVE = os.environ.get("POST_HOUSE_NEGATIVE") == "1"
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


def now_abs():
    return int(drama_engine.now_abs(conn))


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


def letter_at(lid):
    r = one("MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id", {"i": lid})
    return r[0] if r else None


def owner_of(lid):
    r = one("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": lid})
    return r[0] if r else None


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
SEAT = pe.place_of_char(conn, pid)
assert SEAT, "the lord has no seat"
conn.execute("MATCH (g:GameState) SET g.current_time = 720")

# a real town with a road to somewhere, to host the post house
TOWN = None
for (_sid, _t) in q("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                    "RETURN l.id, l.type ORDER BY l.id"):
    if _sid != SEAT and _t == "Settlement":
        TOWN = _sid
        break
assert TOWN, "the world has no settlement"

node("-php_house", "Probe Post House", "Structure", TOWN, {"charter_subcategory": "Post House"})
node("-php_hall", "Sorting Hall", "Room", "-php_house", {"room_role": "post_hall"})
node("-php_zempty", "Empty Post House", "Structure", TOWN, {"charter_subcategory": "Post House"})
node("-php_zempty_hall", "Sorting Hall", "Room", "-php_zempty", {"room_role": "post_hall"})
node("-php_street", "Probe Street", "Structure", TOWN, {"charter_subcategory": "House"})
node("-php_street_room", "Hall", "Room", "-php_street")
HOUSE, HALL = "-php_house", "-php_hall"
PM1 = soul("php_pm1", "Pip Postmaster", ["Resident", "Postmaster"], g=3)
PM2 = soul("php_pm2", "Pell Postmaster", ["Resident", "Postmaster"], g=0)
move_engine._write_both(PM1, HALL)         # keeps the counter, in the hall
move_engine._write_both(PM2, HOUSE)        # rides the post
# the Sorting Hall must be THIS town's nook (the lowest post_hall room id): '-' sorts first
check("setup: the probe's Sorting Hall is the town's mail nook", pe.post_nook(conn, TOWN) == HALL,
      str(pe.post_nook(conn, TOWN)))

# a day when the post house is not shut for its holy day
d0 = one("MATCH (g:GameState) RETURN g.current_date")[0]
for off in range(8):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d0 + datetime.timedelta(days=off)})
    if not ph.closed_word(conn, HOUSE, PM1):
        break
check("setup: the counter is open on the probe's day", not ph.closed_word(conn, HOUSE, PM1))

# a recipient in another place, with a road from the town
RECIP = RPLACE = None
_best = None
for (rc,) in q("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
               "AND NOT c.id STARTS WITH 'php_' RETURN c.id ORDER BY c.id LIMIT 400"):
    p = pe.place_of_char(conn, rc)
    if p and p not in (TOWN, SEAT):
        try:
            d = pe.estimate_days(conn, TOWN, p, now_abs())
        except Exception:
            d = None
        wall = pe._road_wall_minutes(TOWN, p) if d is not None else None
        if wall is not None and (_best is None or wall < _best):
            _best, RECIP, RPLACE = wall, rc, p
assert RECIP, "no recipient with a road from the town"
conn.execute("MATCH (c:Character {id: $c}) SET c.name = 'Rolf Recipient'", {"c": RECIP})

NOOK_SEAT = pe.post_nook(conn, SEAT)
set_gold(pid, 200)


def send(room, body="Greetings from the road."):
    put(pid, room)
    post_api.configure(conn, get_room=main.character_locations.get)
    r = post_api.send_letter(post_api.SendRequest(recipient_cid=RECIP, body=body))
    return r, pe.load_letter(conn, r["letter_id"])


def total_coin():
    return sum(gold(c) for c in (pid, PM1, PM2))


# ---------------------------------------------------------------------------
print("\n=== W. write: where a letter departs from ===")
r, l1 = send("-php_street_room")
check("W1 sealed in a street house (no post house): departs from his SEAT, unchanged",
      l1["from_place"] == SEAT and letter_at(l1["id"]) == NOOK_SEAT, f"{l1['from_place']} {letter_at(l1['id'])}")
r, l2 = send(HALL)
check("W2 sealed inside the post house: departs from THAT TOWN and lies in the town's nook",
      l2["from_place"] == TOWN and letter_at(l2["id"]) == HALL and l2["state"] == "queued",
      f"{l2['from_place']} {letter_at(l2['id'])}")
check("W2b the destination is still the recipient's own place", l2["to_place"] == RPLACE, str(l2["to_place"]))
_orig_rider_for = pe._rider_for
pe._rider_for = lambda *a, **k: None
r, l3 = send(HALL)
pe._rider_for = _orig_rider_for
check("W3 a post house in a town with no rider to send leaves the letter at his seat",
      l3["from_place"] == SEAT, str(l3["from_place"]))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": PM1})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": PM2})
check("W3b with both postmasters dead a resident of the town still rides: it departs from the town",
      send(HALL)[1]["from_place"] == TOWN)
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": PM1})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": PM2})

put(pid, HALL)
d_town = pe.estimate_days(conn, TOWN, RPLACE, now_abs())
d_seat = pe.estimate_days(conn, SEAT, RPLACE, now_abs())
rec = {x["cid"]: x for x in post_api.letter_recipients()["recipients"]}
put(pid, "-php_street_room")
rec_street = {x["cid"]: x for x in post_api.letter_recipients()["recipients"]}
# any known soul whose days differ between the two origins proves the origin moved
_moved = [c for c in rec if c in rec_street and rec[c]["travel_days"] is not None
          and rec[c]["travel_days"] != rec_street[c]["travel_days"]]
check("W4 the composer's travel days are reckoned from the post house he stands in",
      post_api._pen_town(pid) is None and len(rec) > 0 and len(_moved) > 0,
      f"known {len(rec)} moved {len(_moved)} town {d_town} seat {d_seat}")
put(pid, HALL)
check("W4b the pen town is the post house's town while he stands in it", post_api._pen_town(pid) == TOWN)

# the midnight dispatch rides l2 from the town
for l in pe.all_letters(conn):
    if l["id"] != l2["id"] and l.get("state") == "queued" and l["id"].startswith("ltr_") and l.get("sender_cid") == pid:
        pe.set_state(conn, l, "ignored")             # only l2 is left to ride
pe._dispatch_all(conn, pe._active(pe.all_letters(conn)), now_abs(), [])
l2b = pe.load_letter(conn, l2["id"])
hopped = l2b["state"] == "queued" and l2b["from_place"] == RPLACE
check("W5 the dispatch rides it from the town on the postmaster's hand (or hops next door)",
      (l2b["state"] == "in_transit" and l2b.get("courier_cid") in (PM1, PM2)) or hopped,
      f"{l2b['state']} {l2b.get('courier_cid')} {l2b['from_place']}")
# a clean slate for the hire phase: end any post journey of the town
try:
    import tick_engine
    tick_engine._save_journeys([j for j in tick_engine._load_journeys() if j.get("post_home") != TOWN])
except Exception as exc:
    print(f"(journeys not cleared: {exc})")

# ---------------------------------------------------------------------------
print("\n=== C. collect: the mail waiting at his seat ===")
DESK = pe.desk_room_of(conn, pid)
for _l in ph.waiting_for(conn, pid, TOWN):               # the world's own mail for him is not under test
    pe.set_state(conn, _l, "ignored")
sender = soul("php_sender", "Sigurd Sender", ["Resident"], g=0)
move_engine._write_both(sender, RPLACE)


def arrived_letter(body, nook=None, frm=None):
    """A letter to the lord lying in a nook: THIS town's Sorting Hall by default (written here
    for his seat, it waits for a rider - and for him, who stands in the house), or another's."""
    lid = pe.create_letter(conn, sender, pid, body, origin="player")
    l = pe.load_letter(conn, lid)
    l["from_place"], l["to_place"] = (frm or TOWN), SEAT
    pe.save_letter(conn, l)
    pe._place_item(conn, lid, nook or HALL)
    return lid


a1 = arrived_letter("It waited in the nook.")
# REVIEW 2026-11-12: mail lying in a nook ELSEWHERE (his own seat's), and mail on his writing desk
# in a keep days away, are not the post house's to hand over - the lord must be where it lies.
a_far = arrived_letter("It waits at the keep.", nook=NOOK_SEAT, frm=SEAT)
lid_d = pe.create_letter(conn, sender, pid, "It lay on the desk.", origin="player")
ld = pe.load_letter(conn, lid_d)
ld["from_place"], ld["to_place"] = SEAT, SEAT
pe.save_letter(conn, ld)
pe._deliver_room(conn, ld, DESK, [])
# not his to be handed: still to ride; for someone else; on the road
riding = pe.create_letter(conn, sender, pid, "Still on the road.", origin="player")      # sender's place -> seat
lr = pe.load_letter(conn, riding)
lr["from_place"], lr["to_place"] = RPLACE, SEAT
pe.save_letter(conn, lr)
other = pe.create_letter(conn, sender, RECIP, "Not for the lord.", origin="player")
transit = pe.create_letter(conn, sender, pid, "In the saddle.", origin="player")
lt = pe.load_letter(conn, transit)
lt["from_place"], lt["to_place"] = RPLACE, SEAT
pe.save_letter(conn, lt)
pe.set_state(conn, lt, "in_transit", courier_cid=sender)

put(pid, "-php_street_room")
r = ph.collect(conn, pid, "-php_street_room")
check("C1 outside a post house nothing is handed over", (not r["ok"]) and "post house" in r["reason"]
      and owner_of(a1) is None, str(r))
put(pid, HALL)
st = ph.state_for(conn, pid, HALL)
check("C1b the counter shows ONE waiting (this house's nook), not the keep's mail or desk",
      st["here"] and st["open"] and st["waiting"] == 1, str(st))
r = ph.collect(conn, pid, HALL)
check("C2 the postmaster hands over the mail lying in THIS house: to his hand, delivered_hand",
      r["ok"] and set(r["ids"]) == {a1} and owner_of(a1) == pid
      and pe.load_letter(conn, a1)["state"] == "delivered_hand" and letter_at(a1) is None, str(r))
check("C2b ...and NOTHING is teleported out of the keep: its nook's mail and its desk's stay",
      owner_of(a_far) is None and letter_at(a_far) == NOOK_SEAT
      and owner_of(lid_d) is None and pe.load_letter(conn, lid_d)["state"] == "delivered_room", str(r))
r = ph.collect(conn, pid, HALL)
check("C3 a second visit finds nothing", (not r["ok"]) and "nothing" in r["reason"], str(r))
check("C4 a letter still to ride, one for another, one on the road stay where they are",
      owner_of(riding) is None and owner_of(other) is None and owner_of(transit) != pid
      and pe.load_letter(conn, transit)["state"] == "in_transit")
b1 = arrived_letter("Another, after the first visit.")
conn.execute("MATCH (g:GameState) SET g.current_time = 60")          # 01:00, the household abed
r = ph.collect(conn, pid, HALL)
check("C5a shut for the night: refused, the letter stays", (not r["ok"]) and "shut" in r["reason"]
      and owner_of(b1) is None, str(r))
conn.execute("MATCH (g:GameState) SET g.current_time = 720")
put(PM1, "-php_empty_hall")
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": PM2})
r = ph.collect(conn, pid, HALL)
check("C5b no postmaster at the counter: refused", (not r["ok"]) and "postmaster" in r["reason"]
      and owner_of(b1) is None, str(r))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": PM2})
put(PM1, HALL)
r = ph.collect(conn, pid, HALL)
check("C5c with the postmaster back the letter is handed over", r["ok"] and owner_of(b1) == pid, str(r))

# ---------------------------------------------------------------------------
print("\n=== H. hire a rider ===")
# the fee transfer, broken for the negative test
_orig_transfer = purse.transfer
if NEGATIVE:
    def _no_fee(c, src, dst, pence, why, **k):
        if why == "a rider hired at the post house":
            return pence
        return _orig_transfer(c, src, dst, pence, why, **k)
    purse.transfer = _no_fee

set_gold(pid, 200)
set_gold(PM1, 3)
set_gold(PM2, 0)
r, h1 = send(HALL, "Ride, for the matter will not wait.")
fee, days = ph.rider_fee(TOWN, RPLACE)
coin0 = total_coin()
state = ph.state_for(conn, pid, HALL)
check("H0 the outbox lists the letter with its fee", any(o["letter_id"] == h1["id"] and o["fee"] == fee
                                                         for o in state["outbox"]), str(state)[:300])
KEEPER = ph.postmaster_of(conn, HOUSE)
g_keeper = gold(KEEPER)
res = ph.hire_rider(conn, pid, HALL, h1["id"])
h1b = pe.load_letter(conn, h1["id"])
gone = (h1b["state"] == "in_transit" and h1b.get("courier_cid") in (PM1, PM2)) or \
       (h1b["state"] == "queued" and h1b["from_place"] == RPLACE)
check("H1 the rider leaves AT ONCE and the fee goes lord -> postmaster exactly",
      res["ok"] and res["paid"] == fee and gold(pid) == 200 - fee and gold(KEEPER) == g_keeper + fee and gone,
      f"{res} {h1b['state']} pid={gold(pid)} pm={gold(PM1)} fee={fee}")
check("H1b coin is conserved by the hire", total_coin() == coin0, f"{total_coin()} vs {coin0}")
res = ph.hire_rider(conn, pid, HALL, h1["id"])
check("H4a the same letter cannot be hired twice", not res["ok"] and gold(pid) == 200 - fee, str(res))

r, h2 = send(HALL, "A second letter, the rider being out.")
res = ph.hire_rider(conn, pid, HALL, h2["id"])
rode = pe._post_runs(conn) and any(j.get("post_home") == TOWN for j in pe._post_runs(conn))
check("H5 a rider already out of this town refuses (or, with a hop, the second goes too)",
      (not res["ok"] and "out on the road" in res["reason"]) if rode else res["ok"], str(res))
try:
    import tick_engine
    tick_engine._save_journeys([j for j in tick_engine._load_journeys() if j.get("post_home") != TOWN])
except Exception:
    pass

set_gold(pid, 2)
g_pm = gold(PM1)
res = ph.hire_rider(conn, pid, HALL, h2["id"])
check("H2 a short purse refuses, nothing moves", not res["ok"] and "purse" in res["reason"]
      and gold(pid) == 2 and gold(PM1) == g_pm and pe.load_letter(conn, h2["id"])["state"] == "queued", str(res))
set_gold(pid, 200)
put(pid, "-php_street_room")
res = ph.hire_rider(conn, pid, "-php_street_room", h2["id"])
check("H3 outside a post house refuses", not res["ok"] and gold(pid) == 200, str(res))
put(pid, HALL)
res = ph.hire_rider(conn, pid, HALL, l1["id"])
check("H4b a letter lying at his seat (not in this nook) cannot be sent from here",
      not res["ok"] and gold(pid) == 200, str(res))
res = ph.hire_rider(conn, pid, HALL, other)
check("H4c another's letter cannot", not res["ok"] and gold(pid) == 200, str(res))
# the road shut
import db.war_leaguer as wl  # noqa: E402
_orig_locked = wl.place_locked
wl.place_locked = lambda c, p: p == RPLACE
res = ph.hire_rider(conn, pid, HALL, h2["id"])
wl.place_locked = _orig_locked
check("H6 a closed road refuses with no coin moved", not res["ok"] and "closed" in res["reason"]
      and gold(pid) == 200, str(res))

# H7/H8 (review 2026-11-12): a rider whom the ROAD took (lost, purloined, slipped at a border) did ride -
# the fee stays with the postmaster and the counter tells the lord nothing; one who NEVER set out
# (the letter still queued where it began) refunds.
purse.transfer = _orig_transfer
_orig_dr = pe._dispatch_rider
set_gold(pid, 200)
set_gold(PM1, 3)
g_pm0 = gold(KEEPER)


def _road_takes_it(conn_, town, to_place, rider, letters, now, events, trip_tag=""):
    for lt_ in letters:
        pe.set_state(conn_, lt_, "lost")


def _never_sets_out(*a, **k):
    return None


pe._dispatch_rider = _road_takes_it
res = ph.hire_rider(conn, pid, HALL, h2["id"])
check("H7 a letter the road took (lost on a plot hazard) is a rider who rode: fee kept, nothing leaked",
      res["ok"] and gold(pid) == 200 - res["paid"] and gold(KEEPER) == g_pm0 + res["paid"]
      and "could not set out" not in str(res), str(res))
r, h3 = send(HALL, "A third letter, for the never-set-out case.")
fee3, _d3 = ph.rider_fee(TOWN, RPLACE)
g_before = gold(pid)
pe._dispatch_rider = _never_sets_out
res = ph.hire_rider(conn, pid, HALL, h3["id"])
check("H8 a rider who never set out refunds the fee and says so",
      (not res["ok"]) and "could not set out" in res["reason"] and gold(pid) == g_before, str(res))
pe._dispatch_rider = _orig_dr
print(f"\n{TOTAL - len(fails)}/{TOTAL} checks passed")
if fails:
    print("FAILED:", *fails, sep="\n  ")
    sys.exit(1)
