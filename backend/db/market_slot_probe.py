"""
THE MARKET IS THE MARKET (bug inbox 2026-11-09, Living Towns WP-D). The owner
clicked the market of Deepford Town and stood in the Town Hall's Registry Hall:
every further town of a rich county was laid out as a City (the county's wealth,
not the town's charter, picked the layout), its Town Hall found no lot of its
name, and the forge's matcher handed it the FIRST EMPTY lot -- the Market's.

  F1  the forge (_materialize_detailed) lays a town out as a Town and a city as
      a City, whatever the county's wealth
  F2  a Market lot holds the market or nothing; the market stands on a Market lot
  F3  no structure stands on two lots, none on a lot without a door
  F4  a Town/City Hall stands on a hall lot, never on the Market's
  F5  the market's rooms are the open Market Ground alone (not a walled house)
  U1  assign_charter_slots: a charter with no market and too many houses leaves
      the Market and hall lots to their own kind (the overflow never takes them)
  U2  a Town Hall in a layout with only a City Hall lot takes that lot
  S1  every built settlement of the copy, served (ensure_layout_geometry): its
      Market lot holds the market or nothing, no structure on two lots, its hall
      on a lot that is not the Market's
  S2  the Market Structure's open-air data room is still Market Ground (on the
      town's grounds via move_engine.grounds_of / on_grounds, including legacy
      style.kind='plaza' blobs), while move_engine.resolve_target on the Market
      Structure or Market Ground lands on the parent Settlement (never an interior);
      ensure_enough_beds adds no bedrolls to Market Ground
  H1  a cached layout carrying the old link (Town Hall on the Market lot, the
      market on another) is healed when served: the market on its lot, the hall
      linked elsewhere, never on the Market's
  H2  the same with the market unlinked: the Market lot is cleared and the
      market re-attached onto it
  H3  the heal is idempotent: a second serve changes nothing

Runs on a COPY of the world (the runner hands one):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe market_slot_probe
"""
import copy
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR") or not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import move_engine  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import world_paths  # noqa: E402

HALLS = set(pg.HALL_SLOTS)
MARKET = pg.MARKET_SLOT

db = kuzu.Database(os.environ["SOVEREIGN_PROBE_SRC_DB"])
conn = kuzu.Connection(db)
move_engine.configure(conn, lambda: {})


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def layout_faults(buildings, sub_of):
    """The slot-law faults of a layout: `sub_of(structure_id)` -> subcategory or None."""
    faults = []
    seen = {}
    for i, b in enumerate(buildings):
        sid = b.get("structure_id")
        if not sid:
            continue
        seen.setdefault(sid, []).append(i)
        sub = sub_of(sid)
        if b.get("name") == MARKET and sub != MARKET:
            faults.append(f"Market lot {i} holds {sub!r}")
        if sub == MARKET and b.get("name") != MARKET:
            faults.append(f"the market stands on lot {i} {b.get('name')!r}")
        if sub in HALLS and b.get("name") == MARKET:
            faults.append(f"hall on the Market lot {i}")
        if b.get("name") in HALLS and sub not in HALLS:
            faults.append(f"hall lot {i} holds {sub!r}")
        if b.get("shape") in pg.NON_ENTERABLE_SHAPES:
            faults.append(f"lot {i} ({b.get('shape')}) holds {sub!r}")
    for sid, idx in seen.items():
        if len(idx) > 1:
            faults.append(f"{sid} on lots {idx}")
    return faults


# ---------------------------------------------------------------- F: the forge
print("\n-- F: the forge's detailed towns --")
CASES = [("Town", 2.5), ("Town", 1.0), ("City", 2.5)]
SITES = [(400.0, 300.0), (812.5, 455.25)]
for (cx, cy) in SITES:
    for charter, mult in CASES:
        pid = f"loc_probe_{charter}_{mult}_{int(cx)}"
        node = {"id": pid, "x": cx, "y": cy, "type": "Settlement",
                "blob": {"kind": charter, "has_river": False, "has_sea": False}}
        entry = {"node": node, "cid": "c", "mult": mult, "site": None,
                 "charter": charter, "elevation": 10.0}
        random.seed(f"{charter}|{mult}|{cx}|{cy}")   # a str seed: the same draws every run
        nn, ee = [], []
        pg.POIGenerator._materialize_detailed(None, entry, nn, ee)
        with open(os.path.join(world_paths.tier3_dir(), f"{pid}_layout.json"), encoding="utf-8") as f:
            lay = json.load(f)
        tag = f"{charter} mult {mult} at {cx:.0f},{cy:.0f}"
        structs = {n["id"]: n for n in nn if n["type"] == "Structure"}
        sub = lambda sid: (structs.get(sid) or {}).get("blob", {}).get("charter_subcategory")
        bs = lay["buildings"]
        check(f"F1 [{tag}] laid out as a {charter}", lay["name"].startswith(charter + "_"), lay["name"])
        faults = layout_faults(bs, sub)
        check(f"F2/F3 [{tag}] every lot holds its own kind, no structure twice", not faults, "; ".join(faults[:5]))
        lot_of = {b["structure_id"]: (i, b["name"]) for i, b in enumerate(bs) if b.get("structure_id")}
        halls = [s for s in structs.values() if s["blob"]["charter_subcategory"] in HALLS]
        for h in halls:
            at = lot_of.get(h["id"])
            check(f"F4 [{tag}] {h['name']} stands on a hall lot", at is not None and at[1] in HALLS, str(at))
        markets = [s for s in structs.values() if s["blob"]["charter_subcategory"] == MARKET]
        rooms_of = {}
        rooms = {n["id"]: n for n in nn if n["type"] == "Room"}
        for e in ee:
            if e["type"] == "CONTAINS" and e["to"] in rooms:
                rooms_of.setdefault(e["from"], []).append(rooms[e["to"]]["name"])
        for m in markets:
            at = lot_of.get(m["id"])
            check(f"F2 [{tag}] {m['name']} stands on the Market lot", at is not None and at[1] == MARKET, str(at))
            check(f"F5 [{tag}] {m['name']} is the open Market Ground alone",
                  rooms_of.get(m["id"]) == ["Market Ground"], str(rooms_of.get(m["id"])))
        if charter == "Town":
            check(f"F4 [{tag}] the town has its Town Hall and its market",
                  len(halls) == 1 and len(markets) == 1, f"{len(halls)} halls, {len(markets)} markets")

# ---------------------------------------------------------------- U: the matcher
print("\n-- U: assign_charter_slots --")
_town_lay = pg.generate_tier3_layout(400.0, 300.0, "Settlement", 1.0, False, False, "loc_probe_u_town")
_city_lay = pg.generate_tier3_layout(400.0, 300.0, "Settlement", 2.0, False, False, "loc_probe_u_city")
for nm, lay0 in (("Town", _town_lay), ("City", _city_lay)):
    lay = copy.deepcopy(lay0)
    flood = [{"name": f"Small House #{k}", "category": "Residential", "subcategory": "Small House"}
             for k in range(len(lay["buildings"]) + 50)]
    flood += [{"name": "Cooperage", "category": "Function", "subcategory": "Cooper"}] * 5
    got = pg.assign_charter_slots(lay, flood)
    bad = [s["name"] for s in got if s is not None and (s["name"] == MARKET or s["name"] in HALLS)]
    check(f"U1 [{nm}] houses and shops past every lot never take the Market or a hall lot", not bad, str(bad[:5]))
    nolot = [s for s in got if s is not None and s.get("shape") in pg.NON_ENTERABLE_SHAPES]
    check(f"U1 [{nm}] no building on a lot without a door", not nolot)
lay = copy.deepcopy(_city_lay)
got = pg.assign_charter_slots(lay, [{"name": "Town Hall", "category": "Key", "subcategory": "Town Hall"},
                                    {"name": "Market Square", "category": "Key", "subcategory": "Market"}])
check("U2 a Town Hall in a City-shaped layout takes the City Hall lot",
      got[0] is not None and got[0]["name"] == "City Hall", str(got[0] and got[0]["name"]))
check("U2 ...and the market its Market lot", got[1] is not None and got[1]["name"] == MARKET)

# B1 (FIXES-1): a guaranteed cloth shop at the charter's tail is never left lotless by the houses
# listed ahead of it; and a lazy Voronoi layout that rolled none names one itself.
lay = copy.deepcopy(_town_lay)
n_free = len([s_ for s_ in lay["buildings"]
              if not s_.get("structure_id") and s_.get("shape") not in pg.NON_ENTERABLE_SHAPES])
tail = [{"name": f"Small House #{k}", "category": "Residential", "subcategory": "Small House"}
        for k in range(n_free + 20)]
tail.append({"name": "Tailor Shop", "category": "Function", "subcategory": "Tailor"})
for s_ in lay["buildings"]:        # no lot of the Tailor's own name: only the fallback can place it
    if s_.get("name") == "Tailor":
        s_["name"] = "Small House"
got = pg.assign_charter_slots(lay, tail)
check("U3 a Tailor listed after more houses than lots still gets a lot", got[-1] is not None,
      f"{n_free} free lots, {len(tail)} buildings")

from db import test_tier3_voronoi as _vor  # noqa: E402
from shapely.geometry import box as _box  # noqa: E402


class _FakeLayout:
    CLOTH_SHOPS_BY_TYPE = _vor.VoronoiLayoutGenerator.CLOTH_SHOPS_BY_TYPE

    def __init__(self, kind):
        self.settlement_type = kind
        self.cells = [{"seed_type": "building", "building_name": "Small House",
                       "lot": _box(i * 30, 0, i * 30 + 14, 20)} for i in range(6)]


for kind, want in (("Village", {"Weaver"}), ("Town", {"Tailor"}),
                   ("City", {"Tailor", "Draper", "Mercer"})):
    fl = _FakeLayout(kind)
    st = random.getstate()
    _vor.VoronoiLayoutGenerator._ensure_cloth_shops(fl)
    check(f"U4 [{kind}] a layout with no cloth shop names {sorted(want)} (no random draw)",
          {c["building_name"] for c in fl.cells} >= want and random.getstate() == st,
          str([c["building_name"] for c in fl.cells]))
fl = _FakeLayout("Town")
fl.cells[2]["building_name"] = "Tailor"
_vor.VoronoiLayoutGenerator._ensure_cloth_shops(fl)
check("U4 a layout that already has its Tailor is left alone",
      [c["building_name"] for c in fl.cells].count("Tailor") == 1)
import inspect as _inspect  # noqa: E402
check("U4 _assign_buildings ends by calling the cloth-shop floor",
      "self._ensure_cloth_shops()" in _inspect.getsource(_vor.VoronoiLayoutGenerator._assign_buildings))

# ---------------------------------------------------------------- S: the copy's towns, served
print("\n-- S: the copy's settlements, served --")


def sub_in_db(sid):
    r = rows("MATCH (b:LocationNode {id: $i}) RETURN b.name, b.blob", {"i": sid})
    if not r:
        return None
    try:
        bl = json.loads(r[0][1]) if r[0][1] else {}
    except (TypeError, ValueError):
        bl = {}
    return bl.get("charter_subcategory") or r[0][0]


built = [r[0] for r in rows(
    "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE s.type = 'Settlement' AND b.type = 'Structure' "
    "RETURN DISTINCT s.id ORDER BY s.id")]
lazy = [r[0] for r in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")
        if r[0] not in set(built)]
todo = built[:10] + lazy[:2]
if not todo:
    print("SKIP: the copy has no Settlement")
heal_town = None
for pid in todo:
    name = rows("MATCH (s:LocationNode {id: $i}) RETURN s.name", {"i": pid})[0][0]
    lay, _gen = god.ensure_layout_geometry(conn, pid)
    bs = lay["buildings"]
    faults = layout_faults(bs, sub_in_db)
    check(f"S1 [{name}] served: every lot holds its own kind, no structure twice", not faults, "; ".join(faults[:5]))
    lot_of = {b["structure_id"]: b["name"] for b in bs if b.get("structure_id")}
    for sid, _n in [(s["id"], s["name"]) for s in god.existing_structures(conn, pid)
                    if god._structure_subcategory(s) in HALLS]:
        check(f"S1 [{name}] its hall {_n} is on a lot, not the Market's",
              sid in lot_of and lot_of[sid] != MARKET, str(lot_of.get(sid)))
    mi = next((i for i, b in enumerate(bs) if b["name"] == MARKET), None)
    if mi is None:
        continue
    sid = bs[mi].get("structure_id") or god.materialize_single_lot(conn, pid, mi)[0]
    mg = move_engine.entrance_room_of(sid)
    rn = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode {id: $r}) RETURN r.name",
              {"b": sid, "r": mg}) if mg else []
    res_s = move_engine.resolve_target(sid)
    res_r = move_engine.resolve_target(mg) if mg else (None, None, None)
    check(f"S2 [{name}] Market Ground stays the open-air data room on the town's grounds",
          sub_in_db(sid) == MARKET and bool(rn) and rn[0][0] == "Market Ground"
          and move_engine.grounds_of(mg) == pid and move_engine.on_grounds(mg, pid),
          f"{sub_in_db(sid)!r} / {rn} / g={move_engine.grounds_of(mg)}")
    check(f"S2 [{name}] resolve_target on Market Structure or Market Ground lands on the Settlement",
          res_s == (pid, "Settlement", sid) and res_r == (pid, "Settlement", mg),
          f"struct={res_s} room={res_r}")
    added_beds = god.ensure_enough_beds(conn, sid)
    bedrolls = rows(
        "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' AND a.name = 'Bedroll' RETURN a.id", {"r": mg}) if mg else []
    check(f"S2 [{name}] ensure_enough_beds adds no bedroll to open-air Market Ground",
          added_beds == 0 and not bedrolls, f"added={added_beds} bedrolls={bedrolls}")
    if mg:
        raw_blob = rows("MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": mg})[0][0]
        try:
            old_b = json.loads(raw_blob) if isinstance(raw_blob, str) and raw_blob else {}
            if "room_role" in old_b:
                leg_b = {k: v for k, v in old_b.items() if k != "room_role"}
                conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                             {"r": mg, "b": json.dumps(leg_b)})
                move_engine._grounds_cache.pop(mg, None)
                leg_g = move_engine.grounds_of(mg)
                conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                             {"r": mg, "b": raw_blob})
                move_engine._grounds_cache.pop(mg, None)
                check(f"S2 [{name}] legacy Market Ground blob (style.kind='plaza', no room_role) still maps to Settlement",
                      leg_g == pid, f"got {leg_g} want {pid}")
        except Exception as _ex:
            check(f"S2 [{name}] legacy blob check", False, str(_ex))
    hi = next((i for i, b in enumerate(bs) if b["name"] in HALLS), None)
    if heal_town is None and hi is not None:
        heal_town = (pid, name, mi, hi)

# ---------------------------------------------------------------- H: the heal
print("\n-- H: the cached-layout heal --")
if heal_town is None:
    print("SKIP: no served settlement with a Market lot and a hall lot")
else:
    pid, name, mi, hi = heal_town
    lay, _ = god.ensure_layout_geometry(conn, pid)
    bs = lay["buildings"]
    if not bs[hi].get("structure_id"):
        god.materialize_single_lot(conn, pid, hi)
    lay, _ = god.ensure_layout_geometry(conn, pid)
    bs = lay["buildings"]
    market_sid, hall_sid = bs[mi]["structure_id"], bs[hi]["structure_id"]
    # the forge's old shape: the hall on the Market lot, the market on the hall's
    bs[mi]["structure_id"], bs[hi]["structure_id"] = hall_sid, market_sid
    god.save_layout(pid, lay)
    lay, _ = god.ensure_layout_geometry(conn, pid)
    bs = lay["buildings"]
    lot_of = {b["structure_id"]: i for i, b in enumerate(bs) if b.get("structure_id")}
    check(f"H1 [{name}] the market is back on its lot", bs[mi]["structure_id"] == market_sid, bs[mi]["structure_id"])
    check(f"H1 [{name}] the hall is linked, not on the Market lot",
          hall_sid in lot_of and lot_of[hall_sid] != mi, str(lot_of.get(hall_sid)))
    faults = layout_faults(bs, sub_in_db)
    check(f"H1 [{name}] no structure twice after the heal",
          not [f for f in faults if " on lots " in f], "; ".join(faults[:5]))
    # the market unlinked, the hall on the Market lot
    for b in bs:
        if b.get("structure_id") in (market_sid, hall_sid):
            b["structure_id"] = ""
    bs[mi]["structure_id"] = hall_sid
    god.save_layout(pid, lay)
    lay, _ = god.ensure_layout_geometry(conn, pid)
    bs = lay["buildings"]
    lot_of = {b["structure_id"]: i for i, b in enumerate(bs) if b.get("structure_id")}
    check(f"H2 [{name}] the Market lot holds the market again", bs[mi]["structure_id"] == market_sid,
          f"{bs[mi]['structure_id']} ({sub_in_db(bs[mi]['structure_id']) if bs[mi]['structure_id'] else ''})")
    check(f"H2 [{name}] the hall is linked, not on the Market lot",
          hall_sid in lot_of and lot_of[hall_sid] != mi, str(lot_of.get(hall_sid)))
    before = json.dumps(god.load_cached_layout(pid), sort_keys=True)
    changed = god.sanitize_layout_links(conn, pid, god.load_cached_layout(pid))
    god.ensure_layout_geometry(conn, pid)
    check(f"H3 [{name}] a second serve changes nothing",
          not changed and json.dumps(god.load_cached_layout(pid), sort_keys=True) == before)

conn.close()
db.close()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
sys.exit(1 if FAILED else 0)
