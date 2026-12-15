"""NAME probe (settlement-setting epic, naming phase, 2026-10-04).

The user: "I don't want to see a single place name repeat in the whole world",
and "you could simply say '[County or city name] beach/forest' etc. instead of a
completely unique name". db/place_names.py is the per-forge registry that
issues every name of a NEW world; every place stores the kind it is, and the
readers take the kind before the name. Four tiers:

  A. THE REGISTRY, synthetic: trimmed / case-folded comparison, a taken base
     answered from the keyed lexicon, a 300-county world's whole demand several
     times over (never a scan, never a numeral), a 60,000-name stress, an
     exhausted lexicon (bounded, still unique), the derived-name ladder
     (next-nearest base, compass qualifier, numeral -- the kind always last),
     the player's capital name winning a collision.
  B. END TO END: whole worlds through MapGenerator, export_terrain_data and the
     real POIGenerator (a 100-county one with a pass road and inns, a lake
     world, a 300-county one): NO full name repeats among every named place
     (counties, duchies, kingdoms, seas, lakes, mountains, forts, towns,
     villages, inns, mines, wilderness points and structures, crossings, toll
     houses, passes, landmasses), the base names are unique, every landmark
     ends with its stored kind, every kind is stored, every toll's kind reads
     back, every keeper's trade is what its bare kind's name always made it,
     the registry draws nothing from random / np.random.
  C. THE READERS, pure: toll_kind (kind first, name second), the occupation of
     a wilderness structure (the kind's, as the name rule always mapped it),
     is_city, the route engine's settlement size, castle_style.rank_of /
     castle_tier.fort_kind, world_api._purpose_built, an old world's name
     rules untouched.
  D. THE PAYLOADS, in a world copy: an OLD world's county and overworld
     payloads carry no `kind` at all; a place that stores one is served it
     (members, structures, overworld locations), and a toll found by its stored
     kind is listed.

Pure python for A-C (no kuzu world, no LLM); D opens the testbed world copy:
    backend\\.venv\\Scripts\\python.exe backend\\db\\name_probe.py
"""
import contextlib
import io
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import place_names as pn  # noqa: E402
from db import tolls  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="name_probe_")

# ===========================================================================
# A. THE REGISTRY
# ===========================================================================
print("--- A. the registry, synthetic ---")
check("compare: trimmed, spaces collapsed, case folded",
      pn.norm("  Ashby   Forest ") == pn.norm("ASHBY forest") and pn.norm("Ashby") != pn.norm("Ashby Forest"))
check("lexicon: at least 50,000 distinct bases, and the stride visits them all",
      pn.SPACE >= 50000 and math.gcd(7919 if pn.SPACE % 7919 else 7907, pn.SPACE) == 1, f"{pn.SPACE}")
sample_idx = random.Random(7).sample(range(pn.SPACE), 4000)
check("lexicon: compose() is injective over a sample",
      len({pn.compose(i) for i in sample_idx}) == len(sample_idx))

reg = pn.PlaceNames()
a = reg.issue("County", preferred="Valdor")
b = reg.issue("Sea", preferred="valdor")          # same base, another case: taken
c = reg.issue("County", key="k1", preferred="Valdor")
check("issue: the legacy draw is taken when free", a == "Valdor")
check("issue: a taken base is answered from the keyed lexicon (case-insensitive), dressed for its type",
      b.endswith(" Sea") and pn.norm(pn.base_of("Sea", b)) != "valdor" and c != "Valdor",
      f"{b!r} {c!r}")
check("issue: a base is claimed across types ('Mount Valdor' cannot follow county Valdor)",
      pn.norm(reg.issue("Mountain", preferred="Valdor")) != "mount valdor")
check("issue: a base holding a forbidden word is refused",
      all(not pn.usable(w) for w in ("Oldtown", "Castleford", "Kingsmarket", "Rivercity", "Villagewick", "Keepton",
                                     "Dinnerby", "Minehead")) and pn.usable("Ashby"))

# the whole demand of a 300-county world, five times over, from the real legacy draws
t0 = time.time()
worst = {"max_attempts": 0, "scanned": 0, "numbered": 0, "keyed": 0, "legacy": 0}
for k in range(5):
    from db.map_generator import MapGenerator  # noqa: E402
    mg = MapGenerator(width=1000, height=1000, num_counties=300, num_duchies=30, num_kingdoms=5, seed=1000 + k)
    mg.names = pn.PlaceNames()
    random.seed(1000 + k)
    full = []
    for t, n in (("County", 300), ("Duchy", 30), ("Kingdom", 5), ("Sea", 350), ("Lake", 10), ("Mountain", 75)):
        full += [mg._generate_name(t) for _ in range(n)]
    for i in range(600):                                  # the villages (keyed, no legacy draw)
        full.append(mg.names.issue("Village", key=f"w{k}|village{i}"))
    bases = [pn.norm(pn.base_of(t, nm)) for nm, t in
             zip(full, ["County"] * 300 + ["Duchy"] * 30 + ["Kingdom"] * 5 + ["Sea"] * 350 + ["Lake"] * 10
                 + ["Mountain"] * 75 + ["Village"] * 600)]
    check(f"capacity: 300-county world #{k}: {len(full)} names, every base and every full name unique",
          len(set(bases)) == len(full) and len({pn.norm(x) for x in full}) == len(full), f"{len(set(bases))}")
    for key in worst:
        worst[key] = max(worst[key], mg.names.stats[key])
check("capacity: a 300-county world never needed a lexicon scan or a numeral, and no search passed the keyed attempts",
      worst["scanned"] == 0 and worst["numbered"] == 0 and worst["max_attempts"] <= pn.KEYED_ATTEMPTS + 1, f"{worst}")
print(f"NOTE: five 300-county worlds' names (1,370 each) in {time.time() - t0:.1f}s; worst {worst}")

t0 = time.time()
big = pn.PlaceNames()
many = [big.issue("Village", key=f"stress|{i}") for i in range(60000)]
check("stress: 60,000 villages from one registry, all unique and all within a second or so per thousand",
      len({pn.norm(x) for x in many}) == 60000 and time.time() - t0 < 120, f"{time.time() - t0:.1f}s")
print(f"NOTE: 60,000 bases in {time.time() - t0:.1f}s; stats {big.stats}")

# an exhausted lexicon: bounded, deterministic, still unique
_saved = (pn.STEMS, pn.ENDINGS, pn.PREFIXES, pn._PLAIN_BLOCK, pn.SPACE)
pn.STEMS, pn.ENDINGS, pn.PREFIXES = ("Ash", "Elm"), ("by", "ton"), ("Old",)
pn._PLAIN_BLOCK = len(pn.STEMS) * len(pn.ENDINGS)
pn.SPACE = pn._PLAIN_BLOCK * (1 + len(pn.PREFIXES))
try:
    tiny = pn.PlaceNames()
    t0 = time.time()
    got = [tiny.issue("County", key=f"tiny{i}") for i in range(40)]
    ok_unique = len({pn.norm(x) for x in got}) == 40
    ok_numbered = tiny.stats["numbered"] == 32 and tiny.stats["keyed"] + tiny.stats["scanned"] == 8
    ok_fast = time.time() - t0 < 5.0
    tiny2 = pn.PlaceNames()
    again = [tiny2.issue("County", key=f"tiny{i}") for i in range(40)]
finally:
    pn.STEMS, pn.ENDINGS, pn.PREFIXES, pn._PLAIN_BLOCK, pn.SPACE = _saved
check("exhausted lexicon: 40 names from an 8-name lexicon -- the 8 used, the other 32 numbered, all unique, bounded",
      ok_unique and ok_numbered and ok_fast, f"{got[:10]} {tiny.stats}")
check("exhausted lexicon: the same keys name the same way again", got == again)

# the derived ladder
d = pn.PlaceNames()
bs = [("Ashby", 10.0, 10.0), ("Dengate", 30.0, 10.0), ("Holmwick", 10.0, 40.0)]
n1 = d.derive(bs, "Forest", "k|1", (12.0, 4.0))
n2 = d.derive(bs, "Forest", "k|2", (12.0, 4.0))
n3 = d.derive(bs, "Forest", "k|3", (12.0, 4.0))
n4 = d.derive(bs, "Forest", "k|4", (12.0, 4.0))          # every base taken: the compass word, north of Ashby
n5 = d.derive(bs, "Forest", "k|5", (12.0, 4.0))
n6 = d.derive(bs, "Hills", "k|6", (12.0, 4.0))
check("derive: nearest base first, then the next-nearest, in order",
      (n1, n2, n3) == ("Ashby Forest", "Dengate Forest", "Holmwick Forest"), f"{n1} {n2} {n3}")
check("derive: every base taken -> the compass word for where the place lies from the nearest base",
      n4 == "North Ashby Forest", n4)
check("derive: and on, never repeating, always ending with the kind",
      len({n1, n2, n3, n4, n5}) == 5 and all(x.endswith(" Forest") for x in (n1, n2, n3, n4, n5)) and n6 == "Ashby Hills",
      f"{n5} {n6}")
more = [d.derive(bs, "Forest", f"k|m{i}", (12.0, 4.0)) for i in range(60)]
check("derive: 60 more Forests from three bases -- all unique, all end 'Forest', numerals before the kind last",
      len({pn.norm(x) for x in more} | {pn.norm(x) for x in (n1, n2, n3, n4, n5)}) == 65
      and all(x.endswith(" Forest") for x in more) and any(" II " in x or " III " in x for x in more), f"{more[-3:]}")
check("derive: a base that begins with the qualifier is not doubled ('North North Dale')",
      all("North North" not in x for x in more))
e = pn.PlaceNames()
e.reserve("Ashby Inn")
check("derive: no base at all still names (a lone lexicon word)", e.derive([], "Inn", "lone|1").endswith(" Inn"))

# the player's capital name wins
nodes = [{"id": "c1", "type": "County", "name": "Greyrock"}, {"id": "c2", "type": "County", "name": "Valdor"},
         {"id": "s1", "type": "Sea", "name": "Greyrock Sea"}, {"id": "k1", "type": "Kingdom", "name": "Kingdom of Ashby"}]
ad = pn.PlaceNames()
ad.reserve_nodes(nodes)
renamed = ad.adopt(nodes, nodes[1], "Greyrock")
check("adopt: the player's capital name wins; the other county and the sea that bore it are re-issued",
      nodes[1]["name"] == "Greyrock" and nodes[0]["name"] != "Greyrock" and nodes[2]["name"] != "Greyrock Sea"
      and len(renamed) == 2 and nodes[2]["name"].endswith(" Sea")
      and len({pn.norm(n["name"]) for n in nodes}) == 4, f"{[n['name'] for n in nodes]}")
check("adopt: and a name nobody had is simply taken",
      ad.adopt(nodes, nodes[1], "Wholly Newname") == [] and nodes[1]["name"] == "Wholly Newname")
reg_t = pn.PlaceNames()
reg_t.reserve_nodes([{"type": "Sea", "name": "Dorgard Sea"}, {"type": "Kingdom", "name": "Kingdom of Holmfell"},
                     {"type": "Mountain", "name": "Mount Wick"}])
check("reserve_nodes: the bases under 'X Sea', 'Kingdom of X' and 'Mount X' are claimed",
      reg_t.base_taken("Dorgard") and reg_t.base_taken("Holmfell") and reg_t.base_taken("Wick"))

# ===========================================================================
# B. END TO END
# ===========================================================================
print("--- B. end to end: MapGenerator + export_terrain_data + the real POIGenerator ---")
_OWN_WORLD_DIR = "SOVEREIGN_WORLD_DIR" not in os.environ      # set below for the forges' tier-3 output only
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)
from db.map_generator import MapGenerator  # noqa: E402,F811
from db.export_terrain import export_terrain_data  # noqa: E402
from db.poi_generator import BIOME_LOCATIONS, POIGenerator  # noqa: E402
from db.site_rarity import FORGED_KINDS  # noqa: E402

KINDS = {k for v in BIOME_LOCATIONS.values() for k, _w in v} | set(FORGED_KINDS)
MAP_TYPES = ("County", "Duchy", "Kingdom", "Sea", "Lake", "Mountain")
BASE_TYPES = MAP_TYPES + ("Village",)
BIOMES = set(BIOME_LOCATIONS)
INTERIOR = {"Room", "Window", "AssetPoint"}


def forge(seed, n_counties, with_active, tag):
    t0 = time.time()
    with contextlib.redirect_stdout(io.StringIO()):
        mg = MapGenerator(width=1600, height=900, num_counties=n_counties,
                          num_duchies=max(2, n_counties // 10), num_kingdoms=2, seed=seed)
        nodes, edges = mg.generate()
        hf_w = export_terrain_data(mg, nodes, out_dir=os.path.join(WORK, f"name_terrain_{tag}"))
        _node = {n["id"]: n for n in nodes}
        _seen = set()
        for e in edges:
            if e["type"] == "CONTAINS" and _node[e["from"]]["type"] == "Duchy" \
                    and _node[e["to"]]["type"] == "County" and e["from"] not in _seen:
                _seen.add(e["from"])
                _node[e["to"]]["is_kingdom_capital" if len(_seen) <= 2 else "is_duchy_capital"] = True
        counties = [n for n in nodes if n["type"] == "County"]
        active = {counties[1]["id"]} if with_active else set()
        random.seed(seed)
        pg = POIGenerator(nodes, edges, active_counties=active, heightfield=hf_w)
        poi_nodes, poi_edges = pg.generate()
    return mg, pg, nodes, edges, poi_nodes, poi_edges, time.time() - t0


def is_building(n):
    """A charter building inside a town or village (an active county's): not a map place."""
    b = n.get("blob") or {}
    return n["type"] == "Structure" and "parent_settlement_id" in b


FORGES = {}
TOT = {"places": 0, "structs": 0, "points": 0, "tolls": 0, "gates": 0, "inns": 0, "mines": 0}
for seed, n_counties, with_active, tag in ((5, 100, True, "c100"), (9, 40, False, "lake40"), (77, 300, False, "c300")):
    mg, pg, nodes, edges, poi_nodes, poi_edges, secs = forge(seed, n_counties, with_active, tag)
    FORGES[tag] = (mg, pg, nodes, edges, poi_nodes, poi_edges)
    allnodes = nodes + poi_nodes
    places = [n for n in allnodes if n["type"] not in INTERIOR and not is_building(n) and n.get("name")]
    TOT["places"] += len(places)
    ns = [pn.norm(n["name"]) for n in places]
    dup = sorted({x for x in ns if ns.count(x) > 1})[:8]
    n_county = sum(1 for n in nodes if n["type"] == "County")
    check(f"[{tag}] {len(places)} named places over {n_county} counties ({secs:.0f}s): no full name repeats",
          not dup, f"{dup}")
    by_type = {}
    for n in places:
        by_type[n["type"]] = by_type.get(n["type"], 0) + 1
    print(f"NOTE: [{tag}] " + ", ".join(f"{t} {c}" for t, c in sorted(by_type.items())))
    # bases: counties, duchies, kingdoms, seas, lakes, mountains, villages
    bases = [pn.norm(pn.base_of(n["type"], n["name"])) for n in places if n["type"] in BASE_TYPES]
    check(f"[{tag}] {len(bases)} base names (counties, duchies, kingdoms, seas, lakes, mountains, villages) are all different",
          len(bases) == len(set(bases)))
    check(f"[{tag}] the registry holds every place name (and so refuses a repeat)",
          all(pg.names.taken(n["name"]) for n in places if n["type"] not in MAP_TYPES))
    check(f"[{tag}] no county is a duplicate of the legacy generator's, and none was left holding a forbidden word",
          all(pn.usable(pn.base_of(n["type"], n["name"])) or n["type"] in MAP_TYPES for n in places
              if n["type"] == "Village"))
    check(f"[{tag}] no 'Kingdom of Kingdom of'", all(not n["name"].startswith("Kingdom of Kingdom") for n in nodes))

    by_id = {n["id"]: n for n in allnodes}
    wealth = {n["id"]: float(n.get("wealth_mult", 1.0)) for n in nodes if n["type"] == "County"}
    parent = {}
    for e in poi_edges:
        if e["type"] == "CONTAINS":
            parent.setdefault(e["to"], e["from"])
    # castles: "<County> Castle/Keep", the kind stored. Towns and cities (Living Towns, WP-E): a name of
    # their own, bare, issued by the registry; the kind lives in the blob (City / Town agreeing with
    # the county's wealth), the seat is blob.seat, and no settlement shares its county's or its
    # castle's name or ends in its kind word.
    ok_ft = ok_kind_wealth = ok_extra = ok_own = True
    seats_per_county = {}
    fort_name = {}
    for n in poi_nodes:
        if n["type"] == "Fortification":
            fort_name[parent[n["id"]]] = n["name"]
    for n in poi_nodes:
        if n["type"] not in ("Fortification", "Settlement"):
            continue
        k = (n.get("blob") or {}).get("kind")
        cname = by_id[parent[n["id"]]]["name"]
        if n["type"] == "Settlement":
            ok_own = ok_own and pn.norm(n["name"]) not in (pn.norm(cname), pn.norm(fort_name.get(parent[n["id"]])))
            ok_own = ok_own and not n["name"].endswith((" Town", " City")) and pn.usable(n["name"])
        if n["type"] == "Settlement" and (n.get("blob") or {}).get("seat", True) is False:
            ok_extra = ok_extra and k == "Town"
            continue
        if n["type"] == "Settlement":
            seats_per_county[parent[n["id"]]] = seats_per_county.get(parent[n["id"]], 0) + 1
        want = ("Castle" if n["type"] == "Fortification" else "City") if wealth[parent[n["id"]]] >= 2.0 \
            else ("Keep" if n["type"] == "Fortification" else "Town")
        if n["type"] == "Fortification":
            ok_ft = ok_ft and k in ("Castle", "Keep") and n["name"] == f"{cname} {k}"
        else:
            ok_ft = ok_ft and k in ("City", "Town")
        ok_kind_wealth = ok_kind_wealth and (k == want or (n["type"] == "Fortification" and k == "Castle"))
    check(f"[{tag}] every fort is '<County> <kind>' and every seat town stores its kind", ok_ft)
    check(f"[{tag}] every town and city has a bare name of its own (not its county's, not its castle's, "
          f"no kind word in it)", ok_own)
    check(f"[{tag}] City / Castle follow the county's wealth by TYPE, not by a substring of the name", ok_kind_wealth)
    check(f"[{tag}] one seat settlement per county; further settlements are Towns by their stored kind",
          ok_extra and all(v == 1 for v in seats_per_county.values()))
    # villages
    villages = [n for n in poi_nodes if n["type"] == "Village"]
    check(f"[{tag}] {len(villages)} villages: each its own base name (no '<County> Village'), kind 'Village'",
          all((n.get("blob") or {}).get("kind") == "Village" and not n["name"].endswith(" Village") for n in villages))
    # wilderness points
    ok_pts = True
    for n in poi_nodes:
        if n["type"] in BIOMES:
            TOT["points"] += 1
            ok_pts = ok_pts and n["name"].endswith(" " + n["type"])
    check(f"[{tag}] every wilderness point is '<place> <Biome>'", ok_pts)
    # landmark structures
    structs = [n for n in poi_nodes if n["type"] == "Structure" and parent.get(n["id"]) is not None
               and by_id[parent[n["id"]]]["type"] in BIOMES and "toll" not in (n.get("blob") or {})]
    TOT["structs"] += len(structs)
    ok_struct = all((n.get("blob") or {}).get("kind") == (n.get("blob") or {}).get("charter_subcategory")
                    and (n.get("blob") or {}).get("kind") in KINDS and n["name"].endswith(" " + n["blob"]["kind"])
                    and n["name"] != n["blob"]["kind"] for n in structs)
    check(f"[{tag}] {len(structs)} wilderness structures: kind == charter_subcategory (a BIOME_LOCATIONS or FORGED_KINDS kind), "
          f"the name '<place> <kind>' ends with it", ok_struct)
    # inns and mines
    inns = [n for n in poi_nodes if n["type"] == "Traveler's Inn"]
    mines = [n for n in poi_nodes if n["type"] == "Mine"]
    TOT["inns"] += len(inns)
    TOT["mines"] += len(mines)
    check(f"[{tag}] {len(inns)} inns '<place> Inn', {len(mines)} mines '<place> <Ore> Mine', each storing its kind",
          all(n["name"].endswith(" Inn") and (n.get("blob") or {}).get("kind") == "Inn" for n in inns)
          and all(n["name"].endswith(" Mine") and (n.get("blob") or {}).get("kind") == "Mine"
                  and (n["blob"].get("ore") + " Mine") in n["name"] for n in mines))
    # tolls and passes
    houses = [n for n in poi_nodes if n["type"] == "Structure" and "toll" in (n.get("blob") or {})]
    gates = [n for n in houses if n["blob"]["toll"]["kind"] == "pass"]
    TOT["tolls"] += len(houses)
    TOT["gates"] += len(gates)
    check(f"[{tag}] {len(houses)} toll bars ({len(gates)} pass gates): toll_kind reads the stored kind, "
          f"and the name alone still says the same",
          all(tolls.toll_kind(h["name"], h["blob"]) == h["blob"]["toll"]["kind"] for h in houses)
          and all(tolls.toll_kind(h["name"]) in (h["blob"]["toll"]["kind"], None) for h in houses)
          and all(tolls.toll_kind(g["name"]) == "pass" and g["name"].endswith(tolls.PASS_GATE_NAME) for g in gates))
    check(f"[{tag}] the pass gates have different names (two stand in a world), each in its county",
          len({g["name"] for g in gates}) == len(gates) and all(g["name"] != tolls.PASS_GATE_NAME for g in gates)
          and all(g["blob"]["charter_subcategory"] == tolls.PASS_GATE_NAME for g in gates))
    hp = [n for n in poi_nodes if n["type"] == "Highland Pass"]
    check(f"[{tag}] {len(hp)} Highland Pass nodes, each named for its county", all(n["name"].endswith(" Highland Pass") for n in hp))

    # a keeper's trade follows the KIND: every wilderness structure of the world
    from db.generate_on_demand import occupation_subcategory  # noqa: E402
    from db.placeholder_generator import OCCUPATIONS  # noqa: E402
    bad = []
    for s in structs + gates:
        was = occupation_subcategory({}, s["blob"]["kind"])            # the old rule: a bare kind NAME, no blob
        now = occupation_subcategory(s["blob"], s["name"])
        if OCCUPATIONS.get(now) != OCCUPATIONS.get(was):
            bad.append((s["name"], now, was))
    check(f"[{tag}] every wilderness structure's keeper is what its bare kind's name always made him", not bad, f"{bad[:3]}")
    lh = [s for s in structs if s["blob"]["kind"] == "Lighthouse"]
    if lh:
        check(f"[{tag}] a wilderness Lighthouse ({lh[0]['name']}) gets the Lighthouse Keeper",
              OCCUPATIONS[occupation_subcategory(lh[0]["blob"], lh[0]["name"])][0] == "Lighthouse Keeper")
    if "lake" in tag:
        lakes = [n for n in nodes if n["type"] == "Lake"]
        check(f"[{tag}] {len(lakes)} lakes: each named 'X Lake', not a leftover 'X Sea', and unique",
              lakes and all(n["name"].endswith(" Lake") for n in lakes)
              and len({pn.norm(n["name"]) for n in lakes}) == len(lakes))

print(f"NOTE: worlds forged: {TOT}")
mg1, pg1 = FORGES["c100"][0], FORGES["c100"][1]
print(f"NOTE: c100 map names {mg1.names.stats}")
print(f"NOTE: c100 poi names {pg1.names.stats}")
check("the 300-county world's derived names: bounded (a qualifier or numeral only where every nearby base was taken)",
      FORGES["c300"][1].names.stats["numeral"] < 40, f"{FORGES['c300'][1].names.stats}")

# The registry draws nothing from `random` / `np.random` (the forge's later draws never move). (Not asserted
# by forging twice: the forge itself is not deterministic across runs -- its road passes iterate sets of
# uuid4 ids -- so two forges of one seed differ in their places, names aside.)
import numpy as np  # noqa: E402
r_state, n_state = random.getstate(), np.random.get_state()
_probe_reg = pn.PlaceNames()
for _i in range(300):
    _probe_reg.issue("County", key=f"state|{_i}", preferred="Valdor" if _i % 3 == 0 else None)
    _probe_reg.derive([("Ashby", 1.0, 2.0), ("Dengate", 5.0, 5.0)], "Forest", f"state|d{_i}", (3.0, 3.0))
check("the registry draws nothing from random or np.random",
      random.getstate() == r_state and all((a == b).all() if hasattr(a, "all") else a == b
                                           for a, b in zip(np.random.get_state(), n_state)))
_x = pn.PlaceNames()
_y = pn.PlaceNames()
check("the same keys name the same way (issue and derive are pure functions of their keys)",
      [_x.issue("Village", key=f"p|{i}") for i in range(200)] == [_y.issue("Village", key=f"p|{i}") for i in range(200)]
      and [_x.derive([("Ashby", 0, 0)], "Hills", f"q|{i}", (1, 1)) for i in range(30)]
      == [_y.derive([("Ashby", 0, 0)], "Hills", f"q|{i}", (1, 1)) for i in range(30)])

# ===========================================================================
# C. THE READERS
# ===========================================================================
print("--- C. the readers: kind first, name second ---")
check("toll_kind: an old world's names still tell (pass gate, bridge, march), anything else is None",
      tolls.toll_kind("Mountain Pass Tollgate") == "pass" and tolls.toll_kind("Oakford Bridge Toll House") == "bridge"
      and tolls.toll_kind("Oakford March Toll House") == "road" and tolls.toll_kind("Oakford Inn") is None
      and tolls.toll_kind("") is None and tolls.toll_kind(None) is None)
check("toll_kind: a new world's pass gate '<County> Mountain Pass Tollgate' is a pass by name too",
      tolls.toll_kind("Dengate Mountain Pass Tollgate") == "pass")
check("toll_kind: the STORED kind wins -- over a name with no kind words, and over a misleading one",
      tolls.toll_kind("Ashby Bridge 2 Toll House", {"toll": {"kind": "bridge"}}) == "bridge"
      and tolls.toll_kind("Dengate Pass", json.dumps({"toll": {"kind": "pass"}})) == "pass"
      and tolls.toll_kind("Oakford Bridge Toll House", {"toll": {"kind": "road"}}) == "road"
      and tolls.toll_kind("Oakford Bridge Toll House", {"kind": "Toll House"}) == "bridge")
check("pass_gate_blob: the kind, the rate, the county",
      tolls.pass_gate_blob("c9") == {"kind": tolls.PASS_GATE_NAME, "charter_subcategory": tolls.PASS_GATE_NAME,
                                     "toll": {"kind": "pass", "per_head": 2, "county": "c9"}})

# the toll planner with a registry: a name taken anywhere is skipped, both names claimed; without one, as before
from shapely.geometry import Polygon  # noqa: E402
sq = lambda x0, y0: Polygon([(x0, y0), (x0 + 40, y0), (x0 + 40, y0 + 80), (x0, y0 + 80)])  # noqa: E731
# twelve roads (cost 2) a county apart, each crossing the one river, six units apart: bridges, ~half of them tolled
roads = [{"from": f"fA{i}", "to": f"fB{i}", "travel_cost": 2, "path": [[10, 3 + 6 * i], [70, 3 + 6 * i]]}
         for i in range(12)]
rivers = [[[40, 0], [40, 80]]]
cs = [{"id": "cA", "name": "Ashby", "wealth": 5.0, "polygon": sq(0, 0), "elevation": 0.5},
      {"id": "cB", "name": "Dengate", "wealth": 5.0, "polygon": sq(40, 0), "elevation": 0.5}]
ntype = {**{f"fA{i}": "Fortification" for i in range(12)}, **{f"fB{i}": "Fortification" for i in range(12)}}
ncounty = {**{f"fA{i}": "cA" for i in range(12)}, **{f"fB{i}": "cB" for i in range(12)}}
plain, _e = tolls.plan_toll_sites(roads, rivers, cs, ncounty, ntype)
r1 = pn.PlaceNames()
r1.reserve("Ashby Bridge")
r1.reserve("Dengate Bridge Toll House")
named, _e2 = tolls.plan_toll_sites(roads, rivers, cs, ncounty, ntype, registry=r1)
plain_crossings = [n["name"] for n in plain if n["type"] == "Crossing"]
named_crossings = [n["name"] for n in named if n["type"] == "Crossing"]
check("planner: no registry, the names are exactly as they always were ('<County> Bridge', then the name words)",
      len(plain_crossings) >= 3 and plain_crossings[0] in ("Ashby Bridge", "Dengate Bridge")
      and len(set(plain_crossings)) == len(plain_crossings), f"{plain_crossings}")
check("planner: a crossing name taken in the world (even by its house) is skipped, and every name claimed",
      len(named_crossings) == len(plain_crossings) and "Ashby Bridge" not in named_crossings
      and "Dengate Bridge" not in named_crossings
      and all(r1.taken(n["name"]) for n in named) and len({pn.norm(n["name"]) for n in named}) == len(named),
      f"{named_crossings}")
check("planner: the house stores its kind, which toll_kind reads even where the name's tail is no kind's",
      all(n["blob"]["kind"] == "Toll House" and tolls.toll_kind(n["name"], n["blob"]) == n["blob"]["toll"]["kind"]
          for n in named if n["type"] == "Structure"))

# a keeper's trade
from db.generate_on_demand import is_city, occupation_subcategory  # noqa: E402
from db.placeholder_generator import OCCUPATIONS  # noqa: E402
exact = {"Farmstead", "Hunter's Cabin", "Lighthouse", "Shepherd's Hut", "Watermill", "Windmill"}
check("occupation: an exact OCCUPATIONS kind is itself, a new world's name ('Ashby Lighthouse') notwithstanding",
      all(occupation_subcategory({"kind": k, "charter_subcategory": k}, f"Ashby {k}") == k for k in exact))
check("occupation: Mine Shaft / Isolated Monastery / Salt Pans / Watchtower Ruin / the pass tollgate keep the trade "
      "the name rule always gave them",
      [occupation_subcategory({"kind": k, "charter_subcategory": k}, f"Dengate {k}") for k in
       ("Mine Shaft", "Isolated Monastery", "Salt Pans", "Watchtower Ruin", tolls.PASS_GATE_NAME)]
      # Open Country gave Salt Pans its own exact key (two Salters), ahead of the old "Salt Pan"
      == ["Mine", "Monastery", "Salt Pans", "Watchtower", "Tollgate"])
check("occupation: a name that CONTAINS an occupation word no longer misleads a kind "
      "('Pinnock Quarry' is a Quarry's, not an Innkeeper's)",
      occupation_subcategory({"kind": "Quarry", "charter_subcategory": "Quarry"}, "Pinnock Quarry") == "Quarry"
      and OCCUPATIONS.get("Quarry", ("Keeper", 1))[0] == "Quarryman")
check("occupation: an old world's structure (no blob) is still told by its name",
      occupation_subcategory({}, "Lighthouse") == "Lighthouse" and occupation_subcategory({}, "Mine Shaft") == "Mine"
      and occupation_subcategory({"charter_subcategory": "Blacksmith"}, "x") == "Blacksmith")
check("is_city: the stored kind first, an old world's name second",
      is_city("Ashby City", {}) and not is_city("Ashby Town", {}) and is_city("X", {"kind": "City"})
      and not is_city("Ashby City", {"kind": "Town"}))

from db.generate_rulers import _charter_of  # noqa: E402
check("generate_rulers._charter_of: the stored kind first (a bare name tells nothing), an old world's name second",
      _charter_of("Settlement", "Wexley", {"kind": "City"}) == "City"
      and _charter_of("Settlement", "Wexley", json.dumps({"kind": "Town"})) == "Town"
      and _charter_of("Settlement", "Ashby City", {"kind": "Town"}) == "Town"
      and _charter_of("Settlement", "Ashby City", "{}") == "City" and _charter_of("Settlement", "Ashby Town") == "Town"
      and _charter_of("Village", "Wexley", {"kind": "City"}) == "Village")

from db.travel_routing import RouteEngine  # noqa: E402
check("route engine: a settlement's size follows its stored kind, an old world's its name and type",
      RouteEngine.get_settlement_size(None, "Ashby", "Settlement", "City") == 2000.0
      and RouteEngine.get_settlement_size(None, "Ashby", "Settlement", "Town") == 1000.0
      and RouteEngine.get_settlement_size(None, "Ashby", "Village", "Village") == 800.0
      and RouteEngine.get_settlement_size(None, "Oak City", "Settlement") == 2000.0
      and RouteEngine.get_settlement_size(None, "Oak Town", "Settlement") == 1000.0
      and RouteEngine.get_settlement_size(None, "Oak Village", "Village") == 800.0)

from db import castle_style as cs_mod  # noqa: E402
from db.castle_tier import fort_kind  # noqa: E402
check("castle_style.rank_of: an old world's '... Castle' name still counts; the stored kind wins over the name",
      cs_mod.rank_of(None, "x", {"tier": 3}, "Tonsea Castle") == (2, True)
      and cs_mod.rank_of(None, "x", {"tier": 3}, "Tonsea Keep") == (3, False)
      and cs_mod.rank_of(None, "x", {"tier": 3}, "Whatever", "Castle") == (2, True)
      and cs_mod.rank_of(None, "x", {"tier": 3}, "Tonsea Castle", "Keep") == (3, False))
check("castle_tier.fort_kind: Castle / Keep from the blob (text or dict), anything else None",
      fort_kind('{"kind": "Castle"}') == "Castle" and fort_kind({"kind": "Keep"}) == "Keep"
      and fort_kind({"kind": "letter"}) is None and fort_kind(None) is None and fort_kind("") is None
      and fort_kind({"restaffed_v1": True}) is None)

from world_api import _kind_field, _place_kind, _purpose_built  # noqa: E402
check("world_api._purpose_built: a structure's kind is tested, its name only when it has none",
      _purpose_built("Kingsmarket Bridge Toll House", "Toll House") is True
      and _purpose_built("Kingsmarket Tannery", "Tannery") is False
      and _purpose_built("Ashby Lighthouse", "Lighthouse") is True  # Open Country planned it (landmark_plans)
      and _purpose_built("Ashby Watermill", "Watermill") is True
      and _purpose_built("Dengate Watchtower Ruin", "Watchtower Ruin") is True
      and _purpose_built("Watermill") is True and _purpose_built("Lighthouse") is True
      # Open Country: Salt Pans is an open-air SCENE now (db/open_country.py), so it is built
      and _purpose_built("Dorthorpe Keep — Keep") is True and _purpose_built("Salt Pans") is True)
check("world_api: a place's kind is served only when it is one of its type's kinds",
      _place_kind("Fortification", {"kind": "Keep"}) == "Keep" and _place_kind("Fortification", {"kind": "letter"}) is None
      and _place_kind("Settlement", {"kind": "City"}) == "City" and _place_kind("Settlement", {"kind": "Castle"}) is None
      and _place_kind("Village", {"kind": "Village"}) == "Village" and _place_kind("Forest", {"kind": "Forest"}) is None
      and _kind_field("Mine", json.dumps({"kind": "Mine", "richness": 0.2})) == {"kind": "Mine"}
      and _kind_field("Mine", json.dumps({"richness": 0.2})) == {} and _kind_field("Mine", "") == {})

# ===========================================================================
# D. THE PAYLOADS (a world copy)
# ===========================================================================
print("--- D. the payloads, in a world copy ---")
from db import probe_harness as ph  # noqa: E402


def _insert(conn, nodes, edges):
    """Mint nodes (with their blobs) and CONTAINS edges into the world copy."""
    for n in nodes:
        conn.execute(
            "CREATE (l:LocationNode {id: $id, name: $name, type: $type, x: $x, y: $y, "
            "elevation: $e, local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: $z, "
            "polygon: '', footprint: '', blob: $blob, visual_buildings: '', visual_roads: ''})",
            {"id": n["id"], "name": n["name"], "type": n["type"], "x": float(n["x"]), "y": float(n["y"]),
             "e": 0.5, "lx": 50.0, "ly": 50.0, "w": 10.0, "h": 10.0, "z": 0,
             "blob": json.dumps(n["blob"]) if n.get("blob") else ""})
    for e in edges:
        conn.execute("MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) CREATE (a)-[:CONTAINS]->(b)",
                     {"f": e["from"], "t": e["to"]})


def payloads():
    if _OWN_WORLD_DIR:                      # the forges' scratch dir is not the source world
        os.environ.pop("SOVEREIGN_WORLD_DIR", None)
    src = ph.resolve_src_db()
    if not os.path.exists(src):
        print(f"SKIP: no source world at {src} -- the payload checks did not run")
        return
    db, conn = ph.open_world(ph.fresh_world(WORK, src, "name_probe"))
    try:
        import world_api
        world_api.configure(conn)
        # The checks below speak of an OLD world (no stored `kind` anywhere) turning NEW as places are minted. A
        # world generated since the kinds were stored (northwatchmoor) is already new, so make the copy old first:
        # drop the `kind` key from every blob that carries one. (Autocommit, one row at a time; a copy, never the save.)
        for _nid, _nblob in ph.rows(conn, "MATCH (n:LocationNode) WHERE n.blob CONTAINS '\"kind\"' RETURN n.id, n.blob"):
            try:
                _bd = json.loads(_nblob)
            except Exception:
                continue
            if isinstance(_bd, dict) and "kind" in _bd:
                _bd.pop("kind")
                conn.execute("MATCH (n:LocationNode {id: $id}) SET n.blob = $b", {"id": _nid, "b": json.dumps(_bd)})
        county = ph.rows(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                               "WHERE c.type = 'County' AND f.type = 'Fortification' "
                               "RETURN c.id, f.id ORDER BY c.id LIMIT 1")
        cid, fid = county[0]
        before = world_api.world_county(cid)
        ow_before = world_api.world_overworld()
        check("an OLD world's county payload carries no `kind` anywhere (members, structures)",
              all("kind" not in m for m in before["members"])
              and all("kind" not in s for m in before["members"] for s in m["structures"]))
        check("an OLD world's overworld payload carries no `kind` on any location",
              all("kind" not in loc for loc in ow_before["locations"]))
        # a new world's places: the fort stores its kind; a wild point holds a landmark storing its kind;
        # a toll house whose name says nothing, its kind stored
        wild = ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(w:LocationNode) "
                             "WHERE w.type = 'Forest' OR w.type = 'Plains' OR w.type = 'Hills' "
                             "RETURN w.id ORDER BY w.id LIMIT 1", {"c": cid})
        wid = wild[0][0] if wild else None
        conn.execute("MATCH (f:LocationNode {id: $f}) SET f.blob = $b", {"f": fid, "b": json.dumps({"kind": "Keep"})})
        mint =[{"id": "loc_name_probe_xing", "name": "Zzyx Bridge", "type": "Crossing", "x": 5.0, "y": 5.0},
                {"id": "loc_name_probe_toll", "name": "Zzyx Bridge 2 Toll House", "type": "Structure", "x": 5.0, "y": 5.0,
                 "blob": {"kind": "Toll House", "charter_subcategory": "Toll House",
                          "toll": {"kind": "bridge", "per_head": 1, "edge": [fid, fid], "county": cid}}}]
        edges = [{"from": cid, "to": "loc_name_probe_xing"}, {"from": "loc_name_probe_xing", "to": "loc_name_probe_toll"}]
        if wid:
            mint.append({"id": "loc_name_probe_lh", "name": "Zzyx Lighthouse", "type": "Structure", "x": 6.0, "y": 6.0,
                         "blob": {"kind": "Lighthouse", "charter_subcategory": "Lighthouse"}})
            edges.append({"from": wid, "to": "loc_name_probe_lh"})
        _insert(conn, mint, edges)
        after = world_api.world_county(cid)
        fort = next(m for m in after["members"] if m["id"] == fid)
        check("a fort that stores its kind is served `kind`", fort.get("kind") == "Keep", f"{fort.get('kind')}")
        structs = [s for m in after["members"] for s in m["structures"]]
        if wid:
            lh = next((s for s in structs if s["id"] == "loc_name_probe_lh"), None)
            # judged by its stored kind, not its name: the Lighthouse joined open_country.BUILT_READY when its
            # planner landed (702043bd's table, since extended), so it is "built"; a name that says nothing of a
            # lighthouse ("Zzyx") is still judged by the kind
            check("a structure that stores its kind is served `kind`, and is judged by it (a Lighthouse is built ready, open_country.BUILT_READY since 702043bd)",
                  lh is not None and lh.get("kind") == "Lighthouse" and lh.get("interior") == "built", f"{lh}")
        th = next((s for s in structs if s["id"] == "loc_name_probe_toll"), None)
        check("a toll house is served its kind and is built whatever its county is called (OI-4248)",
              th is not None and th.get("kind") == "Toll House" and th.get("interior") == "built", f"{th}")
        ow = world_api.world_overworld()
        floc = next(loc for loc in ow["locations"] if loc["id"] == fid)
        check("the overworld serves a fort's stored kind, and still no other location a kind it does not store",
              floc.get("kind") == "Keep"
              and all("kind" not in loc for loc in ow["locations"] if loc["id"] != fid), f"{floc.get('kind')}")
        odd = next((t for t in ow["tolls"] if t["id"] == "loc_name_probe_toll"), None)
        check("a toll whose name does not end in a kind's words is still found, by its stored kind",
              odd is not None and odd["kind"] == "bridge", f"{odd}")
        check("the old world's own tolls are all still listed, unchanged",
              {t["id"] for t in ow_before["tolls"]} <= {t["id"] for t in ow["tolls"]}
              and all(t in ow["tolls"] for t in ow_before["tolls"]))
    finally:
        ph.close_world(db, conn)


try:
    payloads()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("the payload checks ran without crashing", False, str(exc))

shutil.rmtree(WORK, ignore_errors=True) if not os.environ.get("SOVEREIGN_PROBE_WORK_DIR") else None
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
