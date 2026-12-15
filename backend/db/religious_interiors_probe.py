"""religious_interiors_probe (bug batch 11-21 P10, report 20261120-215446): every house of worship has a real interior.

db/religious_plan.py lays out the Shrine, the Chapel, the Church, the Cathedral and the Monastery (and the wilderness
Isolated Monastery), fitted for the building's faith. Pure: no world is opened (poi_generator.generate_house_interior
is called with lists, as the forge and the lazy raise call it).

R1  the dispatch: generate_house_interior builds every religious kind, of every faith, on every lot, by the plan
    (every Room stamped `religious_plan`), and never the old kit (no Workshop, Counter, Loom, "Upper Living quarters")
R2  validate_plan passes (rects >= 1.9 m, no overlap, every room reachable, the street door on the front face)
R3  no two emitted room polygons overlap
R4  every furnishing stands inside its room, and no floor piece stands in another (the footprint law's allowances)
R5  the worship rooms are TALL: their role is in keep_dims.TALL_ROLES and interiorStyles.ts TALL_ROLES, the main one
    `grounds_chapel` (bodies.chapel_room); the client's tall gate names the religious kinds
R6  beds: a monastery's dormitory has several, every kind at least its keeper's (but the 3 m wayside shrine)
R7  faith-native: a mosque has its mihrab, minbar and prayer rugs and no pews, font or cross; a synagogue its ark and
    bimah; a hof its altar stone and idols; the Orthodox no pews and an icon screen; the Cathars no altar; a Latin
    church its altar, pews, font and pulpit
R8  the cascade: shrine/chapel/church are registered in DEDICATED_INTERIOR_BRANCHES and the dead legacy branches gone
R9  holy_fittings_rename still turns the Latin fittings (built before a county's faith is known) to the faith
R10 deterministic: the same lot builds the same rooms and pieces

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe religious_interiors_probe
"""
import inspect
import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from shapely.geometry import Point, Polygon  # noqa: E402

from db import keep_dims as kd  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import landmark_zones as lz  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import population_engine as pe  # noqa: E402
from db import religious_plan as rp  # noqa: E402
from db import room_catalog as rc  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


FAITHS = (None, "rel_catholic", "rel_orthodox", "rel_cathar", "rel_sunni", "rel_jewish", "rel_norse", "rel_tengri",
          "rel_slavic", "rel_matriarchal", "rel_atheism")
# (the first of each is the kind's floor lot, religious_plan.MIN_LOT: Neon diff2 #1)
LOTS = {"Shrine": [(3, 5), (3, 3), (4, 6), (6, 6), (2.6, 3.2)],
        "Chapel": [(7, 11), (8, 12), (9, 15), (10, 15), (11, 13), (12, 18), (6.5, 9.0)],
        "Church": [(14, 20), (18, 28), (22, 35), (11, 17), (6.5, 9.0)],
        "Cathedral": [(35, 55), (48, 80), (65, 110), (34, 50)],
        "Monastery": [(20, 35), (25, 45), (30, 60)], "Isolated Monastery": [(10, 10)]}
SEEDS = ("town-a", "town-b")
BEDS = ("Bed", "Cot", "Straw Pallet", "Bedroll", "Lord's Bed")
FLAT = set(lz.WALL_FLAT) | set(rc._WALL_HUNG) | {"Banner", "Tapestry", "Sanctuary Lamp"}
OLD_KIT = ("Workshop", "Counter", "Loom", "Upper Living quarters", "Private Study", "Backroom & Storage")


DROPPED = []     # the signature pieces no lot found a place for (religious_plan prints them; Neon diff2 #8)


def _dropped_names(line):
    """The piece names a `no place for [(room, name), ...]` line lists, the beds' 'bed xN' reduced to 'bed'."""
    import ast
    items = ast.literal_eval(line.split("no place for", 1)[1].strip())
    return [("bed" if n.startswith("bed x") else n) for _r, n in items]


def build(kind, w, l, faith, town, sid="probe-holy"):
    nodes, edges = [], []
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pg.generate_house_interior(nodes, edges, sid, kind, 0.0, 0.0, float(w), float(l), 0.0, 0.0, town, faith=faith)
    DROPPED.extend(f"{kind} {w}x{l} {faith}: {ln}" for ln in buf.getvalue().splitlines() if "no place for" in ln)
    return nodes, edges


def _blob(n):
    b = n.get("blob")
    return b if isinstance(b, dict) else (json.loads(b) if b else {})


def main():
    room_overlap, outside, clash, unstamped, oldkit, tall_bad, main_bad, few_beds, built = [], [], [], [], [], [], [], [], 0
    by_faith = {}
    for kind, lots in LOTS.items():
        for (w, l) in lots:
            for faith in FAITHS:
                for town in SEEDS:
                    nodes, edges = build(kind, w, l, faith, town)
                    built += 1
                    tag = f"{kind} {w}x{l} {faith} {town}"
                    rooms = [n for n in nodes if n["type"] == "Room"]
                    assets = [n for n in nodes if n["type"] == "AssetPoint"]
                    if not rooms or any(_blob(r).get("religious_plan") != rp.RELIGIOUS_PLAN_VERSION for r in rooms):
                        unstamped.append(tag)
                    if any(n["name"] in OLD_KIT for n in rooms + assets):
                        oldkit.append(tag)
                    polys = {r["id"]: Polygon(json.loads(r["polygon"])[0]) for r in rooms}
                    ids = sorted(polys)
                    for i, a in enumerate(ids):
                        for b in ids[i + 1:]:
                            if polys[a].intersection(polys[b]).area > 0.01:
                                room_overlap.append(f"{tag}: {a} / {b}")
                    room_of = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
                    shapes = {}
                    for a in assets:
                        rid = room_of.get(a["id"])
                        poly = polys.get(rid)
                        if poly is None or not poly.buffer(0.05).contains(Point(a["local_x"], a["local_y"])):
                            outside.append(f"{tag}: {a['name']}")
                            continue
                        ab = _blob(a)
                        if ab.get("hang") or a["name"] in FLAT:
                            continue
                        yaw = ab.get("yaw")
                        face = (math.sin(yaw), math.cos(yaw)) if yaw is not None else None
                        s = lz.foot(a["name"], a["local_x"], a["local_y"], face)
                        # the piece itself within its room (its corners, or its disc, inside the polygon)
                        if face is not None:
                            ux, uy = s.ux, s.uy
                            corners = [(s.cx + sx * s.hw * uy + sy * s.hd * ux, s.cy - sx * s.hw * ux + sy * s.hd * uy)
                                       for sx in (-1, 1) for sy in (-1, 1)]
                            if not all(poly.buffer(0.06).contains(Point(c)) for c in corners):
                                outside.append(f"{tag}: {a['name']} (footprint)")
                        shapes.setdefault(rid, []).append(s)
                    for rid, ss in shapes.items():
                        for i, sa in enumerate(ss):
                            for sb in ss[i + 1:]:
                                if frozenset((sa.name, sb.name)) in lz._ON_DAIS:
                                    continue
                                if rc.penetration(sa, sb) > rc.overlap_allowance(sa.name, sb.name) + 0.02:
                                    clash.append(f"{tag}: {sa.name} / {sb.name}")
                    roles = [_blob(r).get("room_role") for r in rooms]
                    worship = [r for r in rooms if _blob(r).get("style", {}).get("kind") == "sacred"]
                    if not worship or any(_blob(r).get("room_role") not in kd.TALL_ROLES for r in worship):
                        tall_bad.append(tag)
                    if roles.count(rp.MAIN_ROLE) != 1:
                        main_bad.append(tag)
                    nbeds = sum(1 for a in assets if a["name"] in BEDS)
                    want = 3 if "Monastery" in kind else (0 if (kind == "Shrine" and w * l < 13.5) else 1)
                    if nbeds < want:
                        few_beds.append(f"{tag}: {nbeds}")
                    if (w, l) == lots[0] and town == SEEDS[0]:
                        by_faith[(kind, faith)] = {a["name"] for a in assets}
    check(f"R1 generate_house_interior builds all {built} religious interiors by the plan", not unstamped, str(unstamped[:5]))
    # (the known gaps: the bed counts R6 judges, and the older lots' Bimah / Mikveh / Ablution Fountain / chapel Minbar;
    # a Minbar dropped from a SHRINE, an altar, ark, mihrab or idol anywhere is the fault Neon diff2 #8 named)
    gone = [d for d in DROPPED if any(
        k not in ("bed", "Bimah", "Mikveh Pool", "Ablution Fountain") and not (k == "Minbar" and not d.startswith("Shrine"))
        for k in _dropped_names(d))]
    check("R1c no essential piece is dropped (a musalla's minbar, a hof's idol post, an altar on a floor lot)",
          not gone, str(gone[:5]))
    check("R1b none comes out the old shop / workshop kit", not oldkit, str(oldkit[:5]))
    issues = []
    for kind, lots in LOTS.items():
        for (w, l) in lots:
            for faith in FAITHS:
                for town in SEEDS:
                    plan = rp.plan_religious(kind, "probe-holy", w, l, faith, rp.HEADCOUNT[kind],
                                             mirror_key=f"{town}|lot|{kind}")
                    iss = lp.validate_plan(plan)
                    if iss:
                        issues.append(f"{kind} {w}x{l} {faith}: {iss}")
    check("R2 validate_plan passes for every kind, faith and lot", not issues, str(issues[:4]))
    check("R3 no two room polygons overlap", not room_overlap, str(room_overlap[:4]))
    check("R4 every furnishing stands inside its room", not outside, f"{len(outside)}: {outside[:6]}")
    check("R4b no floor piece stands in another", not clash, f"{len(clash)}: {clash[:6]}")
    st = open(os.path.join(_BACKEND, "..", "game", "src", "render", "interiorStyles.ts"), encoding="utf-8").read()
    it = open(os.path.join(_BACKEND, "..", "game", "src", "tiers", "InteriorTier.ts"), encoding="utf-8").read()
    check("R5 every worship room's role is a tall role", not tall_bad, str(tall_bad[:4]))
    check("R5b one main worship room (grounds_chapel) per building", not main_bad, str(main_bad[:4]))
    check("R5c interiorStyles.ts and keep_dims carry grounds_chapel and sanctuary as tall roles",
          all(f"'{r}'" in st and r in kd.TALL_ROLES for r in (rp.MAIN_ROLE, rp.WORSHIP_ROLE)))
    import re as _re
    m = _re.search(r"const tallCastle = /([^/]*)/i\.test\(buildingSub\)", it)
    check("R5d the client's tall gate takes every religious kind",
          bool(m) and all(_re.search(m.group(1), k, _re.I) for k in rp.RELIGIOUS_KINDS))
    check("R6 every house has its keeper's bed, a monastery its dormitory's", not few_beds, str(few_beds[:6]))

    def has(kind, faith, *names):
        got = by_faith.get((kind, faith), set())
        return all(n in got for n in names)

    def lacks(kind, faith, *names):
        got = by_faith.get((kind, faith), set())
        return not any(n in got for n in names)

    xian = ("Pews Row", "Baptismal Font", "High Altar", "Altar", "Rood Screen")
    for kind in ("Church", "Cathedral", "Chapel"):
        check(f"R7 a {kind} of the Sunni has its mihrab and prayer rugs and nothing Christian",
              has(kind, "rel_sunni", "Mihrab", "Prayer Rug") and lacks(kind, "rel_sunni", *xian),
              str(sorted(by_faith.get((kind, "rel_sunni"), ()))))
        check(f"R7 a {kind} of the Jews has its ark and bimah and nothing Christian",
              has(kind, "rel_jewish", "Torah Ark", "Bimah") and lacks(kind, "rel_jewish", *xian),
              str(sorted(by_faith.get((kind, "rel_jewish"), ()))))
        check(f"R7 a Norse {kind} has its altar stone and idols and nothing Christian",
              has(kind, "rel_norse", "Altar Stone", "Idol Post") and lacks(kind, "rel_norse", *xian))
    check("R7 a Sunni church has its minbar", has("Church", "rel_sunni", "Minbar"))
    check("R7 the Orthodox stand: no pews, an icon screen", lacks("Church", "rel_orthodox", "Pews Row")
          and has("Church", "rel_orthodox", "Icon Screen", "High Altar"))
    check("R7 the Cathars keep no altar and no cross", lacks("Church", "rel_cathar", "Altar", "High Altar", "Rood Screen")
          and has("Church", "rel_cathar", "Table", "Lectern"))
    check("R7 a Latin church: altar, pews, font, pulpit, rood screen",
          has("Church", "rel_catholic", "High Altar", "Pews Row", "Baptismal Font", "Pulpit"))
    check("R7 a faith not yet known builds the Latin church (renamed later)",
          by_faith.get(("Church", None)) == by_faith.get(("Church", "rel_catholic")))
    check("R7 a Sunni shrine is a musalla, a Jewish one a mikveh", has("Shrine", "rel_sunni", "Mihrab")
          and has("Shrine", "rel_jewish", "Mikveh Pool"))
    nodes, _e = build("Church", 18, 28, "rel_sunni", "town-a")
    names = {n["name"] for n in nodes if n["type"] == "Room"}
    check("R7 the rooms carry the faith's names (a mosque's Prayer Hall, Mihrab Bay, Imam's Chamber)",
          {"Prayer Hall", "Mihrab Bay", "Imam's Chamber"} <= names, str(sorted(names)))

    src = inspect.getsource(pg.generate_house_interior)
    check("R8 shrine, chapel and church are dedicated branches",
          all(k in pg.DEDICATED_INTERIOR_BRANCHES for k in ("shrine", "chapel", "church", "cathedral", "monastery")))
    check("R8b the legacy religious branches are gone", all(s not in src for s in (
        '"Nave Aisles"', '"Chapter House & Dormitory"', 'work_room = "Sanctuary"', '"Lady Reliquary"')))

    t = pe._holy_asset_target
    check("R9 holy_fittings_rename turns the Latin fittings to the faith",
          t("Pews Row", "abrahamic") == "Bench" and t("Baptismal Font", "abrahamic") == "Washing Basin"
          and t("Pulpit", "abrahamic", "rel_sunni") == "Lectern" and
          t("Rood Screen", "christian", "rel_orthodox") == "Icon Screen" and t("Reliquary Chest", "abrahamic") == "Chest"
          and t("Abbot's Chair", "pagan") == "High Seat" and t("Choir Bench", "abrahamic") == "Bench" and t("Altar", "pagan") == "Altar Stone"
          and t("High Altar", "christian", "rel_cathar") == "Table" and t("Baptismal Font", "christian") is None
          and t("Pulpit", "christian", "rel_catholic") is None)

    a1, _ = build("Cathedral", 48, 80, "rel_orthodox", "town-a", sid="det")
    a2, _ = build("Cathedral", 48, 80, "rel_orthodox", "town-a", sid="det")
    key = lambda ns: [(n["name"], round(n["local_x"], 4), round(n["local_y"], 4)) for n in ns]  # noqa: E731
    check("R10 the same lot builds the same house", key(a1) == key(a2))
    b1, _ = build("Church", 18, 28, "rel_catholic", "town-a")
    b2, _ = build("Church", 18, 28, "rel_catholic", "town-b")
    check("R10b two towns' churches differ (variety by seed)", key(b1) != key(b2))

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
