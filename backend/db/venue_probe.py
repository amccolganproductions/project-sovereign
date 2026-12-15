"""Venue probe (Living Inn epic, phases A + B): the inn is a real building.

db/venues.py (grades, profiles, the sign, the layout) and poi_generator's inn
branch, wired into every site that creates a tavern or an inn.

V1  kind_for_subcategory is an EXACT table lookup: the charter / catalog /
    county-POI strings are venues, and no word that merely contains "inn" is
    (skinner, spinney, tinner...); world_api._purpose_built reads whole words
V2  PROFILES: kinds, ranges, the best room only for coaching_inn and great_tavern,
    staff roles the placeholder OCCUPATIONS already carry (nobody new)
V3  grade_for_county_inn / grade_for_town: deterministic, in range, never a
    great_tavern for a roadside inn, richer and busier never lowers the kind
V4  sign_name and guest_count: deterministic, spread, in range
V5  the inn branch: deterministic per structure id; the room set per kind (taproom,
    kitchen, cellar and storeroom, a workshop-kind yard, loft, N guest chambers,
    a best chamber when due, a keeper's chamber); guest chambers keep the
    bedroom style, the guest_chamber role and the reserved flag
V6  every footprint (tiny to huge, tall and wide, rotated): the rooms of a floor
    tile it exactly, none overlaps, every room is reachable from the front door,
    the taproom is the entry, exactly one front-door Lantern
V7  beds: every sleeping prop is one sleep_assign recognises; the loft sleeps
    three or more; a REAL database copy deals the household into the loft and the
    keeper's chamber and never into a reserved guest chamber
V8  THE REGRESSION: every other building's interior (106 subcategory strings,
    three footprints each) hashes exactly as it did BEFORE the inn branch existed
V9  venue_of on a database copy: an old inn with no grade is graded and written
    ONCE, every other blob key (a seeded shop) survives, a non-venue is None, a
    stored grade is read, never rewritten
V10 creation: blob_fields, ensure_poi_structures (a county inn is graded and
    sized by its grade), materialize_single_lot, ensure_structure_interior on a
    hollow inn builds the inn and on an already-built structure changes nothing
V11 THE INN AT NIGHT: every inn is given its lights (torch brackets, hanging
    lamps and table candles in the taproom, lanterns in the yard, a torch in the
    store, a sconce on each stairs, a candle in every guest chamber); its open
    rooms carry the `venue_open`
    light_role, so the lighting model keeps them lit on the alehouse's hours
    (`late`) rather than the household's — lit at 19:00, past the keeper's
    bedtime and until the house shuts, never black at noon; a plain house keeps
    the household's rule

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe venue_probe
"""
import collections
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import venues  # noqa: E402

from shapely.geometry import Polygon  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


# ---------------------------------------------------------------------------
# V8's yardstick: the hash of a building's interior, ids made canonical (a
# room's id is a uuid4 and differs every run). The expected values below were
# taken from the code as it stood BEFORE the inn branch was added.
# ---------------------------------------------------------------------------
def canon_hash(sub, w, l, angle):
    nodes, edges = [], []
    pg.generate_house_interior(nodes, edges, "regress-struct", sub, 50.0, 50.0, w, l,
                               angle, 3.0, "regress-parent")
    ids = {}

    def m(i):
        if i in ("regress-struct", "regress-parent"):
            return i
        if i not in ids:
            ids[i] = f"n{len(ids)}"
        return ids[i]
    for n in nodes:
        m(n["id"])
    out_n = []
    for n in nodes:
        d = dict(n)
        d["id"] = m(n["id"])
        out_n.append(d)
    out_e = []
    for e in edges:
        d = dict(e)
        d["from"] = m(e["from"])
        d["to"] = m(e["to"])
        out_e.append(d)
    blob = json.dumps({"n": out_n, "e": out_e}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def regression_hash(sub):
    h1 = canon_hash(sub, 12.0, 18.0, 0.0)
    h2 = canon_hash(sub, 9.0, 14.0, 35.0)
    h3 = canon_hash(sub, 26.0, 40.0, 0.0)
    return hashlib.sha256((h1 + h2 + h3).encode()).hexdigest()[:16]


_REGRESSION = {
    'Academy': 'a7b9631eac190c5f',
    # The town shops (2026-11-12): a Blacksmith, Bakery, Weaver, Tanner, Cooper, Carpenter, Alchemist and Jeweler
    # are laid out by db/town_shop_plan.py on the POI interiors engine (the shop and its counter, the work room, the
    # keeper's rooms upstairs): a deliberate change, each marked (shop). P8 (2026-11-14): the five forms chosen by
    # the lot (db/town_shop_plan.py FORMS), a second deliberate change: re-pinned, marked (shop, P8 forms).
    # P8-3D (2026-11-15): the shop's stair rooms carry their `stair_kind` (ladder / straight), re-pinned, marked
    # (stair_kind P8-3D); no other kind moved. P8b (2026-11-15): the Small House, Big House and Large Farm House take
    # db/town_house_plan.py's forms: re-pinned, only those three, marked (house, P8b forms).
    # 124609 (2026-12-06): Barber-Surgeon, Brewery, Fletcher, Glassblower, Potter, Scribe moved onto town_shop_plan,
    # and poi_generator.place_room_windows no longer spawns front-wall windows overlapping (0, -l/2) doorways.
    'Alchemist': '6b56ca28d2ae23dd',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Alpine Cabin': '5c922fc8aec45e01',
    'Ancient Battlefield': 'f30b7396721195d8',
    'Apiary': 'c766668cf97380e0',
    'Armory': 'b78ca677fec669e2',
    'Bakery': 'ec1f122c72624153',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Bandit Hideout': 'b9d8fff2fa2245cc',
    'Bank': '493000c300d80806',
    'Barber-Surgeon': 'e6b834c23eab7774',   # (shop, 124609: town_shop_plan)
    'Barracks': '629f1b805a6e10c2',
    'Bathhouse': 'e9f069f32c97f983',
    'Big House': '8bd08cae90dc8306',   # (house, P8b forms; 124609 front-door window guard at 26x40)
    'Blacksmith': '00edb06fc435d502',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Boathouse': '42fe8ca442e508ec',
    'Brewery': '3a24bcec740197a3',   # (shop, 124609: town_shop_plan)
    'Brewhouse': '86e6434d3a868785',
    'Brothel': 'b018e283e5f374d3',
    'Burial Mound': '2594fd4f8c3e9e6e',
    'Carpenter': '676219966bb241bb',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Castle': 'e6b355c967d84fa8',
    'Cathedral': 'dfed9dca02c361f9',   # (P10 bug batch 11-21: db/religious_plan.py, a deliberate change)
    'Cave Entrance': '23f6a07899d72b41',
    # Epic B (bodies and burial) gave a church's / chapel's Sanctuary the work_role
    # 'grounds_chapel' (poi_generator), so the bier can find it: a deliberate change.
    'Chapel': 'f4629741b8c11979',   # (P10 bug batch 11-21: db/religious_plan.py, a deliberate change)
    "Charcoal Burner's Kiln": '6a7e739ffaf2477d',
    'Charcoal Kiln': '9b4f734ab9168ffb',
    'Church': '0d9c450d46fbe1ac',   # (P10 bug batch 11-21: db/religious_plan.py, a deliberate change)
    # The town hall (2026-11-11): a Town Hall / City Hall is laid out by db/town_hall_plan.py on the POI interiors
    # engine (the hall and its dais, the counting room, the solar, the guest chamber): a deliberate change.
    # ... and each town its own hall (2026-11-11: the town's arms on its banners, the filler rooms' order, the hearth
    # wall, the dais style keyed on the town; furnished by its wealth): a deliberate change.
    'City Hall': '23eb85beefe92583',
    'Cooper': '6d309cc32eab533b',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'County Gaol': '2460a3d51fbfcdc7',
    'Customs House': '54bb00408fc09cb5',
    'Dinner Hall': 'fd9f66dfbcf704a3',
    'Docks': 'e4e7682b795e039e',
    'Dockyard': '39244d09fad8ec2a',
    'Farmstead': '8532c868dbce0e52',
    'Ferry Crossing': 'd532fb0044571c01',
    'Ferry House': '0ec412d5ddd69643',
    'Fish Market': 'be32deb37ed1ec73',   # (MKT-a; 124609 front-door window guard)
    "Fisherman's Hut": '7c27bde28b50c05b',
    "Fisherman\\'s Hut": '7ce4b5a884a609ae',
    'Fishing Pier': 'ce67a8199692cb11',
    'Fishing Shack': '30127281aa4418cc',
    'Fletcher': '2818f85ff73d4d2b',   # (shop, 124609: town_shop_plan)
    'Gatehouse': '7b0e319331155f5e',
    'Glassblower': '187a7330c115c903',   # (shop, 124609: town_shop_plan)
    'Granary': '64ae7eef68dd0446',
    'Grazing Pasture': '7c3257701a8bbccc',
    "Griffon's Peak": '9f45d99f55a1452e',
    'Guildhall': '947786a134adbbae',
    "Hunter's Cabin": 'fcf127af979016e3',
    "Hunter\\'s Cabin": 'ecd95fc985404db7',
    'Infirmary': '2fad54a343ce5c15',
    'Innovation Hall': '9531a1b62c89ad6e',
    'Isolated Monastery': '428fc9091535e87c',   # (P10 bug batch 11-21: db/religious_plan.py, a deliberate change)
    'Jeweler': '065300d8a46d24b5',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Keep': 'f2cbfe888540c20a',
    'Large Farm House': 'e3e59745eaf01cdf',   # (house, P8b forms; 124609 front-door window guard)
    'Lighthouse': 'b060be3a2cb0c181',
    'Linen Draper': '5c012ea2ba9b55df',
    'Logging Camp': '287fb93f0e1182be',
    'Market': '9a156636dae99a83',   # (MKT-a 9e8c166f / 892045f1: open-air Market Ground plaza)
    'Masonry': '715b3bc787528e14',
    'Mine': 'e19b1befea19b2ac',
    'Mine Shaft': 'c55b094a22f14b50',
    'Monastery': 'a5417dc78b442ec9',   # (P10 bug batch 11-21: db/religious_plan.py, a deliberate change)
    'Nomad Camp': '2284f81f70552146',
    'Overgrown Ruins': '2a94701d69e00157',
    "Pearl Diver's Camp": 'bd4832323b4eab0f',
    'Peat Bog': '7007860ac3ce7d68',
    'Poorhouse': 'e4e9eee126745c4c',
    'Port Authority': '0de0cdfba1eb82c0',
    'Post House': 'b3a602fcbb17f7c9',
    'Potter': '92874eeae2b89ba4',   # (shop, 124609: town_shop_plan)
    'Prison': '68d9761fc597f6ca',
    'Quarry': '8e08fca59ab86def',
    "Ranger's Outpost": 'c71b656f1b411bb6',
    'Salt Pan': '96e15cbcc0eb7f69',
    'Salt Pans': '7bd0b32e0e92057e',
    "Scavenger's Tent": '7487af3774540cda',
    'Scribe': '901226b47f42cefc',   # (shop, 124609: town_shop_plan)
    "Shepherd's Hut": '5371f01a06117aba',
    "Shepherd\\'s Hut": 'e87a81c5cc485485',
    'Shipwreck': '56a9c3d610b5da6b',
    'Shrine': 'ff0cac999730385e',   # (P10 bug batch 11-21: db/religious_plan.py, a deliberate change)
    'Skinner': 'fe4bc8d30075ae2a',
    'Small House': 'eef65e33134b6455',   # (house, P8b forms; 124609 front-door window guard)
    "Smuggler's Cove": '6b94c9b98b306000',
    'Spinney': 'bc53a5fe7e7535f0',
    'Stables': 'ba05c627b42aef24',
    'Stonecutter': '48752b291642f6be',
    'Storehouse': '881a2e71d87df01f',
    "Swamp Witch's Hut": 'ddba6f0d01241d34',
    'Synagogue': '06e5ac1cb1f256ff',
    'Tanner': '6adf09336722ae2b',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Taproom': 'fceb7f56ffd26e06',
    'Tinnery': 'e9284e1514290bf5',
    'Town Hall': 'a5dff16135733fea',  # (the town hall variety, 2026-11-11: deliberate)
    'Watchtower': 'b20b332a69b9db53',
    'Watchtower Ruin': '89b119ab915f6b6b',
    'Watermill': '52964d9be3594171',
    'Wellhouse': '308985a2c6d727b2',
    'Weaver': 'a35cbfe6ba26385b',   # (shop, P8 forms; shop_room marker; P8-C; stair_kind P8-3D)
    'Windmill': '80713153dd224536',
    'Winery': '64d1b5657fbb0bf7',
    "Woodcutter's Cabin": '64be35fe2684fefd',
    "Woodcutter\\'s Cabin": '817fde48396dd023',
}


# ---------------------------------------------------------------------------
# Helpers for the interior checks
# ---------------------------------------------------------------------------
def interior(sub, w, l, angle=0.0, sid="venue-probe-1", venue_kind=None):
    nodes, edges = [], []
    pg.generate_house_interior(nodes, edges, sid, sub, 50.0, 50.0, w, l, angle, 0.0,
                               "parent", venue_kind=venue_kind)
    return nodes, edges


def analyse(nodes, edges):
    rooms = [n for n in nodes if n["type"] == "Room"]
    room_of = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    props = collections.defaultdict(list)
    for n in nodes:
        if n["type"] == "AssetPoint":
            props[room_of[n["id"]]].append(n["name"])
    adj = collections.defaultdict(set)
    entry = None
    for e in edges:
        if e["type"] != "CONNECTS_TO":
            continue
        if e["from"] == "parent":
            entry = e["to"]
        elif e["to"] != "parent":
            adj[e["from"]].add(e["to"])
    seen = set()
    if entry:
        seen, stack = {entry}, [entry]
        while stack:
            x = stack.pop()
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    stack.append(y)
    polys = {r["id"]: Polygon(json.loads(r["polygon"])[0]) for r in rooms}
    return {"rooms": rooms, "props": props, "entry": entry, "reach": seen,
            "polys": polys, "by_name": {r["name"]: r for r in rooms}}


def overlap_and_cover(a, w, l):
    """(worst pairwise overlap area on a floor, worst |sum of areas - w*l|)."""
    worst_overlap, worst_gap = 0.0, 0.0
    for z in (0, 1):
        rs = [r for r in a["rooms"] if r["z_level"] == z]
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                worst_overlap = max(worst_overlap,
                                    a["polys"][rs[i]["id"]].intersection(a["polys"][rs[j]["id"]]).area)
        worst_gap = max(worst_gap, abs(sum(a["polys"][r["id"]].area for r in rs) - w * l))
    return worst_overlap, worst_gap


def run(conn):
    from db import generate_on_demand as gd
    from db import sleep_assign
    from db import placeholder_generator as pgen
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def blob_of(sid):
        r = one("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": sid})
        return json.loads(r[0]) if r and r[0] else None

    def cnt(sid_):
        """(rooms, props) of a structure: the two-hop count, no variable-length path."""
        return one("MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) "
                   "OPTIONAL MATCH (r)-[:CONTAINS]->(a:LocationNode) RETURN count(DISTINCT r), count(a)",
                   {"i": sid_})

    # ----- V1: the exact table --------------------------------------------
    want = {"Tavern": "inn", "Inn": "inn", "Great Tavern": "great_tavern",
            "Simple Tavern": "inn", "Merchant's Inn": "coaching_inn",
            "Village Tavern": "alehouse", "Traveler's Inn": "inn", "The Cozy Inn": "inn",
            "tavern": "inn", "GREAT TAVERN": "great_tavern", "Alehouse": "alehouse"}
    got = {k: venues.kind_for_subcategory(k) for k in want}
    check("V1 the charter / catalog / county subcategories name their kind",
          got == want, f"{got}")
    # every tavern/inn archetype that exists is a venue
    src = open(os.path.join(_HERE, "settlement_charter.py"), encoding="utf-8").read()
    charter_subs = set(re.findall(r'"subcategory":\s*"([^"]+)"', src))
    charter_subs |= set(re.findall(r'\(\s*"[^"]*",\s*"([^"]+)"\s*\)', src))
    tavernish = {s for s in charter_subs if s in ("Tavern", "Inn")}
    check("V1 the charter's tavern and inn subcategories are venues",
          tavernish == {"Tavern", "Inn"}
          and all(venues.kind_for_subcategory(s) for s in tavernish), str(tavernish))
    notvenues = ["Skinner", "Spinney", "Tinner", "Spinning Wheel Shop", "Innkeeper's House",
                 "Linen Draper", "Innovation Hall", "Dinner Hall", "Taproom", "Tavern [3]",
                 "Inn [1]", "Brewery", "Brothel", "Stables", "Cooper", "Tanner", "",
                 "  ", None, 7]
    check("V1 no word that merely contains 'inn' (or a lot name) is a venue",
          all(venues.kind_for_subcategory(s) is None for s in notvenues),
          str([s for s in notvenues if venues.kind_for_subcategory(s)]))
    check("V1 is_venue_name reads whole words only",
          all(venues.is_venue_name(n) for n in
              ("Dorthorpe Inn — Inn", "Tavern [3]", "Great Tavern", "Merchant's Inn",
               "Village Tavern", "The Cozy Inn", "Inn [1]"))
          and not any(venues.is_venue_name(n) for n in
                      ("Skinner's Row", "Spinney Cottage", "Innsworth Keep", "Tinner", "",
                       None, "Blacksmith [2]")))
    from world_api import _purpose_built
    check("V1 the county map calls an inn and a tavern purpose-built, a skinner not",
          _purpose_built("Dorthorpe Inn — Inn") and _purpose_built("Tavern [2]")
          and _purpose_built("Great Tavern") and not _purpose_built("Skinner [1]")
          and not _purpose_built("Spinney [1]") and _purpose_built("Small House [4]")
          # (OI-4248: Toll House is now purpose-built; Tannery remains generic)
          and _purpose_built("Kingsmarket Bridge Toll House", "Toll House")
          and not _purpose_built("Kingsmarket Tannery", "Tannery"))

    # ----- V2: profiles ----------------------------------------------------
    check("V2 four kinds, each with every profile field",
          set(venues.PROFILES) == set(venues.KINDS) == {"alehouse", "inn", "coaching_inn", "great_tavern"}
          and all({"grade_mult", "taproom_seats", "guest_rooms", "best_room", "common_loft",
                   "staff_roles", "performer_p", "footprint"} <= set(p)
                  for p in venues.PROFILES.values()))
    P = venues.PROFILES
    check("V2 grade_mult 0.8 / 1.0 / 1.25 / 1.5",
          [P[k]["grade_mult"] for k in venues.KINDS] == [0.8, 1.0, 1.25, 1.5])
    check("V2 taproom seats rise and stay inside the room cap of 20",
          [P[k]["taproom_seats"] for k in venues.KINDS] == [8, 14, 20, 20])
    check("V2 guest rooms 0-1 / 2-3 / 4-5 / 5-6",
          [P[k]["guest_rooms"] for k in venues.KINDS] == [(0, 1), (2, 3), (4, 5), (5, 6)])
    check("V2 a best room only at a coaching inn and a great tavern; every kind keeps a loft",
          [P[k]["best_room"] for k in venues.KINDS] == [False, False, True, True]
          and all(P[k]["common_loft"] for k in venues.KINDS))
    check("V2 performer chances rise with the grade",
          [P[k]["performer_p"] for k in venues.KINDS] == sorted(P[k]["performer_p"] for k in venues.KINDS)
          and all(0 < P[k]["performer_p"] < 1 for k in venues.KINDS))
    occ_roles = {r for r, _n in pgen.OCCUPATIONS.values()}
    check("V2 staff roles are ones OCCUPATIONS already carries, and OCCUPATIONS is unchanged for them",
          all(set(P[k]["staff_roles"]) <= occ_roles for k in venues.KINDS)
          and pgen.OCCUPATIONS["Tavern"] == ("Tavern Keeper", 2)
          and pgen.OCCUPATIONS["Inn"] == ("Innkeeper", 2))

    # ----- V3: grades ------------------------------------------------------
    sweep = []
    for i in range(300):
        for wealth in (0.7, 1.0, 1.3, 2.0, 4.0):
            for kr in (False, True):
                for tolls in (0, 1, 3):
                    sweep.append(venues.grade_for_county_inn(f"county{i}", wealth, kr, tolls))
    check("V3 a roadside inn is an alehouse, an inn or a coaching inn - never a great tavern",
          set(sweep) <= {"alehouse", "inn", "coaching_inn"} and set(sweep) == {"alehouse", "inn", "coaching_inn"},
          str(collections.Counter(sweep)))
    check("V3 grade_for_county_inn is deterministic",
          all(venues.grade_for_county_inn(f"c{i}", 1.5, True, 2) == venues.grade_for_county_inn(f"c{i}", 1.5, True, 2)
              for i in range(50)))
    rank = {k: i for i, k in enumerate(venues.KINDS)}
    mono = True
    for i in range(200):
        cid = f"mono{i}"
        for wealth_a, wealth_b in ((0.7, 1.3), (1.3, 2.0)):
            if rank[venues.grade_for_county_inn(cid, wealth_b, True, 1)] < rank[venues.grade_for_county_inn(cid, wealth_a, True, 1)]:
                mono = False
        if rank[venues.grade_for_county_inn(cid, 1.0, True, 2)] < rank[venues.grade_for_county_inn(cid, 1.0, False, 0)]:
            mono = False
    check("V3 richer and busier never lowers a county inn's kind", mono)
    check("V3 a poor county off the King's Road keeps an alehouse, a rich one on it a coaching inn",
          venues.grade_for_county_inn("x", 0.7, False, 0) == "alehouse"
          and venues.grade_for_county_inn("x", 4.0, True, 3) == "coaching_inn")
    gt = venues.grade_for_town
    rows_t = [
        (("Village", 1.0, "Tavern"), "alehouse"), (("Village", 1.0, "Village Tavern"), "alehouse"),
        (("Village", 3.0, "Inn"), "alehouse"),
        (("Town", 1.0, "Tavern"), "inn"), (("Town", 1.0, "Inn"), "inn"),
        (("Town", 1.0, "The Cozy Inn"), "inn"), (("Town", 1.8, "Inn"), "coaching_inn"),
        (("City", 2.5, "Great Tavern"), "great_tavern"), (("City", 2.5, "Simple Tavern"), "inn"),
        (("City", 2.5, "Tavern"), "inn"), (("City", 2.5, "Merchant's Inn"), "coaching_inn"),
        (("City", 2.5, "Inn"), "coaching_inn"), (("Town", 1.0, "Merchant's Inn"), "coaching_inn"),
        (("Town", 1.0, "Tavern [4]"), "inn"), (("City", 2.5, "Great Tavern [1]"), "great_tavern"),
        (("Town", 1.0, "Blacksmith"), None), (("Town", 1.0, "Skinner"), None),
    ]
    bad = [(a, gt(*a), w) for a, w in rows_t if gt(*a) != w]
    check("V3 grade_for_town: village alehouse, town inn (rich: coaching), city great tavern",
          not bad, str(bad))
    check("V3 grade_for_town is always a known kind for a venue",
          all(gt(st, m, ar) in venues.KINDS
              for st in ("Village", "Town", "City") for m in (0.5, 1.0, 1.6, 3.0)
              for ar in ("Tavern", "Inn", "Great Tavern", "Merchant's Inn", "Simple Tavern")))
    check("V3 blob_fields names the grade, the sign, and nothing for a non-venue",
          venues.blob_fields("s1", "Tavern", "Great Tavern", "City", 2.5)["venue_kind"] == "great_tavern"
          and venues.blob_fields("s1", "Tavern", "Village Tavern", "Village", 1.0)["venue_grade"] == "alehouse"
          and venues.blob_fields("s1", "Tavern", "Tavern [3]", "Town", 1.0)["venue_kind"] == "inn"
          and venues.blob_fields("s1", "Inn", "Merchant's Inn", "City", 2.5)["venue_kind"] == "coaching_inn"
          and venues.blob_fields("s1", "Tavern", "Great Tavern", "City", 2.5)["sign_name"] == venues.sign_name("s1")
          and venues.blob_fields("s1", "Blacksmith", "Blacksmith", "Town", 1.0) == {}
          and venues.blob_fields("s1", "Skinner", "Skinner", "Town", 1.0) == {})

    # ----- V4: the sign, the guest count -----------------------------------
    signs = [venues.sign_name(f"loc_{i}") for i in range(200)]
    check("V4 sign_name is deterministic", signs == [venues.sign_name(f"loc_{i}") for i in range(200)])
    check("V4 sign_name: a spread of period names, all 'The ...'",
          len(set(signs)) >= 80 and all(s.startswith("The ") and len(s) > 6 for s in signs),
          f"{len(set(signs))} distinct: {signs[:6]}")
    check("V4 the sign tables carry the names in the brief",
          {"Hart", "Plough", "Bell", "Swan"} <= set(venues.SIGN_NOUNS)
          and "Crowned" in venues.SIGN_ADJECTIVES and "Green" in venues.SIGN_ADJECTIVES
          and any(n == "Three" and "Tuns" in t for n, t in venues.SIGN_COUNTED))
    ok = True
    for kind in venues.KINDS:
        lo, hi = venues.PROFILES[kind]["guest_rooms"]
        seen_n = {venues.guest_count(kind, f"k{i}") for i in range(80)}
        ok = ok and seen_n == set(range(lo, hi + 1)) \
            and venues.guest_count(kind, "k1") == venues.guest_count(kind, "k1")
    check("V4 guest_count is a keyed choice that covers the whole range", ok)

    # ----- V5: the branch and its room set -----------------------------------
    n1, e1 = interior("Inn", 13.0, 17.0, sid="det-1", venue_kind="inn")
    n2, e2 = interior("Inn", 13.0, 17.0, sid="det-1", venue_kind="inn")
    sig = lambda ns: [(n["type"], n["name"], round(n["local_x"], 6), round(n["local_y"], 6),  # noqa: E731
                       n.get("z_level")) for n in ns if n["type"] in ("Room", "AssetPoint", "Window")]
    check("V5 the inn branch regenerates identically for the same structure id", sig(n1) == sig(n2))
    n3, _e3 = interior("Inn", 13.0, 17.0, sid="det-2", venue_kind="inn")
    check("V5 ...and differently for another id", sig(n1) != sig(n3))

    from db.poi_generator import room_style
    check("V5 every guest chamber name takes the bedroom style by the name rules",
          all(room_style(f"The {g} Chamber", "Inn", 1)["kind"] == "bedroom" for g in venues.GUEST_NAMES)
          and room_style("Best Chamber", "Inn", 1)["kind"] == "bedroom"
          and room_style("Keeper's Chamber", "Inn", 1)["kind"] == "bedroom")
    check("V5 the yard takes the workshop style (dirt floor, timber walls), enclosed (not a courtyard)",
          room_style("Yard & Stables", "Inn", 0) == {"floor": "dirt", "wall": "timber", "kind": "workshop"})

    for kind, sub in (("alehouse", "Tavern"), ("inn", "Inn"), ("coaching_inn", "Inn"), ("great_tavern", "Great Tavern")):
        w, l = venues.PROFILES[kind]["footprint"]
        for k in range(6):
            sid = f"roomset-{kind}-{k}"
            nodes, edges = interior(sub, w, l, sid=sid, venue_kind=kind)
            a = analyse(nodes, edges)
            names = [r["name"] for r in a["rooms"]]
            want_g = venues.guest_count(kind, sid)
            guests = [r for r in a["rooms"] if (r["blob"].get("room_role") == "guest_chamber"
                                                and r["name"] != "Best Chamber")]
            best = [r for r in a["rooms"] if r["name"] == "Best Chamber"]
            yard = a["by_name"].get("Yard & Stables")
            ok = ("Taproom" in names and "Kitchen" in names and "Cellar & Storeroom" in names
                  and "Common Loft" in names and "Keeper's Chamber" in names
                  and yard is not None and yard["blob"]["style"]["kind"] == "workshop"
                  and yard["blob"]["style"]["kind"] != "courtyard"
                  and len(guests) == want_g
                  and len(best) == (1 if venues.PROFILES[kind]["best_room"] else 0)
                  and names.count("Stairs") == 2
                  and len(set(n for n in names if n != "Stairs")) == len([n for n in names if n != "Stairs"]))
            check(f"V5 {kind} #{k} ({w:g}x{l:g}): taproom, kitchen, cellar, yard, loft, keeper, "
                  f"{want_g} guest chambers" + (", best chamber" if best else ""), ok,
                  f"{sorted(names)} guests={len(guests)}/{want_g}")
            ok = (all(r["blob"].get("reserved") is True and r["blob"]["style"]["kind"] == "bedroom"
                      and r["z_level"] == 1 for r in guests + best)
                  and a["by_name"]["Common Loft"]["blob"]["style"]["kind"] == "bedroom"
                  and a["by_name"]["Taproom"]["blob"]["style"]["kind"] == "hall"
                  and a["by_name"]["Cellar & Storeroom"]["blob"]["style"]["kind"] == "storage"
                  and a["by_name"]["Kitchen"]["blob"]["style"]["kind"] == "kitchen"
                  and a["by_name"]["Taproom"]["z_level"] == 0)
            if k == 0:
                check(f"V5 {kind}: guest chambers reserved + bedroom style on floor 1, the rest styled by name", ok)
            seats = sum(3 if n == "Bench" else 1 for n in a["props"][a["by_name"]["Taproom"]["id"]]
                        if n in ("Bench", "Stool", "Stage Stool", "Chair"))
            if k == 0:
                tgt = venues.PROFILES[kind]["taproom_seats"]
                check(f"V5 {kind}: the taproom seats about {tgt} (got {seats})",
                      0.5 * tgt <= seats <= 20, f"{seats} of {tgt}")

    # ----- V6: every footprint ---------------------------------------------
    sizes = [(5.0, 5.0), (5.0, 6.0), (6.0, 5.0), (6.0, 7.0), (7.0, 9.0), (8.0, 10.0), (9.0, 12.0), (10.0, 12.0), (12.0, 13.0), (12.0, 18.0),
             (7.5, 20.0), (16.0, 24.0), (22.0, 34.0), (18.0, 12.0), (24.0, 10.0), (30.0, 40.0), (8.0, 8.0),
             (14.0, 14.0), (11.0, 15.0), (13.0, 17.0), (15.0, 20.0), (20.0, 28.0)]
    bad_reach, bad_tile, bad_lantern, bad_entry, bad_core, bad_links = [], [], [], [], [], []
    for sub in ("Tavern", "Inn", "Great Tavern"):
        for (w, l) in sizes:
            for ang in (0.0, 35.0):
                sid = f"fp-{sub}-{w}-{l}"
                nodes, edges = interior(sub, w, l, angle=ang, sid=sid)
                a = analyse(nodes, edges)
                tag = f"{sub} {w:g}x{l:g}@{ang:g}"
                if a["reach"] != {r["id"] for r in a["rooms"]}:
                    bad_reach.append(tag)
                ov, gap = overlap_and_cover(a, w, l)
                if ov > 1e-4 or gap > 1e-3:
                    bad_tile.append(f"{tag} overlap={ov:.4f} gap={gap:.4f}")
                ent = next((r for r in a["rooms"] if r["id"] == a["entry"]), None)
                if not ent or ent["name"] != "Taproom":
                    bad_entry.append(tag)
                lanterns = [n for n in a["props"][a["entry"]] if n == "Lantern"]
                if len(lanterns) != 1:
                    bad_lantern.append(f"{tag} x{len(lanterns)}")
                names = {r["name"] for r in a["rooms"]}
                if not ({"Taproom", "Stairs", "Upper Landing"} <= names
                        and ("Common Loft" in names or min(w, l) < 6.0 or l < 7.0)
                        and any(n in names for n in ("Kitchen", "Kitchen & Storeroom"))):
                    bad_core.append(f"{tag} {sorted(names)}")
                doors = collections.Counter()
                for e in edges:
                    if e["type"] == "CONNECTS_TO" and e["from"] != "parent" and e["to"] != "parent":
                        doors[(e["from"], e["to"])] += 1
                if any(doors[(b, a_)] != 1 for (a_, b) in list(doors)):
                    bad_links.append(tag)
    check("V6 every room is reachable from the front door, at every footprint", not bad_reach, str(bad_reach[:5]))
    check("V6 the rooms of a floor tile the footprint: no overlap, no gap", not bad_tile, str(bad_tile[:5]))
    check("V6 the taproom is the entry room", not bad_entry, str(bad_entry[:5]))
    check("V6 exactly one Lantern in the entry room", not bad_lantern, str(bad_lantern[:5]))
    check("V6 every footprint keeps a taproom, the stairs, a landing and a kitchen (and a loft above 6x7)",
          not bad_core, str(bad_core[:3]))
    check("V6 every door is a pair (one CONNECTS_TO each way, none doubled)", not bad_links, str(bad_links[:5]))
    # the plan degrades with the footprint, it does not grow past it
    tiny = analyse(*interior("Inn", 6.0, 7.0, sid="tiny"))
    big_names = {r["name"] for r in analyse(*interior("Inn", 15.0, 20.0, sid="big", venue_kind="coaching_inn"))["rooms"]}
    check("V6 a tiny lot drops the yard and merges kitchen and store; a big one keeps both",
          "Yard & Stables" not in tiny["by_name"] and "Kitchen & Storeroom" in tiny["by_name"]
          and {"Yard & Stables", "Kitchen", "Cellar & Storeroom"} <= big_names)
    # the front-door Lantern behaviour: by the door, on the front wall
    w, l, ang = 13.0, 17.0, 25.0
    nodes, edges = interior("Inn", w, l, angle=ang, sid="lantern")
    a = analyse(nodes, edges)
    th = math.radians(ang)
    fx = 50.0 + (0.0 * math.cos(th) - (-l / 2) * math.sin(th))
    fy = 50.0 + (0.0 * math.sin(th) + (-l / 2) * math.cos(th))
    # the ENTRY room's lantern: the yard and the store hang lanterns of their own now (V11)
    room_of_l = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    lant = [n for n in nodes if n["type"] == "AssetPoint" and n["name"] == "Lantern"
            and room_of_l.get(n["id"]) == a["entry"]]
    d_door = math.hypot(lant[0]["local_x"] - fx, lant[0]["local_y"] - fy) if lant else 0
    check("V6 the Lantern hangs by the door, clear of it", len(lant) == 1 and 1.0 <= d_door <= 3.5, f"{d_door}")

    # ----- V7: beds --------------------------------------------------------
    nodes, edges = interior("Inn", 15.0, 20.0, sid="beds", venue_kind="coaching_inn")
    a = analyse(nodes, edges)
    bedish = re.compile(r"bed|bedroll|pallet|\bcot\b|sleeping mat", re.I)
    sleepers = {"Common Loft", "Keeper's Chamber", "Best Chamber"} | {r["name"] for r in a["rooms"]
                                                                     if r["blob"].get("room_role") == "guest_chamber"}
    bad = []
    cap = {}
    for r in a["rooms"]:
        if r["name"] in sleepers:
            cap[r["name"]] = sum(sleep_assign.BED_CAPACITY.get(n, 0) for n in a["props"][r["id"]])
            for n in a["props"][r["id"]]:
                if bedish.search(n) and n not in sleep_assign.BED_CAPACITY:
                    bad.append(n)
    check("V7 every sleeping prop is one sleep_assign recognises", not bad, str(bad))
    check("V7 the loft sleeps three or more; each guest chamber, the best and the keeper's at least one",
          cap.get("Common Loft", 0) >= 3 and all(v >= 1 for k, v in cap.items() if k != "Common Loft"), str(cap))

    # a REAL database: the household is dealt into the loft and the keeper's chamber, never a reserved guest room
    settle = one("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id")
    settle_id = settle[0] if settle else None
    check("V7 the world copy has a settlement to hang a probe inn on", settle_id is not None)
    if settle_id:
        def plant(sid, name, sub, w, l, blob_extra=None, interior_kind="inn", build=True):
            blob = {"charter_category": "Function", "charter_subcategory": sub,
                    "parent_settlement_id": settle_id, "local_x": 50.0, "local_y": 50.0, "angle": 0.0}
            blob.update(blob_extra or {})
            nodes_, edges_ = [{"id": sid, "name": name, "type": "Structure", "x": 1.0, "y": 1.0,
                               "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": float(w),
                               "height": float(l), "z_level": 0, "blob": blob}], \
                             [{"type": "CONTAINS", "from": settle_id, "to": sid}]
            if build:
                pg.generate_house_interior(nodes_, edges_, sid, sub, 50.0, 50.0, w, l, 0.0, 0.0,
                                           settle_id, venue_kind=interior_kind)
            gd._insert_nodes_edges(conn, nodes_, edges_)
            return sid

        sid = plant("probe_inn_beds", "Probe Inn [1]", "Inn", 15.0, 20.0, interior_kind="coaching_inn")
        dealt = sleep_assign._bedrooms(conn, sid)
        room_names = {r[0]: r[1] for r in rows(
            "MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.name",
            {"i": sid})}
        dealt_names = collections.Counter(room_names[r] for r in dealt)
        check("V7 sleep_assign deals into the loft and the keeper's chamber",
              dealt_names["Common Loft"] >= 3 and dealt_names["Keeper's Chamber"] >= 1, str(dealt_names))
        check("V7 ...and never into a reserved guest chamber or the best chamber",
              not any(n.startswith("The ") or n == "Best Chamber" for n in dealt_names), str(dealt_names))

        # ----- V9: venue_of ------------------------------------------------
        old = plant("probe_inn_old", "Tavern [7]", "Tavern", 12.0, 18.0, build=False,
                    blob_extra={"shop": {"till": 77, "stock": {"ale_gallon": 3}, "week": 5, "haggle": {}},
                                "fence": True, "custom": {"keep": "me"}})
        before = blob_of(old)
        v = venues.venue_of(conn, old)
        after = blob_of(old)
        stype, mult = venues.settlement_context(conn, settle_id)
        want_kind = venues.grade_for_town(stype, mult, "Tavern [7]") or venues.grade_for_town(stype, mult, "Tavern")
        check("V9 an old inn with no venue_kind is graded from its settlement and the profile returned",
              v is not None and v["kind"] == want_kind and v["grade_mult"] == venues.PROFILES[want_kind]["grade_mult"]
              and v["sign_name"] == venues.sign_name(old) and "venue_kind" not in before,
              f"{v and v['kind']} want {want_kind}")
        check("V9 the grade is WRITTEN to the blob once: venue_kind, venue_grade, sign_name",
              after.get("venue_kind") == want_kind and after.get("venue_grade") == want_kind
              and after.get("sign_name") == venues.sign_name(old))
        check("V9 every other blob key survives, the seeded shop and its till included",
              all(after.get(k) == val for k, val in before.items()), f"{before} -> {after}")
        v2 = venues.venue_of(conn, old)
        check("V9 a stored grade is read, never rewritten",
              blob_of(old) == after and v2["kind"] == want_kind and v2["sign_name"] == v["sign_name"])
        blk = plant("probe_blacksmith", "Blacksmith [1]", "Blacksmith", 10.0, 12.0, build=False)
        b_before = blob_of(blk)
        check("V9 a non-venue is None and its blob is untouched",
              venues.venue_of(conn, blk) is None and blob_of(blk) == b_before)
        pre = plant("probe_inn_pre", "Great Tavern", "Tavern", 20.0, 28.0, build=False,
                    blob_extra={"venue_kind": "great_tavern", "venue_grade": "great_tavern",
                                "sign_name": "The Probe Arms"})
        pb = blob_of(pre)
        vp = venues.venue_of(conn, pre)
        check("V9 a stored kind and sign are returned as stored", vp["kind"] == "great_tavern"
              and vp["sign_name"] == "The Probe Arms" and blob_of(pre) == pb
              and vp["guest_count"] in (5, 6) and vp["best_room"] is True)
        check("V9 a missing structure is None", venues.venue_of(conn, "no_such_structure") is None)

        # ----- V10: creation -------------------------------------------------
        county = one("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id, c.name ORDER BY c.id")
        if county:
            cid, cname = county
            poi_id = "probe_poi_inn"
            gd._insert_nodes_edges(conn, [{
                "id": poi_id, "name": f"{cname} Inn", "type": "Traveler's Inn", "x": 5.0, "y": 5.0,
                "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 15.0,
                "z_level": 0}], [{"type": "CONTAINS", "from": cid, "to": poi_id}])
            ctx = venues.county_inn_context(conn, poi_id)
            check("V10 a county inn finds its county, wealth, the King's Road and the toll houses",
                  ctx["county_id"] == cid and isinstance(ctx["wealth"], float)
                  and isinstance(ctx["kings_road"], bool) and isinstance(ctx["toll_count"], int), str(ctx))
            orphan_id = "probe_poi_orphan"
            gd._insert_nodes_edges(conn, [{
                "id": orphan_id, "name": f"{cname} Inn", "type": "Traveler's Inn", "x": 6.0, "y": 6.0,
                "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 15.0,
                "z_level": 0}], [])
            check("V10 an old inn with no CONTAINS edge is found by its name",
                  venues.county_inn_context(conn, orphan_id)["county_id"] == cid)
            made = gd.ensure_poi_structures(conn, poi_id)
            sblob = blob_of(made[0]["id"])
            srow = one("MATCH (n:LocationNode {id: $i}) RETURN n.width, n.height", {"i": made[0]["id"]})
            vk = sblob.get("venue_kind")
            check("V10 ensure_poi_structures grades a county inn and writes the grade, the sign",
                  vk in ("alehouse", "inn", "coaching_inn") and sblob.get("venue_grade") == vk
                  and sblob.get("sign_name") == venues.sign_name(poi_id), str(sblob))  # keyed on the map point
            check("V10 ...and raises the building the grade calls for",
                  (srow[0], srow[1]) == venues.PROFILES[vk]["footprint"], str(srow))
            room_names = {r[0] for r in rows(
                "MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.name",
                {"i": made[0]["id"]})}
            check("V10 ...with the inn's own rooms", {"Taproom", "Kitchen", "Common Loft", "Keeper's Chamber",
                                                       "Cellar & Storeroom", "Yard & Stables"} <= room_names, str(room_names))
            n_before = cnt(made[0]["id"])
            again = gd.ensure_poi_structures(conn, poi_id)
            n_after = cnt(made[0]["id"])
            check("V10 ensure_poi_structures on an inn already raised changes nothing",
                  again == made and n_before == n_after and blob_of(made[0]["id"]) == sblob)
        else:
            check("V10 the world copy has a county", False)

        # a hollow inn (no rooms): ensure_structure_interior builds the inn; a built structure: nothing
        hollow = plant("probe_inn_hollow", "Inn [2]", "Inn", 13.0, 17.0, build=False)
        built_before = one("MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) RETURN count(r)",
                           {"i": hollow})[0]
        did = gd.ensure_structure_interior(conn, hollow)
        names = {r[0] for r in rows(
            "MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.name",
            {"i": hollow})}
        hb = blob_of(hollow)
        check("V10 ensure_structure_interior on a hollow inn builds the inn and grades it once",
              built_before == 0 and did is True and {"Taproom", "Common Loft", "Keeper's Chamber"} <= names
              and hb.get("venue_kind") in venues.KINDS and hb.get("sign_name") == venues.sign_name(hollow), str(names))
        c1, b1 = cnt(hollow), blob_of(hollow)
        again = gd.ensure_structure_interior(conn, hollow)
        check("V10 ensure_structure_interior on an already-built inn changes nothing",
              again is False and cnt(hollow) == c1 and blob_of(hollow) == b1)
        # any structure of the world that already has its rooms
        built = one("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                    "WHERE b.type = 'Structure' AND r.type = 'Room' AND NOT b.id STARTS WITH 'probe_' "
                    "RETURN b.id ORDER BY b.id")
        if built:
            c0, bb0 = cnt(built[0]), blob_of(built[0])
            did2 = gd.ensure_structure_interior(conn, built[0])
            check("V10 ensure_structure_interior on an already-built structure of the world changes nothing",
                  did2 is False and cnt(built[0]) == c0 and blob_of(built[0]) == bb0)

        # the CHARTER path: a village's tavern is raised with its settlement
        vid = None
        for (v_id,) in rows("MATCH (v:LocationNode) WHERE v.type = 'Village' RETURN v.id ORDER BY v.id")[:80]:
            if one("MATCH (v:LocationNode {id: $i})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                   "RETURN count(b)", {"i": v_id})[0] == 0:
                vid = v_id
                break
        if vid:
            gd.ensure_settlement_layout(conn, vid)
            venue_structs = []
            for bid, bname, bblob in rows(
                    "MATCH (v:LocationNode {id: $i})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                    "RETURN b.id, b.name, b.blob ORDER BY b.id", {"i": vid}):
                bl = json.loads(bblob) if bblob else {}
                if venues.kind_for_subcategory(bl.get("charter_subcategory")):
                    venue_structs.append((bid, bname, bl))
            check("V10 a village's charter raises its Village Tavern, and every venue it raises is an alehouse "
                  "graded and signed on its blob",
                  any(n == "Village Tavern" for _b, n, _bl in venue_structs)
                  and all(bl.get("venue_kind") == "alehouse" and bl.get("venue_grade") == "alehouse"
                          and bl.get("sign_name") == venues.sign_name(b_) for b_, _n, bl in venue_structs),
                  str([(n, bl.get("venue_kind")) for _b, n, bl in venue_structs]))
            lacks = []
            for b_, n_, _bl in venue_structs:
                rn = {r[0] for r in rows(
                    "MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.name",
                    {"i": b_})}
                if not {"Taproom", "Stairs", "Upper Landing"} <= rn:
                    lacks.append((n_, sorted(rn)))
            check("V10 ...and builds each as an inn (taproom, stairs, landing at least)", bool(venue_structs) and not lacks,
                  str(lacks))
        else:
            print("NOTE: no empty village in this world copy; the charter path is covered by the lot path only")

        # a lot materialised lazily writes the grade from its settlement
        from db import town_layout as tl
        lot_done = False
        for sid_, stype_ in [(r[0], r[1]) for r in rows(
                "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                "RETURN s.id, s.type ORDER BY s.id")][:6]:
            try:
                layout, _g = gd.ensure_layout_geometry(conn, sid_, fit=True)
            except Exception as exc:
                print(f"NOTE: no layout for {sid_}: {exc}")
                continue
            lots = [i for i, s_ in enumerate(layout.get("buildings", []))
                    if not s_.get("structure_id") and s_.get("name") in ("Tavern", "Inn", "Great Tavern")
                    and s_.get("shape") not in gd.NON_ENTERABLE_SHAPES
                    and tl.has_door(s_)]
            if not lots:
                continue
            idx = lots[0]
            arch = layout["buildings"][idx]["name"]
            new_sid, created = gd.materialize_single_lot(conn, sid_, idx)
            lb = blob_of(new_sid)
            st_, mu_ = venues.settlement_context(conn, sid_)
            want_k = venues.grade_for_town(st_, mu_, arch)
            lrooms = {r[0] for r in rows(
                "MATCH (b:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.name",
                {"i": new_sid})}
            check(f"V10 a lazily materialised {arch} lot ({st_}) is graded {want_k} on its blob and built as an inn",
                  created and lb.get("venue_kind") == want_k and lb.get("venue_grade") == want_k
                  and lb.get("sign_name") == venues.sign_name(new_sid) and {"Taproom", "Common Loft"} <= lrooms,
                  f"{lb} {sorted(lrooms)}")
            lot_done = True
            break
        if not lot_done:
            print("NOTE: no unmaterialised tavern or inn lot in the first six settlements of this world; "
                  "the lot path is covered by blob_fields (V3) only")

    # ----- V11: THE INN AT NIGHT (the inn's lights, and the hours that keep them) ----
    from db import light_state as ls
    from db import room_catalog as rc
    import world_clock
    night_day = world_clock._as_date("1066-01-03")
    bed_min = world_clock.bedtime(night_day)
    close_min = ls.late_close(night_day) % 1440
    check("V11 a venue's open rooms read the `late` class by their light_role, and the household's "
          "rooms (no light_role) read exactly as before",
          ls.schedule_class("venue_open") == "late"
          and ls.schedule_class(None, "storage") == "none"
          and ls.schedule_class("guest_chamber") == "chamber"
          and ls._meta_from(json.dumps({"room_role": "guest_chamber", "light_role": "venue_open",
                                        "style": {"kind": "bedroom"}}), 1, "The Oak Chamber")[0] == "venue_open"
          and ls._meta_from(json.dumps({"room_role": "guest_chamber", "style": {"kind": "bedroom"}}),
                            1, "A castle guest chamber")[0] == "guest_chamber"
          and ls._meta_from(json.dumps({"style": {"kind": "hall"}}), 0, "Taproom")[0] is None)
    glow_bad, role_bad, name_bad, night_bad, noon_bad = [], [], [], [], []
    new_lights = collections.Counter()
    for kind, sub in (("alehouse", "Tavern"), ("inn", "Inn"), ("coaching_inn", "Inn"), ("great_tavern", "Great Tavern")):
        fw, fl = venues.PROFILES[kind]["footprint"]
        for k in range(6):
            sid = f"glow-{kind}-{k}"
            nodes, edges = interior(sub, fw, fl, sid=sid, venue_kind=kind)
            a = analyse(nodes, edges)
            tag = f"{kind}#{k}"
            props = a["props"]
            by = a["by_name"]
            tap = props[by["Taproom"]["id"]]
            if tap.count("Torch Bracket") < 2 or tap.count("Hanging Lamp") < 1 \
                    or not any(n in ("Candle Stand", "Candelabrum") for n in tap):
                glow_bad.append(f"{tag} taproom {collections.Counter(n for n in tap if ls.is_lightable(n))}")
            if tap.count("Lantern") != 1:
                glow_bad.append(f"{tag} taproom lanterns {tap.count('Lantern')}")
            if not any(n == "Lantern" for n in props[by["Yard & Stables"]["id"]]):
                glow_bad.append(f"{tag} the yard has no lantern")
            if not any(ls.is_lightable(n) for n in props[by["Cellar & Storeroom"]["id"]]):
                glow_bad.append(f"{tag} the store has no light")
            if not any(ls.is_lightable(n) for n in props[by["Kitchen"]["id"]]):
                glow_bad.append(f"{tag} the kitchen has no light")
            if not any(ls.is_lightable(n) for n in props[by["Common Loft"]["id"]]):
                glow_bad.append(f"{tag} the loft has no light")
            for st_ in (r for r in a["rooms"] if r["name"] == "Stairs"):
                if not any(ls.is_lightable(n) for n in props[st_["id"]]):
                    glow_bad.append(f"{tag} a stairs has no light")
            for r in a["rooms"]:
                blob = r["blob"]
                is_guest = blob.get("room_role") == "guest_chamber"
                if is_guest and not any(re.search(r"candle|candelabr", n, re.I) for n in props[r["id"]]):
                    glow_bad.append(f"{tag} {r['name']} has no candle")
                if r["name"] == "Best Chamber" and "Candelabrum" not in props[r["id"]]:
                    glow_bad.append(f"{tag} the best chamber has no candelabrum")
                want = r["name"] in ("Taproom", "Kitchen", "Cellar & Storeroom", "Yard & Stables",
                                     "Common Loft", "Best Chamber") or is_guest
                if (blob.get("light_role") == "venue_open") != want:
                    role_bad.append(f"{tag} {r['name']}: light_role={blob.get('light_role')}")
                if is_guest and blob.get("room_role") != "guest_chamber":
                    role_bad.append(f"{tag} {r['name']} lost its room_role")
            for r in a["rooms"]:
                for n in props[r["id"]]:
                    if ls.is_lightable(n) or ls.is_kept_fire(n):
                        new_lights[n] += 1
                        if n not in rc.LIGHT_FITTINGS and not ls.is_kept_fire(n):
                            name_bad.append(f"{tag} {r['name']}: {n}")
            # the light model at the evening, past the household's bedtime, after the house shuts, and noon
            metas, fits_by_room = {}, {}
            for r in a["rooms"]:
                metas[r["id"]] = ls._meta_from(json.dumps(r["blob"]), r["z_level"], r["name"])
                fits_by_room[r["id"]] = []
            room_of = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
            for n in nodes:
                if n["type"] == "AssetPoint" and (ls.is_lightable(n["name"]) or ls.is_kept_fire(n["name"])):
                    fits_by_room[room_of[n["id"]]].append((n["id"], n["name"], n.get("blob") or {}))

            def level(room_name, minute):
                rid = by[room_name]["id"]
                return ls._compute_base(metas[rid], fits_by_room[rid], night_day, minute)["level"]
            guests_ = [r["name"] for r in a["rooms"] if r["blob"].get("room_role") == "guest_chamber"]
            for m_, why in ((19 * 60, "19:00"), (bed_min + 30, "half past bedtime"),
                            (close_min - 30, "half an hour before the house shuts")):
                for rn in ["Taproom", "Yard & Stables", "Cellar & Storeroom", "Kitchen"] + guests_:
                    lv = level(rn, m_)
                    floor_ = "lit" if rn == "Taproom" else "dim"
                    if not ls.at_least(lv, floor_):
                        night_bad.append(f"{tag} {rn} {why}: {lv}")
            if level("Taproom", close_min + 30) not in ("dim", "lit", "bright"):
                night_bad.append(f"{tag} the taproom after the house shuts: {level('Taproom', close_min + 30)}")
            for rn in ["Taproom", "Yard & Stables", "Cellar & Storeroom"] + guests_:
                if level(rn, 12 * 60) in ("pitch", "dark"):
                    noon_bad.append(f"{tag} {rn} at noon: {level(rn, 12 * 60)}")
    check("V11 every inn is given its lights: >= 2 torch brackets, a hanging lamp and a candle at the tables "
          "in the taproom, one lantern in the entry room, a lantern in the yard, a light in the store, "
          "the kitchen, the loft and both stairs, a candle in every guest chamber, a candelabrum in the "
          "best chamber",
          not glow_bad, str(glow_bad[:6]))
    check("V11 the open rooms (taproom, kitchen, store, yard, loft, best and guest chambers) carry the "
          "light_role and the landing, stairs, passage and keeper's chamber do not; a guest chamber "
          "keeps its room_role", not role_bad, str(role_bad[:6]))
    check("V11 every light the inn stands is a name the lighting model knows (room_catalog.LIGHT_FITTINGS)",
          not name_bad, str(name_bad[:6]))
    check("V11 at 19:00, half an hour past the household's bedtime and half an hour before the house "
          "shuts, the taproom is lit (>= lit) and the yard, store, kitchen and every guest chamber at "
          f"least dim (bedtime {bed_min}, shuts {close_min})", not night_bad, str(night_bad[:6]))
    check("V11 at noon no open room is dark or pitch", not noon_bad, str(noon_bad[:6]))
    # the venue rule must not leak: a plain house's store stays unlit, its chambers still go out at bedtime
    plain_store = ls._compute_base(ls._meta_from(json.dumps({"style": {"kind": "storage"}}), 0, "Storage"),
                                   [("a1", "Lantern", {})], night_day, 19 * 60)["level"]
    plain_bed = ls._compute_base(ls._meta_from(json.dumps({"style": {"kind": "bedroom"}}), 1, "Chamber"),
                                 [("a2", "Wall Sconce", {})], night_day, bed_min + 30)["level"]
    check("V11 a house with no light_role keeps the household's rule: its store is pitch and its chamber "
          "unlit past bedtime", plain_store in ("pitch", "dark") and plain_bed in ("pitch", "dark"),
          f"{plain_store} {plain_bed}")
    print(f"      V11 lights stood across 24 inns: {dict(new_lights)}")

    # ----- V8: THE REGRESSION ---------------------------------------------
    bad = [s for s in sorted(_REGRESSION) if regression_hash(s) != _REGRESSION[s]]
    check(f"V8 {len(_REGRESSION)} non-venue subcategories (Skinner and Spinney among them) build "
          "the interiors they built before the inn branch existed",
          not bad and len(_REGRESSION) >= 100 and "Skinner" in _REGRESSION and "Spinney" in _REGRESSION,
          str(bad[:8]))
    for _s in bad:   # what a deliberate change would re-pin (read before pinning)
        print(f"      V8 now {_s!r}: {regression_hash(_s)!r}")


def main():
    work = tempfile.mkdtemp(prefix="venue_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "venue_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
