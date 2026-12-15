"""Landmark v2 probe (POI interiors P1, 2026-11-01): the migration, the kits, the furnishing, the roofs.

db/landmark_plans.py (_V1_PLANNERS, the v2 planners, the stamp), db/landmark_zones.py (the furnishing), db/posture.py.

V1  THE FROZEN v1 (pure): for every one of the twelve built kinds x 4 keys x 4 water bearings,
    `plan_landmark(..., opts={"version": 1})` and its exterior hash to the digest recorded BEFORE P1
    (db/landmark_v1_golden.json): the rooms, rects, dress and the pens / jetty / tower / stilts / headframe / palisade
    / door of the exterior are byte for byte what an old landmark was minted with
V2  THE MIGRATION (real database copy): a landmark of each kind minted by v1 (rooms with plan_key, no plan_version, no
    stamp) is served v1 by the host step -- its exterior door is the v1 plan's, no stamp or plan_version is ever
    written onto it, the stamp repair refuses it -- and the Alpine Cabin (the one kind whose v2 rooms differ) keeps its
    two rooms; a NEW mint of each kind is v2 and stamped {kind, version 2, kit, mirror, angle} after the commit,
    every Room blob says plan_version 2, the stamp's kit is the rooms' kit; losing the stamp, the repair puts it back
    exactly; wild_stage stages a v2 or an unminted candidate, never a v1 interior

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe landmark_v2_probe
"""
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
from db import landmark_golden as gold  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import poi_generator as pg  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


BUILT = gold.BUILT_12
# (the forged Iron Bog, 2026-11-15: v2 only -- it has no frozen v1 plan, so it is in the furnishing checks, never the
# v1 golden or the v1 -> v2 migration)
BUILT_V2 = tuple(BUILT) + ("Iron Bog", "Vineyard")
UNPEOPLED = {"Smuggler's Cove", "Bandit Hideout"}
LIGHTABLE = re.compile(r"candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset", re.I)
# (the tags above are used by the module docstring's V1/V2; the furnishing checks below are V3-V6)


def biome_of_kind(kind):
    if kind == "Iron Bog":
        return "Wetlands"            # a forged site (poi_generator stamps it by a river), not a BIOME_LOCATIONS kind
    if kind == "Vineyard":
        return "Hills"               # a forged site (poi_generator stamps it by vine_land), not a BIOME_LOCATIONS kind
    return next(b for b, lst in pg.BIOME_LOCATIONS.items() if any(k == kind for k, _w in lst))


def run(conn):
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    # ===== V1: THE FROZEN v1 (pure) ================================================================
    with open(gold.GOLDEN_PATH, "r", encoding="utf-8") as f:
        recorded = json.load(f)
    now = gold.compute(lambda k, key, b: lp.plan_landmark(k, key, None, b, {"version": 1}), lp.exterior_of)
    bad = sorted(k for k in recorded if now.get(k) != recorded[k])
    check(f"V1 {len(recorded)} v1 plans + exteriors (12 kinds x {len(gold.KEYS)} keys x {len(gold.BEARINGS)} bearings) are "
          "byte-identical to the digests recorded before P1 (rooms, dress, pens, jetty, tower, stilts, headframe, "
          "palisade, door)", not bad and set(now) == set(recorded), "; ".join(bad[:3]))
    check("V1 the default plan_landmark is v2 (plan_version 2, a kit on every habitable surface room) for the twelve "
          "and still the mills' own for the mills",
          all(lp.plan_landmark(k, "loc_v2probe_k")["plan_version"] == 2 for k in BUILT_V2)
          and all("plan_version" not in lp.plan_landmark(k, "loc_v2probe_k") for k in lp.MILL_KINDS))

    # ===== V2: THE MIGRATION (real database copy) ===================================================
    from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior
    county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    pts = {}
    nodes, edges = [], []
    for i, biome in enumerate(sorted(oc.BIOMES)):
        pid = f"loc_v2probe_pt_{i:02d}"
        pts[biome] = pid
        nodes.append({"id": pid, "name": f"V2 {biome}", "type": biome, "x": 500.0 + 10 * i, "y": 500.0,
                      "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0,
                      "z_level": 0, "blob": None})
        edges.append({"type": "CONTAINS", "from": county, "to": pid})
    fresh, legacy = {}, {}
    for kind in sorted(BUILT):
        slug = kind.replace(" ", "_").replace(chr(39), "")
        for tag, store in (("new", fresh), ("old", legacy)):
            sid = f"loc_v2probe_{tag}_{slug}"
            store[kind] = sid
            nodes.append({"id": sid, "name": f"V2 {tag} {kind}", "type": "Structure", "x": 501.0, "y": 501.0,
                          "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                          "z_level": 0, "blob": {"kind": kind, "charter_subcategory": kind, "angle": 21.0}})
            edges.append({"type": "CONTAINS", "from": pts[biome_of_kind(kind)], "to": sid})
    _insert_nodes_edges(conn, nodes, edges)

    def blob_of(sid):
        raw = rows("MATCH (s:LocationNode {id: $i}) RETURN s.blob", {"i": sid})[0][0]
        return json.loads(raw) if raw else {}

    def room_blobs(sid):
        return [json.loads(r[0]) if r[0] else {} for r in rows(
            "MATCH (s:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.blob "
            "ORDER BY r.id", {"i": sid})]

    # the pre-P1 world: each legacy landmark minted by the FROZEN v1 plan through the emitter (rooms carry plan_key and
    # no plan_version; the Structure carries no stamp)
    for kind, sid in legacy.items():
        parent = pts[biome_of_kind(kind)]
        hc = 0 if kind in UNPEOPLED else oc.headcount_for(kind)
        plan = lp.plan_landmark(kind, sid, hc, lp._water_bearing(conn, sid, blob_of(sid), kind, parent), {"version": 1})
        nodes, edges = [], []
        lp.emit_landmark_interior(plan, nodes, edges, sid, 48.0, 52.0, 21.0, 1.0, parent)
        _insert_nodes_edges(conn, nodes, edges)
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.width = $w, s.height = $l",
                     {"id": sid, "w": float(plan["w"]), "l": float(plan["l"])})
    leg_bad = []
    for kind, sid in legacy.items():
        if any("plan_version" in b for b in room_blobs(sid)) or "landmark_plan" in blob_of(sid):
            leg_bad.append(f"{kind}: the fixture is not a pre-P1 mint")
    check("V2 the pre-P1 fixtures are what v1 minted (plan_key rooms, no plan_version, no stamp)", not leg_bad,
          "; ".join(leg_bad[:3]))

    host_bad = []
    for kind, sid in legacy.items():
        rid = oc.ensure_landmark_host(conn, sid)
        after = blob_of(sid)
        parent = pts[biome_of_kind(kind)]
        hc = 0 if kind in UNPEOPLED else oc.headcount_for(kind)
        v1 = lp.plan_landmark(kind, sid, hc, lp._water_bearing(conn, sid, after, kind, parent), {"version": 1})
        ext = lp.exterior_of(v1)
        got_door = (after.get("wild_host") or {}).get("door_plan")
        want_door = [round(float(ext["door"][0]), 3), round(float(ext["door"][1]), 3)]
        if not rid or got_door != want_door:
            host_bad.append(f"{kind}: host {rid}, door_plan {got_door} != v1's {want_door}")
        if "landmark_plan" in after or any("plan_version" in b for b in room_blobs(sid)):
            host_bad.append(f"{kind}: the host step stamped a legacy landmark")
        if lp.landmark_stamp_wanted(conn, sid) or lp.repair_landmark_stamp(conn, sid) or "landmark_plan" in blob_of(sid):
            host_bad.append(f"{kind}: the stamp repair touched a legacy v1 landmark")
        # replan serves v1 on the strength of the minted rooms
        minted = {}
        for r in rows("MATCH (s:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                      "RETURN r.blob, r.z_level ORDER BY r.id", {"i": sid}):
            b = json.loads(r[0]) if r[0] else {}
            if b.get("plan_key"):
                minted[b["plan_key"]] = (int(r[1] or 0), int(b.get("plan_version") or 0))
        again = lp.replan(kind, sid, hc, lp._water_bearing(conn, sid, after, kind, parent), after, minted)
        if repr(again) != repr(v1):
            host_bad.append(f"{kind}: replan did not serve the v1 plan")
    check("V2 a landmark minted by v1 is served v1 by the host step on every later visit: the front door is the v1 "
          "plan's, replan returns the v1 plan, nothing is stamped on it and the stamp repair refuses it (all twelve)",
          not host_bad, "; ".join(host_bad[:3]))
    alp = legacy["Alpine Cabin"]
    check("V2 the Alpine Cabin (the one kind whose v2 rooms differ) keeps its two v1 rooms after the host step",
          sorted(b["plan_key"] for b in room_blobs(alp) if b.get("plan_key")) == ["byre", "cabin"])

    # a NEW mint
    new_bad, stamps = [], {}
    for kind, sid in fresh.items():
        made = ensure_structure_interior(conn, sid)
        blob = blob_of(sid)
        st = blob.get("landmark_plan")
        stamps[kind] = st
        rbs = [b for b in room_blobs(sid)]
        if made is not True or not isinstance(st, dict):
            new_bad.append(f"{kind}: mint {made}, stamp {st}")
            continue
        kits = {(b.get("style") or {}).get("kit") for b in rbs if b.get("plan_key")}
        if st.get("kind") != kind or st.get("version") != 2 or not {"kit", "mirror", "angle"} <= set(st):
            new_bad.append(f"{kind}: stamp {st}")
        if any(b.get("plan_version") != 2 for b in rbs if b.get("plan_key")):
            new_bad.append(f"{kind}: a room without plan_version 2")
        if st.get("kit") is not None and st["kit"] not in kits:
            new_bad.append(f"{kind}: stamp kit {st['kit']} not among the rooms' {kits}")
        if st.get("kit") is None and (kits - {None}):
            new_bad.append(f"{kind}: no stamp kit but rooms carry {kits}")
        if st.get("angle") != 21.0:
            new_bad.append(f"{kind}: stamp angle {st.get('angle')}")
    check("V2 a NEW mint of each of the twelve kinds is v2: stamped {kind, version 2, kit, mirror, angle} after the "
          "commit, every Room blob says plan_version 2, the stamp's kit is the rooms' kit (none for the lighthouse and "
          "the cove)", not new_bad, "; ".join(new_bad[:3]))

    # the stamp repair: lose the stamp, get it back exactly
    rep_bad = []
    for kind, sid in fresh.items():
        want = dict(stamps[kind] or {})
        blob = blob_of(sid)
        blob.pop("landmark_plan", None)
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(blob)})
        wanted = lp.landmark_stamp_wanted(conn, sid)
        wrote = lp.repair_landmark_stamp(conn, sid)
        got = blob_of(sid).get("landmark_plan")
        if not (wanted and wrote and got == want):
            rep_bad.append(f"{kind}: wanted {wanted}, wrote {wrote}, {got} != {want}")
        if lp.landmark_stamp_wanted(conn, sid) or lp.repair_landmark_stamp(conn, sid):
            rep_bad.append(f"{kind}: the repair is not idempotent")
    check("V2 a v2 landmark that lost its stamp (rooms say plan_version 2) gets it back EXACTLY from the rooms "
          "(kind, version, kit, mirror, angle), and a second repair writes nothing", not rep_bad, "; ".join(rep_bad[:3]))

    # wild_stage: a bench of one of the twelve stages a v2 or an unminted candidate, never a v1 interior
    from db import wild_stage
    stage_bad = []
    for kind in sorted(BUILT):
        cand = wild_stage._fresh_landmark_candidate(conn, kind)
        if cand is None:
            continue
        sid = cand["structure_id"]
        b = blob_of(sid)
        if oc._has_room(conn, sid) and lp.landmark_opts_of(b, kind) is None:
            stage_bad.append(f"{kind}: staged {sid}, a minted landmark with no v2 stamp")
    check("V2 wild_stage's candidate for each of the twelve kinds is a stamped v2 or an unminted landmark, never a v1 "
          "interior", not stage_bad, "; ".join(stage_bad[:3]))

    # a re-plan from the stamp IS the minted plan (the mirror, the kit)
    same_bad = []
    for kind, sid in fresh.items():
        st = blob_of(sid).get("landmark_plan")
        parent = pts[biome_of_kind(kind)]
        hc = 0 if kind in UNPEOPLED else oc.headcount_for(kind)
        bearing = lp._water_bearing(conn, sid, blob_of(sid), kind, parent)
        again = lp.plan_landmark(kind, sid, hc, bearing, lp.landmark_opts_of(blob_of(sid), kind))
        mint = lp.plan_landmark(kind, sid, hc, bearing, {"angle": 21.0, "biome": biome_of_kind(kind),
                                                          **({"kit": st["kit"]} if st.get("kit") else {})})
        if repr(again) != repr(mint) or again["mirrored"] != st["mirror"] or again.get("kit") != st["kit"]:
            same_bad.append(kind)
    check("V2 re-planning a stamped landmark from its stamp {kit, mirror, angle} gives the plan it was minted with, "
          "mirror and kit included (all twelve)", not same_bad, "; ".join(same_bad[:3]))

    run_furnishing(conn, fresh, legacy, pts, blob_of, room_blobs)


# ===== V3-V6: the furnishing, the keeper, the roofs, the posture ==================================================
V3_KEYS = [f"loc_v2probe_key_{i}" for i in range(6)]
FLAT_OR_HUNG = None


def plan_frame_pieces(nodes, edges, rid, ox=52.0, oy=47.0):
    """[(name, x, y, facing | None, hang)] of room `rid`'s AssetPoints in the plan frame (the emission at angle 0)."""
    ids = {e["to"] for e in edges if e["type"] == "CONTAINS" and e["from"] == rid}
    out = []
    for n in nodes:
        if n["id"] in ids and n["type"] == "AssetPoint":
            b = n.get("blob") or {}
            yaw = b.get("yaw")
            out.append((n["name"], n["local_x"] - ox, n["local_y"] - oy,
                        None if yaw is None else (math.sin(yaw), math.cos(yaw)), bool(b.get("hang"))))
    return out


def emit_plain(plan, key, angle=0.0, occupant=None, wealth=None):
    nodes, edges = [], []
    made = lp.emit_landmark_interior(plan, nodes, edges, key, 52.0, 47.0, angle, 3.0, "loc_v2probe_parent",
                                     occupant=occupant, wealth=wealth)
    return nodes, edges, made


def room_doors(plan, rk):
    """[(x, y, kind)] of room rk's doorways in the plan frame, as the emitter builds them."""
    by = {r["key"]: r for r in plan["rooms"]}
    out = []
    for a, b in plan["links"]:
        ra, rb = by[a], by[b]
        if rk not in (a, b) or ra["z"] != rb["z"]:
            continue
        x, y, span = lp._shared_wall(ra, rb)
        out.append((x, y, lp._door_kind(ra, rb, span, plan["door_opts"].get((a, b)) or {})))
    if plan["entrance"]["room"] == rk:
        out.append((plan["entrance"]["x"], plan["entrance"]["y"], "normal"))
    return out


# P1 round 2 (user 11-01). What the checks below mean, stated in the probe's own numbers (never the engine's constants,
# so a loosened engine cannot loosen its own test): a door's OPENING is 1.5 m wide (a small door's 1.0: castle_grammar.doors.HALF_W), a window's 1.5 m,
# and a wall hanging keeps 0.3 m clear of both; a rack is BACKED (its back within a hand of 0.18 off a wall) and clear of
# every door's keep-out (the CASTLE's: opening + 0.3 a side, clear_r deep) widened by 0.35 a side and 0.45 deeper.
RACKS = frozenset({"Weapon Rack", "Tool Rack", "Crook Rack", "Drying Rack", "Net Rack", "Hurdle Pen", "Hay Rack",
                   "Cask Rack", "Cattle Stall"})


def hang_issues(plan, nodes, room, R, pieces, tag):
    """The wall hangings of `room` (the antler trophy, hides, nets, pegs, lanterns...) that stand in, or within 0.3 m of,
    a door's or a window's opening."""
    from db import landmark_zones as lz
    from shapely.geometry import Point, Polygon
    out = []
    ring_w = Polygon(rc_corners(room["rect"])).exterior
    wins = []
    for w in nodes:
        if w["type"] != "Window" or w["z_level"] != room["z"]:
            continue
        wx, wy = w["local_x"] - 52.0, w["local_y"] - 47.0
        if ring_w.distance(Point(wx, wy)) < 0.2:
            ws = R._side_of(wx, wy)
            wins.append((ws, wx if ws in ("S", "N") else wy))
    doors_k = room_doors(plan, room["key"])
    for name, x, y, _fc, _hung in pieces:
        if name not in lz.WALL_FLAT:
            continue
        hside = R._side_of(x, y)
        hc, hhw = (x if hside in ("S", "N") else y), lz.size_of(name)[0]
        for dx, dy, dk in doors_k:
            if R._side_of(dx, dy) != hside:
                continue
            gap = abs(hc - (dx if hside in ("S", "N") else dy)) - hhw - (0.75 if dk == "normal" else 0.5)
            if gap < 0.3 - 0.01:
                out.append(f"{tag}: {name} hangs {gap:.2f} m from a door's opening on {room['key']}'s {hside} wall")
        for ws, wc in wins:
            gap = abs(hc - wc) - hhw - 0.75
            if ws == hside and gap < 0.3 - 0.01:
                out.append(f"{tag}: {name} hangs {gap:.2f} m from a window on {room['key']}'s {hside} wall")
    return out


def rack_issues(plan, room, R, shapes, tag):
    """The racks, hurdles and stall frames of `room` that stand free (not backed flush against a wall) or in a door's
    swing or approach."""
    from db import room_catalog as rc
    out = []
    x1, y1, x2, y2 = (float(v) for v in room["rect"])
    for s in shapes:
        if s.name not in RACKS:
            continue
        back = None
        if s.r is None:
            for n, line in (((0.0, 1.0), y1), ((0.0, -1.0), -y2), ((1.0, 0.0), x1), ((-1.0, 0.0), -x2)):
                if s.ux * n[0] + s.uy * n[1] > 0.995:
                    back = s.cx * n[0] + s.cy * n[1] - s.hd - line
        if back is None or abs(back - rc.WALL_CLEAR) > 0.1:
            out.append(f"{tag}: {s.name} of {room['key']} stands free (back {back} off a wall) at ({s.cx:.2f},{s.cy:.2f})")
            continue
        for dx, dy, dk in room_doors(plan, room["key"]):
            side = R._side_of(dx, dy)
            nx, ny = {"S": (0.0, 1.0), "N": (0.0, -1.0), "W": (1.0, 0.0), "E": (-1.0, 0.0)}[side]
            hw = (0.75 if dk == "normal" else 0.5) + 0.3 + 0.35
            k = rc.keepout_box(dx, dy, nx, ny, hw, (1.3 if dk == "normal" else 1.0) + 0.45)
            if rc.penetration(s, k) > rc.FIT_TOL:
                out.append(f"{tag}: {s.name} of {room['key']} stands in a door's approach at ({s.cx:.2f},{s.cy:.2f})")
                break
    return out


def floor_door_issues(plan, room, R, shapes, tag):
    """The CASTLE's door rule for floor furniture (castle_plan._door_keepouts_by_room): no floor piece's footprint enters
    the keep-out rectangle of a doorway -- the opening plus 0.3 m a side, the door's own clear radius deep."""
    from db import room_catalog as rc
    out = []
    for dx, dy, dk in room_doors(plan, room["key"]):
        side = R._side_of(dx, dy)
        nx, ny = {"S": (0.0, 1.0), "N": (0.0, -1.0), "W": (1.0, 0.0), "E": (-1.0, 0.0)}[side]
        k = rc.keepout_box(dx, dy, nx, ny, (0.75 if dk == "normal" else 0.5) + 0.3, 1.3 if dk == "normal" else 1.0)
        out += [f"{tag}: {s.name} of {room['key']} stands in the keep-out of a door at ({dx:.2f},{dy:.2f})"
                for s in shapes if rc.penetration(s, k) > rc.FIT_TOL + 0.02]
    return out


def run_furnishing(conn, fresh, legacy, pts, blob_of, room_blobs):
    from db import landmark_zones as lz
    from db import room_catalog as rc
    from db import posture
    from db.sleep_assign import BED_CAPACITY
    from shapely.geometry import Point, Polygon

    ent_ok = ("Cloak Pegs", "Water Butt")
    names_ok = set(lp.MAPPED_NAMES) | set(lp.NEW_ASSET_NAMES)
    geo_bad, bed_bad, win_bad, hearth_bad, name_bad, hang_bad, light_bad, rot_bad, tbl = [], [], [], [], [], [], [], [], []
    ceil_bad, plume_bad, log_bad, cover_bad = [], [], [], []
    hang_door_bad, rack_bad, racks_seen = [], [], [0]
    placed_names, rooms_seen, tables_near = set(), 0, [0, 0]
    for kind in sorted(BUILT_V2):
        for key in V3_KEYS:
            for bearing in (None, 90.0, 270.0):
                plan = lp.plan_landmark(kind, key, None, bearing)
                tag = f"{kind}/{key}/{bearing}"
                nodes, edges, made = emit_plain(plan, key)
                if made["essential"]:
                    geo_bad.append(f"{tag}: no place for {made['essential']}")
                cap = sum(BED_CAPACITY.get(n["name"], 0) for n in nodes if n["type"] == "AssetPoint")
                for room in plan["rooms"]:
                    if room.get("poly"):
                        continue                       # (the lighthouse's rings keep the ring furnisher)
                    rooms_seen += 1
                    rid = f"{key}_{room['key']}"
                    pieces = plan_frame_pieces(nodes, edges, rid)
                    R = lz._Room(room, plan["rooms"], plan["entrance"], room_doors(plan, room["key"]), "probe")
                    shapes = []
                    for name, x, y, fc, hung in pieces:
                        placed_names.add(name)
                        if name not in names_ok:
                            name_bad.append(f"{tag}: {name} is mapped by nothing")
                        if (name in lz.RAFTER_HUNG) != hung:
                            hang_bad.append(f"{tag}: {name} hang={hung}")
                        if hung or name in lz.WALL_FLAT:
                            continue
                        s = lz.foot(name, x, y, fc)
                        if not rc.inside(s, rc.inner_bounds(room["rect"]), tol=0.03):
                            geo_bad.append(f"{tag}: {name} at ({x:.2f},{y:.2f}) stands through a wall of {room['key']}")
                        if any(rc.door_blocks(s, k) for k in R.fit.keepouts):
                            geo_bad.append(f"{tag}: {name} in a door swing of {room['key']}")
                        for o in shapes:
                            if rc.penetration(s, o) > rc.overlap_allowance(name, o.name) + 0.03:
                                geo_bad.append(f"{tag}: {name} overlaps {o.name} in {room['key']}")
                        shapes.append(s)
                        if name == "Hearth":
                            side = R._side_of(x, y)
                            c = x if side in ("S", "N") else y
                            kinds = [k for a, b, k in R.segs[side] if a - 1e-6 <= c <= b + 1e-6]
                            if kinds != ["exterior"]:
                                hearth_bad.append(f"{tag}: the hearth of {room['key']} stands on a {kinds} {side} wall")
                    hang_door_bad += hang_issues(plan, nodes, room, R, pieces, tag)
                    rack_bad += rack_issues(plan, room, R, shapes, tag) + floor_door_issues(plan, room, R, shapes, tag)
                    racks_seen[0] += sum(1 for s in shapes if s.name in RACKS)
                    if not any(LIGHTABLE.search(p[0]) for p in pieces):
                        light_bad.append(f"{tag}: {room['key']} has no light")
                    # F3: no rafter-hung piece in a room with a storey above it (it has a ceiling, no roof to hang from)
                    if R.ceiling_above:
                        ceil_bad += [f"{tag}: {n} hangs from the rafters of {room['key']} under a storey"
                                     for n, _x, _y, _f, hung in pieces if hung]
                    # F6: nothing hung from the rafters in the hearth's smoke
                    fire = next(((px, py) for n, px, py, _f, _h in pieces if n == "Hearth"), None)
                    if fire:
                        plume_bad += [f"{tag}: {n} hangs {math.hypot(px - fire[0], py - fire[1]):.2f} m from the fire of "
                                      f"{room['key']}" for n, px, py, _f, hung in pieces
                                      if hung and math.hypot(px - fire[0], py - fire[1]) < lz.HEARTH_PLUME]
                    # a log stack or woodpile is an OUTDOOR piece: never in a room (the client stands the firewood)
                    if room["kind"] != "courtyard":
                        log_bad += [f"{tag}: a {n} in {room['key']}" for n, *_r in pieces if n in ("Log Stack", "Woodpile")]
                    # F6: no tall floor piece stands over a flat hanging (a rack in front of a net, the pegs, a lantern)
                    for n, hx, hy, _f, _h in pieces:
                        if n not in lz.WALL_FLAT:
                            continue
                        side = R._side_of(hx, hy)
                        c = hx if side in ("S", "N") else hy
                        hw = lz.size_of(n)[0]
                        for s in shapes:
                            if s.name not in lz.WALL_TALL:
                                continue
                            ex, ey = s.extent()
                            if side == "S":
                                near, a, b = s.cy - ey < room["rect"][1] + 0.95, s.cx - ex, s.cx + ex
                            elif side == "N":
                                near, a, b = s.cy + ey > room["rect"][3] - 0.95, s.cx - ex, s.cx + ex
                            elif side == "W":
                                near, a, b = s.cx - ex < room["rect"][0] + 0.95, s.cy - ey, s.cy + ey
                            else:
                                near, a, b = s.cx + ex > room["rect"][2] - 0.95, s.cy - ey, s.cy + ey
                            if near and b > c - hw and a < c + hw:
                                cover_bad.append(f"{tag}: {s.name} stands over the {n} hung on {room['key']}'s {side} wall")
                    # >= 1 window in every above-ground habitable room
                    if room["windows"] is True and room["z"] >= 0 and room["kind"] in ("hall", "bedroom", "workshop"):
                        ring = Polygon(rc_corners(room["rect"])).exterior
                        have = [n for n in nodes if n["type"] == "Window" and n["z_level"] == room["z"]
                                and ring.distance(Point(n["local_x"] - 52.0, n["local_y"] - 47.0)) < 0.2]
                        if not have:
                            win_bad.append(f"{tag}: {room['key']} has no window")
                        tb = [p for p in pieces if p[0] == "Table"]
                        if tb and have:
                            tables_near[1] += 1
                            if min(math.hypot(tb[0][1] - (w["local_x"] - 52.0), tb[0][2] - (w["local_y"] - 47.0))
                                   for w in have) <= 1.9:
                                tables_near[0] += 1
                if kind not in UNPEOPLED and cap != plan["headcount"]:
                    bed_bad.append(f"{tag}: {cap} sleeping places for {plan['headcount']} souls")
                # turned through an angle the same pieces stand in the same rooms
                if bearing is None and key == V3_KEYS[0]:
                    n2, e2, _m2 = emit_plain(plan, key, angle=37.0)
                    c1 = sorted((n["name"], n["id"]) for n in nodes if n["type"] == "AssetPoint")
                    c2 = sorted((n["name"], n["id"]) for n in n2 if n["type"] == "AssetPoint")
                    if c1 != c2:
                        rot_bad.append(tag)
    check(f"V3 {rooms_seen} v2 rooms (12 kinds x {len(V3_KEYS)} keys x 3 bearings): no floor piece stands through a wall, "
          "in a door's swing or on another piece, no hanging in a doorway, and every hearth/table/bed/signature piece "
          "found a place (nothing is forced)", not geo_bad, "; ".join(geo_bad[:4]))
    check("V3 the hearth stands on an EXTERIOR wall, never on a partition or the stair's", not hearth_bad, "; ".join(hearth_bad[:3]))
    check("V3 beds == headcount in every peopled kind (spare 0): the capacity of the bedding is the souls who sleep there",
          not bed_bad, "; ".join(bed_bad[:3]))
    check("V3 every above-ground habitable room (hall, bedroom, workshop with windows) has a window of its own",
          not win_bad, "; ".join(win_bad[:3]))
    check(f"V3 the table stands under a window (within 1.9 m of one) in most rooms that have both: "
          f"{tables_near[0]} of {tables_near[1]}", tables_near[1] > 0 and tables_near[0] >= 0.7 * tables_near[1])
    check("V3 every room has a light", not light_bad, "; ".join(light_bad[:3]))
    check("V3 no rafter-hung piece in a room with a storey above it (herbs hang flat on a wall there as a Herb Bundle)",
          not ceil_bad, "; ".join(ceil_bad[:3]))
    check("V3 nothing hangs from the rafters within 0.75 m of the hearth", not plume_bad, "; ".join(plume_bad[:3]))
    check("V3 no Log Stack or Woodpile stands in a room (they are the exterior's props; the client lays the firewood)",
          not log_bad, "; ".join(log_bad[:3]))
    check("V3 no tall piece (rack, shelf, cupboard...) stands over a flat hanging (a net, the pegs, a lantern) on its wall",
          not cover_bad, "; ".join(cover_bad[:3]))
    # P1 round 2: more keys, the same two laws (the 6 keys above plus 40 more, every kind)
    from shapely.geometry import Point as _Pt  # noqa: F401
    more_rooms = 0
    for kind in sorted(BUILT_V2):
        for i in range(40):
            mkey = f"loc_v2probe_more_{i:02d}"
            plan = lp.plan_landmark(kind, mkey, None, (None, 90.0, 270.0)[i % 3])
            nodes, edges, _made = emit_plain(plan, mkey)
            for room in plan["rooms"]:
                if room.get("poly"):
                    continue
                more_rooms += 1
                rid = f"{mkey}_{room['key']}"
                pcs = plan_frame_pieces(nodes, edges, rid)
                Rm = lz._Room(room, plan["rooms"], plan["entrance"], room_doors(plan, room["key"]), "probe")
                shp = [lz.foot(n, x, y, fc) for n, x, y, fc, hung in pcs if not hung and n not in lz.WALL_FLAT]
                mtag = f"{kind}/{mkey}"
                hang_door_bad += hang_issues(plan, nodes, room, Rm, pcs, mtag)
                rack_bad += rack_issues(plan, room, Rm, shp, mtag) + floor_door_issues(plan, room, Rm, shp, mtag)
                racks_seen[0] += sum(1 for s in shp if s.name in RACKS)
    check(f"V3 no wall hanging (the antler trophy too) stands in or within 0.3 m of a door's or a window's opening, over "
          f"{rooms_seen + more_rooms} rooms (12 kinds x 46 keys)", not hang_door_bad, "; ".join(hang_door_bad[:3]))
    check(f"V3 every rack, hurdle and stall frame ({racks_seen[0]} placed) stands BACKED flush against a wall and out of "
          f"every door's swing and approach: never free on the floor, never across a doorway", not rack_bad and racks_seen[0] > 20,
          "; ".join(rack_bad[:3]))
    check("V3 every placed name is one the client draws or one of the ten new specs; rafter-hung names (and only those) "
          "carry hang", not name_bad and not hang_bad, "; ".join((name_bad + hang_bad)[:3]))
    check("V3 turned through 37 degrees a plan emits the same pieces in the same rooms", not rot_bad, "; ".join(rot_bad[:3]))
    new_names = set(lz.NEW_PROPS)
    check("V3 the ten NEW prop names are all placed somewhere across the twelve kinds, and no other new name is",
          new_names <= placed_names and (placed_names - names_ok) == set(),
          f"unplaced {sorted(new_names - placed_names)}")
    check("V3 Bandit Hideout's windowless den is DARK_ROLE (its torches burn by day, light_state)",
          all(next(r for r in lp.plan_landmark("Bandit Hideout", k)["rooms"] if r["key"] == "den")["light_role"] == lp.DARK_ROLE
              for k in V3_KEYS))
    check("V3 the kits: each kind's habitable surface rooms carry the kit CONTRACT section 1 lists for it, with the legacy "
          "floor and wall tokens still valid; the Alpine Cabin is drystone below and log above",
          kit_ok(), kit_ok.__doc__ or "")

    # ----- V3 bench fixes: the Alpine byre is a byre, the Fishing Shack's net store a fisher's store ---------------------
    bench_bad = []
    for key in V3_KEYS:
        for kind, rk, need in (("Alpine Cabin", "byre", ("Cattle Stall", "Hay Rack", "Stool", "Water Bucket", "Hay Pile")),
                               ("Fishing Shack", "nets", ("Net Rack", "Fishing Net", "Bench", "Basket", "Fish Crate",
                                                          "Salting Tub"))):
            plan = lp.plan_landmark(kind, key)
            nodes, edges, _m = emit_plain(plan, key)
            ids = {e["to"] for e in edges if e["type"] == "CONTAINS" and e["from"] == f"{key}_{rk}"}
            got = [n for n in nodes if n["id"] in ids and n["type"] == "AssetPoint"]
            names = [n["name"] for n in got]
            lack = [nm for nm in need if nm not in names]
            if lack:
                bench_bad.append(f"{kind}/{key}: the {rk} lacks {lack}")
            if kind == "Alpine Cabin":
                piles = [n for n in got if n["name"] == "Hay Pile"]
                if len(piles) > 1 or any((n.get("blob") or {}).get("scale", 1.0) > 0.7 for n in piles):
                    bench_bad.append(f"{kind}/{key}: the byre's hay is {len(piles)} piles, scales "
                                     f"{[(n.get('blob') or {}).get('scale') for n in piles]}")
    check("V3 the Alpine byre has its stalls, hay rack, milking stool and pail and ONE small hay pile (scale <= 0.7); "
          "the Fishing Shack's net store its net rack, a hung net, bench, creels, fish boxes and salting tub",
          not bench_bad, "; ".join(bench_bad[:3]))

    # ----- V3 marks: a keeper's traits and faith leave their mark (pure) ------------------------------------------
    def names_of(kind, key, occ):
        plan = lp.plan_landmark(kind, key)
        nodes, _edges, _m = emit_plain(plan, key, occupant=occ, wealth="rich")
        out = {}
        for n in nodes:
            if n["type"] == "AssetPoint":
                out[n["name"]] = out.get(n["name"], 0) + 1
        return out

    marks_bad = []
    cases = (("Drunkard", None, "Beer Barrel"), ("Zealous", "rel_catholic", "Candle Stand"),
             ("Zealous", "rel_norse", "Idol Post"), ("Zealous", "rel_sunni", "Prayer Niche"),
             ("Diligent", None, "Tool Rack"), ("Lazy", None, "Sack"))
    for kind in ("Ferry Crossing", "Ranger's Outpost", "Hunter's Cabin"):
        for trait, faith, name in cases:
            gained = 0
            for key in V3_KEYS:
                base = names_of(kind, key, {"traits": [], "faith": faith})
                marked = names_of(kind, key, {"traits": [trait], "faith": faith})
                gained += 1 if marked.get(name, 0) > base.get(name, 0) else 0
            if gained < 3:
                marks_bad.append(f"{kind}: {trait}/{faith} left a {name} in {gained} of {len(V3_KEYS)} houses")
    plain = names_of("Ferry Crossing", V3_KEYS[0], {"traits": ["Honest", "Calm"], "faith": "rel_catholic"})
    base = names_of("Ferry Crossing", V3_KEYS[0], None)
    check("V3 a keeper's trait leaves ITS mark and only its own: Drunkard a beer barrel, Zealous a shrine by his faith "
          "(shelf and candle; the old gods' post; a niche), Diligent a tidy rack, Lazy a spilled sack; a keeper with "
          "no such trait leaves none (an Honest, Calm man's house is the plain one)",
          not marks_bad and plain == base, "; ".join(marks_bad[:3]) + ("" if plain == base else " / plain differs"))
    check("V3 an unpeopled kind has archetype marks only (no occupant is needed to furnish it)",
          all(names_of(k, V3_KEYS[0], None) for k in UNPEOPLED))

    # ----- V4: the keeper is minted BEFORE the interior, with traits ------------------------------------------------
    from db.placeholder_generator import landmark_keeper_traits
    from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior
    import json as _json
    traits = [landmark_keeper_traits(f"loc_v2probe_t{i}") for i in range(40)]
    vp = _json.load(open(os.path.join(os.path.dirname(lp.__file__), "traits.json")))["visible_personality"]
    groups_ = vp["mutually_exclusive_groups"]
    allowed = {t for g in groups_ for t in g} | set(vp["independent"])
    from db.generator import ADULT_TRAIT_AXES
    from db.placeholder_generator import landmark_keeper_sheet

    def one_per_axis(t):
        return all(sum(1 for x in t if x in g) <= 1 for g in groups_)

    check("V4 the pre-rolled keeper traits are the four an adult holds (an independent one counts as one of them), at "
          "most one pole of any axis, a pure function of the structure id, and not all alike",
          all(len(t) == ADULT_TRAIT_AXES and set(t) <= allowed and one_per_axis(t) for t in traits)
          and traits == [landmark_keeper_traits(f"loc_v2probe_t{i}") for i in range(40)]
          and len({tuple(t) for t in traits}) > 8)
    sheets = [landmark_keeper_sheet(f"loc_v2probe_t{i}", 20 + (7 * i) % 40, ("Male", "Female")[i % 2]) for i in range(40)]
    check("V4 a keeper's sheet is COMPLETE at the mint (F1): his visible traits do not depend on his age or sex, and "
          "he has the hidden traits, physical traits, sexuality, health, piety and stress rolled",
          all(s["visible_traits"] == landmark_keeper_traits(f"loc_v2probe_t{i}") for i, s in enumerate(sheets))
          and all(s["sexuality"] and isinstance(s["health"], int) and isinstance(s["piety"], int)
                  and isinstance(s["hidden_traits"], list) and isinstance(s["physical_traits"], list)
                  for s in sheets) and any(s["hidden_traits"] for s in sheets))
    from db.generator import trait_floor
    import datetime as _dt
    floor_bad = []
    for sal in range(60):
        for held in (["Zealous"], ["Drunkard"], ["Diligent"], ["Brave"], ["Loyal"], ["Genius"]):
            v_, _h, _t = trait_floor(held, [], "Floor Test", 30, "Male", _dt.date(1066, 1, 1), f"v4floor{sal}")
            if not one_per_axis(v_) or v_[0] != held[0] or len(v_) < 2:
                floor_bad.append(f"{held}+{sal}: {v_}")
    check("V4 trait_floor tops a sparse sheet up WITHOUT its opposite pole (a Zealous soul gains no Cynical, a Drunkard "
          "no Temperate, a Diligent no Lazy): at most one pole of an axis, the canon trait kept", not floor_bad,
          "; ".join(floor_bad[:3]))
    seen = {}
    orig = lp._occupant_marks

    def spy(c, sid):
        got = orig(c, sid)
        seen[sid] = got
        return got

    lp._occupant_marks = spy
    try:
        extra = {}
        nodes, edges = [], []
        for kind in sorted(set(BUILT_V2) - UNPEOPLED):
            sid = f"loc_v2probe_keeper_{kind.replace(' ', '_').replace(chr(39), '')}"
            extra[kind] = sid
            nodes.append({"id": sid, "name": f"V2 keeper {kind}", "type": "Structure", "x": 501.0, "y": 501.0,
                          "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                          "z_level": 0, "blob": {"kind": kind, "charter_subcategory": kind}})
            edges.append({"type": "CONTAINS", "from": pts[biome_of_kind(kind)], "to": sid})
        _insert_nodes_edges(conn, nodes, edges)
        keeper_bad = []
        for kind, sid in extra.items():
            ensure_structure_interior(conn, sid)
            marks_ = seen.get(sid)
            rows_ = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $i}) RETURN c.id, c.roles, "
                                  "c.visible_traits ORDER BY c.id", {"i": sid})
            masters = [r_ for r_ in rows_ if not any("Apprentice" in str(x) or "'s Hand" in str(x) for x in (r_[1] or []))]
            if not rows_ or marks_ is None:
                keeper_bad.append(f"{kind}: no keeper when the interior was planned ({marks_})")
                continue
            if sorted(marks_["traits"]) != sorted(landmark_keeper_traits(sid)) or sorted(masters[0][2]) != sorted(landmark_keeper_traits(sid)):
                keeper_bad.append(f"{kind}: keeper traits {masters[0][2]} / read {marks_['traits']}")
            if not marks_.get("faith"):
                keeper_bad.append(f"{kind}: the keeper's faith was not read")
            # F7: the keeper (and his hands) sleep in a room of the house, whichever path minted its interior
            slept = ph.rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-"
                                  "(s:LocationNode {id: $i}) RETURN count(DISTINCT c.id)", {"i": sid})[0][0]
            if slept < len(rows_):
                keeper_bad.append(f"{kind}: {slept} of {len(rows_)} souls have a bed (SLEEPS_AT)")
        check("V4 a peopled landmark's keeper is minted BEFORE its interior is planned (the planner read his traits and "
              "faith), his traits are the pre-rolled ones; an unpeopled kind has none", not keeper_bad,
              "; ".join(keeper_bad[:3]))
    finally:
        lp._occupant_marks = orig
    unp_bad = [k for k in UNPEOPLED if ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $i}) "
                                              "RETURN count(c)", {"i": fresh[k]})[0][0]]
    check("V4 the unpeopled kinds (cove, hideout) still have NO occupants after their mint", not unp_bad,
          str(unp_bad))

    # ----- V5: the roofs seen from inside ----------------------------------------------------------------------------
    roof_bad = []
    for kind, sid in fresh.items():
        roofs = lp.landmark_roofs_for(conn, sid)
        plan = lp.plan_landmark(kind, sid, 0 if kind in UNPEOPLED else oc.headcount_for(kind),
                                lp._water_bearing(conn, sid, blob_of(sid), kind, pts[biome_of_kind(kind)]),
                                lp.landmark_opts_of(blob_of(sid), kind))
        if kind in ("Lighthouse", "Smuggler's Cove"):
            if roofs:
                roof_bad.append(f"{kind}: has roofs")
            continue
        if not roofs:
            roof_bad.append(f"{kind}: no roofs")
            continue
        poly_of = {}
        for r_ in ph.rows(conn, "MATCH (s:LocationNode {id: $i})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                                "RETURN r.blob, r.polygon", {"i": sid}):
            b_ = _json.loads(r_[0] or "{}")
            if b_.get("plan_key"):
                poly_of[b_["plan_key"]] = _json.loads(r_[1])[0]
        keys_ = [r["room_key"] for r in roofs]
        if len(keys_) != len(set(keys_)):
            roof_bad.append(f"{kind}: a room twice")
        for rf in roofs:
            room = next(r for r in plan["rooms"] if r["key"] == rf["room_key"])
            if room["kind"] == "courtyard" or room["z"] < 0 or (room["kind"] == "stair" and room.get("light_role") == lp.DARK_ROLE):
                roof_bad.append(f"{kind}: {rf['room_key']} is not an enclosed top-storey room")
            if any(o["z"] > room["z"] and not (o["rect"][2] <= room["rect"][0] + 0.01 or o["rect"][0] >= room["rect"][2] - 0.01
                                                or o["rect"][3] <= room["rect"][1] + 0.01 or o["rect"][1] >= room["rect"][3] - 0.01)
                   for o in plan["rooms"]):
                roof_bad.append(f"{kind}: {rf['room_key']} has a room above it")
            ring = rf["ring"]
            poly = poly_of.get(rf["room_key"], [])
            if len(ring) != 4 or not all(any(math.hypot(a - b[0], c - b[1]) < 0.01 for b in poly) for a, c in ring):
                roof_bad.append(f"{kind}: {rf['room_key']} ring is not the room's polygon")
            if rf["mode"] not in ("gable", "lean_to") or not rf["rise"] > 0 or rf["eave_h"] != 3.0 \
                    or rf["material"] not in ("thatch", "shingle", "slate", "turf", "tile"):
                roof_bad.append(f"{kind}: {rf['room_key']} spec {rf}")
            if rf["mode"] == "gable" and (not rf["ridge"] or rf["high_edge"] is not None):
                roof_bad.append(f"{kind}: {rf['room_key']} gable without a ridge")
            if rf["mode"] == "lean_to" and (not rf["high_edge"] or rf["ridge"] is not None):
                roof_bad.append(f"{kind}: {rf['room_key']} lean_to without a high edge")
    check("V5 landmark_roofs: one per enclosed top-storey room under a roof (a stair head under a box too; never a "
          "courtyard, cellar, the stair going down, the lantern, the lighthouse or the cove), the ring the room's own "
          "polygon, a gable with its ridge or a lean_to with its high edge, a rise > 0, eave_h 3.0, a material",
          not roof_bad, "; ".join(roof_bad[:3]))
    alp = lp.landmark_roofs_for(conn, fresh["Alpine Cabin"])
    hunter = {r["room_key"]: r["mode"] for r in lp.landmark_roofs_for(conn, fresh["Hunter's Cabin"])}
    check("V5 the Alpine Cabin's roofs are its LOFT's, its HAY LOFT's (over the byre) and the stair head's (the cabin "
          "and the byre have a loft above them; the woodpile lean-to the wild map moves is outdoors and gives none); "
          "the Hunter's shed is a lean_to, its loft a gable",
          sorted(r["room_key"] for r in alp) == ["hayloft", "loft", "stairs1"] and hunter.get("shed") == "lean_to"
          and hunter.get("loft") == "gable")
    # F2: ONE roof per exterior box. The served roofs of every two-storey kind agree with the box that draws the outside
    # roof: the ridge runs along the box's ridge axis at the box's own ridge line, the gable's rise is the box's half-span
    # at the box's pitch (a lean-to's never more), the high edge lies along the ridge axis; no room under the box is a
    # single-storey wing (each has a room above it) and no top-storey room under the box is left unroofed
    box_bad = []
    for kind in ("Hunter's Cabin", "Alpine Cabin", "Ranger's Outpost"):
        for key in V3_KEYS:
            for bearing in (None, 90.0):
                plan = lp.plan_landmark(kind, key, None, bearing)
                ext = lp.exterior_of(plan)
                tag = f"{kind}/{key}/{bearing}"
                box = max((b for b in ext["massing"] if b["shape"] == "box"), key=lambda b: b["w"] * b["d"])
                axis = box.get("ridge") or ("w" if box["w"] >= box["d"] else "d")
                pitch = box.get("roof_pitch")
                if not isinstance(pitch, (int, float)) or not 10 < pitch < 75:
                    pitch = 52.0 if kind == "Alpine Cabin" else lp.ROOF_PITCH[box["roof"]]
                half, c_r = ((box["d"] / 2.0, box["y"]) if axis == "w" else (box["w"] / 2.0, box["x"]))
                full = half * math.tan(math.radians(pitch))
                roofs = {r["room_key"]: r for r in lp.landmark_roofs(plan, ext, lambda x, y: [x, y])}

                def under(r):
                    cx_, cy_ = (r["rect"][0] + r["rect"][2]) / 2.0, (r["rect"][1] + r["rect"][3]) / 2.0
                    return abs(cx_ - box["x"]) <= box["w"] / 2.0 and abs(cy_ - box["y"]) <= box["d"] / 2.0

                def above(r):
                    return any(o["z"] > r["z"] and min(r["rect"][2], o["rect"][2]) - max(r["rect"][0], o["rect"][0]) > 0.01
                               and min(r["rect"][3], o["rect"][3]) - max(r["rect"][1], o["rect"][1]) > 0.01
                               for o in plan["rooms"])
                for r in plan["rooms"]:
                    if r.get("poly") or r["z"] < 0 or r["kind"] == "courtyard" or not under(r):
                        continue
                    if r["z"] == 0 and not above(r):
                        box_bad.append(f"{tag}: {r['key']} is a single-storey wing under the two-storey box")
                    if not above(r) and r["key"] not in roofs:
                        box_bad.append(f"{tag}: {r['key']} (top storey under the box) has no roof")
                for rk, rf in roofs.items():
                    if rf["mode"] == "gable":
                        (ax_, ay_), (bx_, by_) = rf["ridge"]
                        along_ok = abs(ay_ - by_) < 1e-6 and abs(ay_ - c_r) < 0.01 if axis == "w" \
                            else abs(ax_ - bx_) < 1e-6 and abs(ax_ - c_r) < 0.01
                        if not along_ok or abs(rf["rise"] - full) > 0.01:
                            box_bad.append(f"{tag}: {rk} gable ridge {rf['ridge']} rise {rf['rise']} != the box's "
                                           f"{axis} ridge at {c_r:.2f}, rise {full:.2f}")
                    else:
                        (ax_, ay_), (bx_, by_) = rf["high_edge"]
                        along_ok = abs(ay_ - by_) < 1e-6 if axis == "w" else abs(ax_ - bx_) < 1e-6
                        if not along_ok or rf["rise"] > full + 0.01:
                            box_bad.append(f"{tag}: {rk} lean_to high edge {rf['high_edge']} rise {rf['rise']} (box {full:.2f})")
    check("V5 ONE roof per exterior box: every roof served under a two-storey box runs along the box's own ridge axis at its "
          "ridge line with its rise (a lean-to's no more), no single-storey wing stands under it (each has a loft over "
          "it), and no top-storey room under it is unroofed", not box_bad, "; ".join(box_bad[:3]))
    check("V5 a legacy v1 landmark serves NO roofs (an absent field is today's behaviour exactly)",
          all(lp.landmark_roofs_for(conn, sid) == [] for sid in legacy.values()))
    import world_api
    world_api.configure(conn)
    pay = world_api.world_building(fresh["Hunter's Cabin"])
    pay_old = world_api.world_building(legacy["Hunter's Cabin"])
    hung = [a for a in pay["asset_points"] if a.get("hang")]
    check("V5 the building payload carries landmark_roofs for a v2 landmark and not for a legacy one; its hung props "
          "(and only the rafter-hung names) carry `hang: true` on the asset payload",
          bool(pay["building"].get("landmark_roofs")) and "landmark_roofs" not in pay_old["building"]
          and hung and all(a["name"] in lz.RAFTER_HUNG for a in hung)
          and not any(a.get("hang") for a in pay_old["asset_points"]))

    # ----- V6: posture, mirrored with SpotManager.STATION_KINDS ------------------------------------------------------
    seat = posture.FURNITURE_KINDS[0][0].pattern
    work = next(p.pattern for p, k in posture.FURNITURE_KINDS if k == "work")
    slots = posture.FURNITURE_SLOTS[1][0].pattern
    post_bad = []
    for nm, kd in (("Skinning Bench", "work"), ("Fletching Bench", "work"), ("Cheese Press", "work"),
                   ("Butter Churn", "work"), ("Grindstone", "work"), ("Log Desk", "work"), ("Salting Tub", "work"),
                   ("Net Mending Frame", "work"), ("Bench", "seat"), ("Log Bench", "seat"), ("Stool", "seat"),
                   ("Table", "stand"), ("Workbench", "stand"), ("Hearth", "warm"), ("Bed", "rest")):
        if posture.furniture_kind(nm) != kd:
            post_bad.append(f"{nm}: {posture.furniture_kind(nm)} != {kd}")
    if posture.capacity("Skinning Bench") != 1 or posture.capacity("Fletching Bench") != 1 or posture.capacity("Bench") != 3:
        post_bad.append("slots")
    check("V6 posture: trade benches are WORK stations, not seats (one place, not a pew's three); a bench is still a "
          "seat; the press, churn, tub, grindstone, mending frame and log desk are work", not post_bad, "; ".join(post_bad[:4]))
    print(f"     posture seat   : {seat}")
    print(f"     posture work   : {work}")
    print(f"     posture slots  : {slots}")

    # ----- V7: the rooms' wall kit served for the OUTSIDE (F8) -------------------------------------------------------
    from db import wild_map as _wm
    kit_bad = []
    pure = {k: lp.exterior_kits(lp.plan_landmark(k, V3_KEYS[0])) for k in ("Alpine Cabin", "Hunter's Cabin", "Lighthouse",
                                                                           "Smuggler's Cove", "Mine Shaft")}
    if pure["Alpine Cabin"] != {"kit": "drystone", "kit_upper": "log"}:
        kit_bad.append(f"Alpine Cabin pure {pure['Alpine Cabin']}")
    if set(pure["Hunter's Cabin"]) != {"kit"} or pure["Lighthouse"] or pure["Smuggler's Cove"]:
        kit_bad.append(f"pure {pure}")
    if lp.exterior_kits(lp.plan_landmark("Alpine Cabin", V3_KEYS[0], None, None, {"version": 1})):
        kit_bad.append("a v1 plan carries a kit")
    for kind in ("Alpine Cabin", "Hunter's Cabin", "Lighthouse"):
        host = oc.ensure_landmark_host(conn, fresh[kind])
        lay = _wm.ensure_map(conn, fresh[kind])["wild_layout"]["landmark"] if host else None
        want = lp.exterior_kits(lp.replan(kind, fresh[kind], oc.headcount_for(kind), None,
                                          blob_of(fresh[kind]), {}))
        if lay is None:
            kit_bad.append(f"{kind}: no wild_layout.landmark")
            continue
        got = {k: lay[k] for k in ("kit", "kit_upper") if k in lay}
        if kind == "Lighthouse":
            if got:
                kit_bad.append(f"Lighthouse served {got}")
        elif not got.get("kit") or (kind == "Alpine Cabin" and got.get("kit_upper") != "log") \
                or (kind == "Hunter's Cabin" and "kit_upper" in got) or got.get("kit") != want.get("kit"):
            kit_bad.append(f"{kind}: served {got}, the plan's {want}")
    check("V7 wild_layout.landmark carries `kit` (the dominant above-ground kit) for a stamped v2 landmark, and "
          "`kit_upper` where the upper storey differs (the Alpine Cabin: drystone, log); none for the lighthouse or a "
          "v1 plan; exterior_of's massing is untouched", not kit_bad, "; ".join(kit_bad[:3]))


def rc_corners(rect):
    x1, y1, x2, y2 = rect
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def kit_ok():
    """each kind's habitable surface rooms carry a listed kit and valid legacy tokens; the Alpine Cabin drystone below, log above"""
    allowed = {"Hunter's Cabin": {"log", "timber_frame"}, "Ranger's Outpost": {"log"}, "Alpine Cabin": {"drystone"},
               "Shepherd's Hut": {"wattle", "drystone", "turf", "cob"}, "Fishing Shack": {"wattle", "plank", "cob"},
               "Ferry Crossing": {"plank", "timber_frame"}, "Charcoal Burner's Kiln": {"wattle", "cob"},
               "Mine Shaft": {"drystone", "plank"}, "Swamp Witch's Hut": {"wattle", "cob"},
               "Bandit Hideout": {"turf", "wattle", "cob"}, "Lighthouse": set(), "Smuggler's Cove": set(),
               "Iron Bog": {"turf", "wattle", "cob"}, "Vineyard": {"drystone", "cob"}}
    valid_f, valid_w = {"planks", "stone", "dirt", "rushes", "carpet"}, {"plaster", "stone", "timber"}
    seen = {}
    for kind, ok_kits in allowed.items():
        for key in V3_KEYS + [f"loc_v2probe_kit_{i}" for i in range(30)]:
            for biome in (None, "Forest", "Hills", "Mountainside", "Plains", "Coastline"):
                for wealth in (None, 0.0, 0.9):
                    plan = lp.plan_landmark(kind, key, None, None, {"biome": biome, "wealth": wealth})
                    for r in plan["rooms"]:
                        k = r["style"].get("kit")
                        seen.setdefault(kind, set()).add(k)
                        if r["style"]["floor"] not in valid_f or r["style"]["wall"] not in valid_w:
                            return False
                        if kind == "Alpine Cabin":
                            if r["z"] >= 1 and k != "log":
                                return False
                            if r["z"] == 0 and r["kind"] != "stair" and k != "drystone":
                                return False
                        elif k is not None and k not in ok_kits:
                            return False
                    if not ok_kits and any(r["style"].get("kit") for r in plan["rooms"]):
                        return False
    return all(len(v - {None}) >= 1 for kind, v in seen.items() if allowed[kind]) \
        and len(seen["Shepherd's Hut"] - {None}) >= 3


def main():
    work = tempfile.mkdtemp(prefix="landmark_v2_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "landmark_v2_probe"))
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
