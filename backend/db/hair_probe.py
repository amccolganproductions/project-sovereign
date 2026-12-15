"""Offline probe: THE BARBER AND THE HAIR THAT GROWS BACK (AFK-1129 WP-PROBES).

`db/town_services.cut_hair` (the lord's cut at a town Barber-Surgeon's shop, POST
/api/player/barber) and `db/physique.hair_regrow_pass` (the month's growth, run by
tick_engine on the first day processed in each month) had no probe.

Fixtures are minted on the world copy (a Barber-Surgeon's shop and its barber in a town;
probe_fixtures.create_full / insert_placeholder_char write every STRING column), so the probe
passes on any world.

Checks
  C. THE CUT  C1 outside a barber's shop: refused, nothing spent; C2 a cut to his own length or
     longer: refused ("cannot make it grow"), nothing spent, the sheet untouched; C3 a short
     purse: refused, nothing spent; C4 a cut shorter: 1d lord -> barber exactly (coin conserved),
     the new length, `hair_natural` = the length before, `hair_grow_month` = this month, 20
     minutes pass; C5 a second, shorter cut keeps the FIRST natural length.
  R. THE REGROWTH (replay-idempotent: each head's own stored cursor, not the pass's month gate)
     R1 the month of the cut: nothing grows; R2 HAIR_GROW_MONTHS on: one step longer, the
     cursor moved by exactly HAIR_GROW_MONTHS; R3 the same day replayed (the month gate
     cleared, as a restart clears it): nothing more; R4 a skipped growth (two periods at once,
     as a long journey over the 1st lands): both steps, none lost; R5 grown back to the natural
     length: the book-keeping goes and a later pass changes nothing; R6 the pass's own month
     gate: a second call in the same month on the same connection is a no-op.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe hair_probe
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
from db import physique, probe_fixtures, purse, town_services as ts  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
fails = []
TOTAL = 0
SCALE = physique.ORDINAL_SCALES["hair_length"]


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


def sheet(cid):
    return physique.get_physique(one("MATCH (c:Character {id: $c}) RETURN c.physique",
                                     {"c": cid})[0]) or {}


def set_sheet(cid, p):
    conn.execute("MATCH (c:Character {id: $c}) SET c.physique = $p", {"c": cid, "p": json.dumps(p)})


def clock():
    r = one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    return r[0], int(r[1] or 0)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]
conn.execute("MATCH (g:GameState) SET g.current_time = 720, g.fight_state = ''")
if (one("MATCH (g:GameState) RETURN coalesce(g.current_mode, '')") or [""])[0] == "parley":
    conn.execute("MATCH (g:GameState) SET g.current_mode = ''")

TOWN = None
for (_sid,) in q("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                 "RETURN l.id ORDER BY l.id"):
    TOWN = _sid
    break
assert TOWN, "the world has no settlement"


def node(nid, name, ntype, parent, blob=None):
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": nid, "name": name, "type": ntype, "blob": json.dumps(blob or {})})
    conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
                 "CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": nid})


node("hp_barber", "Barber-Surgeon's Shop", "Structure", TOWN,
     {"charter_subcategory": ts.BARBER_SUBCAT})
node("hp_barber_room", "Shop", "Room", "hp_barber")
node("hp_house", "A Plain House", "Structure", TOWN, {"charter_subcategory": "House"})
node("hp_house_room", "Hall", "Room", "hp_house")
BARBER = "hp_barber_m"
insert_placeholder_char(conn, BARBER, "Bertolf Barber", datetime.date(1030, 1, 1), "Male",
                        roles=["Resident", "Barber-Surgeon"])
set_gold(BARBER, 0)
move_engine._write_both(BARBER, "hp_barber_room")
move_engine._write_both(pid, "hp_barber_room")
LOCS = {pid: "hp_barber_room", BARBER: "hp_barber_room"}

# a day on which the barber keeps his shop open (not his faith's holy day)
d0 = clock()[0]
for off in range(8):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 720",
                 {"d": d0 + datetime.timedelta(days=off)})
    if ts.barber_of(conn, pid, LOCS)[0]:
        break
found, why = ts.barber_of(conn, pid, LOCS)
check("setup: the barber is in his open shop and the lord stands in it",
      bool(found) and found[1] == BARBER, why)

# the lord's head: grown out to the longest length but one, never cut before, not balding
p0 = sheet(pid)
check("setup: the lord has a sheet with a height (his figure can be read)", bool(p0.get("height_cm")))
p0.pop("hair_natural", None)
p0.pop("hair_grow_month", None)
p0.pop("hair_style", None)
if "bald" in str(p0.get("hair_colour") or "").lower():
    p0["hair_colour"] = "brown"
p0["hair_length"] = "long"
set_sheet(pid, p0)
from db import dressing  # noqa: E402
_o = dressing.hair_options(conn, pid)
check("setup: the lord's hair can be cut (readable, not locked)",
      _o is not None and not _o["locked"] and _o["length"] == "long", str(_o))


def spent_nothing(g_lord, g_barber, before_sheet, before_clock):
    return (gold(pid) == g_lord and gold(BARBER) == g_barber and sheet(pid) == before_sheet
            and clock() == before_clock)


# ---------------------------------------------------------------------------
print("\n=== C. the cut ===")
set_gold(pid, 10)
g_l, g_b, s_b, c_b = gold(pid), gold(BARBER), sheet(pid), clock()
r = ts.cut_hair(conn, pid, {pid: "hp_house_room", BARBER: "hp_barber_room"}, "collar")
check("C1 outside a barber's shop: refused, nothing spent",
      not r.get("ok") and "no barber" in str(r.get("reason")) and spent_nothing(g_l, g_b, s_b, c_b),
      str(r))

for _len in ("long", "waist"):
    r = ts.cut_hair(conn, pid, LOCS, _len)
    check(f"C2 a cut to '{_len}' (his own length or longer): refused, nothing spent",
          not r.get("ok") and "cannot make it grow" in str(r.get("reason"))
          and spent_nothing(g_l, g_b, s_b, c_b), str(r))
r = ts.cut_hair(conn, pid, LOCS, "bob")
check("C2 a length that is no length: refused, nothing spent",
      not r.get("ok") and spent_nothing(g_l, g_b, s_b, c_b), str(r))

set_gold(pid, 0)
g_l = 0
r = ts.cut_hair(conn, pid, LOCS, "collar")
check("C3 an empty purse: refused, nothing spent",
      not r.get("ok") and "purse" in str(r.get("reason")) and spent_nothing(g_l, g_b, s_b, c_b),
      str(r))

set_gold(pid, 10)
d_cut, t_cut = clock()
total = gold(pid) + gold(BARBER)
r = ts.cut_hair(conn, pid, LOCS, "collar")
s = sheet(pid)
month = physique.hair_month(d_cut.toordinal())
check("C4 a shorter cut: ok, 1d from the lord to the barber exactly, coin conserved",
      r.get("ok") and r.get("paid") == ts.BARBER_PENCE == 1 and gold(pid) == 9
      and gold(BARBER) == 1 and gold(pid) + gold(BARBER) == total, str(r)[:300])
check("C4 ...the new length, the length before kept as natural, the cursor at this month",
      s.get("hair_length") == "collar" and s.get("hair_natural") == "long"
      and s.get("hair_grow_month") == month, str({k: s.get(k) for k in
                                                   ("hair_length", "hair_natural", "hair_grow_month")}))
d1, t1 = clock()
check("C4 ...and twenty minutes pass", (d1, t1) == (d_cut, t_cut + ts.BARBER_MINUTES),
      f"{d_cut} {t_cut} -> {d1} {t1}")
r = ts.cut_hair(conn, pid, LOCS, "cropped")
s = sheet(pid)
check("C5 a second, shorter cut keeps the FIRST natural length",
      r.get("ok") and s.get("hair_length") == "cropped" and s.get("hair_natural") == "long"
      and gold(pid) == 8, str(r)[:200] + " " + str({k: s.get(k) for k in ("hair_length", "hair_natural")}))

# ---------------------------------------------------------------------------
print("\n=== R. the regrowth ===")
G = physique.HAIR_GROW_MONTHS


def ord_months_on(n):
    """A day ordinal `n` whole months after the cut's month (the 1st of that month)."""
    y, m = divmod(month + n, 12)
    return datetime.date(y, m + 1, 1).toordinal()


def regrow(day_ord):
    physique._HAIR_PASS_MONTH.pop(id(conn), None)   # as a restart: only the stored cursor decides
    return physique.hair_regrow_pass(conn, day_ord)


def head():
    s = sheet(pid)
    return s.get("hair_length"), s.get("hair_natural"), s.get("hair_grow_month")


regrow(ord_months_on(0))
check("R1 the month of the cut: nothing grows", head() == ("cropped", "long", month), str(head()))
regrow(ord_months_on(G - 1))
check(f"R1 ...nor {G - 1} months on", head() == ("cropped", "long", month), str(head()))
n = regrow(ord_months_on(G))
check(f"R2 {G} months on: one step longer, the cursor moved by exactly {G}",
      head() == ("collar", "long", month + G), f"{n} {head()}")
n = regrow(ord_months_on(G))
check("R3 the same day replayed: nothing more (the cursor, not the gate)",
      n == 0 and head() == ("collar", "long", month + G), f"{n} {head()}")
n = regrow(ord_months_on(G + 1))
check("R3 ...nor the month after", n == 0 and head() == ("collar", "long", month + G),
      f"{n} {head()}")
# a long journey: two growth periods owed at once (collar -> shoulder -> long = natural)
n = regrow(ord_months_on(3 * G))
s = sheet(pid)
check("R4+R5 two periods owed at once: both steps, back to his natural length",
      s.get("hair_length") == "long", f"{n} {head()}")
check("R5 grown back: the book-keeping goes",
      "hair_natural" not in s and "hair_grow_month" not in s, str(head()))
before = sheet(pid)
n = regrow(ord_months_on(5 * G))
check("R5 ...and a later pass changes nothing", n == 0 and sheet(pid) == before, f"{n} {head()}")

# R6: the pass's own once-a-month gate (a second call in the month on this connection)
p = sheet(pid)
p.update(hair_length="collar", hair_natural="long", hair_grow_month=month)
set_sheet(pid, p)
physique._HAIR_PASS_MONTH[id(conn)] = physique.hair_month(ord_months_on(G))
n = physique.hair_regrow_pass(conn, ord_months_on(G))
check("R6 the pass already ran this month on this connection: a no-op",
      n == 0 and head() == ("collar", "long", month), f"{n} {head()}")
physique._HAIR_PASS_MONTH.pop(id(conn), None)

print(f"\n{TOTAL - len(fails)} passed, {len(fails)} failed")
if fails:
    print("FAILED:")
    for f in fails:
        print(f"  {f}")
try:
    main.conn.close()
    main.db.close()
except Exception:
    pass
sys.exit(1 if fails else 0)
