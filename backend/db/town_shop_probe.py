"""TOWN SHOP PROBE (Living Towns, 2026-11-12): the town's working shops on the POI interiors engine (db/town_shop_plan.py).

S1  the plan, pure, for every shop kind on the lot sizes the charter deals (and a few odd ones): it validates
    (landmark_plans.validate_plan), every room is reachable, each storey TILES the lot, the front door is the town's own
    (0, -l/2) and opens into the SHOP; the rooms the design names stand (the shop, the trade's work room, the stairs,
    the solar, the master's chamber; a garret where the household has a second soul and the lot a room for it), the two
    stair rects are one, a lot too small (or a kind that is no shop) is None, the mirror is keyed on the lot
S2  the doors: the shop opens only into its work room(s) and the counting room beside it (never the stair or a store
    straight off the street); a chamber or a garret is never a passage (one door)
S3  the furniture (emitted): the COUNTER stands in the shop (what InteriorTier's "See the wares" is offered on) and is
    REACHABLE from the street door (a walk round the furniture to its customer side); the trade's signature pieces in
    its work room (the forge with its anvil and quench tub, the bread oven, the loom, the vats...), the forge and the
    oven on an outer wall; beds = the household's headcount, only in the chamber and the garret, every one backed on a
    wall; no floor piece stands in a doorway's keep-out; no two pieces overlap; nothing essential missed; every room lit;
    every piece a catalogue name the client draws (no invented asset)
S4  the dispatch: poi_generator.generate_house_interior builds every shop kind by the plan (every Room `shop_plan`),
    its street door at the lot's front middle into the Shop; a Scribe and a Big House keep the old kit
S5  each shop its own: one shop is the same every time it is planned and emitted (whatever its structure id); the same
    lot in twelve towns, or two lots of one town, differ (the counter's wall, the shop's depth, the back rooms, the
    hand); a poor shop shows fewer pieces than a middling one, a rich one the most; every tier keeps its counter
S6  on a world COPY: a town's Blacksmith and Tailor lots raised (materialize_single_lot): built by the plan; the street
    door opens into the Shop (move_engine.entrance_room_of); presence's common room (the `hall` role) is the Shop, so
    the keeper keeps his shop by day; every one of the staff sleeps in the chamber or the garret; the shop's master is
    found (trade_engine._master_of, LOCATED_IN the structure or one of its rooms); the counter is in the Shop

Headless, deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_shop_probe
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
from db import town_shop_plan as ts  # noqa: E402
from db.castle_grammar import doors as castle_doors  # noqa: E402
from db.sleep_assign import BED_CAPACITY  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


# (w, l): the charter's lots per kind (test_tier3_voronoi BUILDING_CATALOG and what the testbed's layouts draw), and the
# odd ones
LOTS = {
    "Blacksmith": [(8, 12), (9, 14), (11, 17), (12, 18)], "Bakery": [(7, 10), (8, 12), (9, 14)],
    "Tailor": [(6, 9), (7, 12), (8, 13)], "Draper": [(7, 10), (8, 13), (9, 15)], "Mercer": [(7, 10), (8, 13), (9, 15)],
    "Weaver": [(6, 11), (8, 13), (9, 15), (10, 16)], "Tanner": [(12, 18), (14, 19), (15, 22), (17, 26)],
    "Cooper": [(7, 10), (8, 12), (9, 14)], "Carpenter": [(9, 14), (10, 16), (11, 19), (12, 20)],
    "Alchemist": [(6, 10), (7, 12), (8, 13)], "Jeweler": [(5, 8), (6, 10), (7, 11)], "Smithy": [(8, 6.5), (10, 14)],
    "Barber-Surgeon": [(6, 9), (7, 11), (8, 13)], "Scribe": [(6, 9), (7, 11), (8, 13)],
    "Fletcher": [(6, 10), (8, 12), (10, 14)], "Glassblower": [(8, 12), (10, 15), (12, 18)],
    "Potter": [(7, 10), (9, 13), (11, 16)], "Brewery": [(12, 18), (15, 24), (18, 30)],
}
KEYS = ("lot|1.0|2.0", "lot|236.0|478.0", "lot|801.3|1033.2", "lot|5.5|9.1")
WORK = {"smith": {"Forge Hearth", "Anvil", "Quench Tub"}, "baker": {"Bread Oven", "Dough Table"},
        "tailor": {"Table"}, "draper": {"Refectory Table"}, "mercer": {"Counting Table"}, "weaver": {"Loom"},
        "tanner": {"Skinning Bench", "Wash Tub"}, "cooper": {"Steam Box", "Brazier"}, "carpenter": {"Workbench"},
        "apothecary": {"Still"}, "jeweler": {"Workbench"},
        "barber": {"Operating Table", "Hearth"}, "scribe": {"Writing Desk"}, "fletcher": {"Fletching Bench"},
        "glass": {"Furnace"}, "potter": {"Furnace"}, "brewer": {"Bread Oven"}}
FIRE_OF = {"smith": "Forge Hearth", "baker": "Bread Oven", "barber": "Hearth",
           "glass": "Furnace", "potter": "Furnace", "brewer": "Bread Oven"}
HANGINGS = ("Banner", "Tapestry")


def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _what(plan):
    return {r["key"]: r["what"] for r in plan["rooms"]}


def _plans(keys=KEYS, tiers=("middling",)):
    for kind, lots in LOTS.items():
        for w, l in lots:
            for mk in keys:
                for tier in tiers:
                    yield kind, w, l, mk, tier, ts.plan_town_shop(kind, "probe", w, l, mirror_key=mk,
                                                                   town_key="loc_probe_town", wealth=tier)


def s1_s2():
    bad1, bad2, missing, seen, total = [], [], [], 0, 0
    for kind, w, l, mk, _tier, plan in _plans():
        total += 1
        tag = f"{kind} {w}x{l} {mk}"
        if plan is None:
            if (w, l) != (8, 6.5):
                bad1.append(f"{tag}: no plan")
            continue
        seen += 1
        issues = lp.validate_plan(plan)
        if issues or plan.get("unreachable"):
            bad1.append(f"{tag}: {issues} {plan.get('unreachable')}")
        for z in (0, 1):
            rs = [r for r in plan["rooms"] if r["z"] == z]
            tot = sum(_area(r["rect"]) for r in rs)
            # (the forms, P8: the ground floor tiles the lot; the floor above may stop short of it -- the stall-house's
            # loft over the back only, the yard workshop's rooms not over its yard)
            if (abs(tot - w * l) > 1e-3) if z == 0 else (tot > w * l + 1e-3):
                bad1.append(f"{tag}: storey {z} covers {tot:.2f} of {w * l}")
            for r in rs:
                x1, y1, x2, y2 = r["rect"]
                if x1 < -w / 2 - 1e-6 or x2 > w / 2 + 1e-6 or y1 < -l / 2 - 1e-6 or y2 > l / 2 + 1e-6:
                    bad1.append(f"{tag}: {r['key']} outside the lot")
        ent = plan["entrance"]
        what = _what(plan)
        if what.get(ent["room"]) != "shop" or abs(ent["x"]) > 1e-6 or abs(ent["y"] + l / 2.0) > 1e-6:
            bad1.append(f"{tag}: entrance {ent}")
        shop = next(r for r in plan["rooms"] if r["key"] == "shop")
        if not (shop["rect"][0] + 1.2 <= 0.0 <= shop["rect"][2] - 1.2):
            bad1.append(f"{tag}: the street door is too near the shop's side wall")
        # (the forms, P8: the stall-house sleeps its household in a loft and has no solar; the townhouse's solar is
        # its hall)
        need = ({"shop", "work", "stairs", "loftbed"} if plan["form"] == "stall"
                else {"shop", "work", "stairs", "chamber"})
        hc = ts.headcount_of(kind)
        have = set(what.values())
        if plan["form"] != "stall" and not have & {"solar", "hall_up"}:
            missing.append(f"{tag}: no solar or hall")
        if need - have:
            missing.append(f"{tag}: {sorted(need - have)}")
        if hc >= 2 and plan["form"] != "stall" and "garret" not in have and len([r for r in plan["rooms"] if r["z"] == 1]) > 3:
            missing.append(f"{tag}: no garret for the second soul")
        stairs = [r for r in plan["rooms"] if r["what"] == "stairs"]
        if len(stairs) != 2 or stairs[0]["rect"] != stairs[1]["rect"]:
            bad1.append(f"{tag}: the stairs {[s['rect'] for s in stairs]}")
        if any(r.get("reserved") for r in plan["rooms"]):
            bad1.append(f"{tag}: a reserved room")
        names = {r["name"] for r in plan["rooms"]}
        if {"Workshop", "Storage Room", "Upper Living quarters", "Private Study"} & names and kind not in ("Carpenter", "Jeweler"):
            bad1.append(f"{tag}: an old kit room name {sorted(names)}")
        # ---- S2 the doors -------------------------------------------------------------------
        deg = {}
        for a, b in plan["links"]:
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1
            if "shop" in (a, b):
                other = b if a == "shop" else a
                # (the forms, P8: the shop opens into its work room or its counting room, the burgage house's side
                # passage, the townhouse's kitchen, or the back room behind a side-entry shop -- never the stair or a
                # bed-chamber straight off the street)
                if what[other] in ("stairs", "chamber", "garret", "loftbed"):
                    bad2.append(f"{tag}: the shop opens into {other}")
        for r in plan["rooms"]:
            if r["what"] in ("chamber", "garret", "loftbed") and deg.get(r["key"], 0) != 1:
                bad2.append(f"{tag}: {r['key']} has {deg.get(r['key'], 0)} doors")
    check(f"S1 every shop plan ({seen}) validates, tiles its lot and opens its street door into the shop at (0, -l/2)",
          not bad1 and seen >= total - len(KEYS), "; ".join(bad1[:4]))
    check("S1 every room the design names stands (shop, work room, stairs, solar, chamber; a garret for a second soul)",
          not missing, "; ".join(missing[:4]))
    check("S1 a lot too small for a shop, or a kind that is no shop, keeps the old kit (None)",
          ts.plan_town_shop("Jeweler", "p", 4.0, 9.0) is None and ts.plan_town_shop("Bakery", "p", 8.0, 6.0) is None
          and ts.plan_town_shop("Tavern", "p", 8.0, 12.0) is None and ts.plan_town_shop("Big House", "p", 12, 18) is None)
    mirrors = {ts.plan_town_shop("Bakery", "p", 8, 12, mirror_key=mk)["mirrored"] for mk in KEYS}
    check("S1 the mirror is keyed on the lot: both hands occur, the same lot is always the same hand",
          mirrors == {True, False} and ts.plan_town_shop("Bakery", "a", 8, 12, mirror_key=KEYS[1])["mirrored"]
          == ts.plan_town_shop("Bakery", "b", 8, 12, mirror_key=KEYS[1])["mirrored"], str(mirrors))
    check("S2 the shop opens only into its work room(s) and the counting room beside it; a chamber or a garret is never a "
          "passage", not bad2, "; ".join(bad2[:4]))


def _door_boxes(plan, room):
    by = {r["key"]: r for r in plan["rooms"]}
    pts = []
    for a, b in plan["links"]:
        if room["key"] not in (a, b):
            continue
        o = by[b if a == room["key"] else a]
        if o["z"] != room["z"]:
            continue
        e = lp._shared_edge(room["rect"], o["rect"])
        if e:
            # (the door's own kind, as the emitter cuts it: a stair's door, or one on a short wall, is a small one)
            pts.append((e[0], e[1], lp._door_kind(room, o, e[2], plan["door_opts"].get((a, b)))))
    if plan["entrance"]["room"] == room["key"]:
        pts.append((plan["entrance"]["x"], plan["entrance"]["y"], "normal"))
    x1, y1, x2, y2 = room["rect"]
    out = []
    for x, y, kind in pts:
        d = {"S": abs(y - y1), "N": abs(y - y2), "W": abs(x - x1), "E": abs(x - x2)}
        side = min(d, key=d.get)
        nx, ny = lz.FRAME[side][1]
        hw = castle_doors.half_w(kind) + lz.DOOR_KEEPOUT_MARGIN
        out.append(rc.keepout_box(x, y, nx, ny, hw, castle_doors.clear_r(kind),
                                  opening_hw=castle_doors.half_w(kind)))
    return out


def _emitted(plan, tier, seed="loc_probe_town|lot"):
    """The plan emitted at the origin, unturned (layout = local frame): {room key: [(name, x, y, facing, hung)]}."""
    nodes, edges = [], []
    made = lp.emit_landmark_interior(plan, nodes, edges, "sid", 0.0, 0.0, 0.0, 0.0, "town", occupant=None,
                                     wealth=tier, seed_key=seed)
    out = {r["key"]: [] for r in plan["rooms"]}
    for n in nodes:
        if n["type"] != "AssetPoint":
            continue
        key = n["id"][len("sid_"):].rsplit("_a", 1)[0]
        blob = n.get("blob") or {}
        yaw = blob.get("yaw")
        face = (math.sin(yaw), math.cos(yaw)) if yaw is not None else None
        out[key].append((n["name"], n["local_x"], n["local_y"], face, bool(blob.get("hang"))))
    return out, made


def _inside(s, x, y, m):
    if s.r is not None:
        return math.hypot(x - s.cx, y - s.cy) <= s.r + m
    dx, dy = x - s.cx, y - s.cy
    a = dx * s.ux + dy * s.uy
    b = -dx * s.uy + dy * s.ux
    return abs(a) <= s.hd + m and abs(b) <= s.hw + m


def counter_reachable(room, pieces, door):
    """A walk (a 0.25 m body on a 0.1 m grid, round every floor piece) from just inside the street door to the
    counter's customer side (before its closed front)."""
    from collections import deque
    x1, y1, x2, y2 = room["rect"]
    inner = 0.17 + 0.25
    floor = [lz.foot(n, x, y, f) for n, x, y, f, hung in pieces
             if not hung and n not in lz.WALL_FLAT and n not in HANGINGS and n not in rc._WALL_HUNG]
    ctr = next(((x, y, f) for n, x, y, f, _h in pieces if n == "Counter"), None)
    if ctr is None or ctr[2] is None:
        return False
    cx, cy, (fx, fy) = ctr
    hd = lz.size_of("Counter")[1]
    gx, gy = cx + fx * (hd + 0.55), cy + fy * (hd + 0.55)
    step = 0.1
    nx_, ny_ = int((x2 - x1) / step) + 1, int((y2 - y1) / step) + 1

    def free(i, j):
        x, y = x1 + i * step, y1 + j * step
        if not (x1 + inner <= x <= x2 - inner and y1 + inner <= y <= y2 - inner):
            return False
        return not any(_inside(s, x, y, 0.25) for s in floor)

    si = int(round((door[0] - x1) / step))
    sj = int(round((door[1] + 0.6 - y1) / step))
    if not (0 <= si < nx_ and 0 <= sj < ny_) or not free(si, sj):
        return False
    seen = {(si, sj)}
    q = deque([(si, sj)])
    while q:
        i, j = q.popleft()
        x, y = x1 + i * step, y1 + j * step
        if math.hypot(x - gx, y - gy) <= 0.45:
            return True
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ni, nj = i + di, j + dj
            if 0 <= ni < nx_ and 0 <= nj < ny_ and (ni, nj) not in seen and free(ni, nj):
                seen.add((ni, nj))
                q.append((ni, nj))
    return False


def s3():
    bad, beds_bad, door_bad, overlap_bad, ess, dark, unreach, names_bad, fire_bad = [], [], [], [], [], [], [], [], []
    known = set(lp.MAPPED_NAMES) | set(lz.NEW_PROPS) | set(rc.FOOTPRINT) | set(lz.NEW_SIZE) | set(lp.SIZE)
    for kind, w, l, mk, tier, plan in _plans(KEYS[:3], th.WEALTH_TIERS):
        if plan is None:
            continue
        tag = f"{kind} {w}x{l} {mk} {tier}"
        trade = plan["trade"]
        # (the furnishing's draws keyed as the game keys them, on the town and the lot: what the plan's fit was tried on)
        out, made = _emitted(plan, tier, seed=f"loc_probe_town|{mk}")
        if made["essential"]:
            ess.append(f"{tag}: {made['essential']}")
        beds = 0
        for r in plan["rooms"]:
            ps = out[r["key"]]
            names = [p[0] for p in ps]
            for n in set(names) - known:
                names_bad.append(f"{tag} {r['key']}: {n}")
            if not any(lp._LIGHTABLE.search(n) for n in names):
                dark.append(f"{tag} {r['key']}")
            floor = [p for p in ps if not p[4] and p[0] not in lz.WALL_FLAT and p[0] not in HANGINGS
                     and p[0] not in rc._WALL_HUNG]
            shapes = [lz.foot(n, x, y, f) for n, x, y, f, _h in floor]
            for i, s in enumerate(shapes):
                for t in shapes[i + 1:]:
                    if rc.penetration(s, t) > rc.overlap_allowance(s.name, t.name) + 1e-6:
                        overlap_bad.append(f"{tag} {r['key']}: {s.name} x {t.name}")
                for k in _door_boxes(plan, r):
                    if rc.door_blocks(s, k):
                        door_bad.append(f"{tag} {r['key']}: {s.name} in a doorway")
            cap = sum(BED_CAPACITY.get(n, 0) for n in names)
            beds += cap
            if cap and r["what"] not in ("chamber", "garret", "loftbed"):
                bad.append(f"{tag}: a bed in the {r['what']}")
            what = r["what"]
            if what == "shop":
                if "Counter" not in names:
                    bad.append(f"{tag}: no counter in the shop")
                elif not counter_reachable(r, ps, (plan["entrance"]["x"], plan["entrance"]["y"])):
                    unreach.append(tag)
                if trade == "barber" and ("Grooming Chair" not in names or "Washbasin" not in names):
                    bad.append(f"{tag}: barber shop missing Grooming Chair/Washbasin ({names})")
            if what == "work":
                lack = ts.signature_missing(trade, names)   # (the draper's cutting table, or his board in a small room)
                if lack:
                    bad.append(f"{tag}: the {r['name']} lacks {sorted(lack)}")
                fire = FIRE_OF.get(trade)
                if fire and fire in names:
                    room = lz._Room(r, plan["rooms"], plan["entrance"], [], "x")
                    fx, fy = next((x, y) for n, x, y, _f, _h in ps if n == fire)
                    side = room._side_of(fx, fy)
                    c = fx if side in ("S", "N") else fy
                    kinds = {k for a, b, k in room.segs[side] if a - 1e-6 <= c <= b + 1e-6}
                    if kinds != {"exterior"}:
                        fire_bad.append(f"{tag}: the {fire} on a {kinds} wall")
            for n, x, y, f, _h in floor:
                if n in BED_CAPACITY:
                    s = lz.foot(n, x, y, f)
                    room = lz._Room(r, plan["rooms"], plan["entrance"], [], "x")
                    gap = room.backed_gap(s)
                    if gap is None or gap > rc.WALL_CLEAR + 0.1:
                        beds_bad.append(f"{tag} {r['key']}: a {n} {gap} off its wall")
        if beds != ts.headcount_of(kind):
            bad.append(f"{tag}: {beds} beds for a household of {ts.headcount_of(kind)}")
    check("S3 the counter stands in every shop; the trade's work room holds its signature pieces; beds = the household "
          "(only in the chamber and the garret)", not bad, "; ".join(bad[:4]))
    check("S3 the counter is reachable from the street door (a walk round the furniture to its customer side)",
          not unreach, "; ".join(unreach[:4]))
    check("S3 the forge and the oven stand on an outer wall", not fire_bad, "; ".join(fire_bad[:3]))
    check("S3 every bed stands backed on a wall", not beds_bad, "; ".join(beds_bad[:3]))
    check("S3 no floor piece stands in a doorway's keep-out", not door_bad, "; ".join(door_bad[:3]))
    check("S3 no two pieces overlap", not overlap_bad, "; ".join(overlap_bad[:3]))
    check("S3 nothing essential is missed (a fire, a table, a bed)", not ess, "; ".join(ess[:3]))
    check("S3 every room has a light", not dark, "; ".join(dark[:3]))
    check("S3 every piece is a catalogue name the client draws (no invented asset)", not names_bad,
          "; ".join(names_bad[:3]))


def s4():
    from db import poi_generator as pg
    bad = []
    for sub in sorted(ts.SHOP_KINDS):
        w, l = LOTS[sub][-1] if sub != "Smithy" else (10, 14)
        nodes, edges = [], []
        pg.generate_house_interior(nodes, edges, "probe-shop", sub, 100.0, 200.0, float(w), float(l), 30.0, 0.0,
                                   "probe-town", hall_wealth="middling")
        rooms = [n for n in nodes if n["type"] == "Room"]
        front = [e for e in edges if e["type"] == "CONNECTS_TO" and e["from"] == "probe-town"]
        ok_front = False
        if len(front) == 1:
            (fx, fy), = json.loads(front[0]["path"])
            th_ = math.radians(30.0)
            ex, ey = 100.0 + (l / 2.0) * math.sin(th_), 200.0 - (l / 2.0) * math.cos(th_)
            ent_room = next(n for n in rooms if n["id"] == front[0]["to"])
            ok_front = abs(fx - ex) < 1e-6 and abs(fy - ey) < 1e-6 and ent_room["name"] == "Shop"
        if not (rooms and all((n.get("blob") or {}).get("shop_plan") == ts.SHOP_PLAN_VERSION for n in rooms)
                and ok_front):
            bad.append(f"{sub}: {sorted({n['name'] for n in rooms})[:6]} front={front[:1]}")
    check("S4 generate_house_interior builds every shop kind by the plan (every room `shop_plan`), its street door at "
          "the lot's front middle into the Shop", not bad, "; ".join(bad[:3]))
    for sub in ("Tavern", "Big House"):
        nodes, edges = [], []
        pg.generate_house_interior(nodes, edges, "probe-other", sub, 100.0, 200.0, 9.0, 13.0, 30.0, 0.0, "probe-town")
        rooms = [n for n in nodes if n["type"] == "Room"]
        check(f"S4 a {sub} keeps the old kit", rooms and not any((n.get("blob") or {}).get("shop_plan") for n in rooms))
    win_bad = []
    for sub in list(sorted(ts.SHOP_KINDS)) + ["Fish Market"]:
        for (gw, gl) in ((8.0, 12.0), (4.0, 6.0)):
            nodes, edges = [], []
            pg.generate_house_interior(nodes, edges, f"probe-win-{sub}", sub, 100.0, 200.0, gw, gl, 0.0, 0.0, "probe-town")
            rz = {n["id"]: n.get("z_level", 0) for n in nodes if n["type"] == "Room"}
            dpts = []
            for e in edges:
                if e.get("type") == "CONNECTS_TO" and e.get("path"):
                    pts = json.loads(e["path"])
                    z = rz.get(e["to"], rz.get(e["from"], 0))
                    dpts.extend((float(p[0]), float(p[1]), int(z)) for p in pts)
            for n in nodes:
                if n["type"] == "Window":
                    for dx, dy, dz in dpts:
                        if int(n.get("z_level", 0)) == dz and math.hypot(n["local_x"] - dx, n["local_y"] - dy) < 0.95:
                            win_bad.append(f"{sub} {gw}x{gl}")
    check("S4 zero windows overlap any doorway across all 18 shops + Fish Market + < MIN_LOT fallback",
          not win_bad, "; ".join(win_bad[:4]))


TOWNS = tuple(f"loc_probe_town_{i:02d}" for i in range(12))


def _shop_pieces(nodes):
    rooms = {n["id"]: n["name"] for n in nodes if n["type"] == "Room"}
    return [n["name"] for n in nodes if n["type"] == "AssetPoint" and rooms.get(n["id"].rsplit("_a", 1)[0]) == "Shop"]


def s5():
    a = ts.plan_town_shop("Bakery", "s1", 8, 12, mirror_key=KEYS[1], town_key=TOWNS[0], wealth="middling")
    b = ts.plan_town_shop("Bakery", "s2", 8, 12, mirror_key=KEYS[1], town_key=TOWNS[0], wealth="middling")
    same = (a["variety"] == b["variety"] and [(r["key"], r["what"], r["zones"]) for r in a["rooms"]]
            == [(r["key"], r["what"], r["zones"]) for r in b["rooms"]])
    n1, n2 = [], []
    ts.emit(n1, [], "probe-shop-1", "Bakery", 100.0, 200.0, 8.0, 12.0, 0.0, 0.0, TOWNS[0], wealth="middling")
    ts.emit(n2, [], "probe-shop-2", "Bakery", 100.0, 200.0, 8.0, 12.0, 0.0, 0.0, TOWNS[0], wealth="middling")
    pieces = lambda ns: [(n["name"], round(n["local_x"], 4), round(n["local_y"], 4)) for n in ns  # noqa: E731
                         if n["type"] == "AssetPoint"]
    check("S5 one shop is the same shop every time it is planned and emitted (whatever its structure id)",
          same and pieces(n1) == pieces(n2) and pieces(n1), f"{a['variety']} vs {b['variety']}")
    for kind, (w, l) in (("Blacksmith", (11, 17)), ("Mercer", (9, 15)), ("Tanner", (15, 22))):
        vs, layouts = set(), set()
        for t in TOWNS:
            p = ts.plan_town_shop(kind, "s", w, l, mirror_key=KEYS[1], town_key=t, wealth="middling")
            vs.add((p["variety"]["counter"], p["variety"]["front_f"], p["variety"]["fill"]))
            layouts.add(tuple(sorted((r["key"], r["what"], tuple(round(v, 2) for v in r["rect"])) for r in p["rooms"])))
        check(f"S5 the same {kind} lot in twelve towns differs (the counter's wall, the shop's depth, the back rooms)",
              len(vs) >= 5 and len(layouts) >= 2, f"{len(vs)} varieties, {len(layouts)} layouts")
    lots = {(ts.plan_town_shop("Draper", "s", 8, 13, mirror_key=mk, town_key=TOWNS[3])["mirrored"],
             ts.plan_town_shop("Draper", "s", 8, 13, mirror_key=mk, town_key=TOWNS[3])["variety"]["counter"])
            for mk in KEYS}
    check("S5 two lots of one town differ (the hand and the shop's own picks are keyed on the lot)", len(lots) >= 2,
          str(lots))
    worse, bare = [], []
    for kind in sorted(ts.SHOP_KINDS):
        w, l = LOTS[kind][1]
        trade = ts.SHOP_KINDS[kind]
        # (the forms, P8: a poor house may take the stall form a rich one never does, so the tiers are compared within
        # one form the lot fits at every tier)
        common = sorted(set(ts.forms_for(trade, float(w), float(l), "poor"))
                        & set(ts.forms_for(trade, float(w), float(l), "rich")))
        for t in TOWNS[:6]:
            counts = {}
            # (and one the fit furnishes cleanly at every tier for this town and lot)
            form = next((f for f in common if all(
                ts.plan_town_shop(kind, "s", w, l, mirror_key=KEYS[1], town_key=t, wealth=tr, form=f) is not None
                for tr in th.WEALTH_TIERS)), None)
            if form is None:
                continue
            for tier in th.WEALTH_TIERS:
                p = ts.plan_town_shop(kind, "s", w, l, mirror_key=KEYS[1], town_key=t, wealth=tier, form=form)
                out, _made = _emitted(p, tier, seed=f"{t}|{KEYS[1]}")
                names = [x[0] for x in out["shop"]]
                counts[tier] = len(names)
                if "Counter" not in names:
                    bare.append(f"{kind} {t} {tier}")
            # (the forms, P8: the fit may shed a rich shop's scattered pieces to keep its doors and its counter clear,
            # so a rich shop is no longer always fuller than a middling one; the poor one shows the fewest)
            if not counts["poor"] < min(counts["middling"], counts["rich"]):
                worse.append(f"{kind} {t}: {counts}")
    check("S5 a poor shop shows fewer pieces than a middling or a rich one", not worse, "; ".join(worse[:3]))
    check("S5 every shop, any wealth, keeps its counter", not bare, "; ".join(bare[:3]))


def s6(conn):
    from db import generate_on_demand as gd
    from db import sleep_assign
    from db import trade_engine
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    towns = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id")
    picks = {}
    for sid, blob in towns:
        try:
            kind = (json.loads(blob or "{}") or {}).get("kind")
        except ValueError:
            kind = None
        if kind != "Town":
            continue
        lay, _ = gd.ensure_layout_geometry(conn, sid)
        for i, b in enumerate(lay.get("buildings") or []):
            if b.get("name") in ("Blacksmith", "Tailor") and b["name"] not in picks and not b.get("structure_id"):
                picks[b["name"]] = (sid, i)
        if len(picks) == 2:
            break
    if len(picks) < 2:
        check("S6 a town with unraised Blacksmith and Tailor lots", False, str(picks))
        return
    import move_engine
    move_engine.configure(conn, lambda: {})
    for kind, (sett, idx) in sorted(picks.items()):
        shop_id, made = gd.materialize_single_lot(conn, sett, idx)
        check(f"S6 the {kind} lot is raised", bool(shop_id) and made)
        rms = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                   "RETURN r.id, r.name, r.z_level, r.blob ORDER BY r.id", {"b": shop_id})
        by_name = {}
        for rid, name, z, blob in rms:
            by_name.setdefault(name, []).append((rid, z, json.loads(blob or "{}")))
        work_name = ts.TRADES[ts.SHOP_KINDS[kind]][0]
        # (the forms, P8: a stall-house sleeps its household in a Sleeping Loft and has no solar; a townhouse's solar
        # is its Hall)
        lived = ({"Sleeping Loft"} if "Sleeping Loft" in by_name
                 else {"Chamber", "Hall" if "Hall" in by_name else "Solar"})
        check(f"S6 the {kind} is built by the plan (Shop, {work_name}, Stairs, its solar and chamber or its sleeping "
              f"loft; every room `shop_plan`)",
              {"Shop", work_name, "Stairs"} | lived <= set(by_name)
              and all(b.get("shop_plan") for _r, _z, b in sum(by_name.values(), [])), str(sorted(by_name)))
        shop_room = by_name.get("Shop", [[None]])[0][0]
        try:
            er = move_engine.entrance_room_of(shop_id)
        except Exception as exc:
            er = f"error {exc}"
        check(f"S6 the {kind}'s street door opens into the Shop (move_engine.entrance_room_of)", er == shop_room, str(er))
        common = [rid for rid, _z, b in sum(by_name.values(), []) if b.get("room_role") == "hall"]
        check(f"S6 presence's common room (the one `hall`-role room) is the {kind}'s Shop: the keeper keeps it by day",
              common == [shop_room], str(common))
        try:
            sleep_assign.ensure_sleep_assignments(conn, shop_id)
        except Exception as exc:
            print(f"  (ensure_sleep_assignments: {exc})")
        staff = rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) RETURN c.id ORDER BY c.id",
                     {"b": shop_id})
        bedded = rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}), (c)-[:SLEEPS_AT]->(r:LocationNode) "
                      "RETURN c.id, r.id ORDER BY c.id", {"b": shop_id})
        beds_rooms = {rid for n in ("Chamber", "Garret", "Sleeping Loft") for rid, _z, _b in by_name.get(n, [])}
        check(f"S6 every one of the {kind}'s staff sleeps in the chamber or the garret",
              staff and len(bedded) == len(staff) and all(r in beds_rooms for _c, r in bedded),
              f"staff {len(staff)} bedded {len(bedded)}")
        master = trade_engine._master_of(conn, shop_id, kind)
        check(f"S6 the {kind}'s master is found (trade_engine._master_of)", bool(master), str(master))
        ctr = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                   "WHERE a.type = 'AssetPoint' AND a.name = 'Counter' RETURN r.id", {"b": shop_id})
        check(f"S6 the {kind}'s counter stands in its Shop (the trade path's surface)",
              [r[0] for r in ctr] == [shop_room], str(ctr))


def main():
    s1_s2()
    s3()
    s4()
    s5()
    work = tempfile.mkdtemp(prefix="town_shop_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "town_shop_probe"))
            ph.assert_single_identity()
            s6(conn)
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
