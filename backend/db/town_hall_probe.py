"""TOWN HALL PROBE (Living Towns, 2026-11-11): the reeve's hall on the POI interiors engine (db/town_hall_plan.py).

H1  the plan, pure, on every lot size the charter deals (and the odd ones an old layout has): it validates
    (landmark_plans.validate_plan), every room is reachable, each storey TILES the lot (no overlap, no gap: the
    exterior the settlement tier draws is the lot), the front door is the town's own (0, -l/2) and opens into the
    HALL; the rooms the design names stand (hall, counting room, kitchen, stairs; solar, guest chamber, clerks'
    chamber; a City Hall's second counting room and council chamber on a lot that holds them), the two stair rects
    are one, the guest chamber and the solar are `reserved`, a too-small lot is None (the old kit keeps it)
H2  the doors: the hall opens only into the counting room(s), the stairs and the kitchen, never through its dais
    wall; a private room (solar, guest chamber, clerks' chamber) is never a passage (one door)
H3  the furniture (emitted): the dais at the high end with the reeve's chair and table ON it, petitioners' benches,
    a hearth on an outer wall; the counting table, the chest and the rolls; the kitchen's hearth; a lord's bed in the
    guest chamber with a chest and a stool; a bed in the solar; a bed per clerk; every bed backed on a wall; no
    floor piece stands in a doorway's keep-out; no piece overlaps another (bar the dais's own); nothing essential
    missed; every room lit
H4  the dispatch: poi_generator.generate_house_interior builds a Town Hall / City Hall by the plan (every Room
    carries `hall_plan`), a Guildhall and a house still by the old kit, the front door edge at the lot's front middle
H5  on a world COPY: a town's Town Hall lot raised (materialize_single_lot): the street door opens into the Hall
    (the room move_engine.entrance_room_of stands the reeve's office hours and the sheriff's post in); the reeve's
    schedule finds the hall (schedule_model._reeve_hall); presence's common room is the Hall; the clerks are bedded
    in the Clerks' Chamber and never in the guest chamber or the solar; the shire finds any of its rooms
    (shire_session.hall_at_room) when the town is its county's; the raised hall's banners carry the town's arms
H6  each town its own hall (2026-11-11): one town's hall is the same every time; twelve towns on one lot differ in the
    filler rooms' order, the hearth wall and the dais style (a City Hall's include the aldermen's benches); every
    banner carries its town's arms; a poor town's hall has fewer pieces than a middling one's, a rich one's the most,
    a poor one hangs no tapestry; every style and wealth keeps the dais, chair, table, hearth and benches

Headless, deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_hall_probe
"""
import json
import math
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import landmark_zones as lz  # noqa: E402
from db import room_catalog as rc  # noqa: E402
from db import town_hall_plan as th  # noqa: E402
from db.castle_grammar import doors as castle_doors  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


# (w, l): the charter's Town Hall lots (15-25 x 25-45), its City Hall lots (25-40 x 40-70), the testbed's odd ones,
# and the small lots venue_probe's regression hash builds
LOTS = [(9, 14), (12, 18), (15, 25), (16, 29), (18, 32), (20, 37), (25, 40), (25, 45), (30, 43), (32, 60),
        (40, 70), (55, 53), (26, 40)]
KEYS = ("lot|1.0|2.0", "lot|236.0|478.0", "lot|801.3|1033.2", "lot|5.5|9.1")
PRIVATE = ("solar", "guest", "clerks")
# flat on a wall by the wall ledger (put_hung), never a floor piece
HANGINGS = ("Banner", "Tapestry")


def _what(plan):
    return {r["key"]: r["what"] for r in plan["rooms"]}


def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def h1_h2():
    bad1, bad2, missing, seen = [], [], [], 0
    for kind in th.HALL_KINDS:
        for w, l in LOTS:
            for mk in KEYS:
                plan = th.plan_town_hall(kind, "probe", w, l, 2, mirror_key=mk)
                tag = f"{kind} {w}x{l} {mk}"
                if plan is None:
                    bad1.append(f"{tag}: no plan")
                    continue
                seen += 1
                issues = lp.validate_plan(plan)
                if issues or plan.get("unreachable"):
                    bad1.append(f"{tag}: {issues} {plan.get('unreachable')}")
                for z in (0, 1):
                    rs = [r for r in plan["rooms"] if r["z"] == z]
                    tot = sum(_area(r["rect"]) for r in rs)
                    if abs(tot - w * l) > 1e-3:
                        bad1.append(f"{tag}: storey {z} covers {tot:.2f} of {w * l}")
                    for r in rs:
                        x1, y1, x2, y2 = r["rect"]
                        if x1 < -w / 2 - 1e-6 or x2 > w / 2 + 1e-6 or y1 < -l / 2 - 1e-6 or y2 > l / 2 + 1e-6:
                            bad1.append(f"{tag}: {r['key']} outside the lot")
                ent = plan["entrance"]
                what = _what(plan)
                if what.get(ent["room"]) != "hall" or abs(ent["x"]) > 1e-6 or abs(ent["y"] + l / 2.0) > 1e-6:
                    bad1.append(f"{tag}: entrance {ent}")
                hall = next(r for r in plan["rooms"] if r["key"] == "hall")
                hx1, _hy1, hx2, hy2 = hall["rect"]
                if not (hx1 + 1.2 <= 0.0 <= hx2 - 1.2):
                    bad1.append(f"{tag}: the front door is {min(-hx1, hx2):.2f} m from the hall's side wall")
                need = {"hall", "counting", "kitchen", "stairs", "solar", "guest", "clerks"}
                if kind == "City Hall" and w >= 15 and l >= 25:
                    need |= {"counting2", "council"}
                have = set(what.values())
                if need - have:
                    missing.append(f"{tag}: {sorted(need - have)}")
                stairs = [r for r in plan["rooms"] if r["what"] == "stairs"]
                if len(stairs) != 2 or stairs[0]["rect"] != stairs[1]["rect"]:
                    bad1.append(f"{tag}: the stairs {[s['rect'] for s in stairs]}")
                for r in plan["rooms"]:
                    if r["what"] in ("guest", "solar") and not r.get("reserved"):
                        bad1.append(f"{tag}: {r['key']} not reserved")
                    if r["what"] not in ("guest", "solar") and r.get("reserved"):
                        bad1.append(f"{tag}: {r['key']} reserved")
                # ---- H2 the doors --------------------------------------------------------------
                deg = {}
                for a, b in plan["links"]:
                    deg[a] = deg.get(a, 0) + 1
                    deg[b] = deg.get(b, 0) + 1
                    if "hall" in (a, b):
                        other = b if a == "hall" else a
                        if what[other] not in ("counting", "counting2", "stairs", "kitchen"):
                            bad2.append(f"{tag}: the hall opens into {other}")
                        e = lp._shared_edge(hall["rect"], next(r for r in plan["rooms"] if r["key"] == other)["rect"])
                        if e is not None and abs(e[1] - hy2) < 1e-6:
                            bad2.append(f"{tag}: a door through the dais wall into {other}")
                for r in plan["rooms"]:
                    if r["what"] in PRIVATE and deg.get(r["key"], 0) != 1:
                        bad2.append(f"{tag}: {r['key']} has {deg.get(r['key'], 0)} doors")
    check(f"H1 every hall plan ({seen}) validates, tiles its lot and opens its street door into the hall at (0, -l/2)",
          not bad1 and seen == 2 * len(LOTS) * len(KEYS), "; ".join(bad1[:4]))
    check("H1 every room the design names stands (a City Hall's second counting room and council chamber too)",
          not missing, "; ".join(missing[:4]))
    check("H1 a lot too small for a hall keeps the old kit (None)",
          th.plan_town_hall("Town Hall", "p", 8.0, 20.0) is None and th.plan_town_hall("Town Hall", "p", 12.0, 10.0) is None)
    mirrors = {th.plan_town_hall("Town Hall", "p", 16, 29, 2, mirror_key=mk)["mirrored"] for mk in KEYS}
    check("H1 the mirror is keyed on the lot: both hands occur, the same lot is always the same hand",
          mirrors == {True, False} and th.plan_town_hall("Town Hall", "a", 16, 29, 2, mirror_key=KEYS[1])["mirrored"]
          == th.plan_town_hall("Town Hall", "b", 16, 29, 2, mirror_key=KEYS[1])["mirrored"], str(mirrors))
    check("H2 the hall opens only into the counting room(s), the stairs and the kitchen, never through its dais wall; "
          "the solar, the guest chamber and the clerks' chamber are never a passage", not bad2, "; ".join(bad2[:4]))


def _door_boxes(plan, room):
    by = {r["key"]: r for r in plan["rooms"]}
    out = []
    pts = []
    for a, b in plan["links"]:
        if room["key"] not in (a, b):
            continue
        o = by[b if a == room["key"] else a]
        if o["z"] != room["z"]:
            continue
        e = lp._shared_edge(room["rect"], o["rect"])
        if e:
            pts.append((e[0], e[1]))
    if plan["entrance"]["room"] == room["key"]:
        pts.append((plan["entrance"]["x"], plan["entrance"]["y"]))
    x1, y1, x2, y2 = room["rect"]
    for x, y in pts:
        d = {"S": abs(y - y1), "N": abs(y - y2), "W": abs(x - x1), "E": abs(x - x2)}
        side = min(d, key=d.get)
        nx, ny = lz.FRAME[side][1]
        hw = castle_doors.half_w("normal") + lz.DOOR_KEEPOUT_MARGIN
        out.append(rc.keepout_box(x, y, nx, ny, hw, castle_doors.clear_r("normal"),
                                  opening_hw=castle_doors.half_w("normal")))
    return out


def h3():
    bad, beds_bad, door_bad, overlap_bad, ess, dark = [], [], [], [], [], []
    for kind in th.HALL_KINDS:
        for w, l in LOTS[2:]:
            for mk in KEYS[:2]:
                tag = f"{kind} {w}x{l} {mk}"
                plan = th.plan_town_hall(kind, "probe", w, l, 2, mirror_key=mk)
                by = {r["key"]: r for r in plan["rooms"]}
                ent = plan["entrance"]
                doors = {r["key"]: [] for r in plan["rooms"]}
                for a, b in plan["links"]:
                    if by[a]["z"] != by[b]["z"]:
                        continue
                    e = lp._shared_edge(by[a]["rect"], by[b]["rect"])
                    doors[a].append((e[0], e[1], "normal"))
                    doors[b].append((e[0], e[1], "normal"))
                doors[ent["room"]].append((ent["x"], ent["y"], "normal"))
                for r in plan["rooms"]:
                    fr = lz.furnish(r, plan["rooms"], ent, doors[r["key"]], f"probe|{r['key']}",
                                    wealth="rich" if kind == "City Hall" else "middling",
                                    light_name=lp._light_name(r))
                    names = [p["name"] for p in fr["pieces"]]
                    what = r["what"]
                    if fr["essential"]:
                        ess.append(f"{tag} {r['key']}: {fr['essential']}")
                    if not any(lp._LIGHTABLE.search(n) for n in names):
                        dark.append(f"{tag} {r['key']}")
                    floor = [p for p in fr["pieces"] if not p["hang"] and p["name"] not in lz.WALL_FLAT and p["name"] not in HANGINGS
                             and p["name"] not in rc._WALL_HUNG]
                    shapes = [lz.foot(p["name"], p["x"], p["y"], p["facing"]) for p in floor]
                    for i, s in enumerate(shapes):
                        for t in shapes[i + 1:]:
                            if frozenset((s.name, t.name)) in lz._ON_DAIS:
                                continue
                            if rc.penetration(s, t) > rc.overlap_allowance(s.name, t.name) + 1e-6:
                                overlap_bad.append(f"{tag} {r['key']}: {s.name} x {t.name}")
                        for k in _door_boxes(plan, r):
                            if rc.door_blocks(s, k):
                                door_bad.append(f"{tag} {r['key']}: {s.name} in a doorway")
                    if what == "hall":
                        need = {"Dais", "Chair", "Table", "Hearth", "Bench"}
                        if need - set(names):
                            bad.append(f"{tag} hall lacks {sorted(need - set(names))}")
                        dais = next((p for p in floor if p["name"] == "Dais"), None)
                        if dais is not None:
                            ds = lz.foot("Dais", dais["x"], dais["y"], dais["facing"])
                            for nm in ("Chair", "Table"):
                                on = [p for p in floor if p["name"] == nm
                                      and rc.penetration(lz.foot(nm, p["x"], p["y"], p["facing"]), ds) > 0.2]
                                if not on:
                                    bad.append(f"{tag}: no {nm} on the dais")
                            x1, y1, x2, y2 = r["rect"]
                            if abs(dais["y"] - y2) > 1.4:
                                bad.append(f"{tag}: the dais stands {y2 - dais['y']:.2f} m off the high end")
                        if names.count("Bench") < 2:
                            bad.append(f"{tag}: {names.count('Bench')} benches")
                        hearth = next((p for p in floor if p["name"] == "Hearth"), None)
                        if hearth is not None:
                            side = min(("S", "N", "W", "E"), key=lambda s, h=hearth: abs(
                                {"S": h["y"] - r["rect"][1], "N": r["rect"][3] - h["y"],
                                 "W": h["x"] - r["rect"][0], "E": r["rect"][2] - h["x"]}[s]))
                            kinds = {k for a, b, k in fr["wall_kinds"][side]
                                     if a - 1e-6 <= (hearth["x"] if side in ("S", "N") else hearth["y"]) <= b + 1e-6}
                            if kinds != {"exterior"}:
                                bad.append(f"{tag}: the hall's hearth on a {kinds} wall")
                    elif what in ("counting", "counting2"):
                        if {"Counting Table", "Chest", "Shelf"} - set(names):
                            bad.append(f"{tag} {r['key']} lacks {sorted({'Counting Table', 'Chest', 'Shelf'} - set(names))}")
                    elif what == "kitchen":
                        if "Hearth" not in names:
                            bad.append(f"{tag}: the kitchen has no hearth")
                    elif what == "guest":
                        if {"Lord's Bed", "Chest", "Stool"} - set(names):
                            bad.append(f"{tag}: the guest chamber lacks {sorted({'Lord' + chr(39) + 's Bed', 'Chest', 'Stool'} - set(names))}")
                    elif what == "solar":
                        if "Bed" not in names:
                            bad.append(f"{tag}: the solar has no bed")
                    elif what == "clerks":
                        if names.count("Bed") != 2:
                            bad.append(f"{tag}: {names.count('Bed')} beds for the two clerks")
                    for p in floor:
                        if p["name"] in ("Bed", "Lord's Bed"):
                            s = lz.foot(p["name"], p["x"], p["y"], p["facing"])
                            room = lz._Room(r, plan["rooms"], ent, doors[r["key"]], "x")
                            gap = room.backed_gap(s)
                            if gap is None or gap > rc.WALL_CLEAR + 0.1:
                                beds_bad.append(f"{tag} {r['key']}: a {p['name']} {gap} off its wall")
    check("H3 the hall: the dais at the high end with the reeve's chair and table ON it, benches, its hearth on an "
          "outer wall; the counting rooms, the kitchen, the guest chamber, the solar and the clerks' beds",
          not bad, "; ".join(bad[:4]))
    check("H3 every bed stands backed on a wall", not beds_bad, "; ".join(beds_bad[:3]))
    check("H3 no floor piece stands in a doorway's keep-out", not door_bad, "; ".join(door_bad[:3]))
    check("H3 no two pieces overlap (bar the chair and the table on the dais)", not overlap_bad,
          "; ".join(overlap_bad[:3]))
    check("H3 nothing essential is missed (the dais, a hearth, a table, a bed)", not ess, "; ".join(ess[:3]))
    check("H3 every room has a light", not dark, "; ".join(dark[:3]))


def h4():
    from db import poi_generator as pg
    for sub in th.HALL_KINDS:
        nodes, edges = [], []
        pg.generate_house_interior(nodes, edges, "probe-hall", sub, 100.0, 200.0, 16.0, 29.0, 30.0, 0.0, "probe-town")
        rooms = [n for n in nodes if n["type"] == "Room"]
        names = {n["name"] for n in rooms}
        front = [e for e in edges if e["type"] == "CONNECTS_TO" and e["from"] == "probe-town"]
        ok_front = False
        if len(front) == 1:
            (fx, fy), = json.loads(front[0]["path"])
            th_ = math.radians(30.0)
            ex, ey = 100.0 + 14.5 * math.sin(th_), 200.0 - 14.5 * math.cos(th_)
            ent_room = next(n for n in rooms if n["id"] == front[0]["to"])
            ok_front = abs(fx - ex) < 1e-6 and abs(fy - ey) < 1e-6 and ent_room["name"] == "Hall"
        check(f"H4 generate_house_interior builds a {sub} by the plan (Hall, Counting Room, Solar, Guest Chamber; "
              "every room `hall_plan`), its street door at the lot's front middle into the Hall",
              all((n.get("blob") or {}).get("hall_plan") == th.HALL_PLAN_VERSION for n in rooms)
              and {"Hall", "Counting Room", "Kitchen", "Solar", "Guest Chamber", "Clerks' Chamber"} <= names
              and "Registry Hall" not in names and ok_front, f"{sorted(names)[:8]} front={front[:1]}")
    for sub in ("Guildhall", "Big House"):
        nodes, edges = [], []
        pg.generate_house_interior(nodes, edges, "probe-other", sub, 100.0, 200.0, 16.0, 29.0, 30.0, 0.0, "probe-town")
        rooms = [n for n in nodes if n["type"] == "Room"]
        check(f"H4 a {sub} keeps the old kit", rooms and not any((n.get("blob") or {}).get("hall_plan") for n in rooms))


TOWNS = tuple(f"loc_probe_town_{i:02d}" for i in range(12))


def _hall_names(nodes):
    rooms = {n["id"]: n["name"] for n in nodes if n["type"] == "Room"}
    return [n["name"] for n in nodes if n["type"] == "AssetPoint" and rooms.get(n["id"].rsplit("_a", 1)[0]) == "Hall"]


def h6():
    """EACH TOWN ITS OWN HALL (town hall variety, 2026-11-11): stable per town, different across towns, the town's
    arms on every banner, a poor town's hall plainer than a rich one's."""
    # stable: one town, one lot, built twice (and the plan's own picks the same)
    a = th.plan_town_hall("Town Hall", "s1", 16, 29, 2, mirror_key=KEYS[1], town_key=TOWNS[0], wealth="middling")
    b = th.plan_town_hall("Town Hall", "s2", 16, 29, 2, mirror_key=KEYS[1], town_key=TOWNS[0], wealth="middling")
    same = (a["variety"] == b["variety"] and [(r["key"], r["what"], r["zones"]) for r in a["rooms"]]
            == [(r["key"], r["what"], r["zones"]) for r in b["rooms"]])
    n1, n2 = [], []
    th.emit(n1, [], "probe-hall-1", "Town Hall", 100.0, 200.0, 16.0, 29.0, 0.0, 0.0, TOWNS[0], wealth="middling")
    # (a second raise mints a new structure id: the hall must not change with it -- look bench round 2 caught the
    # store rooms' scatter keyed on the id)
    th.emit(n2, [], "probe-hall-2", "Town Hall", 100.0, 200.0, 16.0, 29.0, 0.0, 0.0, TOWNS[0], wealth="middling")
    pieces = lambda ns: [(n["name"], round(n["local_x"], 4), round(n["local_y"], 4)) for n in ns  # noqa: E731
                         if n["type"] == "AssetPoint"]
    check("H6 one town's hall is the same hall every time it is planned and emitted (stable, never a fresh draw)",
          same and pieces(n1) == pieces(n2), f"{a['variety']} vs {b['variety']}")
    # differs: the same lot in twelve towns
    fills, hearths, styles, layouts = set(), set(), set(), set()
    for t in TOWNS:
        for tier in th.WEALTH_TIERS:
            p = th.plan_town_hall("Town Hall", "s", 18, 32, 2, mirror_key=KEYS[1], town_key=t, wealth=tier)
            v = p["variety"]
            fills.add(v["ground_fill"])
            hearths.add(v["hearth"])
            styles.add(v["dais"])
            layouts.add(tuple(sorted((r["key"], r["what"]) for r in p["rooms"])))
    check("H6 two towns' halls on the same lot differ: the filler rooms' order, the hearth wall, the dais style",
          len(fills) >= 4 and len(hearths) >= 2 and len(styles) >= 3 and len(layouts) >= 2,
          f"fills {len(fills)} hearths {sorted(hearths)} styles {sorted(styles)} layouts {len(layouts)}")
    cstyles = {th.plan_town_hall("City Hall", "s", 25, 40, 2, mirror_key=KEYS[1], town_key=t, wealth="rich")
               ["variety"]["dais"] for t in TOWNS}
    check("H6 a City Hall's dais styles include the aldermen's benches", "dais_aldermen" in cstyles, str(cstyles))
    # the arms: every banner of the hall carries its town
    bad = []
    for kind in th.HALL_KINDS:
        for t in TOWNS[:4]:
            ns = []
            th.emit(ns, [], f"probe-{t}", kind, 100.0, 200.0, 25.0, 40.0, 0.0, 0.0, t, wealth="rich")
            bans = [n for n in ns if n["type"] == "AssetPoint" and n["name"] == "Banner"]
            if not bans or any((n.get("blob") or {}).get("arms") != t for n in bans):
                bad.append(f"{kind} {t}: {[(n.get('blob') or {}).get('arms') for n in bans]}")
    check("H6 every banner of a hall carries its town's arms (the AssetPoint blob's `arms` = the settlement id)",
          not bad, "; ".join(bad[:3]))
    import world_api
    src = open(world_api.__file__, encoding="utf-8").read()
    check("H6 world_api serves a prop's `arms` beside its scale and tint", 'out["arms"] = blob["arms"]' in src)
    # poor < rich; a poor hall hangs nothing but its banner; every style stands (nothing essential missed)
    worse, hung, ess, bare = [], [], [], []
    for kind, w, l in (("Town Hall", 16, 29), ("Town Hall", 20, 37), ("City Hall", 25, 40), ("Town Hall", 55, 53)):
        for t in TOWNS:
            counts = {}
            for tier in th.WEALTH_TIERS:
                ns = []
                made = th.emit(ns, [], f"probe-{t}", kind, 100.0, 200.0, float(w), float(l), 0.0, 0.0, t, wealth=tier)
                names = _hall_names(ns)
                counts[tier] = len(names)
                if made["essential"]:
                    ess.append(f"{kind} {w}x{l} {t} {tier}: {made['essential']}")
                if {"Dais", "Chair", "Table", "Hearth"} - set(names) or names.count("Bench") < 2:
                    bare.append(f"{kind} {w}x{l} {t} {tier}: {sorted(set(names))}")
                if tier == "poor" and "Tapestry" in names:
                    hung.append(f"{kind} {w}x{l} {t}")
            if not counts["poor"] < counts["middling"] <= counts["rich"]:
                worse.append(f"{kind} {w}x{l} {t}: {counts}")
    check("H6 a poor town's hall has less furniture than a middling one's, a rich one's the most", not worse,
          "; ".join(worse[:3]))
    check("H6 a poor town's hall hangs no tapestry", not hung, "; ".join(hung[:3]))
    check("H6 every town's hall, any style and any wealth, keeps its dais, chair, table, hearth and benches",
          not ess and not bare, "; ".join((ess + bare)[:3]))
    check("H6 the wealth tier reads the county's wealth figure (an old world's bare wealth_mult of 1 is middling)",
          th.wealth_tier(0.8) == "poor" and th.wealth_tier(1.0) == "poor" and th.wealth_tier(1.5) == "middling"
          and th.wealth_tier(2.5) == "rich" and th.wealth_tier(1.0, from_mult=True) == "middling"
          and th.wealth_tier(None) == "middling")


def h5(conn):
    from db import generate_on_demand as gd
    from db import schedule_model as sm
    from db import shire_session as ss
    from db import clergy_gen
    from db import sleep_assign
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    # a Town whose hall is not yet raised (in id order), with a layout lot for it
    towns = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id")
    pick = None
    for sid, blob in towns:
        try:
            kind = (json.loads(blob or "{}") or {}).get("kind")
        except ValueError:
            kind = None
        if kind != "Town":
            continue
        if clergy_gen._structures_of(conn, sid).get("Town Hall"):
            continue
        lay, _ = gd.ensure_layout_geometry(conn, sid)
        idx = next((i for i, b in enumerate(lay.get("buildings") or []) if b.get("name") == "Town Hall"), None)
        if idx is not None:
            pick = (sid, idx)
            break
        if pick is None and sid == towns[-1][0]:
            break
    if pick is None:
        print("SKIP: no town with an unraised Town Hall lot on this world")
        check("H5 a town with an unraised Town Hall lot", False, "none found")
        return
    sett, idx = pick
    hall_id, made = gd.materialize_single_lot(conn, sett, idx)
    check("H5 the Town Hall lot is raised", bool(hall_id) and made)
    rms = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
               "RETURN r.id, r.name, r.z_level, r.blob ORDER BY r.id", {"b": hall_id})
    by_name = {}
    for rid, name, z, blob in rms:
        by_name.setdefault(name, []).append((rid, z, json.loads(blob or "{}")))
    check("H5 it is built by the plan (Hall, Counting Room, Kitchen, Solar, Guest Chamber, Clerks' Chamber)",
          {"Hall", "Counting Room", "Kitchen", "Solar", "Guest Chamber", "Clerks' Chamber"} <= set(by_name)
          and all(b.get("hall_plan") for _r, _z, b in sum(by_name.values(), [])), str(sorted(by_name)))
    # the street door (move_engine.entrance_room_of's query, verbatim)
    ent = rows("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}), "
               "(p)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s) "
               "WHERE NOT p.type IN $interior AND r.type = 'Room' "
               "RETURN DISTINCT r.id ORDER BY r.id LIMIT 1",
               {"id": hall_id, "interior": ["Structure", "Room", "Window", "AssetPoint"]})
    hall_room = by_name.get("Hall", [[None]])[0][0]
    check("H5 the street door opens into the Hall (where the reeve's office hours and the sheriff's post stand them)",
          bool(ent) and ent[0][0] == hall_room, f"{ent} vs {hall_room}")
    import move_engine
    try:
        move_engine.configure(conn, lambda: {})
        er = move_engine.entrance_room_of(hall_id)
    except Exception as exc:
        er = f"error {exc}"
    check("H5 move_engine.entrance_room_of(the hall) is the Hall", er == hall_room, str(er))
    node = sm._reeve_hall(conn, {"id": sett}, {"id": "home"})
    check("H5 the reeve's schedule finds the hall (schedule_model._reeve_hall)", (node or {}).get("id") == hall_id,
          str(node))
    bans = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                "WHERE a.type = 'AssetPoint' AND a.name = 'Banner' RETURN a.id, a.blob ORDER BY a.id", {"b": hall_id})
    arms = [(json.loads(bl or "{}") or {}).get("arms") for _a, bl in bans]
    check("H5 the raised hall's banners carry the town's arms (its settlement id)",
          bool(arms) and all(x == sett for x in arms), str(arms))
    hall_rows = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                     "WHERE r.name = 'Hall' AND a.type = 'AssetPoint' RETURN a.name ORDER BY a.id", {"b": hall_id})
    tier = th.town_wealth(conn, sett)
    check("H5 the town's wealth tier is read from the world (town_wealth)", tier in th.WEALTH_TIERS, str(tier))
    if tier == "poor":
        check("H5 a poor town's raised hall hangs no tapestry", "Tapestry" not in [r[0] for r in hall_rows])
    common = [rid for rid, _z, b in sum(by_name.values(), []) if b.get("room_role") == "hall"]
    check("H5 presence's common room (the one `hall`-role room) is the Hall", common == [hall_room], str(common))
    guest = {rid for rid, _z, b in by_name.get("Guest Chamber", [])}
    solar = {rid for rid, _z, b in by_name.get("Solar", [])}
    clerks_room = {rid for rid, _z, b in by_name.get("Clerks' Chamber", [])}
    check("H5 the guest chamber and the solar are reserved",
          all(b.get("reserved") for n in ("Guest Chamber", "Solar") for _r, _z, b in by_name.get(n, [])))
    beds = sleep_assign._bedrooms(conn, hall_id)
    check("H5 sleep_assign deals beds only outside the guest chamber and the solar (the clerks' chamber's)",
          beds and not (set(beds) & (guest | solar)) and set(beds) & clerks_room, str(sorted(set(beds))))
    staff = rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) RETURN c.id ORDER BY c.id", {"b": hall_id})
    try:
        sleep_assign.ensure_sleep_assignments(conn, hall_id)
    except Exception as exc:
        print(f"  (ensure_sleep_assignments: {exc})")
    bedded = rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}), (c)-[:SLEEPS_AT]->(r:LocationNode) "
                  "RETURN c.id, r.id ORDER BY c.id", {"b": hall_id})
    rooms_of = {r for _c, r in bedded}
    check("H5 the hall's staff (its clerks) sleep in the Clerks' Chamber, never in the guest chamber or the solar",
          staff and not (rooms_of & (guest | solar)), f"staff {len(staff)} rooms {sorted(rooms_of)}")
    # the shire: any room of the county town's hall is the hall (a county whose town is this settlement)
    county = clergy_gen._county_above(conn, sett)
    town = clergy_gen._county_town(conn, county) if county else None
    if town and town[0] == sett:
        got = ss.hall_at_room(conn, by_name["Counting Room"][0][0])
        check("H5 the shire finds the hall from any of its rooms (shire_session.hall_at_room)",
              bool(got) and got.get("structure_id") == hall_id, str(got))
    else:
        hall = ss.hall_of(conn, county) if county else None
        check("H5 the shire's hall_of names the county town's hall, not this town's",
              hall is None or hall.get("settlement_id") != sett, str(hall))


def main():
    h1_h2()
    h3()
    h4()
    h6()
    work = tempfile.mkdtemp(prefix="town_hall_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "town_hall_probe"))
            ph.assert_single_identity()
            h5(conn)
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
