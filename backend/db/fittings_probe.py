"""
Fittings probe — every room that should have light has real fittings
(the room-lighting epic, WP-FIT; plans/room-lighting-build.md section 4).

THE CONTRACT THIS PINS
----------------------
Castles used to stand a hearth, a brazier, a candle stand and a rare hanging
lamp, and about forty kinds of room had no light at all. The furnisher
(castle_plan._furnish_rooms -> _furnish_lights, outdoor_light_spots) now ADDS
the design's fittings after each room's own furniture, and poi_generator does
the same for houses. What must hold:

  F1  nothing that stood before moved or vanished: every piece the
      furnishing stood without the lights stands at the very same spot with
      the lights, under its own name or its wealth's variant of a Candle
      Stand (Candelabrum / Rushlight Holder).
  F2  every room whose schedule class is hall / common / chamber / nursery /
      sacred / watch / passage has at least one light-bearing fitting; the
      stores and cellars (pantry, larder, cellar_store, wine_cellar,
      undercroft, well_chamber) have none.
  F3  placement: every NEW fitting stands inside its room's true outline and
      out of every doorway (a floor stand out of the door's whole keep-clear
      circle, a wall-hung light at least out of its opening and a hand past
      the jambs); every wall-hung one is ON a wall — within 0.4 m of the
      inner face of the wall nearest it, facing into the room; none overlaps
      furniture (a floor stand any piece, a wall-hung light any TALL piece).
  F4  courts have braziers, open roofs have cressets, gate passages torch
      brackets, guard rooms and porter lodges a torch bracket, great halls
      2-4 torch brackets, kitchens a wall sconce, christian/abrahamic chapels
      a Sanctuary Lamp.
  F5  wealth: a rich castle shows Candelabra (and no rushlight in a
      chamber); a poor one Rushlight Holders and no Candle Stand outside a
      sacred room and no Candelabrum anywhere.
  F6  names: every fitting placed is one of the design's names exactly.
  F7  the OUTDOOR lights are a pure function of the plan: the light
      AssetPoints emitted into courts, walks and gate passages are exactly
      castle_plan.outdoor_light_spots(plan) (name, spot, storey, yaw), the
      same on every call and at every wealth.
  F8  houses (poi_generator): a tavern's or inn's entry room has a Lantern by
      the front door (on the front wall, clear of the door); every hall has a
      light; a poor household has Rushlight Holders and no Candle Stand; a
      building regenerates identically.
  F9  (world copy) ensure_castle_plan's wealth stamp is castle_style's, and a
      plan cached without one gains it (castle_plan.stamp_cached_wealth).

Pure plan path for F1-F8 (solve_plan + emit_interior into lists; no
database). F9 runs only on a world copy (SOVEREIGN_WORLD_DIR, which
run_probes sets): it opens the copy's database READ-ONLY and writes one plan
file into the copy's own plan cache, never the live world's.

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe fittings_probe
"""
import collections
import contextlib
import io
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import castle_plan as cp  # noqa: E402
from db import room_catalog as rc  # noqa: E402
from db.castle_grammar import doors as door_table  # noqa: E402
from db.test_castle_plan import fake_manifest  # noqa: E402

PASSED, FAILED = [], []
_fail_counts = collections.Counter()


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    if not cond:
        _fail_counts[name.split(" ")[0]] += 1
        if _fail_counts[name.split(" ")[0]] <= 12:
            print("FAIL " + name + (f" — {detail}" if detail else ""))


LIT_CLASSES = ("hall", "common", "chamber", "nursery", "sacred", "watch", "passage")
STORES = ("pantry", "larder", "cellar_store", "wine_cellar", "undercroft", "well_chamber")
VARIANTS = {"Candle Stand": {"Candle Stand", "Candelabrum", "Rushlight Holder"}}
FAITHS = (None, "rel_sunni", "rel_norse", "rel_orthodox", "rel_atheism")
CASES = [(tier, seed) for tier in (1, 2, 3, 4, 5) for seed in (1, 2, 3)]


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def baseline(plan):
    """The furnishing with no lights, per plan key: [(name, x, y, facing)]."""
    out = collections.defaultdict(list)

    def rec(name, x, y, z, key, facing=None):
        out[key].append((name, float(x), float(y), facing))
    quiet(cp._furnish_rooms, plan, lambda k: k, cp._door_points_by_room(plan), rec,
          cp._MidDraws(), lights=False)
    return out


def emitted(plan):
    """emit_interior into lists at lot angle 0, offset 0 (layout == plan frame):
    {plan key: [(name, x, y, yaw)]}, and {plan key: room node}."""
    nodes, edges = [], []
    quiet(cp.emit_interior, plan, nodes, edges, "probe_struct", 0.0, 0.0, 0.0, 0.0, "parent")
    by_id = {n["id"]: n for n in nodes}
    room_of = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    rooms = {}
    for n in nodes:
        if n["type"] == "Room":
            rooms[n["blob"]["plan_key"]] = n
    assets = collections.defaultdict(list)
    for n in nodes:
        if n["type"] != "AssetPoint":
            continue
        room = by_id.get(room_of.get(n["id"]))
        if room is None or room["type"] != "Room":
            continue
        yaw = (n.get("blob") or {}).get("yaw")
        assets[room["blob"]["plan_key"]].append((n["name"], float(n["local_x"]), float(n["local_y"]), yaw))
    return assets, rooms, nodes


def mid_emit(plan):
    """_furnish_rooms WITH lights through a plain recorder (the _MidDraws
    stream, as the baseline): {plan key: [(name, x, y, facing)]}."""
    out = collections.defaultdict(list)

    def rec(name, x, y, z, key, facing=None):
        out[key].append((name, float(x), float(y),
                         None if facing is None else (float(facing[0]), float(facing[1]))))
    quiet(cp._furnish_rooms, plan, lambda k: k, cp._door_points_by_room(plan), rec, cp._MidDraws())
    return out


def split_new(before, after):
    """Match every baseline piece to the lit furnishing by spot. Returns
    (missing_or_moved, new pieces)."""
    pool = list(after)
    missing = []
    for name, x, y, _f in before:
        hit = None
        for i, (n2, x2, y2, _f2) in enumerate(pool):
            if abs(x - x2) < 1e-6 and abs(y - y2) < 1e-6 and n2 in VARIANTS.get(name, {name}):
                hit = i
                break
        if hit is None:
            missing.append((name, round(x, 3), round(y, 3)))
        else:
            pool.pop(hit)
    return missing, pool


def inner_face_dist(lr, px, py):
    """(distance in from the nearest edge's wall inner face, that edge)."""
    best = None
    for i, ((ax, ay), (bx, by)) in enumerate(lr.edges):
        d = cp._seg_dist(px, py, ax, ay, bx, by) - (rc.WALL_CLEAR + lr.insets[i])
        if best is None or d < best[0]:
            best = (d, i)
    return best


table = collections.defaultdict(collections.Counter)      # role -> counter (middling runs)
wealth_names = {w: collections.Counter() for w in cp.WEALTHS}
relaxed_doors = 0
over_low = 0
new_total = 0

for tier, seed in CASES:
    fort = f"fit_{tier}_{seed}"
    faith = FAITHS[(tier + seed) % len(FAITHS)]
    plan = quiet(cp.solve_plan, fort, fake_manifest(tier, seed), {}, faith_id=faith)
    # The castle grammar names the chapel for the faith but does not stamp
    # plan["faith"] (only the legacy quadrangle solver did), so every grammar
    # chapel is furnished christian; set it here so the other faiths'
    # furnishing and lights are exercised too.
    if faith:
        plan["faith"] = faith
    grp = cp._faith_group(plan.get("faith"))
    rooms_by_key = {r["key"]: r for r in plan["rooms"]}
    classes = None
    try:
        from db.keep_dims import _Classes
        classes = _Classes(plan)
    except Exception:
        pass
    door_pts = cp._door_points_by_room(plan)
    spots_by_wealth = {}
    for wealth in cp.WEALTHS:
        plan["wealth"] = wealth
        tag = f"T{tier}s{seed}/{wealth}"
        before = baseline(plan)
        lit = mid_emit(plan)
        assets, room_nodes, nodes = emitted(plan)

        # F7: the outdoor lights ARE outdoor_light_spots(plan)
        spots = cp.outdoor_light_spots(plan)
        spots2 = cp.outdoor_light_spots(plan)
        spots_by_wealth[wealth] = spots
        check(f"F7 {tag} outdoor_light_spots deterministic", spots == spots2)
        want = sorted((s["room_key"], s["name"], round(s["x"], 9), round(s["y"], 9), s["z_level"],
                       None if s["yaw"] is None else round(s["yaw"], 9)) for s in spots)
        got = []
        for key, lst in assets.items():
            r = rooms_by_key[key]
            if r["kind"] not in cp.OUTDOOR_LIGHT_ROLES:
                continue
            for name, x, y, yaw in lst:
                if name in rc.LIGHT_FITTINGS:
                    got.append((key, name, round(x, 9), round(y, 9), room_nodes[key]["z_level"],
                                None if yaw is None else round(yaw, 9)))
        got.sort()
        check(f"F7 {tag} emitted outdoor lights == outdoor_light_spots", got == want,
              f"{len(got)} emitted vs {len(want)} spots; first diff "
              f"{next(((a, b) for a, b in zip(got, want) if a != b), None)}")

        faith_lamp = grp in ("christian", "abrahamic")
        names_here = collections.Counter()
        for r in plan["rooms"]:
            key, kind = r["key"], r["kind"]
            cls = "chamber" if key == "solar" else cp.light_class(kind)
            missing, new = split_new(before.get(key, ()), lit.get(key, ()))
            # F1
            check(f"F1 {tag} {key} keeps its furniture", not missing, f"moved/vanished {missing[:3]}")
            pieces = lit.get(key, [])
            lights_here = [p for p in pieces if rc.LIGHT_NAME_RE.search(p[0])]
            # F2
            if cls in LIT_CLASSES:
                check(f"F2 {tag} {key} ({kind}) has a light", bool(lights_here))
            if kind in STORES:
                check(f"F2 {tag} {key} ({kind}) is dark", not lights_here, str(lights_here[:2]))
            # F6
            for p in new:
                check(f"F6 {tag} {key} new piece is a design name", p[0] in rc.LIGHT_FITTINGS, p[0])
            names_here.update(p[0] for p in pieces if p[0] in rc.LIGHT_FITTINGS)
            if wealth == "middling":
                table[kind]["rooms"] += 1
                table[kind]["lit"] += 1 if lights_here else 0
                for p in pieces:
                    if p[0] in rc.LIGHT_FITTINGS:
                        table[kind][p[0]] += 1
            # F3 placement of the NEW fittings
            if new:
                lr = cp._LitRoom(r, classes, door_pts.get(key, ()), None)
                others = [p for p in pieces if p not in new]
                for p in new:
                    name, x, y, facing = p
                    new_total += 1
                    wall = name in rc.WALL_MOUNTED
                    check(f"F3 {tag} {key} {name} inside its room", cp._pip(x, y, lr.pts),
                          f"({x:.2f},{y:.2f})")
                    need_rel = False
                    for dx, dy, cr in lr.doors:
                        d = math.hypot(x - dx, y - dy)
                        if d < cr - 1e-6:
                            need_rel = True
                        if name in (rc.BRAZIER, rc.CRESSET):
                            need = cr + 0.3          # a fire: the circle and its own bowl
                        elif wall:
                            need = cr - 0.25         # hung high: the opening and a hand past it
                        else:
                            need = cr                # on the floor: the whole keep-clear circle
                        check(f"F3 {tag} {key} {name} out of the doorway", d >= need - 1e-6,
                              f"{d:.2f} m from a door (clear_r {cr})")
                    relaxed_doors += 1 if need_rel else 0
                    if wall:
                        d_in, ei = inner_face_dist(lr, x, y)
                        check(f"F3 {tag} {key} {name} on a wall", -0.01 <= d_in <= 0.4,
                              f"{d_in:.2f} m in from the wall face")
                        (ax, ay), (bx, by) = lr.edges[ei]
                        L = math.hypot(bx - ax, by - ay) or 1.0
                        inward = (-(by - ay) / L, (bx - ax) / L)
                        check(f"F3 {tag} {key} {name} faces the room",
                              facing is not None and facing[0] * inward[0] + facing[1] * inward[1] >= 0.9,
                              f"facing {facing}")
                    elif name in rc.LIGHT_FITTINGS and name not in (rc.BRAZIER, rc.CRESSET):
                        d_in, _ei = inner_face_dist(lr, x, y)
                        check(f"F3 {tag} {key} {name} stands at a wall", -0.01 <= d_in <= 0.6,
                              f"{d_in:.2f} m in from the wall face")
                    half = rc.FITTING_R.get(name, 0.3)
                    for q in others + [o for o in new if o is not p]:
                        gap = rc.footprint_gap(x, y, q)
                        if wall and q[0] not in rc.TALL_PIECES:
                            if gap < half:
                                over_low += 1
                            continue
                        check(f"F3 {tag} {key} {name} clear of {q[0]}", gap >= half - 1e-6,
                              f"gap {gap:.2f} < {half}")
            # F4
            nm = collections.Counter(p[0] for p in pieces)
            if kind in cp.COURT_ROLES:
                check(f"F4 {tag} {key} court has a brazier", nm["Brazier"] >= 1)
            if kind == "battlements":
                _c, _a, _L, W = cp._axes(cp._ring_ccw(r)[1])
                if W > cp.WALK_MAX_W:
                    check(f"F4 {tag} {key} open roof has a cresset", nm["Cresset"] >= 1)
            if kind == "gate_passage":
                check(f"F4 {tag} {key} gate passage has a torch bracket", nm["Torch Bracket"] >= 1)
            if kind in ("guard_room", "porter_lodge"):
                check(f"F4 {tag} {key} {kind} has a torch bracket", nm["Torch Bracket"] >= 1)
            if kind == "great_hall":
                check(f"F4 {tag} {key} great hall 2-4 torch brackets", 2 <= nm["Torch Bracket"] <= 4,
                      str(nm["Torch Bracket"]))
            if kind in ("kitchen", "bakehouse", "brewhouse"):
                check(f"F4 {tag} {key} {kind} has a wall sconce", nm["Wall Sconce"] >= 1)
            if kind == "chapel" and faith_lamp:
                check(f"F4 {tag} {key} chapel has a sanctuary lamp", nm["Sanctuary Lamp"] >= 1)
            # F5 per room
            if wealth == "poor":
                if cp.light_class(kind) != "sacred":
                    check(f"F5 {tag} {key} poor: no Candle Stand", nm["Candle Stand"] == 0)
                check(f"F5 {tag} {key} poor: no Candelabrum", nm["Candelabrum"] == 0)
            if wealth == "rich" and (kind in cp._CHAMBER_CANDLE_ROLES or key == "solar"):
                check(f"F5 {tag} {key} rich chamber: no rushlight", nm["Rushlight Holder"] == 0)
        wealth_names[wealth].update(names_here)
        if wealth == "rich":
            check(f"F5 {tag} rich castle shows a Candelabrum", names_here["Candelabrum"] >= 1)
        if wealth == "poor":
            check(f"F5 {tag} poor castle shows a Rushlight Holder", names_here["Rushlight Holder"] >= 1)
    check(f"F7 T{tier}s{seed} outdoor lights do not vary with wealth",
          spots_by_wealth["rich"] == spots_by_wealth["middling"] == spots_by_wealth["poor"])

# ---- F8: houses --------------------------------------------------------------
from db.poi_generator import generate_house_interior, room_style  # noqa: E402

POOR_HOUSES = ("Cottage", "Longhouse", "Farmstead", "Large Farm House", "Fisherman's Hut",
               "Poorhouse", "Shepherd's Hut")
RICH_ENOUGH = ("Small House", "Big House", "Tavern", "Inn", "Great Tavern", "Guildhall",
               "Scribe", "Blacksmith", "Post House", "Church", "Barracks")


def house(sid, sub, w=10.0, l=12.0, angle=20.0):
    nodes, edges = [], []
    quiet(generate_house_interior, nodes, edges, sid, sub, 40.0, 60.0, w, l, angle, 0.0, "parent")
    return nodes, edges


house_table = collections.Counter()
for sub in POOR_HOUSES + RICH_ENOUGH:
    for k in range(4):
        sid = f"loc_fit_{sub}_{k}"
        w, l = 8.0 + 1.5 * k, 10.0 + k
        nodes, edges = house(sid, sub, w, l, 25.0 * k)
        again, _e2 = house(sid, sub, w, l, 25.0 * k)
        sig = lambda ns: [(n["type"], n["name"], round(n["local_x"], 6), round(n["local_y"], 6))  # noqa: E731
                          for n in ns if n["type"] in ("Room", "AssetPoint")]
        check(f"F8 {sub}#{k} regenerates identically", sig(nodes) == sig(again))
        by_id = {n["id"]: n for n in nodes}
        room_of = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
        per_room = collections.defaultdict(list)
        for n in nodes:
            if n["type"] == "AssetPoint":
                per_room[room_of[n["id"]]].append(n)
        names = collections.Counter(n["name"] for n in nodes if n["type"] == "AssetPoint")
        house_table.update({f"{sub}:{nm}": c for nm, c in names.items() if nm in rc.LIGHT_FITTINGS})
        if sub in POOR_HOUSES:
            check(f"F8 {sub}#{k} poor household: no Candle Stand", names["Candle Stand"] == 0)
        else:
            check(f"F8 {sub}#{k} no rushlight in a house that is not poor",
                  names["Rushlight Holder"] == 0)
        for n in nodes:
            if n["type"] != "Room":
                continue
            if (n.get("blob") or {}).get("style", {}).get("kind") == "hall":
                lit_ = [a for a in per_room.get(n["id"], ()) if rc.LIGHT_NAME_RE.search(a["name"])]
                check(f"F8 {sub}#{k} hall '{n['name']}' has a light", bool(lit_))
        if re.search(r"inn|tavern", sub, re.I):
            # the front door in the layout frame: (0, -l/2) turned and moved
            th = math.radians(25.0 * k)
            fx = 40.0 + (0.0 * math.cos(th) - (-l / 2) * math.sin(th))
            fy = 60.0 + (0.0 * math.sin(th) + (-l / 2) * math.cos(th))
            ent = [e for e in edges if e["type"] == "CONNECTS_TO" and e["from"] == "parent"]
            ent_room = ent[0]["to"] if ent else None
            lanterns = [a for a in per_room.get(ent_room, ()) if a["name"] == "Lantern"]
            check(f"F8 {sub}#{k} a Lantern in the entry room", len(lanterns) == 1, str(len(lanterns)))
            for a in lanterns:
                d_door = math.hypot(a["local_x"] - fx, a["local_y"] - fy)
                check(f"F8 {sub}#{k} the Lantern is by the door, clear of it",
                      1.0 <= d_door <= 3.5, f"{d_door:.2f} m from the door")
                # on the front wall: its distance to the front wall line
                nxw, nyw = -math.sin(th) * -1.0, math.cos(th) * -1.0   # outward normal of the front
                d_wall = -((a["local_x"] - fx) * nxw + (a["local_y"] - fy) * nyw)
                check(f"F8 {sub}#{k} the Lantern hangs on the front wall", 0.0 <= d_wall <= 0.4,
                      f"{d_wall:.2f} m in from the front wall line")

# ---- F9: the wealth stamp, on the world copy ----------------------------------
wd = os.environ.get("SOVEREIGN_WORLD_DIR")
db_path = os.path.join(wd, "world.kuzu") if wd else None
if db_path and os.path.exists(db_path):
    import kuzu  # noqa: E402
    from db.castle_style import castle_style  # noqa: E402
    db = kuzu.Database(db_path, read_only=True)
    conn = kuzu.Connection(db)
    res = conn.execute("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")
    forts = []
    while res.has_next():
        forts.append(res.get_next()[0])
    for fid in forts[:4]:
        want_w = quiet(castle_style, conn, fid, None).get("wealth")
        p = {"tier": 2}
        got_w = quiet(cp._stamp_wealth, conn, fid, p)
        check(f"F9 {fid} stamp == castle_style wealth", got_w == want_w and p["wealth"] == got_w,
              f"{got_w} vs {want_w}")
    # A plan cached before the epic has no wealth. The copy carries no plan
    # cache (run_probes copies the database only), so one is WRITTEN for a
    # real fort — into the copy's own assets, never the live world's.
    inside = os.path.normcase(os.path.abspath(cp.ASSETS_TIER3_DIR)).startswith(
        os.path.normcase(os.path.abspath(wd)))
    check("F9 the plan cache is the world copy's", inside, cp.ASSETS_TIER3_DIR)
    if inside and forts:
        fid = forts[0]
        raw = cp.load_cached_plan(fid)
        if raw is None:
            # stamped with the fort's own envelope, or ensure_castle_plan re-solves it
            # on sight (57d2d5dd: a plan whose envelope differs is an old plan)
            from db import castle_envelope as _ce_f9
            raw = quiet(cp.solve_plan, fid, fake_manifest(2, 7), {},
                        envelope=_ce_f9.read(conn, fid))
        raw = json.loads(json.dumps(raw))
        raw.pop("wealth", None)
        cp.save_plan(raw)
        cp._WEALTH_STAMPED.discard((cp.ASSETS_TIER3_DIR, fid))
        quiet(cp.stamp_cached_wealth, conn, fid)
        after = cp.load_cached_plan(fid)
        want_w = quiet(castle_style, conn, fid, after).get("wealth")
        check(f"F9 {fid} a cached plan with no wealth gains it",
              after is not None and after.get("wealth") == want_w,
              f"{after.get('wealth') if after else None} vs {want_w}")
        check(f"F9 {fid} and keeps every other number",
              after is not None and {k: v for k, v in after.items() if k != "wealth"} == raw)
        mtime = os.stat(cp._plan_path(fid)).st_mtime_ns
        quiet(cp.stamp_cached_wealth, conn, fid)
        check(f"F9 {fid} a second stamp writes nothing",
              os.stat(cp._plan_path(fid)).st_mtime_ns == mtime)
        again = quiet(cp.ensure_castle_plan, conn, fid)
        check(f"F9 {fid} ensure_castle_plan returns the stamped plan untouched",
              again == after)
    if inside:
        # (code review D4) a fort with NO cached plan is not remembered as
        # stamped: the plan cached for it later must still be looked at.
        ghost = "probe-fort-no-plan-d4"
        cp._WEALTH_STAMPED.discard((cp.ASSETS_TIER3_DIR, ghost))
        quiet(cp.stamp_cached_wealth, conn, ghost)
        check("F9 a fort with no cached plan is not marked stamped",
              (cp.ASSETS_TIER3_DIR, ghost) not in cp._WEALTH_STAMPED)
    conn.close()
    db.close()
else:
    print("  [F9] no world copy (SOVEREIGN_WORLD_DIR): the wealth stamp is not exercised")

# ---- the table ----------------------------------------------------------------
fit_names = ["Candle Stand", "Candelabrum", "Rushlight Holder", "Wall Sconce", "Torch Bracket",
             "Hanging Lamp", "Sanctuary Lamp", "Lantern", "Cresset", "Brazier"]
short = {"Candle Stand": "cand", "Candelabrum": "cdlb", "Rushlight Holder": "rush",
         "Wall Sconce": "scon", "Torch Bracket": "trch", "Hanging Lamp": "hlmp",
         "Sanctuary Lamp": "slmp", "Lantern": "lant", "Cresset": "cres", "Brazier": "braz"}
print(f"\nPER-ROLE FITTINGS (middling runs, {len(CASES)} plans)")
print(f"{'role':22s} {'class':8s} {'rooms':>5s} {'lit':>5s} " + " ".join(f"{short[n]:>5s}" for n in fit_names))
for kind in sorted(table):
    c = table[kind]
    print(f"{kind:22s} {cp.light_class(kind):8s} {c['rooms']:5d} {c['lit']:5d} "
          + " ".join(f"{c[n]:5d}" for n in fit_names))
print("\nBY WEALTH (all plans): " + "; ".join(
    f"{w}: " + ", ".join(f"{short[n]} {wealth_names[w][n]}" for n in fit_names if wealth_names[w][n])
    for w in cp.WEALTHS))
print(f"new fittings checked: {new_total}; wall-hung lights inside a door's keep-clear circle "
      f"(opening clear): {relaxed_doors}; wall-hung lights over a LOW piece: {over_low}")
print("HOUSES: " + ", ".join(f"{k} {v}" for k, v in sorted(house_table.items())))
if _fail_counts:
    print("FAILED checks by family: " + ", ".join(f"{k} x{v}" for k, v in sorted(_fail_counts.items())))
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
