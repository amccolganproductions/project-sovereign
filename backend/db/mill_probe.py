"""Mill probe (the machine slice, 2026-11-01): the Watermill and the Windmill planned from ONE plan, with the gear
train described for the client (CONTRACT: logs/poi-mill/CONTRACT.md, v2).

P1  THE PLANS (pure): a Watermill and a Windmill plan across many keys, water bearings, lot angles and world
    inputs; every plan is sound (validate_plan); the same inputs give the same plan and a stamp's opts reproduce it
    exactly; keys vary the footprint; the kit follows the county's wealth, the pairs of stones its mill level (1 at
    level 1, 2 at 2-3); a Windmill is exactly three round storeys, a Watermill two rect ones
P2  THE MACHINE (pure): every part has a unique id and a source that exists; every part lies inside the footprint of
    ITS storey except the waterwheel (outside, on the stream side) and the sails; the wheel_shaft crosses the
    stream-side wall; no AssetPoint stands on a machine part's floor (the furnisher keeps it clear); NO AssetPoint is
    emitted for a part; the exterior's wheel and sails are the machine's, at the same place and radius; turned
    through a lot's angle the parts go the same way the props do
P3  THE MINT (real database copy): an unminted Watermill and Windmill under a wilderness point are planned by
    ensure_structure_interior (rooms by plan_key), the `landmark_plan` stamp and the `machine` ride on the blob; the
    host step (ensure_landmark_host) does NOT erase them; the exterior is the plan's (box + wheel; tower + sails),
    the wheel in the water (a river or the dug leat within its reach); an UNSTAMPED old-style mill (minted by
    poi_generator) keeps its old interior and its old exterior path (boxes, no stamp, no machine)
P4  THE DRIVE: 0 at night, > 0 at noon on a normal day; a watermill 0 with its sluice shut under heavy lying snow
    and a spate in rain; a windmill reefed and still in a gale and when becalmed, turning in a breeze; a failure is
    the fallback; the building payload carries `machine` with its drive (and an old mill's carries none)
P5  THE BENCH: wild_stage.stage_place('Watermill') / ('Windmill') stages a mill with the NEW plan, idempotently
P6  THE RIVERSIDE WATERMILL: a watermill first entered beside a river is turned to it (angle = bank -+ 90, `mill_bank`),
    its wheel's axle perpendicular to the current, its centre over the water, its lowest bucket 0.2-0.8 m under the
    surface, no leat, the river straight and LEVEL (the water.ts surface rule) through 60 m either side, the door
    dry and reachable; a mill that already had rooms is never turned

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe mill_probe
"""
import datetime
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

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import poi_generator as pg  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


KEYS = [f"loc_millprobe_key_{i}" for i in range(12)]
MILLS = ("Watermill", "Windmill")


def machine_shape(part):
    """The plan-view footprint of a machine part (a shapely geometry), in the plan's frame: a vertical-axis part a
    disc, a shaft a capsule along its axis, a horizontal wheel a thin slab across its axle."""
    from shapely.geometry import LineString, Point
    ax, ay, az = part["axis"]
    x, y, r, ln = part["x"], part["y"], part["r"], part["len"]
    if abs(az) > 0.9:
        return Point(x, y).buffer(max(r, 0.15))
    ux, uy = ax, ay
    nrm = math.hypot(ux, uy) or 1.0
    ux, uy = ux / nrm, uy / nrm
    if ln > 0:
        return LineString([(x - ux * ln / 2, y - uy * ln / 2), (x + ux * ln / 2, y + uy * ln / 2)]).buffer(max(r, 0.15))
    # a wheel on a horizontal axle: a slab 0.3 thick along the axle, 2r across it
    return LineString([(x - uy * r, y + ux * r), (x + uy * r, y - ux * r)]).buffer(0.15)


# the parts that cross the drum or the stream-side wall to the outside (their outer end is outside the rooms)
CROSSING = ("waterwheel", "sails", "wheel_shaft", "windshaft")
WORK_ROOM = {"Watermill": {0: "mill", 1: "stones"}, "Windmill": {0: "meal", 1: "stones", 2: "bins"}}


def part_footprint(p):
    """machine_shape plus the cogs: a toothed wheel stands 0.15 m beyond its pitch radius."""
    shp = machine_shape(p)
    return shp.buffer(0.15) if p["teeth"] else shp


def footprint_issues(plan, tag):
    """The full footprint of every INDOOR part lies inside its work room (the one of its storey; an upright shaft
    inside every storey it climbs through), and every part -- a prime shaft's indoor end too -- is clear of the
    stairs (`stairs*` rooms), which are the player's way up."""
    from shapely.ops import unary_union
    out = []
    by_key = {r["key"]: lp._shape(r) for r in plan["rooms"]}
    stairs = unary_union([lp._shape(r) for r in plan["rooms"] if r["key"].startswith("stairs")])
    top = max(r["z"] for r in plan["rooms"])
    work = WORK_ROOM[plan["kind"]]
    for p in plan["machine_parts"]:
        if p["part"] in ("waterwheel", "sails"):
            continue
        fp = part_footprint(p)
        if fp.intersection(stairs).area > 1e-6:
            out.append(f"{tag}: {p['id']} cuts the stair ({fp.intersection(stairs).area:.2f} m2)")
        if p["part"] in CROSSING:
            continue
        zs = range(p["z_level"], top + 1) if p["part"] == "upright_shaft" else (p["z_level"],)
        for z in zs:
            if not by_key[work[z]].buffer(0.02).contains(fp):
                out.append(f"{tag}: {p['id']} (z{p['z_level']}) leaves the {work[z]} room at z{z}")
    return out


def run(conn):
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union

    # ===== P1: THE PLANS (pure) ======================================================================
    bad, n_plans = [], 0
    for kind in MILLS:
        for key in KEYS:
            for bearing in (None, 0.0, 90.0, 180.0, 270.0):
                for opts in (None, {"wealth": 0.95, "level": 3, "angle": 37.0}, {"wealth": 0.0, "level": 1, "angle": 212.0}):
                    plan = lp.plan_landmark(kind, key, None, bearing, opts)
                    n_plans += 1
                    issues = lp.validate_plan(plan)
                    if issues:
                        bad.append(f"{kind}/{key}/{bearing}/{opts}: {issues[:2]}")
    check(f"P1 {n_plans} mill plans (2 kinds x {len(KEYS)} keys x 5 bearings x 3 world inputs) are sound "
          "(validate_plan == [])", not bad, "; ".join(bad[:3]))
    same_bad = []
    for kind in MILLS:
        for key in KEYS[:6]:
            a = lp.plan_landmark(kind, key, None, 100.0, {"wealth": 0.8, "level": 2, "angle": 40.0})
            b = lp.plan_landmark(kind, key, None, 100.0, {"wealth": 0.8, "level": 2, "angle": 40.0})
            stamp = {k: a["mill"][k] for k in ("kit", "pairs", "mirror", "angle")}
            # a re-plan from the STAMP alone (no wealth, no level, a different bearing) is the same plan
            c = lp.plan_landmark(kind, key, None, 280.0, stamp)
            if repr(a) != repr(b) or repr(a) != repr(c):
                same_bad.append(f"{kind}/{key}")
    check("P1 the same inputs give the same plan, and a plan re-made from its own stamp (kit, pairs, mirror, angle) "
          "is identical whatever the bearing and the world say", not same_bad, str(same_bad))
    vary = {kind: len({repr(lp.plan_landmark(kind, key)["rooms"][0]["rect"]) for key in KEYS}) for kind in MILLS}
    wm_plans = [lp.plan_landmark("Watermill", k, None, 90.0) for k in KEYS]
    check("P1 keys vary the footprint (a Watermill's rects differ) and the Watermill's stream side follows the water "
          "(the wheel east of the mill for an eastern bearing at angle 0, west for a western one)",
          vary["Watermill"] > 3
          and all(p["mill"]["wheel"]["x"] > 0 for p in wm_plans)
          and all(lp.plan_landmark("Watermill", k, None, 270.0)["mill"]["wheel"]["x"] < 0 for k in KEYS),
          str(vary))
    kits_poor = {lp.plan_landmark("Watermill", k, None, 90.0, {"wealth": 0.0})["mill"]["kit"] for k in KEYS}
    kits_rich = {lp.plan_landmark("Watermill", k, None, 90.0, {"wealth": 1.0})["mill"]["kit"] for k in KEYS}
    pairs = {(lv, lp.plan_landmark("Watermill", KEYS[0], None, 90.0, {"level": lv})["mill"]["pairs"])
             for lv in (1, 2, 3)}
    check("P1 the kit follows the county's wealth (a poor county never builds stone_timber, a rich one does) and "
          "is one of plank | timber_frame | stone_timber; the pairs of stones are 1 at level 1 and 2 at levels 2-3",
          "stone_timber" not in kits_poor and "stone_timber" in kits_rich
          and (kits_poor | kits_rich) <= set(lp.MILL_KITS) and pairs == {(1, 1), (2, 2), (3, 2)},
          f"poor={kits_poor} rich={kits_rich} pairs={pairs}")
    shape_bad = []
    for key in KEYS[:4]:
        wmp = lp.plan_landmark("Watermill", key)
        wip = lp.plan_landmark("Windmill", key)
        if {r["z"] for r in wmp["rooms"]} != {0, 1} or any(r.get("poly") for r in wmp["rooms"]):
            shape_bad.append(f"watermill {key}")
        if {r["z"] for r in wip["rooms"]} != {0, 1, 2} or not all(r.get("poly") for r in wip["rooms"]):
            shape_bad.append(f"windmill {key}")
        if not all(r["style"].get("kit") in lp.MILL_KITS and r["style"]["floor"] in ("planks", "stone", "dirt")
                   and r["style"]["wall"] in ("stone", "timber") for r in wmp["rooms"] + wip["rooms"]):
            shape_bad.append(f"kit/style {key}")
    check("P1 a Watermill is two rect storeys, a Windmill exactly three ROUND storeys (CONTRACT v2 D); every room "
          "style carries a `kit` beside valid legacy floor/wall tokens", not shape_bad, str(shape_bad))

    # ===== P2: THE MACHINE (pure) ====================================================================
    m_bad = []
    for kind in MILLS:
        for key, ang, bearing in ((KEYS[0], 0.0, 90.0), (KEYS[1], 37.0, 270.0), (KEYS[2], 212.0, None),
                                  (KEYS[3], 90.0, 180.0), (KEYS[4], 0.0, 0.0), (KEYS[5], 300.0, 45.0)):
            for opts in ({"wealth": 0.5, "level": 1, "angle": ang}, {"wealth": 0.9, "level": 3, "angle": ang}):
                plan = lp.plan_landmark(kind, key, None, bearing, opts)
                tag = f"{kind}/{key}/{ang}/{opts['level']}"
                parts = plan["machine_parts"]
                ids = [p["id"] for p in parts]
                if len(set(ids)) != len(ids):
                    m_bad.append(f"{tag}: duplicate part ids")
                for p in parts:
                    if p["from"] is not None and p["from"] not in ids:
                        m_bad.append(f"{tag}: {p['id']} is driven by a part that is not there ({p['from']})")
                have = {p["part"] for p in parts}
                need = ({"waterwheel", "wheel_shaft", "pit_wheel", "wallower", "upright_shaft", "great_spur",
                         "stone_nut", "runner_stone", "bed_stone", "hopper", "meal_spout", "meal_bin", "sack_hoist"}
                        if kind == "Watermill" else
                        {"sails", "windshaft", "brake_wheel", "wallower", "upright_shaft", "great_spur", "stone_nut",
                         "runner_stone", "bed_stone", "hopper", "meal_spout", "meal_bin", "sack_hoist"})
                if not need <= have:
                    m_bad.append(f"{tag}: missing parts {sorted(need - have)}")
                if kind == "Windmill" and have & {"waterwheel", "wheel_shaft", "pit_wheel"}:
                    m_bad.append(f"{tag}: a windmill has a water part")
                n_pairs = sum(1 for p in parts if p["part"] == "runner_stone")
                if n_pairs != plan["mill"]["pairs"] or n_pairs != (2 if opts["level"] >= 2 else 1):
                    m_bad.append(f"{tag}: {n_pairs} pairs of stones")
                # the footprint, by storey
                by_z = {}
                for r in plan["rooms"]:
                    by_z.setdefault(r["z"], []).append(lp._shape(r))
                union_z = {z: unary_union(g).buffer(0.05) for z, g in by_z.items()}
                ground = union_z[0]
                for p in parts:
                    pt = Point(p["x"], p["y"])
                    if p["part"] in ("waterwheel", "sails"):
                        # (the sails stand on the windward face of the CAP: outside the top storey's drum)
                        if (ground if p["part"] == "waterwheel" else union_z[max(union_z)]).contains(pt):
                            m_bad.append(f"{tag}: the {p['part']} is inside the footprint")
                        continue
                    if not union_z[p["z_level"]].contains(pt):
                        m_bad.append(f"{tag}: {p['id']} (z {p['z_level']}) stands outside its storey's footprint")
                if kind == "Watermill":
                    wheel = next(p for p in parts if p["part"] == "waterwheel")
                    shaft = next(p for p in parts if p["part"] == "wheel_shaft")
                    ux, uy = shaft["axis"][0], shaft["axis"][1]
                    a = (shaft["x"] - ux * shaft["len"] / 2, shaft["y"] - uy * shaft["len"] / 2)
                    b = (shaft["x"] + ux * shaft["len"] / 2, shaft["y"] + uy * shaft["len"] / 2)
                    seg = LineString([a, b])
                    mill_room = next(lp._shape(r) for r in plan["rooms"] if r["key"] == "mill")
                    crossing = seg.intersection(mill_room.boundary)
                    inner_in = mill_room.contains(Point(a)) != mill_room.contains(Point(b))
                    # the wheel is on the side of the shaft's outer end, a few metres off the wall
                    if crossing.is_empty or not inner_in or not seg.intersects(Point(wheel["x"], wheel["y"]).buffer(0.3)):
                        m_bad.append(f"{tag}: the wheel_shaft does not cross the mill room's wall to the wheel")
                    if mill_room.distance(Point(wheel["x"], wheel["y"])) > 1.6:
                        m_bad.append(f"{tag}: the wheel is {mill_room.distance(Point(wheel['x'], wheel['y'])):.1f} m off the wall")
                # no emitted AssetPoint on a machine part, and none EMITTED for a part
                nodes, edges = [], []
                made = lp.emit_landmark_interior(plan, nodes, edges, key, 0.0, 0.0, 0.0, 0.0, "loc_millprobe_parent")
                names = {n["name"] for n in nodes if n["type"] == "AssetPoint"}
                if names & {"Pit Wheel", "Waterwheel", "Millstone", "Runner Stone", "Hopper", "Great Spur"}:
                    m_bad.append(f"{tag}: a machine part was emitted as an AssetPoint")
                shapes = [(p, machine_shape(p)) for p in parts if p["part"] not in ("waterwheel", "sails")]
                for n in nodes:
                    if n["type"] != "AssetPoint" or n["name"] in lp.HUNG:
                        continue
                    pt = Point(n["local_x"], n["local_y"])
                    for p, shp in shapes:
                        zs = {p["z_level"]} | ({p["z_level"] + 1} if p["part"] in ("upright_shaft",) else set())
                        if n["z_level"] in zs and shp.contains(pt):
                            m_bad.append(f"{tag}: {n['name']} on z{n['z_level']} stands on the {p['id']}")
                # the exterior's wheel / sails ARE the machine's
                ext = lp.exterior_of(plan)
                if kind == "Watermill":
                    blk = next(b for b in ext["massing"] if b["shape"] == "wheel")
                    wh = next(p for p in parts if p["part"] == "waterwheel")
                    if abs(blk["x"] - wh["x"]) > 0.011 or abs(blk["y"] - wh["y"]) > 0.011 or abs(blk["r"] - wh["r"]) > 1e-6:
                        m_bad.append(f"{tag}: the exterior's wheel is not the machine's")
                    if [b["shape"] for b in ext["massing"]] != ["box", "wheel"]:
                        m_bad.append(f"{tag}: watermill massing {[b['shape'] for b in ext['massing']]}")
                else:
                    blk = next(b for b in ext["massing"] if b["shape"] == "sails")
                    sl = next(p for p in parts if p["part"] == "sails")
                    if abs(blk["x"] - sl["x"]) > 0.011 or abs(blk["y"] - sl["y"]) > 0.011 or abs(blk["r"] - sl["r"]) > 1e-6:
                        m_bad.append(f"{tag}: the exterior's sails are not the machine's")
                    if [b["shape"] for b in ext["massing"]] != ["tower", "sails"]:
                        m_bad.append(f"{tag}: windmill massing {[b['shape'] for b in ext['massing']]}")
                    t = next(b for b in ext["massing"] if b["shape"] == "tower")
                    if not (8.0 <= t["h"] <= 12.0 and t["r_top"] < t["r_base"] and 6.0 <= blk["r"] <= 9.0
                            and blk["hub_h"] >= 6.0):
                        m_bad.append(f"{tag}: tower {t['h']} / sails {blk['r']} / hub {blk['hub_h']} out of range")
                # turned through the lot's angle: the descriptor goes the way the props do
                for turn in (37.0, 212.0):
                    nodes2, edges2 = [], []
                    made2 = lp.emit_landmark_interior(plan, nodes2, edges2, key, 52.0, 47.0, turn, 3.0, None)
                    mp = made2["machine"]["parts"]
                    th = math.radians(turn)
                    for src, out in zip(parts, mp):
                        ex = src["x"] * math.cos(th) - src["y"] * math.sin(th) + 52.0
                        ey = src["x"] * math.sin(th) + src["y"] * math.cos(th) + 47.0
                        eax = src["axis"][0] * math.cos(th) - src["axis"][1] * math.sin(th)
                        eay = src["axis"][0] * math.sin(th) + src["axis"][1] * math.cos(th)
                        if (src["id"] != out["id"] or abs(out["x"] - ex) > 0.002 or abs(out["y"] - ey) > 0.002
                                or abs(out["axis"][0] - eax) > 2e-4 or abs(out["axis"][1] - eay) > 2e-4
                                or out["axis"][2] != round(src["axis"][2], 4)):
                            m_bad.append(f"{tag}@{turn}: {src['id']} is not turned like a prop")
                            break
                if made["machine"] is None or made["machine"]["version"] != 1 or made["machine"]["kind"] != kind.lower():
                    m_bad.append(f"{tag}: emitted machine {made['machine'] and made['machine'].get('kind')}")
    check("P2 every part has a unique id and a source that exists, lies inside the footprint of its own storey "
          "(the waterwheel and the sails outside), the wheel_shaft crosses the stream-side wall to a wheel a few "
          "metres off it, no AssetPoint stands on a machine part or is emitted for one, the exterior's wheel / sails "
          "are the machine's, and a turned lot turns the descriptor like its props", not m_bad, "; ".join(m_bad[:4]))
    # the six plans of the other twelve kinds carry no machine at all
    check("P2 a plan of any other kind carries no machine (its plan dict and its emitted result are as they were)",
          all("machine_parts" not in lp.plan_landmark(k, KEYS[0]) and "mill" not in lp.plan_landmark(k, KEYS[0])
              for k in lp.PLANNERS if k not in MILLS)
          and all(lp.emit_landmark_interior(lp.plan_landmark(k, KEYS[0]), [], [], KEYS[0], 50.0, 50.0, 0.0, 0.0, None)["machine"] is None
                  for k in ("Lighthouse", "Hunter's Cabin")))

    # ===== P2b: THE MACHINE'S FULL FOOTPRINT (pure) ==================================================
    # (review 2026-11-01: the old check tested a part's CENTRE only, and a windmill's great spur / brake wheel cut
    # through the spiral stair's partition). Every windmill key x mirror x lot angle, every watermill key x stream
    # side: each indoor part's whole footprint is inside its work room and clear of every `stairs*` room.
    fp_bad, n_fp = [], 0
    for kind in MILLS:
        for i in range(60 if kind == "Windmill" else 24):
            key = f"loc_millprobe_fp_{i}"
            for mirror in (False, True):
                for ang in (0.0, 90.0, 212.0):
                    for lv in (1, 3):
                        plan = lp.plan_landmark(kind, key, None, None,
                                                {"wealth": 0.5, "level": lv, "angle": ang, "mirror": mirror})
                        n_fp += 1
                        fp_bad += footprint_issues(plan, f"{kind}/{key}/m{int(mirror)}/a{int(ang)}/l{lv}")
    check(f"P2b {n_fp} mill plans: every indoor machine part's FULL footprint (cogs included) lies inside its work "
          "room (an upright shaft inside every storey it climbs), and no part -- the windshaft and brake wheel "
          "included, whichever way the wind is -- touches a stairs room", not fp_bad, "; ".join(fp_bad[:4]))

    # the client pairs a spout with a bin of its own storey, and draws a hoist as a free drum across x
    sp_bad = []
    for kind in MILLS:
        for i in range(12):
            plan = lp.plan_landmark(kind, f"loc_millprobe_fp_{i}", None, None, {"level": 3, "angle": 37.0})
            parts = plan["machine_parts"]
            bins = {p["z_level"] for p in parts if p["part"] == "meal_bin"}
            for p in parts:
                if p["part"] == "meal_spout" and (p["z_level"] not in bins or p["h"] < lp.STOREY - 0.5):
                    sp_bad.append(f"{kind}: {p['id']} on z{p['z_level']} h {p['h']} (bins on {bins})")
                if p["part"] == "sack_hoist":
                    want_z = 2 if kind == "Windmill" else 1
                    if (p["from"] is not None or abs(p["axis"][2]) > 1e-9 or abs(p["len"] - 1.0) > 1e-9
                            or p["z_level"] != want_z):
                        sp_bad.append(f"{kind}: the sack hoist {p['z_level']} from {p['from']} axis {p['axis']} len {p['len']}")
    check("P2b a meal spout stands on its bin's storey and hangs from the ceiling; the sack hoist is a free drum "
          "(no driver, horizontal axis, 1 m) on the stone floor (watermill) / the cap frame (windmill)",
          not sp_bad, "; ".join(sp_bad[:3]))

    # no window behind the outside wheel, on either storey (the wheel is solid; the review's sun-shafts)
    win_bad, n_win = [], 0
    for i in range(24):
        for mirror in (False, True):
            key = f"loc_millprobe_fp_{i}"
            plan = lp.plan_landmark("Watermill", key, None, None, {"level": 1, "angle": 0.0, "mirror": mirror})
            nodes, edges = [], []
            lp.emit_landmark_interior(plan, nodes, edges, key, 0.0, 0.0, 0.0, 0.0, None)
            wheel = next(p for p in plan["machine_parts"] if p["part"] == "waterwheel")
            mrect = next(r["rect"] for r in plan["rooms"] if r["key"] == "mill")
            wall_x = mrect[2] if wheel["x"] > 0 else mrect[0]
            for n in nodes:
                if n["type"] != "Window":
                    continue
                n_win += 1
                if abs(n["local_x"] - wall_x) < 0.5 and abs(n["local_y"] - wheel["y"]) < wheel["r"] + 0.3:
                    win_bad.append(f"{key}/m{int(mirror)}: a window at ({n['local_x']:.1f}, {n['local_y']:.1f}) z{n['z_level']} "
                                   f"behind the wheel (y {wheel['y']:.1f} +- {wheel['r']:.1f})")
    check(f"P2b no window is cut on the wheel's wall across the wheel's span, z0 or z1 ({n_win} windows over 48 plans)",
          not win_bad and n_win > 0, "; ".join(win_bad[:3]))

    # ===== P3: THE MINT (real database copy) ============================================================
    from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior
    county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    pts = {}
    nodes, edges = [], []
    for i, biome in enumerate(("Riverbank", "Plains")):
        pid = f"loc_millprobe_pt_{i:02d}"
        pts[biome] = pid
        nodes.append({"id": pid, "name": f"Probe {biome}", "type": biome, "x": 400.0 + 10 * i, "y": 400.0,
                      "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0,
                      "z_level": 0, "blob": None})
        edges.append({"type": "CONTAINS", "from": county, "to": pid})
    fx = {}

    def fixture(tag, kind, biome, angle=None):
        sid = f"loc_millprobe_{tag}"
        blob = {"kind": kind, "charter_subcategory": kind}
        if angle is not None:
            blob["angle"] = angle
        fx[tag] = sid
        nodes.append({"id": sid, "name": f"Probe {kind}", "type": "Structure", "x": 401.0, "y": 401.0,
                      "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                      "z_level": 0, "blob": blob})
        edges.append({"type": "CONTAINS", "from": pts[biome], "to": sid})
        return sid

    wm_new = fixture("wm_new", "Watermill", "Riverbank", angle=37.0)
    wi_new = fixture("wi_new", "Windmill", "Plains", angle=212.0)
    wm_host = fixture("wm_host", "Watermill", "Riverbank", angle=90.0)      # first touched by the HOST step
    wi_host = fixture("wi_host", "Windmill", "Plains")
    wm_old = fixture("wm_old", "Watermill", "Riverbank")
    wi_old = fixture("wi_old", "Windmill", "Plains")
    _insert_nodes_edges(conn, nodes, edges)
    # the two OLD-style mills: minted by poi_generator, as every mill of an old world is (no plan_key, no stamp)
    for sid, kind, biome in ((wm_old, "Watermill", "Riverbank"), (wi_old, "Windmill", "Plains")):
        n2, e2 = [], []
        pg.generate_house_interior(n2, e2, sid, kind, 48.0, 52.0, 10.0, 10.0, 0.0, 1.0, pts[biome])
        _insert_nodes_edges(conn, n2, e2)

    def sblob(sid):
        r = rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid})
        return json.loads(r[0][0]) if r and r[0][0] else {}

    def room_keys(sid):
        return {(json.loads(r[1]) if r[1] else {}).get("plan_key") for r in rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.blob",
            {"s": sid})}

    mint_bad = []
    for sid, kind in ((wm_new, "Watermill"), (wi_new, "Windmill")):
        made = ensure_structure_interior(conn, sid)
        b = sblob(sid)
        stamp = b.get("landmark_plan") or {}
        mach = b.get("machine") or {}
        angle = float(b.get("angle") or 0.0)
        want_plan = lp.plan_landmark(kind, sid, None, None, lp.mill_opts_of(b, kind))
        if not (made is True and room_keys(sid) == {r["key"] for r in want_plan["rooms"]}
                and stamp.get("kind") == kind and stamp.get("version") == 2
                and stamp.get("kit") in lp.MILL_KITS and stamp.get("pairs") in (1, 2)
                and stamp.get("angle") == angle
                and mach.get("kind") == kind.lower() and mach.get("version") == 1 and len(mach.get("parts", [])) >= 13
                and ensure_structure_interior(conn, sid) is False):
            mint_bad.append(f"{kind}: made={made} stamp={stamp} parts={len(mach.get('parts', []))}")
        # the descriptor is the plan's, turned and moved by the lot (local 48, 52) exactly as emit gives it
        nodes3, edges3 = [], []
        exp = lp.emit_landmark_interior(want_plan, nodes3, edges3, sid, 48.0, 52.0, angle, 1.0, None)["machine"]
        if mach.get("parts") != exp["parts"]:
            mint_bad.append(f"{kind}: the stored machine is not the plan's emitted descriptor")
        # the rooms' kit is the stamp's
        kits = {(json.loads(r[0]) if r[0] else {}).get("style", {}).get("kit") for r in rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.blob", {"s": sid})}
        if kits != {stamp.get("kit")}:
            mint_bad.append(f"{kind}: room kits {kits} vs stamp {stamp.get('kit')}")
        # no AssetPoint was minted for a machine part
        an = {r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                                  "WHERE a.type = 'AssetPoint' RETURN a.name", {"s": sid})}
        if an & {"Pit Wheel", "Waterwheel", "Runner Stone", "Millstone", "Hopper", "Great Spur", "Bed Stone"}:
            mint_bad.append(f"{kind}: machine AssetPoints {an}")
    check("P3 an unminted Watermill (lot angle 37) and Windmill (angle 212) under a wilderness point are planned by "
          "ensure_structure_interior: the rooms by plan_key, the `landmark_plan` stamp, the `machine` descriptor "
          "(the plan's, turned and placed by the lot) on the Structure's blob, the stamp's kit on every room, and a "
          "second entry creates nothing", not mint_bad, "; ".join(mint_bad[:3]))
    # the old-style mills are untouched by anything above
    old_bad = []
    for sid in (wm_old, wi_old):
        b = sblob(sid)
        keys = room_keys(sid)
        if "landmark_plan" in b or "machine" in b or keys != {None} or ensure_structure_interior(conn, sid) is not False:
            old_bad.append(f"{sid}: {sorted(b)} {keys}")
    check("P3 an old-style mill (minted by poi_generator: no plan_key, no stamp) keeps its interior: entry does not "
          "re-plan it, and no stamp or machine appears on its blob", not old_bad, "; ".join(old_bad))

    # the host step and the exterior
    from db import wild_map as wm
    host_bad = []
    for sid, kind in ((wm_new, "Watermill"), (wi_new, "Windmill"), (wm_host, "Watermill"), (wi_host, "Windmill"),
                      (wm_old, "Watermill"), (wi_old, "Windmill")):
        try:
            if sid in (wm_host, wi_host):
                # a mill whose FIRST touch is the host step: the host step mints it, then writes the blob back
                # (`wild_host`) -- from the blob as the mint left it, or the stamp is erased
                if room_keys(sid) != set():
                    host_bad.append(f"{sid}: not hollow at the start")
            rid = oc.ensure_landmark_host(conn, sid)
            b = sblob(sid)
            stamped = sid in (wm_new, wi_new, wm_host, wi_host)
            if not rid or "wild_host" not in b:
                host_bad.append(f"{sid}: no host ({rid})")
            if stamped and not (b.get("landmark_plan") and (b.get("machine") or {}).get("parts")):
                host_bad.append(f"{sid}: the host step ERASED the stamp / machine (stale blob write)")
            if not stamped and ("landmark_plan" in b or "machine" in b):
                host_bad.append(f"{sid}: an old mill grew a stamp")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            host_bad.append(f"{sid}: {exc}")
    check("P3 the host step (ensure_landmark_host) wires a wild room to each of the six mills (two of them minted BY it) and keeps a stamped "
          "mill's `landmark_plan` and `machine` (it writes the blob back: it must work from the blob as the mint "
          "left it)", not host_bad, "; ".join(host_bad))

    ext_bad = []
    for sid, kind, stamped in ((wm_new, "Watermill", True), (wi_new, "Windmill", True),
                               (wm_host, "Watermill", True), (wi_host, "Windmill", True),
                               (wm_old, "Watermill", False), (wi_old, "Windmill", False)):
        try:
            f = wm.facts(conn, sid)
            lm = f["landmark"]
            shapes = [b["shape"] for b in lm["massing"]]
            if bool(f.get("stamped_mill")) is not stamped:
                ext_bad.append(f"{sid}: stamped_mill {f.get('stamped_mill')}")
            if stamped:
                want = ["box", "wheel"] if kind == "Watermill" else ["tower", "sails"]
                if shapes != want:
                    ext_bad.append(f"{sid}: stamped massing {shapes}, wanted {want}")
                mach = sblob(sid)["machine"]
                if kind == "Watermill":
                    wb = next(b for b in lm["massing"] if b["shape"] == "wheel")
                    wp = next(p for p in mach["parts"] if p["part"] == "waterwheel")
                    if math.hypot(wb["x"] - wp["x"], wb["z"] - wp["y"]) > 0.02 or abs(wb["r"] - wp["r"]) > 1e-6:
                        ext_bad.append(f"{sid}: the outside wheel ({wb['x']},{wb['z']}) is not the machine's ({wp['x']},{wp['y']})")
                else:
                    sb = next(b for b in lm["massing"] if b["shape"] == "sails")
                    sp = next(p for p in mach["parts"] if p["part"] == "sails")
                    if math.hypot(sb["x"] - sp["x"], sb["z"] - sp["y"]) > 0.02:
                        ext_bad.append(f"{sid}: the outside sails ({sb['x']},{sb['z']}) are not the machine's ({sp['x']},{sp['y']})")
            else:
                # the OLD path: a box per room (and the tower + sails of a windmill, the wheel of a watermill)
                need = {"box", "tower", "sails"} if kind == "Windmill" else {"box", "wheel"}
                if not need <= set(shapes) or "landmark_plan" in sblob(sid):
                    ext_bad.append(f"{sid}: old massing {shapes}")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            ext_bad.append(f"{sid}: {exc}")
    check("P3 a STAMPED mill's exterior is the plan's (box + wheel; tower + sails) with the wheel / sails at the "
          "machine's own place and radius; an UNSTAMPED old-style mill keeps the old exterior path (a box per room, "
          "the wheel / the tower and sails)", not ext_bad, "; ".join(ext_bad[:3]))

    # STAMP REPAIR (review 2026-11-01): the post-commit stamp write can be lost. Delete the stamp and the machine
    # from each minted mill's blob (the rooms stay), and the repair puts back the SAME stamp and machine; a whole
    # mill and an old-style one are left alone; the host step on a mill that lost its stamp keeps the same exterior.
    rep_bad = []
    for sid, kind in ((wm_new, "Watermill"), (wi_new, "Windmill"), (wm_host, "Watermill"), (wi_host, "Windmill")):
        try:
            whole = sblob(sid)
            gone = {k: v for k, v in whole.items() if k not in ("landmark_plan", "machine")}
            conn.execute("MATCH (s:LocationNode {id: $s}) SET s.blob = $b", {"s": sid, "b": json.dumps(gone)})
            if not lp.mill_stamp_wanted(conn, sid):
                rep_bad.append(f"{sid}: a mill that lost its stamp is not seen as needing repair")
            if lp.repair_mill_stamp(conn, sid) is not True:
                rep_bad.append(f"{sid}: the repair wrote nothing")
            back = sblob(sid)
            if back.get("landmark_plan") != whole.get("landmark_plan") or back.get("machine") != whole.get("machine"):
                rep_bad.append(f"{sid}: the repaired stamp {back.get('landmark_plan')} / machine is not the minted one "
                               f"({whole.get('landmark_plan')})")
            if {k: v for k, v in back.items() if k not in ("landmark_plan", "machine")} != gone:
                rep_bad.append(f"{sid}: the repair changed something else on the blob")
            if lp.repair_mill_stamp(conn, sid) is not False or lp.mill_stamp_wanted(conn, sid):
                rep_bad.append(f"{sid}: the repair is not idempotent")
            if sblob(sid) != back:
                rep_bad.append(f"{sid}: the second repair rewrote the blob")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            rep_bad.append(f"{sid}: {exc}")
    for sid in (wm_old, wi_old):
        before = sblob(sid)
        if lp.mill_stamp_wanted(conn, sid) or lp.repair_mill_stamp(conn, sid) is not False or sblob(sid) != before:
            rep_bad.append(f"{sid}: an old-style mill was touched by the repair")
    check("P3 the stamp repair: a minted mill whose `landmark_plan` and `machine` were lost (rooms kept) gets the SAME "
          "stamp (kit, pairs, mirror, angle) and machine back, nothing else on the blob changes, a second call "
          "writes nothing, and an old-style mill is never touched", not rep_bad, "; ".join(rep_bad[:3]))

    # the wheel stands in water: the layout's nearest river (or the dug leat) is within the wheel's reach
    water_bad = []
    for sid in (wm_new,):
        try:
            got = wm.ensure_map(conn, sid)
            lay = got["wild_layout"]
            wheel = next(b for b in lay["landmark"]["massing"] if b["shape"] == "wheel")
            best = 1e9
            for w in lay.get("water", []):
                if w.get("kind") != "river" or not w.get("line"):
                    continue
                pts_ = w["line"]
                for (ax_, az_), (bx_, bz_) in zip(pts_, pts_[1:]):
                    ex, ez = bx_ - ax_, bz_ - az_
                    ll = ex * ex + ez * ez
                    t = 0.0 if ll < 1e-12 else max(0.0, min(1.0, ((wheel["x"] - ax_) * ex + (wheel["z"] - az_) * ez) / ll))
                    best = min(best, math.hypot(wheel["x"] - (ax_ + t * ex), wheel["z"] - (az_ + t * ez)) - float(w["width"]) / 2.0)
            reach = float(wheel["r"]) * 0.5 + 0.8
            # the client hangs the wheel at the descriptor's hub (low, <= 1.2 m) and the race's water stands at
            # hub - r + 0.42 in the layout's y (pad 0): the lowest buckets 0.42 m in it
            mach_w = next(p for p in sblob(sid)["machine"]["parts"] if p["part"] == "waterwheel")
            pit = next(p for p in sblob(sid)["machine"]["parts"] if p["part"] == "pit_wheel")
            want_lvl = mach_w["h"] - mach_w["r"] + 0.42
            lv = [w for w in lay.get("water", []) if w.get("kind") == "river" and w.get("line")
                  and abs(float(w["level"]) - want_lvl) < 0.02]
            if not (mach_w["h"] <= 1.2 and abs(pit["h"] - mach_w["h"]) < 1e-6 and lv):
                water_bad.append(f"{sid}: hub {mach_w['h']} pit {pit['h']} want race level {want_lvl:.2f}, "
                                 f"water {[w.get('level') for w in lay.get('water', [])]}")
            if best > reach:
                water_bad.append(f"{sid}: water {best:.1f} m from the wheel (reach {reach:.1f} m)")
            # NO FLOATING WATER (review 2026-11-01): every vertex of the race's water line stands over a bed dug
            # below its level (wild/water.ts floats the surface at bed + 0.06 where the bed is higher)
            import numpy as np
            hts = wm.load_heights(sid)
            cxl, czl = lay["center"]
            n_pts, high = 0, []
            for w in lv:
                for (px_, pz_) in w["line"]:
                    n_pts += 1
                    bed = float(wm._sample(hts, px_ - cxl, pz_ - czl)[0])
                    if bed > float(w["level"]) - 0.05 + 0.02:
                        high.append(f"({px_ - cxl:.0f},{pz_ - czl:.0f}) bed {bed:.2f} > level {w['level']}")
            if high or n_pts < 2:
                water_bad.append(f"{sid}: the race's water line floats over {len(high)} of {n_pts} un-dug points: "
                                 f"{high[:3]}")
            if wm.validate_layout(lay, got["terrain"]):
                water_bad.append(f"{sid}: layout invalid {wm.validate_layout(lay, got['terrain'])[:2]}")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            water_bad.append(f"{sid}: {exc}")
    check("P3 the stamped watermill's wheel stands in its water (works.ts hangs the lowest bucket 0.42 m under the "
          "surface when the water is within R/2 + 0.8 m of the hub): a river or the dug leat reaches it, and the "
          "layout validates", not water_bad, "; ".join(water_bad))

    # ===== P4: THE DRIVE ================================================================================
    from db import mill_drive
    noon = (datetime.date(1066, 10, 14), 12 * 60)
    midnight = (datetime.date(1066, 10, 14), 0)
    clear = {"sky": "clear", "storm": False, "strength": 0.0, "lying": 0.0, "temp": 8.0, "wind": [1.0, 0.0]}
    d_bad = []
    d_noon = mill_drive.drive(conn, wm_new, weather=clear, when=noon)
    d_night = mill_drive.drive(conn, wm_new, weather=clear, when=midnight)
    if not (0.0 < d_noon["drive"] <= 1.7 and d_night["drive"] == 0.0 and d_noon["sluice"] == "open"):
        d_bad.append(f"noon/night {d_noon} / {d_night}")
    d_snow = mill_drive.drive(conn, wm_new, weather={**clear, "lying": 0.8, "temp": -6.0}, when=noon)
    d_frost = mill_drive.drive(conn, wm_new, weather={**clear, "lying": 0.1, "temp": -9.0}, when=noon)
    if not (d_snow["drive"] == 0.0 and d_snow["sluice"] == "shut" and d_frost["drive"] > 0.0):
        d_bad.append(f"snow/frost {d_snow} / {d_frost}  (a hard air frost alone must not stop it)")
    d_rain = mill_drive.drive(conn, wm_new, weather={**clear, "sky": "rain", "strength": 0.8}, when=noon)
    d_storm = mill_drive.drive(conn, wm_new, weather={**clear, "sky": "rain", "storm": True, "strength": 0.95}, when=noon)
    if not (d_rain["drive"] >= d_noon["drive"] and d_storm["drive"] == 1.7):
        d_bad.append(f"rain/storm {d_rain} / {d_storm}")
    # a heavy snowfall is `storm` in the weather entry, and it is not a spate (review 2026-11-01)
    d_blizzard = mill_drive.drive(conn, wm_new, weather={**clear, "sky": "snow", "storm": True, "strength": 0.95,
                                                         "lying": 0.2, "temp": -3.0}, when=noon)
    if not (0.0 < d_blizzard["drive"] < 1.7):
        d_bad.append(f"snowstorm {d_blizzard}")
    # a windmill: a gale reefs it, a calm reefs it, a breeze turns it; and it stands at night
    w_gale = mill_drive.drive(conn, wi_new, weather={**clear, "sky": "rain", "storm": True, "strength": 0.95}, when=noon)
    w_night = mill_drive.drive(conn, wi_new, weather=clear, when=midnight)
    seen_calm = seen_blow = False
    for dday in range(40):
        for hour in (8, 11, 14, 17):
            r = mill_drive.drive(conn, wi_new, weather=clear, when=(datetime.date(1066, 10, 14) + datetime.timedelta(days=dday), hour * 60))
            if r["drive"] == 0.0 and r["reefed"] is True:
                seen_calm = True
            if 0.0 < r["drive"] <= 1.5 and r["reefed"] is False:
                seen_blow = True
    if not (w_gale["drive"] == 0.0 and w_gale["reefed"] is True and w_night["drive"] == 0.0 and seen_calm and seen_blow):
        d_bad.append(f"windmill gale/night/calm/blow {w_gale} / {w_night} / {seen_calm} / {seen_blow}")
    fb = mill_drive.drive(conn, "loc_no_such_mill", weather=clear, when=noon)
    live = mill_drive.drive(conn, wm_new)
    if not (fb == {"drive": 0.6, "drive_reason": "fallback"} and 0.0 <= live["drive"] <= 1.7 and live["drive_reason"] != "fallback"):
        d_bad.append(f"fallback/live {fb} / {live}")
    check("P4 drive: a watermill 0 at night and > 0 at noon on a normal day, 0 with its sluice shut under heavy lying "
          "snow (an air frost of -9 alone leaves it turning), a spate in rain (1.7 in a storm); a windmill reefed and "
          "still in a gale, reefed when becalmed, turning in a breeze, still at night; a failure is the fallback; the "
          "live read works", not d_bad, "; ".join(d_bad[:3]))

    import world_api
    world_api.configure(conn)
    pay_bad = []
    for sid in (wm_new, wi_new):
        pay = world_api.world_building(sid)
        m = pay.get("machine")
        if not (m and m.get("parts") and 0.0 <= m.get("drive", -1) <= 1.7 and m.get("drive_reason")
                and ("sluice" in m if sid == wm_new else "reefed" in m)):
            pay_bad.append(f"{sid}: payload machine {m and sorted(m)}")
    for sid in (wm_old, wi_old):
        pay = world_api.world_building(sid)
        if "machine" in pay:
            pay_bad.append(f"{sid}: an old mill's payload carries a machine")
    check("P4 the building payload of a stamped mill carries `machine` (the parts, `drive`, `drive_reason`, and "
          "`sluice` / `reefed`); an old-style mill's carries none", not pay_bad, "; ".join(pay_bad))

    # ===== P5: THE BENCH ================================================================================
    from db import wild_stage
    st_bad = []
    for key, kind in (("watermill", "Watermill"), ("windmill", "Windmill")):
        host, note = wild_stage.stage_place(conn, key)
        host2, _note2 = wild_stage.stage_place(conn, key)
        b = sblob(host) if host else {}
        want_keys = {r["key"] for r in lp.plan_landmark(kind, host)["rooms"]}
        if not (host and host == host2 and oc.kind_of(b, None) == kind and lp.is_stamped_mill(b, kind)
                and want_keys <= room_keys(host) and (b.get("machine") or {}).get("parts")):
            st_bad.append(f"{key}: {host} / {host2} {note}")
    check("P5 wild_stage.stage_place('watermill' / 'windmill') stages a mill of the NEW plan (stamped, planned rooms, "
          "a machine) and finds the same one again", not st_bad, "; ".join(st_bad))


def river_surface(h, rv, cx, cz):
    """The river ribbon's surface at each station of the river line, as game/src/world/wild/water.ts builds it
    (riverMesh): the level, but no higher than the lower of the two banks read 1.5 m past the channel's edge (minus
    0.05) and no lower than 0.06 over the bed, smoothed over +-3 stations. [(x, z, surface)]."""
    import numpy as np
    from db import wild_map as wm
    pts = []
    for (ax, az), (bx, bz) in zip(rv["line"][:-1], rv["line"][1:]):
        n = max(1, math.ceil(math.hypot(bx - ax, bz - az) / 2.0))
        pts += [(ax + (bx - ax) * k / n, az + (bz - az) * k / n) for k in range(n)]
    pts.append(tuple(rv["line"][-1]))
    off = rv["width"] / 2.0 + 1.5
    s0 = []
    for i, p in enumerate(pts):
        a, b = pts[max(0, i - 1)], pts[min(len(pts) - 1, i + 1)]
        ll = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        tx, tz = (b[0] - a[0]) / ll, (b[1] - a[1]) / ll
        u, v = p[0] - cx, p[1] - cz
        bed = float(wm._sample(h, u, v)[0])
        bank = min(float(wm._sample(h, u - tz * off, v + tx * off)[0]), float(wm._sample(h, u + tz * off, v - tx * off)[0]))
        s0.append(max(min(rv["level"], bank - 0.05), bed + 0.06))
    out = []
    for i, p in enumerate(pts):
        lo, hi = max(0, i - 3), min(len(s0) - 1, i + 3)
        out.append((p[0], p[1], float(np.mean(s0[lo:hi + 1]))))
    return out


def run_riverside(conn):
    """P6: THE RIVERSIDE WATERMILL (user, 2026-11-01, on the review shot of the mill: "River looks like it dips and
    goes back up again, and why not rotate the building so the wheel is in line with the water?"). A watermill
    first entered beside a river is turned and sited so its wheel stands IN the river along the current."""
    from shapely.geometry import LineString, Point, Polygon
    from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior
    from db import wild_map as wm
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    N = 20
    nodes, edges, sids = [], [], []
    for i in range(N):
        pid = f"loc_millbank_pt_{i:02d}"
        sid = f"loc_millbank_wm_{i:02d}"
        sids.append(sid)
        nodes.append({"id": pid, "name": f"Bank {i}", "type": "Riverbank", "x": 420.0 + 10 * i, "y": 420.0 + 7 * i,
                      "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0,
                      "z_level": 0, "blob": None})
        edges.append({"type": "CONTAINS", "from": county, "to": pid})
        nodes.append({"id": sid, "name": "Watermill", "type": "Structure", "x": 421.0 + 10 * i, "y": 421.0 + 7 * i,
                      "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                      "z_level": 0, "blob": {"kind": "Watermill", "charter_subcategory": "Watermill"}})
        edges.append({"type": "CONTAINS", "from": pid, "to": sid})
    # one mill MINTED BEFORE this change: rooms already stand (its lot angle was the road's), no `mill_bank`
    old_pid, old_sid = "loc_millbank_pt_old", "loc_millbank_wm_old"
    nodes.append({"id": old_pid, "name": "Bank old", "type": "Riverbank", "x": 700.0, "y": 700.0, "elevation": 1.0,
                  "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0, "blob": None})
    edges.append({"type": "CONTAINS", "from": county, "to": old_pid})
    nodes.append({"id": old_sid, "name": "Watermill", "type": "Structure", "x": 701.0, "y": 701.0, "elevation": 1.0,
                  "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0, "z_level": 0,
                  "blob": {"kind": "Watermill", "charter_subcategory": "Watermill", "angle": 37.0}})
    edges.append({"type": "CONTAINS", "from": old_pid, "to": old_sid})
    _insert_nodes_edges(conn, nodes, edges)

    def sblob(sid):
        r = rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid})
        return json.loads(r[0][0]) if r and r[0][0] else {}

    # the old-style one is minted first, by the angle it carries (as every mill was before the host step turned it)
    ensure_structure_interior(conn, old_sid)
    old_before = sblob(old_sid)
    old_rooms_before = {r[0]: r[1] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.polygon",
        {"s": old_sid})}

    turn_bad, geo_bad, leat_bad, door_bad, dip_bad, bed_bad, foot_bad = [], [], [], [], [], [], []
    n_mirror = n_unmirror = n_ford = 0
    for sid in sids:
        try:
            oc.ensure_landmark_host(conn, sid)
            b = sblob(sid)
            bank, angle, stamp = b.get("mill_bank"), b.get("angle"), b.get("landmark_plan") or {}
            if bank is None or angle is None:
                turn_bad.append(f"{sid}: not turned (mill_bank {bank}, angle {angle})")
                continue
            mirrored = bool(stamp.get("mirror"))
            n_mirror += 1 if mirrored else 0
            n_unmirror += 0 if mirrored else 1
            want = (bank + 90.0) % 360.0 if mirrored else (bank - 90.0) % 360.0
            if abs((want - angle + 180.0) % 360.0 - 180.0) > 0.11 or stamp.get("angle") != angle:
                turn_bad.append(f"{sid}: angle {angle} / stamp {stamp.get('angle')} for bank {bank} mirror {mirrored}")
            h, layout, _terrain = wm.build(conn, sid)
            f = wm.facts(conn, sid)
            cx, cz = f["center"]
            lm = layout["landmark"]
            wb = next(x for x in lm["massing"] if x["shape"] == "wheel")
            rivers = [w for w in layout["water"] if w["kind"] == "river"]
            if len(rivers) != 1:
                leat_bad.append(f"{sid}: {len(rivers)} river entries (a leat was dug beside a river)")
            rv = rivers[0]
            ls = LineString(rv["line"])
            wp = Point(wb["x"], wb["z"])
            hw = rv["width"] / 2.0
            # the wheel's axle perpendicular to the current, within 15 degrees
            s = ls.project(wp)
            p0, p1 = ls.interpolate(max(0.0, s - 4.0)), ls.interpolate(min(ls.length, s + 4.0))
            fl = math.hypot(p1.x - p0.x, p1.y - p0.y) or 1.0
            fx, fz = (p1.x - p0.x) / fl, (p1.y - p0.y) / fl
            ax_, az_ = math.cos(math.radians(wb["yaw"])), math.sin(math.radians(wb["yaw"]))
            ang = math.degrees(math.acos(min(1.0, abs(ax_ * fx + az_ * fz))))
            # the river does not bend at the mill: the chord of +-30 m runs within 3 degrees of the local flow
            c0, c1 = ls.interpolate(max(0.0, s - 30.0)), ls.interpolate(min(ls.length, s + 30.0))
            cl = math.hypot(c1.x - c0.x, c1.y - c0.y) or 1.0
            bend = math.degrees(math.acos(min(1.0, abs(((c1.x - c0.x) * fx + (c1.y - c0.y) * fz) / cl))))
            if bend > 3.0:
                geo_bad.append(f"{sid}: the river bends {bend:.1f} deg within 30 m of the wheel")
            # the wheel over the water, the lowest bucket 0.2-0.8 m under its surface
            lowest = wb["hub"] - wb["r"]
            depth = rv["level"] - lowest
            if not (ls.distance(wp) < hw and 75.0 <= ang <= 90.5 and 0.2 <= depth <= 0.8
                    and abs(rv["level"] - wb["level"]) < 0.02):
                geo_bad.append(f"{sid}: wheel {ls.distance(wp):.2f} from the line (half width {hw:.1f}), axle {ang:.1f} deg "
                               f"to the flow, lowest bucket {depth:.2f} under the water, level {rv['level']} vs "
                               f"the plan's {wb['level']}")
            # the clearance under the riverward half of the wheel (the wall side is the quay)
            tx_, tz_ = (ls.interpolate(s + 0.0).x - wp.x), (ls.interpolate(s + 0.0).y - wp.y)
            tl = math.hypot(tx_, tz_) or 1.0
            tx_, tz_ = tx_ / tl, tz_ / tl
            bed_r = float(wm._sample(h, wb["x"] - cx + tx_ * 0.5, wb["z"] - cz + tz_ * 0.5)[0])
            if bed_r > rv["level"] - 0.42 - 0.2:
                bed_bad.append(f"{sid}: bed under the riverward half of the wheel {rv['level'] - bed_r:.2f} m under the water")
            # the mill is not standing in the water; the door is dry, away from the water, and the track starts at it
            fp = Polygon(lm["footprint"])
            if ls.distance(fp) < hw - 0.05:
                foot_bad.append(f"{sid}: the footprint is {hw - ls.distance(fp):.2f} m into the channel")
            door = Point(lm["door"])
            ddx, ddz = lm["door_dir"]
            tr = [r for r in layout["roads"] if r["cls"] == "track"]
            step = (lm["door"][0] + 1.5 * ddx, lm["door"][1] + 1.5 * ddz)
            if not (tr and Point(tr[0]["pts"][0]).distance(door) < 9.0 and ls.distance(door) > hw + 3.0
                    and ls.distance(Point(*step)) > hw + 1.5 and ls.distance(Point(tr[0]["pts"][0])) > hw + 1.5
                    and abs(ddx * fx + ddz * fz) > 0.9):
                door_bad.append(f"{sid}: track {bool(tr)}, door {ls.distance(door) - hw:.1f} m from the water, door "
                                f"direction vs the flow {abs(ddx * fx + ddz * fz):.2f}")
            # the surface does not dip through the mill's reach (60 m either side), fords included
            prof = river_surface(h, rv, cx, cz)
            near = [z for (x, y, z) in prof if math.hypot(x - wb["x"], y - wb["z"]) <= 60.0]
            n_ford += 1 if rv.get("fords") else 0
            if max(near) - min(near) > 0.05 or min(near) < rv["level"] - 0.05:
                dip_bad.append(f"{sid}: the surface runs {min(near):.2f}..{max(near):.2f} against the level {rv['level']}")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            turn_bad.append(f"{sid}: {exc}")
    check(f"P6 {N} watermills first entered beside a river are TURNED to it (the host step writes `mill_bank` and the "
          f"angle bank -+ 90 for the stream side the stamp's mirror names; {n_unmirror} unmirrored, {n_mirror} mirrored)",
          not turn_bad and n_mirror > 0 and n_unmirror > 0, "; ".join(turn_bad[:3]))
    check("P6 the riverside wheel's axle is perpendicular to the local flow within 15 degrees, its centre lies over the "
          "river's water, its lowest bucket is 0.2-0.8 m under the surface, and the river's level is the plan's",
          not geo_bad, "; ".join(geo_bad[:3]))
    check("P6 no leat is dug beside a river in the wheel's reach: the layout's water is the river alone",
          not leat_bad, "; ".join(leat_bad[:3]))
    check("P6 the bed under the riverward half of the wheel clears its lowest bucket (the wheel's pool)",
          not bed_bad, "; ".join(bed_bad[:3]))
    check("P6 the mill's footprint stays out of the channel", not foot_bad, "; ".join(foot_bad[:3]))
    check("P6 the door is reachable: dry, off the water, facing along the bank, a track starts at it and begins on dry "
          "ground", not door_bad, "; ".join(door_bad[:3]))
    check(f"P6 THE RIVER DOES NOT DIP: the ribbon's surface (water.ts' rule) is level to 0.05 m over 60 m either side "
          f"of the wheel, {n_ford} of the {N} with a ford in the layout", not dip_bad, "; ".join(dip_bad[:3]))

    # a mill that already has rooms is never turned or moved under them
    oc.ensure_landmark_host(conn, old_sid)
    old_after = sblob(old_sid)
    old_rooms_after = {r[0]: r[1] for r in rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.polygon",
        {"s": old_sid})}
    f_old = wm.facts(conn, old_sid)
    check("P6 a mill that already stood (rooms, the road's angle) is NOT turned: same angle, no `mill_bank`, same "
          "rooms, and its layout keeps the old river / leat siting",
          old_after.get("angle") == old_before.get("angle") == 37.0 and "mill_bank" not in old_after
          and all(old_rooms_after.get(k) == v for k, v in old_rooms_before.items())
          and f_old.get("bank_mill") is None,
          f"{old_before.get('angle')} -> {old_after.get('angle')}, mill_bank {old_after.get('mill_bank')}, "
          f"rooms same {all(old_rooms_after.get(k) == v for k, v in old_rooms_before.items())}, "
          f"bank_mill {f_old.get('bank_mill')}")
    again = {sid: sblob(sid).get("angle") for sid in sids[:4]}
    for sid in sids[:4]:
        oc.ensure_landmark_host(conn, sid)
    check("P6 entering a turned mill again changes nothing (angle and mill_bank stay)",
          all(sblob(sid).get("angle") == again[sid] and sblob(sid).get("mill_bank") is not None for sid in sids[:4]))


def main():
    work = tempfile.mkdtemp(prefix="mill_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "mill_probe"))
            ph.assert_single_identity()
            run(conn)
            run_riverside(conn)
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
