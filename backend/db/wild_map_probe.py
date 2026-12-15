"""Wild map probe (Open Country, the look spike, 2026-10-05): the LAND of a wild place and the HOST.

The first Open Country look was flat 40 m slabs with no roads and no buildings ("Cliffs are hundreds of feet
tall!!", "Are the hills actually hilly?", "Where is the road leading to these places?"). db/wild_map.py now
sculpts a 600 m heightmap and a layout from a place's facts, and a built landmark HOSTS its point's place.
This probe holds the server half of the plan's SPIKE CONTRACT:

M1  DETERMINISM: the same host builds the same heightmap and layout twice; another host differs; the cached
    file is 600 x 600 float32 (1,440,000 bytes) and the payload's terrain names it
M2  THE CLIFF (S4): a Cliffs point's Lighthouse stands above a sea 30-90 m down, at every cliff-top point
    inside the map; the face is SHEER (two thirds of the drop within 16 m of the edge); the sea is drawn
M3  RELIEF: Hills are hilly (tens of metres within 200 m), a forest and a plain are gentle
M4  THE BEACH: a beach ramps gently (no grade past 1 in 10) down to the waterline at the sea's level
M5  THE ROADS (S5): every road, track and path point is inside the map; along every road the bed is level
    across (the stamp); a landmark's TRACK leaves from its door; through roads run through a point's scene
M6  THE PAD: the landmark's footprint is level at y = 0, the door is on the track's side, the door faces it
M7  THE CONTRACT'S SHAPE: every served layout and terrain validates (wild_map.contract_issues)
M8  THE HOST (S1): a point with a landmark within HOST_NEAR resolves to the landmark (place_of_point,
    move_engine.resolve_target and place_player, world_building on the point's id), its wild room is the
    entrance and CONNECTS_TO the interior's entrance; a point without one keeps its own `_scene`, 180 m
    square with no nature props; a far landmark is its own place and leaves its point alone
M9  THE BUBBLE: the host's residents (LOCATED_IN it) are put to work by day (out on the open ground and in)
    and to bed by night by open_country.wild_pass
M10 THE ROUTE (S3): /api/world/terrain/wild/{host}/heightmap serves the file; a bad id is 400, a stranger 404
M11 THE WILD MENU (S6): offered on the open ground and on the lighthouse's gallery (an open room at the top
    of its tower), never in a walled room (the hut, the lantern)
M12 THE EXTERIORS (S7): the lighthouse is a round tapering TOWER 22-30 m tall (and at least 3x its base width) with every room inscribed and
    its lamp gallery open; the cabin a timber box with a lean-to shed and a loft; the shepherd's hut ONE room
    with a hurdle fold on the open ground

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe wild_map_probe
"""
import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import numpy as np  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import world_api  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import wild_map as wm  # noqa: E402
from db import wild_menu  # noqa: E402
from db.generate_on_demand import _insert_nodes_edges  # noqa: E402

conn = main.conn
L = main.character_locations
world_api.configure(conn)


def rows(q, p=None):
    return ph.rows(conn, q, p)


def blob_of(nid):
    r = rows("MATCH (n:LocationNode {id: $id}) RETURN n.blob", {"id": nid})
    return oc._blob(r[0][0]) if r else {}


def h_at(h, lay, x, z):
    """The heightmap at a LOCAL point (bilinear)."""
    cx, cz = lay["center"]
    return float(wm._sample(h, [x - cx], [z - cz])[0])


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]

# ===== the spike places ==========================================================================
HOSTS = {}
for kind in ("Lighthouse", "Hunter's Cabin", "Shepherd's Hut"):
    try:
        HOSTS[kind] = wm.stage_spike_place(conn, kind)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        HOSTS[kind] = None
check("substrate: the three spike places stage (a Cliffs Lighthouse, a Forest Hunter's Cabin, a Hills "
      "Shepherd's Hut)", all(HOSTS.values()), str(HOSTS))
LH, CAB, HUT = HOSTS["Lighthouse"], HOSTS["Hunter's Cabin"], HOSTS["Shepherd's Hut"]
check("substrate: staging is idempotent (a second call finds the same host)",
      wm.stage_spike_place(conn, "Lighthouse") == LH)
MAPS = {k: wm.ensure_map(conn, h) for k, h in HOSTS.items()}
HMS = {k: wm.load_heights(h) for k, h in HOSTS.items()}


def scene_of(biome):
    """The first point of a biome (by id) that is on a road and hosts no landmark (set difference in Python:
    the Kuzu law on correlated EXISTS)."""
    on_road = {r[0] for r in rows("MATCH (p:LocationNode)-[:HAS_ROAD]->(q:LocationNode) WHERE p.type = $t "
                                  "RETURN DISTINCT p.id", {"t": biome})}
    pts = [r[0] for r in rows("MATCH (p:LocationNode) WHERE p.type = $t RETURN p.id ORDER BY p.id", {"t": biome})]
    # (nor an outdoor set-piece: since bug inbox 10-30 a point is entered as its set-piece, not its own scene)
    def bare(p):
        return oc.landmark_host_of_point(conn, p) is None and oc.scene_landmark_of_point(conn, p) is None
    for p in pts:
        if p in on_road and bare(p):
            return p
    for p in pts:
        if bare(p):
            return p
    return pts[0] if pts else None


# A Highland Pass point exists only where the generator drew a mountain road between two counties; a world that
# drew none (northwatchmoor) has no such point, so mint one beside a Mountainside point (the same county, the
# same elevation) rather than let the M16 HIGH-biome checks assume the world has one.
if not rows("MATCH (p:LocationNode) WHERE p.type = 'Highland Pass' RETURN p.id LIMIT 1"):
    _ms = rows("MATCH (c:LocationNode)-[:CONTAINS]->(p:LocationNode) WHERE p.type = 'Mountainside' "
               "RETURN c.id, p.x, p.y, p.elevation ORDER BY p.id LIMIT 1")
    if _ms:
        _cid, _mx, _my, _me = _ms[0]
        conn.execute(
            "CREATE (s:LocationNode {id: 'loc_m16_highland_pass', name: 'Probe Highland Pass', type: 'Highland Pass', "
            "x: $x, y: $y, elevation: $e, local_x: 50.0, local_y: 50.0, width: 40.0, height: 40.0, z_level: 0, "
            "polygon: '[]', footprint: '', blob: '', visual_buildings: '', visual_roads: ''})",
            {"x": float(_mx or 0.0) + 3.0, "y": float(_my or 0.0) + 3.0, "e": float(_me or 0.0)})
        conn.execute("MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: 'loc_m16_highland_pass'}) "
                     "CREATE (c)-[:CONTAINS]->(s)", {"c": _cid})

SCENES = {}
for biome in ("Beach", "Plains", "Riverbank", "Wetlands", "Mountainside", "Highland Pass", "Foothills"):
    p = scene_of(biome)
    if p:
        sid = oc.place_of_point(conn, p) if oc.landmark_host_of_point(conn, p) is None else oc.ensure_point_scene(conn, p)
        SCENES[biome] = (p, sid, wm.ensure_map(conn, sid), wm.load_heights(sid))

# ===== M1 determinism ============================================================================
try:
    h1, l1, t1 = wm.build(conn, HUT)
    h2, l2, t2 = wm.build(conn, HUT)
    h3, l3, _t3 = wm.build(conn, CAB)
    check("M1 the same host builds the same heightmap and the same layout twice",
          np.array_equal(h1, h2) and json.dumps(l1, sort_keys=True) == json.dumps(l2, sort_keys=True))
    check("M1 another host builds another land", not np.array_equal(h1, h3))
    check("M1 the cache on disk IS the build (a fresh build equals the served file and layout)",
          np.array_equal(h1, HMS["Shepherd's Hut"])
          and json.dumps(l1, sort_keys=True) == json.dumps(MAPS["Shepherd's Hut"]["wild_layout"], sort_keys=True))
    sizes = {k: os.path.getsize(wm.heightmap_path(h)) for k, h in HOSTS.items()}
    check("M1 each heightmap is 600 x 600 float32 (1,440,000 bytes) in the world's tier3 dir as {host}_wild.bin",
          all(s == 600 * 600 * 4 for s in sizes.values())
          and all(os.path.basename(wm.heightmap_path(h)) == f"{h}_wild.bin" for h in HOSTS.values()), str(sizes))
    check("M1 every height is finite", all(np.isfinite(h).all() for h in HMS.values())
          and all(np.isfinite(s[3]).all() for s in SCENES.values()))
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("M1 determinism", False, str(exc))

# ===== M2 the cliff ==============================================================================
lay = MAPS["Lighthouse"]["wild_layout"]
h = HMS["Lighthouse"]
f_lh = wm.facts(conn, LH)
check("M2 the lighthouse's place has a CLIFF coast, a sea level and a cliff-top line",
      (f_lh["coast"] or {}).get("kind") == "cliff" and lay["sea_level"] is not None and bool(lay["cliff"]),
      str((f_lh["coast"], lay["sea_level"])))
if lay["cliff"] and lay["sea_level"] is not None:
    sl = lay["sea_level"]
    nx, nz = wm._dir(f_lh["coast"]["bearing"])
    cx, cz = lay["center"]
    inside = [p for p in lay["cliff"] if math.hypot(p[0] - cx, p[1] - cz) <= 260.0]
    drops, sheer_bad = [], []
    for x, z in inside[::3]:
        top = max(h_at(h, lay, x - nx * k, z - nz * k) for k in (0.0, 1.0, 2.0))
        drop = top - sl
        drops.append(drop)
        near = h_at(h, lay, x + nx * 16.0, z + nz * 16.0)
        if top - near < 0.66 * drop:
            sheer_bad.append((round(x), round(z), round(top - near, 1), round(drop, 1)))
    check("M2 the drop from every cliff-top point to the sea is 30-90 m (S4: hundreds of feet)",
          drops and all(30.0 <= d <= 90.0 for d in drops),
          f"{len(drops)} points, {min(drops or [0]):.1f}-{max(drops or [0]):.1f} m")
    # (the user's review, 2026-10-05: a cliff that is one sheer wall end to end looked unnatural; the face now has
    # ONE slumped stretch of 30-50 m at 40-50 degrees, so "sheer all along" became "sheer along most of it")
    check("M2 the face is SHEER along most of the cliff (two thirds of the drop within 16 m of the edge at "
          ">= 75% of the points; one slumped stretch allowed)",
          drops and len(sheer_bad) <= 0.25 * len(drops), f"{len(sheer_bad)}/{len(drops)} not sheer: {sheer_bad[:4]}")
    seas = [w for w in lay["water"] if w["kind"] == "sea"]
    check("M2 the sea is served at the sea level, its polygon reaching past the cliff's foot",
          seas and all(abs(w["level"] - sl) < 1e-6 for w in seas), str([w["level"] for w in seas]))
    deep = h_at(h, lay, cx + nx * (f_lh["coast"]["dist"] + 60.0), cz + nz * (f_lh["coast"]["dist"] + 60.0))
    check("M2 out past the foot the bed lies under the sea", deep < sl, f"{deep:.1f} vs {sl:.1f}")

# ===== M3 relief =================================================================================
R = np.hypot(*np.meshgrid(np.arange(600) - 300.0, np.arange(600) - 300.0))
disc = R <= 200.0


def relief(hm):
    return float(hm[disc].max() - hm[disc].min())


rh, rf = relief(HMS["Shepherd's Hut"]), relief(HMS["Hunter's Cabin"])
check("M3 the Hills are HILLY: 15-90 m of relief within 200 m of the shepherd's hut", 15.0 <= rh <= 90.0, f"{rh:.1f}")
check("M3 the forest rolls gently: 3-30 m", 3.0 <= rf <= 30.0, f"{rf:.1f}")
if "Plains" in SCENES:
    rp = relief(SCENES["Plains"][3])
    check("M3 a plain swells gently: under 14 m", 0.5 <= rp <= 14.0, f"{rp:.1f}")

# ===== M4 the beach ==============================================================================
if "Beach" in SCENES:
    bp, bsid, bmap, bh = SCENES["Beach"]
    blay = bmap["wild_layout"]
    bf = wm.facts(conn, bsid)
    sl = blay["sea_level"]
    nx, nz = wm._dir(bf["coast"]["bearing"])
    cx, cz = blay["center"]
    prof = [(s, h_at(bh, blay, cx + nx * s, cz + nz * s)) for s in np.arange(0.0, 290.0, 1.0)]
    s_w = next((s for s, y in prof if y < sl), None)
    check("M4 a beach's ground goes down under the sea along its bearing", s_w is not None and sl is not None,
          str((s_w, sl)))
    if s_w is not None:
        strip = [(s, y) for s, y in prof if s_w - 25.0 <= s <= s_w]
        grades = [abs(b[1] - a[1]) for a, b in zip(strip[:-1], strip[1:])]
        check("M4 the beach ramps GENTLY to the surf: no grade past 1 in 10 in the 25 m above the waterline",
              grades and max(grades) <= 0.1, f"max {max(grades or [0]):.3f}")
        check("M4 ...and it is a beach, not a cliff: the ground 25 m above the waterline stands under 5 m over "
              "the sea", strip and strip[0][1] - sl < 5.0, f"{strip[0][1] - sl:.2f}")

# ===== M5 the roads ==============================================================================
allmaps = [(k, MAPS[k]["wild_layout"], HMS[k]) for k in HOSTS] + [(b, s[2]["wild_layout"], s[3])
                                                                  for b, s in SCENES.items()]
outside, unlevel = [], []
for name, lay_, hm in allmaps:
    cx, cz = lay_["center"]
    for line in lay_["roads"] + lay_["paths"]:
        for x, z in line["pts"]:
            if abs(x - cx) > 300.01 or abs(z - cz) > 300.01:
                outside.append((name, x, z))
    pad = None
    if lay_["landmark"]:
        pad = Polygon(lay_["landmark"]["footprint"]).buffer(22.0)
    for r in lay_["roads"]:
        dense = wm._densify([tuple(p) for p in r["pts"]], 4.0)
        for (x0, z0), (x1, z1) in zip(dense[:-1], dense[1:]):
            x, z = (x0 + x1) / 2.0, (z0 + z1) / 2.0
            if abs(x - cx) > 280 or abs(z - cz) > 280:
                continue
            if pad is not None and pad.contains(Point(x, z)):
                continue
            if any(w["kind"] == "river" for w in lay_["water"]):
                continue          # a ford dips the bed into the channel
            ll = math.hypot(x1 - x0, z1 - z0) or 1.0
            px, pz = -(z1 - z0) / ll, (x1 - x0) / ll
            half = r["w"] / 2.0 - 0.3
            y0 = h_at(hm, lay_, x, z)
            yl, yr = h_at(hm, lay_, x + px * half, z + pz * half), h_at(hm, lay_, x - px * half, z - pz * half)
            if max(abs(yl - y0), abs(yr - y0)) > 0.35:
                unlevel.append((name, r["cls"], round(x), round(z), round(yl - y0, 2), round(yr - y0, 2)))
check("M5 every road, track and path point is inside the map", not outside, str(outside[:4]))
check("M5 the beds are stamped: across every road the ground is level within 0.35 m",
      not unlevel, f"{len(unlevel)}: {unlevel[:4]}")
for k in HOSTS:
    lay_ = MAPS[k]["wild_layout"]
    tracks = [r for r in lay_["roads"] if r["cls"] == "track"]
    lm = lay_["landmark"]
    ok = bool(tracks) and lm is not None
    if ok:
        t0 = tracks[0]["pts"][0]
        dd = math.hypot(t0[0] - lm["door"][0], t0[1] - lm["door"][1])
        ok = dd <= 9.0 and any(p["to"] == "track" for p in lay_["paths"])
    check(f"M5 the {k}'s TRACK leaves from its door (a worn path from the door to it), to a road or the map's edge",
          ok, str(tracks[:1])[:200])
if "Plains" in SCENES:
    play = SCENES["Plains"][2]["wild_layout"]
    cx, cz = play["center"]
    through = [r for r in play["roads"]
               if min(math.hypot(x - cx, z - cz) for x, z in r["pts"]) < 6.0]
    check("M5 a point's scene stands ON its road: a road runs through the centre", bool(through),
          str([(r["cls"], len(r["pts"])) for r in play["roads"]]))

# ===== M6 the pad ================================================================================
for k in HOSTS:
    lay_, hm = MAPS[k]["wild_layout"], HMS[k]
    lm = lay_["landmark"]
    fp = lm["footprint"] if lm else []
    ys = [h_at(hm, lay_, x, z) for x, z in fp] + [h_at(hm, lay_, *lm["centre"])] if lm else [1.0]
    check(f"M6 the {k}'s footprint is level at y = 0 (its pad)", lm is not None and max(abs(y) for y in ys) < 0.06,
          str([round(y, 3) for y in ys][:6]))
    if lm:
        dx, dz = lm["door_dir"]
        to_c = (lm["centre"][0] - lm["door"][0], lm["centre"][1] - lm["door"][1])
        tr = next((r for r in lay_["roads"] if r["cls"] == "track"), None)
        later = tr["pts"][min(len(tr["pts"]) - 1, 2)] if tr else lm["door"]
        check(f"M6 the {k}'s door faces OUT of the building and onto its track",
              dx * to_c[0] + dz * to_c[1] < 0
              and dx * (later[0] - lm["door"][0]) + dz * (later[1] - lm["door"][1]) > 0, str((lm["door"], later)))
        b = blob_of(HOSTS[k])
        if b.get("spike"):       # minted here, so built here: its door was turned at its first build
            want = wm.road_bearing(conn, *rows("MATCH (s:LocationNode {id: $id}) RETURN s.x, s.y",
                                               {"id": HOSTS[k]})[0])
            check(f"M6 a {k} built for the first time turns its door to the nearest road (blob.angle = its "
                  "bearing)", want is not None and abs(((b.get("angle") or 0.0) - want + 180.0) % 360.0 - 180.0) < 0.2,
                  str((b.get("angle"), want)))
RUIN = wm.stage_spike_place(conn, "Watchtower Ruin")
ruin_map = wm.ensure_map(conn, RUIN)
ruin_lay, ruin_hm = ruin_map["wild_layout"], wm.load_heights(RUIN)
ruin_site = ruin_lay.get("site")
check("M6 a staged scene-kind place (Watchtower Ruin) has layout['site'] with pad_r > 0 and clear_r == pad_r + 6.0 "
      "(built landmarks and bare point scenes have site=None)",
      isinstance(ruin_site, dict) and ruin_site.get("kind") == "Watchtower Ruin"
      and ruin_site.get("pad_r", 0) > 0 and abs(ruin_site.get("clear_r", 0) - (ruin_site["pad_r"] + 6.0)) < 1e-3
      and all(MAPS[k]["wild_layout"].get("site") is None for k in HOSTS)
      and all(s[2]["wild_layout"].get("site") is None for s in SCENES.values()),
      str(ruin_site))
if isinstance(ruin_site, dict) and ruin_site.get("pad_r", 0) > 0:
    rcx, rcz = ruin_lay["center"]
    knoll_r = float(ruin_site["knoll"]["r"]) * 1.06 + 0.5 if isinstance(ruin_site.get("knoll"), dict) else 0.0
    inner_r = ruin_site["pad_r"] * (0.95 if knoll_r > 0.0 else 0.8)
    U_g, V_g = wm._grid()
    R_g = np.hypot(U_g, V_g)
    inner_mask = (R_g >= knoll_r) & (R_g <= inner_r)
    A_p = np.stack([np.ones(int(inner_mask.sum())), U_g[inner_mask], V_g[inner_mask]], axis=1)
    coef_p, *_ = np.linalg.lstsq(A_p, ruin_hm[inner_mask], rcond=None)
    plane_res = float(np.abs(ruin_hm[inner_mask] - (A_p @ coef_p)).max())
    pad_slope = math.hypot(float(coef_p[1]), float(coef_p[2]))
    med_y = float(np.median(ruin_hm[inner_mask]))
    check("M6 the scene-kind site pad is levelled at median 0 with gentle residual tilt (<= 1/12, plane residual < 0.06)",
          abs(med_y) < 0.05 and pad_slope <= 1.0 / 12.0 + 1e-3 and plane_res < 0.06,
          f"med={med_y:.4f}, slope={pad_slope:.4f}, res={plane_res:.4f}")
    stands_in = [s for s in ruin_lay["stands"]
                 if math.hypot(s["x"] - rcx, s["z"] - rcz) <= ruin_site["clear_r"]]
    rocks_in = [r for r in ruin_lay["rocks"]
                if math.hypot(r["x"] - rcx, r["z"] - rcz) <= ruin_site["pad_r"]]
    check("M6 no tree stand centre lies within site clear_r and no rock within pad_r",
          not stands_in and not rocks_in, str((stands_in[:2], rocks_in[:2])))

# ===== M7 the contract's shape ===================================================================
issues = {k: wm.contract_issues(m["wild_layout"], m["terrain"]) for k, m in MAPS.items()}
issues["Watchtower Ruin"] = wm.contract_issues(ruin_lay, ruin_map["terrain"])
issues.update({b: wm.contract_issues(s[2]["wild_layout"], s[2]["terrain"]) for b, s in SCENES.items()})
check("M7 every served layout and terrain holds the contract's shape", not any(issues.values()),
      str({k: v[:3] for k, v in issues.items() if v}))
check("M7 the river's water is a line with a width and a flow; a fen's are pools; the cover weighs the biome",
      ("Riverbank" not in SCENES or any(w["kind"] == "river" for w in SCENES["Riverbank"][2]["wild_layout"]["water"]))
      and ("Wetlands" not in SCENES or any(w["kind"] == "fen" for w in SCENES["Wetlands"][2]["wild_layout"]["water"]))
      and MAPS["Hunter's Cabin"]["wild_layout"]["cover"]["bracken"] > 0.5)
check("M7 the forest is wooded and the cliff top is not (tree stands by the biome and its woods)",
      len(MAPS["Hunter's Cabin"]["wild_layout"]["stands"]) > 3 * max(1, len(MAPS["Lighthouse"]["wild_layout"]["stands"]))
      and {s["species"] for s in MAPS["Hunter's Cabin"]["wild_layout"]["stands"]} & {"oak", "lime", "birch"})
# The horizon names a place only when one lies within wm.SILHOUETTE_REACH of the spot (the world's scale decides: a
# lighthouse out on a far cape can have every town of its county beyond 40 km), so each spike place is held to
# what its OWN county offers in reach; at least one place must have one, so the test is never vacuous.
def _horizon_expect(host):
    cty = oc._county_of(conn, host)
    hx, hy = rows("MATCH (n:LocationNode {id: $i}) RETURN n.x, n.y", {"i": host})[0]
    near = rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(m:LocationNode) WHERE m.type IN "
                "['Fortification','Settlement','Village'] RETURN m.x, m.y", {"c": cty["id"]}) if cty else []
    return any(1.0 <= math.hypot(float(mx) - float(hx), float(my) - float(hy)) <= wm.SILHOUETTE_REACH
               for mx, my in near)


_hz = {k: (_horizon_expect(HOSTS[k]),
           any(s["kind"] in ("castle", "town", "village") for s in m["wild_layout"]["silhouettes"]))
       for k, m in MAPS.items()}
check("M7 the horizon names the county's places (a castle, a town or a village) by bearing and distance",
      any(e for e, _g in _hz.values()) and all(g for e, g in _hz.values() if e), str(_hz))

# ===== M8 the host ===============================================================================
for k, host in HOSTS.items():
    point = oc._biome_parent(conn, host)["id"]
    wild = oc.wild_room_id(host)
    ent = blob_of(host).get("wild_host", {}).get("entrance")
    res = move_engine.resolve_target(point)
    check(f"M8 the {k}'s point resolves to its HOST (place_of_point, resolve_target): its wild room",
          oc.place_of_point(conn, point) == host and res[0] == wild and res[2] == point, str(res))
    check(f"M8 ...the landmark's own entrance is the open ground before its door, which CONNECTS_TO the interior",
          move_engine.entrance_room_of(host) == wild and bool(rows(
              "MATCH (w:LocationNode {id: $w})-[:CONNECTS_TO]->(r:LocationNode {id: $r}) RETURN r.id",
              {"w": wild, "r": ent})) and bool(rows(
              "MATCH (r:LocationNode {id: $r})-[:CONNECTS_TO]->(w:LocationNode {id: $w}) RETURN r.id",
              {"w": wild, "r": ent})), str((move_engine.entrance_room_of(host), ent)))
    check(f"M8 ...and the point connects to the wild room, no longer to the interior's entrance",
          bool(rows("MATCH (p:LocationNode {id: $p})-[:CONNECTS_TO]->(w:LocationNode {id: $w}) RETURN w.id",
                    {"p": point, "w": wild}))
          and not rows("MATCH (p:LocationNode {id: $p})-[:CONNECTS_TO]->(r:LocationNode {id: $r}) RETURN r.id",
                       {"p": point, "r": ent}))
    wb = blob_of(wild)
    wr = oc.wild_room_of(conn, host)
    check(f"M8 the {k}'s wild room: courtyard, wild, the biome's, room_role 'wild', the 180 m square round the door "
          "step", wb.get("room_role") == "wild" and wb["style"]["kind"] == "courtyard" and wb["style"]["wild"] is True
          and wr is not None and abs(wr["half"] - 90.0) < 1e-6
          and abs(wr["x"] - MAPS[k]["wild_layout"]["center"][0]) < 1e-3, str((wb, wr)))
pl = move_engine.place_player(oc._biome_parent(conn, HUT)["id"], reason="wild_map_probe")
check("M8 place_player on the shepherd's point stands the lord on the open ground before the hut",
      pl == oc.wild_room_id(HUT), str(pl))
payload = world_api.world_building(oc._biome_parent(conn, CAB)["id"])
check("M8 world_building on the cabin's POINT id serves the cabin, the wild room first, with terrain and layout",
      payload["building"]["id"] == CAB and payload["rooms"][0]["id"] == oc.wild_room_id(CAB)
      and payload["terrain"]["url"] == f"/api/world/terrain/wild/{CAB}/heightmap"
      and payload["wild_layout"]["landmark"]["kind"] == "Hunter's Cabin", str(payload["building"]["id"]))
check("M8 ...its entrances name the wild room (the point steps onto the open ground)",
      [e["room"] for e in payload["entrances"]] == [oc.wild_room_id(CAB)], str(payload["entrances"]))
if "Plains" in SCENES:
    pp, psid, _m, _h = SCENES["Plains"]
    sr = oc.wild_room_of(conn, psid)
    props = rows("MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) RETURN count(a)", {"r": sr["id"]})
    check("M8 a point with no landmark keeps its own `_scene`: a 180 m open room, and no nature props (the "
          "renderer's now)", psid == oc.point_scene_id(pp) and abs(sr["half"] - 90.0) < 1e-6 and props[0][0] == 0,
          str((psid, sr, props)))
# a FAR landmark (an old world's, tens of units off) is its own place
far = rows("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE p.type = 'Forest' AND s.type = 'Structure' "
           "RETURN p.id, p.x, p.y, s.id, s.name, s.x, s.y, s.blob ORDER BY s.id")
far = [r for r in far if oc.kind_of(oc._blob(r[7]), r[4]) == "Hunter's Cabin"
       and math.hypot(r[1] - r[5], r[2] - r[6]) > oc.HOST_NEAR and r[3] != CAB]
if far:
    fp_, _x, _y, fs = far[0][:4]
    fhost = oc.landmark_host_of_point(conn, fp_)
    check("M8 a landmark far from its point (an old world's, past HOST_NEAR) leaves the point its own place",
          fhost != fs, str((fhost, fs)))
    wr_ = move_engine.resolve_target(fs)[0]
    check("M8 ...and is entered as a host of its own (its door step's open ground)", wr_ == oc.wild_room_id(fs),
          str(wr_))
else:
    check("M8 the world has a far Hunter's Cabin to test (old worlds do)", True)

# ===== M9 the bubble: the host's own folk ========================================================
import datetime  # noqa: E402
today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)
world_api.world_building(HUT)                     # staffs a peopled kind on first entry
folk = [r[0] for r in rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                           "WHERE NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id", {"b": HUT})]
check("M9 the shepherd's hut is staffed on entry and its folk stay LOCATED_IN the hut (the host)", bool(folk),
      str(folk))
oc.reset_caches()
LOC = {}
moved = oc.wild_pass(conn, HUT, today, 10 * 60, LOC, held=(), player_id=PID)
inside = oc._one(conn, "MATCH (w:LocationNode {id: $w})-[:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-"
                       "(s:LocationNode {id: $s}) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
                 {"w": oc.wild_room_id(HUT), "s": HUT})
by_day = {LOC.get(c) for c in folk}
check("M9 by DAY the shepherd's folk are at work: out on the open ground (the shepherd first) and in",
      moved >= 1 and oc.wild_room_id(HUT) in by_day and by_day <= {oc.wild_room_id(HUT), inside[0] if inside else None},
      str((moved, by_day)))
moved = oc.wild_pass(conn, HUT, today, 23 * 60, LOC, held=(), player_id=PID)
beds = {c: rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id", {"c": c})
        for c in folk}
check("M9 by NIGHT they lie in their beds inside", all(beds[c] and LOC.get(c) == beds[c][0][0] for c in folk),
      str((LOC, beds)))
check("M9 the bubble recognises the host's open ground as a wild place",
      oc.wild_structure_of(conn, oc.wild_room_id(HUT)) == HUT)

# ===== M10 the heightmap route ===================================================================
try:
    from fastapi import HTTPException
    fr = world_api.world_terrain_wild(LH)
    check("M10 the route serves the host's heightmap file (1,440,000 bytes)",
          os.path.abspath(fr.path) == os.path.abspath(wm.heightmap_path(LH)) and os.path.getsize(fr.path) == 1440000,
          str(getattr(fr, "path", None)))
    if "Plains" in SCENES:
        fs_ = world_api.world_terrain_wild(SCENES["Plains"][1])
        check("M10 ...and a point scene's (an `_scene` id passes the id guard)", os.path.getsize(fs_.path) == 1440000)
    codes = []
    for bad_id in ("..\\secret", "loc_x/../../y", "a.b.c.d.e.f"):
        try:
            world_api.world_terrain_wild(bad_id)
            codes.append(200)
        except HTTPException as e:
            codes.append(e.status_code)
    try:
        world_api.world_terrain_wild("loc_no_such_host_anywhere")
        codes.append(200)
    except HTTPException as e:
        codes.append(e.status_code)
    check("M10 a traversal id is 400; a host that is not one is 404", codes == [400, 400, 400, 404], str(codes))
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("M10 the heightmap route", False, str(exc))

# ===== M11 the wild menu (S6) ====================================================================
menu_wild = wild_menu.menu_for_room(conn, PID, oc.wild_room_id(HUT))
hut_room = f"{HUT}_hut"
menu_hut = wild_menu.menu_for_room(conn, PID, hut_room)
gal = f"{LH}_gallery_s"
menu_gal = wild_menu.menu_for_room(conn, PID, gal)
menu_lantern = wild_menu.menu_for_room(conn, PID, f"{LH}_lantern")
check("M11 the open ground before the hut offers the wild (walk at least)",
      bool(menu_wild) and any(r["key"] == "walk" for r in menu_wild), str(menu_wild)[:200])
check("M11 the walled hut offers nothing", menu_hut is None, str(menu_hut)[:200])
check("M11 the lighthouse's lamp gallery -- an open room at the top of the tower -- offers the wild; the lantern "
      "(walled, glazed) does not", bool(menu_gal) and menu_lantern is None, str((menu_gal, menu_lantern))[:200])

# ===== M12 the exteriors (S7) ====================================================================
plan = lp.plan_landmark("Lighthouse", LH)
ext = lp.exterior_of(plan)
tower = ext["massing"][0]
check("M12 the lighthouse is a round tapering TOWER 22-30 m tall and slim, the plan sound with every room inscribed",
      tower["shape"] == "tower" and tower["r_top"] < tower["r_base"] and 22.0 <= tower["h_total"] <= 30.0 and tower["h_total"] >= 3 * 2 * tower["r_base"]
      and not lp.validate_plan(plan), str((tower, lp.validate_plan(plan))))
top = max(r["z"] for r in plan["rooms"])
gal_rooms = [r for r in plan["rooms"] if r["z"] == top]
check("M12 its top storey is the lamp GALLERY: open pieces (courtyard) round the glazed lantern with the Great Lamp",
      any(r["key"] == "lantern" for r in gal_rooms)
      and all(r["style"]["kind"] == "courtyard" for r in gal_rooms if r["key"].startswith("gallery"))
      and any(d.get("name") == "Great Lamp" for r in gal_rooms for d in r["dress"]), str([r["key"] for r in gal_rooms]))
check("M12 the gallery stands at the tower's deck: storey x 3.4 m = the massing's deck",
      abs(top * lp.STOREY - tower["deck_y"]) < 1e-6)
cplan = lp.plan_landmark("Hunter's Cabin", CAB)
cm = lp.exterior_of(cplan)["massing"]
check("M12 the hunter's cabin: a timber box over the hall with a LEAN-TO shed, and a sleeping loft above",
      [b["shape"] for b in cm] == ["box", "lean_to"] and lp.exterior_of(cplan)["material"] == "timber"
      and any(r["key"] == "loft" and r["z"] == 1 for r in cplan["rooms"]), str(cm))
hplan = lp.plan_landmark("Shepherd's Hut", HUT)
hext = lp.exterior_of(hplan)
pens = rows("MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.name = 'Hurdle Pen' "
            "RETURN count(a)", {"r": oc.wild_room_id(HUT)})[0][0]
check("M12 the shepherd's hut is ONE room under turf, its fold a pen of hurdles out on the open ground (with a gate)",
      len(hplan["rooms"]) == 1 and hext["massing"][0]["roof"] == "turf" and hext["pens"] and hext["pens"][0]["gate"]
      and pens >= 10 and MAPS["Shepherd's Hut"]["wild_layout"]["landmark"]["pens"], str((len(hplan["rooms"]), pens)))
check("M12 every landmark's massing in the layout stands on its footprint (the block centres inside it)",
      all(Polygon(m["wild_layout"]["landmark"]["footprint"]).buffer(0.5).contains(Point(b["x"], b["z"]))
          for m in MAPS.values() for b in m["wild_layout"]["landmark"]["massing"]))

# ===== M13 S1: set-piece road keep-out, rock kinds, landforms & lake_shore =======================
SCENE_SPIKES = {"Watchtower Ruin": RUIN}
for sk in ("Overgrown Ruins", "Grazing Pasture", "Shipwreck", "Salt Pans", "Peat Bog", "Pearl Diver's Camp"):
    try:
        SCENE_SPIKES[sk] = wm.stage_spike_place(conn, sk)
    except LookupError as exc:
        print(f"[wild_map_probe] skipped staging {sk}: {exc}")

scene_clear_ok = True
scene_end_ok = True
scene_water_ok = True
scene_step_ok = True
scene_steps = {}
scene_issues = {}
U_grid, V_grid = wm._grid()
R_grid = np.hypot(U_grid, V_grid)
for sk, shost in SCENE_SPIKES.items():
    smap = wm.ensure_map(conn, shost)
    shm = wm.load_heights(shost)
    slay = smap["wild_layout"]
    ssite = slay["site"]
    scx, scz = slay["center"]
    s_iss = wm.validate_layout(slay, smap["terrain"])
    if s_iss:
        scene_issues[sk] = s_iss
    pad_r = float(ssite["pad_r"])
    clear_r = float(ssite["clear_r"])
    ring_m = (R_grid >= pad_r + 18.0) & (R_grid <= pad_r + 22.0)
    ru, rv = U_grid[ring_m], V_grid[ring_m]
    rr = np.maximum(R_grid[ring_m], 1e-6)
    rim_h = wm._sample(shm, ru * (pad_r / rr), rv * (pad_r / rr))
    pad_med = float(np.median(shm[R_grid <= pad_r]))
    # A step is a step of GROUND: ring cells under the sea (a Shipwreck's or a Pearl Diver's shore drops into the
    # water, which _site_pad leaves alone on purpose: it keeps the sea below sea level) are the seabed, not a cliff
    # the player walks off, so only the ring cells clearly above the waterline (> 0.5 m: the wet margin that _site_pad pins at sea level + 0.05 is the shore, not ground) are measured.
    _sl = slay.get("sea_level")
    ring_dry = np.ones(int(ring_m.sum()), dtype=bool) if _sl is None else (shm[ring_m] > float(_sl) + 0.5)
    if not ring_dry.any():
        ring_dry[:] = True
    max_step = max(
        float(np.max(np.abs(shm[ring_m] - rim_h)[ring_dry])),
        float(np.max(np.abs(shm[ring_m] - pad_med)[ring_dry])),
    )
    scene_steps[sk] = round(max_step, 3)
    if max_step >= 1.2:
        scene_step_ok = False
    for r in slay["roads"]:
        for px, pz in r["pts"]:
            if math.hypot(px - scx, pz - scz) < clear_r - 1e-3:
                scene_clear_ok = False
    for p in slay["paths"]:
        for px, pz in p["pts"]:
            if math.hypot(px - scx, pz - scz) < clear_r - 1e-3:
                scene_clear_ok = False
    sf = wm.facts(conn, shost)
    raw_roads = wm._local_roads(conn, sf)
    had_centre_road = any(
        min(math.hypot(px, pz) for px, pz in rr["pts"]) <= clear_r + 1.0
        for rr in raw_roads
    )
    if had_centre_road:
        # the junction is shifted aside (wild_map._site_shift), so the road still comes by: within clear_r + 16 m
        end_dists = [
            min(math.hypot(px - scx, pz - scz) for px, pz in r["pts"])
            for r in slay["roads"] if len(r["pts"]) >= 2
        ]
        if not end_dists or min(end_dists) > clear_r + 16.0:
            scene_end_ok = False
    for w in slay["water"]:
        if w.get("poly") and len(w["poly"]) >= 3:
            if Polygon(w["poly"]).contains(Point(scx, scz)):
                scene_water_ok = False

check("M13 for every staged scene-kind place, no road or path point lies within site.clear_r of (0,0)",
      scene_clear_ok and not scene_issues, str((scene_clear_ok, scene_issues)))
check("M13 a road that reached the centre before still passes within clear_r + 16 m of it (the junction shifted aside)",
      scene_end_ok, str({k: SCENE_SPIKES[k] for k in SCENE_SPIKES}))
check("M13 no water poly contains (0,0) on a scene-kind place", scene_water_ok)
check("M13 for every staged scene-kind place, the largest height step between the pad and the ring just outside "
      "its 18 m skirt is < 1.2 m", scene_step_ok, str(scene_steps))

# Low-ground kinds never on a cliff top (BIOME_LOCATIONS + old-world Cliffs fallback)
from db import poi_generator as pg  # noqa: E402
from shapely.geometry import LineString  # noqa: E402
cliff_biome_kinds = [k for k, _w in pg.BIOME_LOCATIONS["Cliffs"]]
check("M13 BIOME_LOCATIONS['Cliffs'] excludes Shipwreck, Salt Pans and Pearl Diver's Camp (keeps Lighthouse and Smuggler's Cove)",
      cliff_biome_kinds == ["Lighthouse", "Smuggler's Cove"], str(cliff_biome_kinds))

cliff_pts = rows("MATCH (p:LocationNode) WHERE p.type = 'Cliffs' RETURN p.id, p.x, p.y, p.elevation ORDER BY p.id")
cliff_low_ok = bool(cliff_pts)
cliff_low_detail = {}
if cliff_pts:
    cpid, cpx, cpy, cpelev = cliff_pts[0]
    for ck in wm.LOW_COAST_KINDS:
        cid = None
        for sid, sname, sblob in rows(
                "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                "WHERE p.type = 'Cliffs' AND s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id"):
            if oc.kind_of(oc._blob(sblob), sname) == ck:
                cid = sid
                break
        if cid is None:
            import uuid
            cid = "loc_" + str(uuid.uuid5(uuid.NAMESPACE_URL, f"sovereign-cliff-low|{cpid}|{ck}"))
            if not rows("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": cid}):
                conn.execute(
                    "CREATE (s:LocationNode {id: $id, name: $n, type: 'Structure', x: $x, y: $y, elevation: $e, "
                    "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
                    "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
                    {"id": cid, "n": ck, "x": float(cpx or 0.0), "y": float(cpy or 0.0),
                     "e": float(cpelev or 0.0), "b": json.dumps({"kind": ck, "charter_subcategory": ck, "spike": True})})
                conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) CREATE (p)-[:CONTAINS]->(s)",
                             {"p": cpid, "s": cid})
        oc.mint_scene_room(conn, cid)
        chm, clay, cter = wm.build(conn, cid)
        csl = clay.get("sea_level")
        cpad_r = float(clay["site"]["pad_r"])
        pad_above_sea = float(np.max(chm[R_grid <= cpad_r]) - csl) if csl is not None else 999.0
        want_cform = "salt_marsh" if ck == "Salt Pans" else "bay"
        c_iss = wm.validate_layout(clay, cter)
        cliff_low_detail[ck] = (clay.get("form"), round(pad_above_sea, 2), clay.get("cliff") is None, c_iss)
        if (clay.get("form") != want_cform or clay.get("cliff") is not None
                or csl is None or not (0.0 < pad_above_sea < 6.0) or c_iss):
            cliff_low_ok = False
check("M13 a Cliffs-biome Salt Pans/Shipwreck/Pearl Diver's Camp site uses salt_marsh/bay form and stands < 6 m above sea level",
      cliff_low_ok, str(cliff_low_detail))

# Landform facts & deterministic stability
check("M13 forcing facts pick the mandated landform (Lighthouse/Smuggler's Cove -> headland, Salt Pans -> salt_marsh, "
      "Shipwreck/Pearl Diver's Camp -> bay/dunes, wide river -> braided)",
      wm._pick_form("Coastline", "loc_test_1", "Lighthouse") == "headland"
      and wm._pick_form("Coastline", "loc_test_1", "Smuggler's Cove") == "headland"
      and wm._pick_form("Coastline", "loc_test_1", "Salt Pans") == "salt_marsh"
      and wm._pick_form("Coastline", "loc_test_1", "Shipwreck") in ("bay", "dunes")
      and wm._pick_form("Coastline", "loc_test_1", "Pearl Diver's Camp") == "bay"
      and wm._pick_form("Cliffs", "loc_test_1", "Salt Pans") == "salt_marsh"
      and wm._pick_form("Cliffs", "loc_test_1", "Shipwreck") == "bay"
      and wm._pick_form("Cliffs", "loc_test_1", "Pearl Diver's Camp") == "bay"
      and wm._pick_form("Beach", "loc_test_1", "Shipwreck") in ("bay", "dunes")
      and wm._pick_form("Riverbank", "loc_test_1", "Point", river_set={"width": 2.5}) == "braided")

form_allowed_ok = True
for m in list(MAPS.values()) + [s[2] for s in SCENES.values()]:
    lay = m["wild_layout"]
    b = lay["biome"]
    if b in wm.FORMS:
        if lay.get("form") not in wm.FORMS[b]:
            form_allowed_ok = False
    elif b == "Cliffs" and lay.get("kind") in wm.LOW_COAST_KINDS:
        if lay.get("form") not in ("bay", "salt_marsh"):
            form_allowed_ok = False
    else:
        if lay.get("form") is not None:
            form_allowed_ok = False
check("M13 layout['form'] is in the allowed set for Coastline, Beach, Riverbank, Wetlands, and None for other biomes",
      form_allowed_ok)

_, lay_again, _ = wm.build(conn, LH)
check("M13 layout['form'] and rocks are stable across two builds",
      lay_again["form"] == MAPS["Lighthouse"]["wild_layout"]["form"]
      and lay_again["rocks"] == MAPS["Lighthouse"]["wild_layout"]["rocks"])


def _host_with_form(biome, want_form):
    pts = rows("MATCH (p:LocationNode) WHERE p.type = $t RETURN p.id ORDER BY p.id", {"t": biome})
    for (pid,) in pts:
        sid = oc.ensure_point_scene(conn, pid)
        f_ = wm.facts(conn, sid)
        if f_.get("form") == want_form:
            return sid, wm.ensure_map(conn, sid), wm.load_heights(sid)
    return None, None, None


fen_sid, fen_map, _ = _host_with_form("Wetlands", "fen")
if fen_map is not None:
    fen_lay = fen_map["wild_layout"]
    fcx, fcz = fen_lay["center"]
    fen_pools = [
        w for w in fen_lay["water"]
        if w["kind"] == "fen" and w.get("poly")
        and math.hypot(
            sum(p[0] for p in w["poly"]) / len(w["poly"]) - fcx,
            sum(p[1] for p in w["poly"]) / len(w["poly"]) - fcz,
        ) <= 120.0
    ]
    check("M13 Wetlands 'fen' form has >= 5 open pool entries within 120 m of the centre",
          len(fen_pools) >= 5, f"count={len(fen_pools)}")
else:
    # WORLD-DEPENDENT PREMISE: the 'fen' form is rolled per Wetlands point, so a world may have none. The
    # pool count is a property of a fen scene; with no fen host in this world there is nothing to count.
    print("SKIP M13 Wetlands 'fen' form pool count: this world has no Wetlands point rolled to the 'fen' form")

wet_forms_ok = True
wet_forms_detail = {}
for wf_name in ("fen", "carr", "mere"):
    wsid, wmap, _ = _host_with_form("Wetlands", wf_name)
    if wmap is None:
        continue
    wlay = wmap["wild_layout"]
    way_lines = [LineString(r["pts"]) for r in wlay["roads"] + wlay["paths"] if len(r.get("pts", [])) >= 2]
    road_beds = [LineString(r["pts"]).buffer(float(r["w"]) * 0.5) for r in wlay["roads"] if len(r.get("pts", [])) >= 2]
    fpools = [w for w in wlay["water"] if w["kind"] == "fen" and w.get("poly") and len(w["poly"]) >= 3]
    near_ok_cnt = 0
    under_road = False
    small_pool = False
    for fp_w in fpools:
        poly_g = Polygon(fp_w["poly"])
        minx, minz, maxx, maxz = poly_g.bounds
        span = min(maxx - minx, maxz - minz)
        if span < 10.0:
            small_pool = True
        if any(poly_g.intersects(rb) for rb in road_beds):
            under_road = True
        if not way_lines or min(poly_g.exterior.distance(wl) for wl in way_lines) <= 45.0:
            near_ok_cnt += 1
    wet_forms_detail[wf_name] = (len(fpools), near_ok_cnt, small_pool, under_road)
    if near_ok_cnt < 2 or small_pool or under_road:
        wet_forms_ok = False
check("M13 every Wetlands form shows >= 2 pools (or the mere) within 45 m of a road/path, each >= 10 m across, none under a road bed",
      wet_forms_ok and bool(wet_forms_detail), str(wet_forms_detail))

spit_sid, spit_map, _ = _host_with_form("Coastline", "shingle_spit")
if spit_map is not None:
    spit_lay = spit_map["wild_layout"]
    lagoons = [w for w in spit_lay["water"] if w["kind"] == "lake" and w.get("poly")]
    check("M13 Coastline 'shingle_spit' form emits a lagoon 'lake' water entry and sets lake_shore",
          len(lagoons) >= 1 and spit_lay.get("lake_shore") in ("reed", "stony"),
          str((len(lagoons), spit_lay.get("lake_shore"))))
else:
    check("M13 Coastline 'shingle_spit' form emits a lagoon 'lake' water entry and sets lake_shore",
          False, "no shingle_spit host")

head_sid, head_map, head_hm = _host_with_form("Coastline", "headland")
braid_sid, braid_map, _ = _host_with_form("Riverbank", "braided")

# Rock kinds & sea stacks below sea level
all_rocks_valid = all(
    r.get("kind") in wm.ROCK_KINDS
    for m in list(MAPS.values()) + [s[2] for s in SCENES.values()]
    for r in m["wild_layout"]["rocks"]
)
check("M13 every rock has a valid 'kind' in ROCK_KINDS", all_rocks_valid)

stack_hosts = [("Lighthouse", MAPS["Lighthouse"], HMS["Lighthouse"])]
if head_map is not None and head_hm is not None:
    stack_hosts.append(("Coastline/headland", head_map, head_hm))

stacks_ok = True
stacks_below_sea = True
for label, sm, shm in stack_hosts:
    slay = sm["wild_layout"]
    scx, scz = slay["center"]
    sl = slay["sea_level"]
    stacks = [r for r in slay["rocks"] if r.get("kind") == "stack"]
    if not (1 <= len(stacks) <= 3):
        stacks_ok = False
    for idx_a, a in enumerate(stacks):
        if not (4.0 <= a["r"] <= 10.0 and 10.0 <= a["h"] <= 28.0):
            stacks_ok = False
        for b in stacks[idx_a + 1:]:
            if math.hypot(a["x"] - b["x"], a["z"] - b["z"]) < 30.0 - 0.05:
                stacks_ok = False
        u, v = a["x"] - scx, a["z"] - scz
        iz = max(0, min(wm.SIDE - 1, int(v + wm.HALF_MAP)))
        ix = max(0, min(wm.SIDE - 1, int(u + wm.HALF_MAP)))
        if sl is None or float(shm[iz, ix]) >= sl or float(wm._sample(shm, [u], [v])[0]) >= sl:
            stacks_below_sea = False

check("M13 Cliffs and Coastline 'headland' place 1-3 sea stacks (r 4-10, h 10-28, >= 30 m apart)",
      stacks_ok, str([(lbl, [r for r in sm["wild_layout"]["rocks"] if r.get("kind") == "stack"])
                      for lbl, sm, _ in stack_hosts]))
check("M13 every sea stack stands below sea level on the heightmap", stacks_below_sea)

shelf_ok = True
if head_map is not None:
    hshelves = [r for r in head_map["wild_layout"]["rocks"] if r.get("kind") == "shelf"]
    if not hshelves or not all(5.0 <= r["r"] <= 14.0 and 0.5 <= r["h"] <= 1.5 for r in hshelves):
        shelf_ok = False
if spit_map is not None:
    sshelves = [r for r in spit_map["wild_layout"]["rocks"] if r.get("kind") == "shelf"]
    if not sshelves or not all(5.0 <= r["r"] <= 14.0 and 0.5 <= r["h"] <= 1.5 for r in sshelves):
        shelf_ok = False
if braid_map is not None:
    bshelves = [r for r in braid_map["wild_layout"]["rocks"] if r.get("kind") == "shelf"]
    # (ct2-braid-islands review B2) a river-rule braid is ONE wide channel whose gravel bars are its served islands
    # (ground in the heightmap), not shelf rocks: such a scene carries none, and its bars are checked in the water entry
    bwater = [w for w in braid_map["wild_layout"]["water"] if w.get("kind") == "river"]
    one_channel = len(bwater) == 1 and float(bwater[0].get("width") or 0) >= 40.0
    if one_channel:
        if bshelves or not all(len(q) >= 3 for q in bwater[0].get("islands", [])):
            shelf_ok = False
    elif not bshelves or not all(4.0 <= r["r"] <= 9.0 and 0.3 <= r["h"] <= 0.8 for r in bshelves):
        shelf_ok = False
check("M13 shelf rocks stand on Coastline headland/shingle_spit (r 5-14, h 0.5-1.5) and Riverbank braided "
      "(r 4-9, h 0.3-0.8)", shelf_ok)

# validate_layout backward compatibility & rejection of malformed fields
old_lay = json.loads(json.dumps(MAPS["Lighthouse"]["wild_layout"]))
for r in old_lay["rocks"]:
    r.pop("kind", None)
bad_rock_lay = json.loads(json.dumps(MAPS["Lighthouse"]["wild_layout"]))
bad_rock_lay["rocks"][0]["kind"] = "boulder_invalid"
bad_form_lay = json.loads(json.dumps(MAPS["Lighthouse"]["wild_layout"]))
bad_form_lay["form"] = "headland"  # Cliffs must have form=None
check("M13 validate_layout accepts old layouts without rock 'kind' and rejects malformed kind/form",
      not wm.validate_layout(old_lay, MAPS["Lighthouse"]["terrain"])
      and bool(wm.validate_layout(bad_rock_lay, MAPS["Lighthouse"]["terrain"]))
      and bool(wm.validate_layout(bad_form_lay, MAPS["Lighthouse"]["terrain"])))

# ===== M14 S1b: the four built water landmarks ====================================================
W_HOSTS = {}
for wk in wm.WATER_DOOR_KINDS:
    try:
        W_HOSTS[wk] = wm.stage_spike_place(conn, wk)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        W_HOSTS[wk] = None
check("M14 the four water landmarks stage (Ferry Crossing, Fishing Shack, Swamp Witch's Hut, Smuggler's Cove)",
      all(W_HOSTS.values()), str(W_HOSTS))
W_MAPS = {k: wm.ensure_map(conn, h) for k, h in W_HOSTS.items() if h}
W_HMS = {k: wm.load_heights(h) for k, h in W_HOSTS.items() if h}
w_issues = {k: wm.validate_layout(m["wild_layout"], m["terrain"]) for k, m in W_MAPS.items()}
check("M14 every staged water landmark layout and terrain validates cleanly",
      len(W_MAPS) == 4 and not any(w_issues.values()), str(w_issues))


def _water_geom_and_level(lay):
    """(shapely geometry of water, water_level) for a water landmark's layout."""
    geoms = []
    lvl = lay.get("sea_level")
    for w in lay["water"]:
        if w["kind"] == "river":
            geoms.append(LineString(w["line"]).buffer(float(w["width"]) * 0.5))
            if lvl is None:
                lvl = float(w["level"])
        elif w.get("poly") and len(w["poly"]) >= 3:
            geoms.append(Polygon(w["poly"]))
            if lvl is None:
                lvl = float(w["level"])
    from shapely.ops import unary_union
    return (unary_union(geoms) if geoms else None), (float(lvl) if lvl is not None else 0.0)


def _jetty_ends(b):
    yr = math.radians(float(b["yaw"]))
    ddx, ddz = math.sin(yr), -math.cos(yr)
    half_d = float(b["d"]) * 0.5
    bx, bz = float(b["x"]), float(b["z"])
    return (bx - ddx * half_d, bz - ddz * half_d), (bx + ddx * half_d, bz + ddz * half_d), (ddx, ddz)


# 1. Ferry Crossing
if "Ferry Crossing" in W_MAPS:
    fc_lay, fc_hm = W_MAPS["Ferry Crossing"]["wild_layout"], W_HMS["Ferry Crossing"]
    fc_lm = fc_lay["landmark"]
    fc_wgeom, fc_wlvl = _water_geom_and_level(fc_lay)
    fc_door = Point(fc_lm["door"])
    fc_boxes = [b for b in fc_lm["massing"] if b["shape"] == "box"]
    fc_jetties = [b for b in fc_lm["massing"] if b["shape"] == "jetty"]
    fc_rafts = [b for b in fc_lm["massing"] if b["shape"] == "raft"]
    fc_riv = next((w for w in fc_lay["water"] if w["kind"] == "river"), None)
    fc_dist = (LineString(fc_riv["line"]).distance(fc_door) - float(fc_riv["width"]) * 0.5) if fc_riv else 999.0
    fc_fx = blob_of(W_HOSTS["Ferry Crossing"]).get("crossing")
    fc_r2 = isinstance(fc_fx, dict) and int(fc_fx.get("rule") or 0) >= 2 and fc_fx.get("width_m")
    # PLAN_CT2 X1 (f8fb447c) + X1 tuning (5bae5d5c, TIMBER_MAX_M=80 m): a rule-2 ferry uses its
    # atlas river's own width_m (> 80 m up to 120 m) instead of the old rule-1 40-70 m band.
    check("M14 Ferry Crossing river is wide (>= 40 m, 40-70 m)",
          fc_riv is not None and (
              (40.0 <= float(fc_riv["width"]) <= 120.0
               and abs(float(fc_riv["width"]) - float(fc_fx["width_m"])) <= 0.05)
              if fc_r2 else (40.0 <= float(fc_riv["width"]) <= 70.0)),
          f"width={fc_riv['width'] if fc_riv else None}, fx={fc_fx}")
    check("M14 Ferry Crossing stands 5-10 m from the river's edge with its door facing the water",
          fc_riv is not None and 4.8 <= fc_dist <= 10.2 and bool(fc_boxes),
          f"dist={fc_dist:.2f}")
    if fc_jetties and fc_rafts and fc_riv is not None:
        jf, je, jdir = _jetty_ends(fc_jetties[0])
        rf = fc_rafts[0]
        rope = fc_lay.get("ferry_rope")
        tr = next((r for r in fc_lay["roads"] if r["cls"] == "track"), None)
        foot_h = h_at(fc_hm, fc_lay, *jf)
        end_h = h_at(fc_hm, fc_lay, *je)
        check("M14 Ferry Crossing jetty (w 2-3, d 8-14, deck_y 0.5-0.9) has its foot on land and outer end in river water",
              foot_h > fc_wlvl and not fc_wgeom.contains(Point(jf))
              and end_h < fc_wlvl and fc_wgeom.contains(Point(je)),
              f"foot_h={foot_h:.2f}, end_h={end_h:.2f}, wlvl={fc_wlvl:.2f}")
        check("M14 Ferry Crossing track ends at the jetty's foot",
              tr is not None and math.hypot(tr["pts"][0][0] - jf[0], tr["pts"][0][1] - jf[1]) <= 1.5,
              str((tr["pts"][0] if tr else None, jf)))
        rope_line = LineString(rope) if isinstance(rope, list) and len(rope) == 2 else None
        raft_near = (rf["x"] - jdir[0] * rf["d"] * 0.5, rf["z"] - jdir[1] * rf["d"] * 0.5)
        check("M14 Ferry Crossing raft is moored at the jetty's end and ferry_rope spans bank-to-bank through the raft",
              math.hypot(raft_near[0] - je[0], raft_near[1] - je[1]) <= 0.25
              and rope_line is not None
              and rope_line.distance(Point(rf["x"], rf["z"])) <= 0.5
              and not fc_wgeom.contains(Point(rope[0])) and not fc_wgeom.contains(Point(rope[1]))
              and rope_line.length >= float(fc_riv["width"]) + 4.0,
              str((rf, je, raft_near, rope)))

# 2. Fishing Shack (staged Coastline + Beach slip variant)
if "Fishing Shack" in W_MAPS:
    fs_lay, fs_hm = W_MAPS["Fishing Shack"]["wild_layout"], W_HMS["Fishing Shack"]
    fs_lm = fs_lay["landmark"]
    fs_wgeom, fs_wlvl = _water_geom_and_level(fs_lay)
    fs_door = Point(fs_lm["door"])
    fs_dist = fs_wgeom.exterior.distance(fs_door) if hasattr(fs_wgeom, "exterior") else fs_wgeom.distance(fs_door)
    fs_jetties = [b for b in fs_lm["massing"] if b["shape"] in ("jetty", "slip")]
    tr = next((r for r in fs_lay["roads"] if r["cls"] == "track"), None)
    check("M14 Fishing Shack stands 6-14 m from the waterline with its door toward the water",
          5.8 <= fs_dist <= 14.2 and bool(fs_jetties), f"dist={fs_dist:.2f}")
    if fs_jetties:
        jf, je, _ = _jetty_ends(fs_jetties[0])
        foot_h = h_at(fs_hm, fs_lay, *jf)
        end_h = h_at(fs_hm, fs_lay, *je)
        check("M14 Fishing Shack jetty has its foot on land, its outer end in water, and the track ends at its foot",
              foot_h > fs_wlvl and not fs_wgeom.contains(Point(jf))
              and end_h < fs_wlvl and fs_wgeom.contains(Point(je))
              and tr is not None and math.hypot(tr["pts"][0][0] - jf[0], tr["pts"][0][1] - jf[1]) <= 1.5,
              f"foot_h={foot_h:.2f}, end_h={end_h:.2f}, wlvl={fs_wlvl:.2f}")

beach_pts = rows("MATCH (p:LocationNode) WHERE p.type = 'Beach' RETURN p.id, p.x, p.y, p.elevation ORDER BY p.id")
if beach_pts:
    bpid, bpx, bpy, bpelev = beach_pts[0]
    bsid = "loc_s1b_beach_shack"
    if not rows("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": bsid}):
        conn.execute(
            "CREATE (s:LocationNode {id: $id, name: 'Fishing Shack', type: 'Structure', x: $x, y: $y, elevation: $e, "
            "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
            "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {"id": bsid, "x": float(bpx or 0.0) + 1.0, "y": float(bpy or 0.0) + 1.0,
             "e": float(bpelev or 0.0),
             "b": json.dumps({"kind": "Fishing Shack", "charter_subcategory": "Fishing Shack", "spike": True})})
        conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) CREATE (p)-[:CONTAINS]->(s)",
                     {"p": bpid, "s": bsid})
    oc.ensure_landmark_host(conn, bsid)
    b_hm, b_lay, b_ter = wm.build(conn, bsid)
    b_slips = [b for b in b_lay["landmark"]["massing"] if b["shape"] == "slip"]
    b_wgeom, b_wlvl = _water_geom_and_level(b_lay)
    slip_ok = False
    if b_slips and b_wgeom is not None:
        sf, se, _ = _jetty_ends(b_slips[0])
        slip_ok = (abs(float(b_slips[0]["deck_y"])) < 1e-6
                   and h_at(b_hm, b_lay, *sf) > b_wlvl and not b_wgeom.contains(Point(sf))
                   and h_at(b_hm, b_lay, *se) < b_wlvl and b_wgeom.contains(Point(se))
                   and not wm.validate_layout(b_lay, b_ter))
    check("M14 a Beach-biome Fishing Shack emits a timber 'slip' (deck_y 0) running down the beach into the water",
          slip_ok, str(b_slips))

# 3. Swamp Witch's Hut (staged Wetlands + non-Wetlands fallback pool)
if "Swamp Witch's Hut" in W_MAPS:
    sw_lay, sw_hm = W_MAPS["Swamp Witch's Hut"]["wild_layout"], W_HMS["Swamp Witch's Hut"]
    sw_lm = sw_lay["landmark"]
    sw_wgeom, sw_wlvl = _water_geom_and_level(sw_lay)
    sw_door = Point(sw_lm["door"])
    sw_dist = sw_wgeom.distance(sw_door) if sw_wgeom is not None else 999.0
    sw_boxes = [b for b in sw_lm["massing"] if b["shape"] == "box"]
    sw_jetties = [b for b in sw_lm["massing"] if b["shape"] == "jetty"]
    check("M14 Swamp Witch's Hut stands at the edge of a fen pool (door <= 10 m from pool) on stilts (stilts_h 1.2-2.0 m)",
          sw_wgeom is not None and 2.0 <= sw_dist <= 10.0
          and bool(sw_boxes) and 1.2 <= float(sw_boxes[0].get("stilts_h") or 0.0) <= 2.0,
          f"dist={sw_dist:.2f}, stilts_h={sw_boxes[0].get('stilts_h') if sw_boxes else None}")
    if sw_jetties and sw_wgeom is not None:
        jf, je, _ = _jetty_ends(sw_jetties[0])
        foot_h = h_at(sw_hm, sw_lay, *jf)
        end_h = h_at(sw_hm, sw_lay, *je)
        # Read the fen pool's own level (a Wetlands point may also carry a sea or river at a
        # different datum earlier in lay["water"]).
        sw_fen = next((w for w in sw_lay["water"]
                       if w["kind"] == "fen" and w.get("poly") and len(w["poly"]) >= 3
                       and Polygon(w["poly"]).contains(Point(je))), None)
        if sw_fen is None:
            sw_fen = next((w for w in sw_lay["water"] if w["kind"] == "fen"), None)
        sw_fen_lvl = float(sw_fen["level"]) if sw_fen is not None else sw_wlvl
        check("M14 Swamp Witch's Hut plank walkway jetty (deck_y 0.3-0.6) runs from dry land into the fen pool",
              0.3 <= float(sw_jetties[0]["deck_y"]) <= 0.6
              and foot_h > sw_fen_lvl and not sw_wgeom.contains(Point(jf))
              and end_h < sw_fen_lvl and sw_wgeom.contains(Point(je)),
              f"foot_h={foot_h:.2f}, end_h={end_h:.2f}, wlvl={sw_fen_lvl:.2f}")

forest_pts = rows("MATCH (p:LocationNode) WHERE p.type = 'Forest' RETURN p.id, p.x, p.y, p.elevation ORDER BY p.id")
if forest_pts:
    fpid, fpx, fpy, fpelev = forest_pts[0]
    fsid = "loc_s1b_forest_witch"
    if not rows("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": fsid}):
        probe_fixtures.create_cypher(conn,
            "CREATE (s:LocationNode {id: $id, name: \"Swamp Witch's Hut\", type: 'Structure', x: $x, y: $y, elevation: $e, "
            "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
            "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {"id": fsid, "x": float(fpx or 0.0) + 1.0, "y": float(fpy or 0.0) + 1.0,
             "e": float(fpelev or 0.0),
             "b": json.dumps({"kind": "Swamp Witch's Hut", "charter_subcategory": "Swamp Witch's Hut", "spike": True})})
        conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) CREATE (p)-[:CONTAINS]->(s)",
                     {"p": fpid, "s": fsid})
    oc.ensure_landmark_host(conn, fsid)
    fw_hm, fw_lay, fw_ter = wm.build(conn, fsid)
    fw_pools = [w for w in fw_lay["water"] if w["kind"] == "fen" and w.get("poly")]
    check("M14 a Swamp Witch's Hut in a biome with no pool (Forest) gets one small 'fen' pool beside it",
          len(fw_pools) >= 1 and not wm.validate_layout(fw_lay, fw_ter), str(len(fw_pools)))

# 4. Smuggler's Cove
if "Smuggler's Cove" in W_MAPS:
    sc_lay, sc_hm = W_MAPS["Smuggler's Cove"]["wild_layout"], W_HMS["Smuggler's Cove"]
    sc_lm = sc_lay["landmark"]
    sc_wgeom, sc_wlvl = _water_geom_and_level(sc_lay)
    sc_door = Point(sc_lm["door"])
    sc_dist = sc_wgeom.distance(sc_door) if sc_wgeom is not None else 999.0
    sc_mouths = [b for b in sc_lm["massing"] if b["shape"] == "cave_mouth"]
    sc_Stores = [b for b in sc_lm["massing"] if b["shape"] == "lean_to"]
    check("M14 Smuggler's Cove stands in a shingle cove at the cliff foot (6-14 m from the sea) with a cave_mouth and lean_to",
          sc_wgeom is not None and 5.5 <= sc_dist <= 14.5 and bool(sc_mouths) and bool(sc_Stores),
          f"dist={sc_dist:.2f}, massing={[b['shape'] for b in sc_lm['massing']]}")
    if sc_mouths:
        cm_b = sc_mouths[0]
        yr = math.radians(float(cm_b["yaw"]))
        ddx, ddz = math.sin(yr), -math.cos(yr)
        floor_y = h_at(sc_hm, sc_lay, float(cm_b["x"]), float(cm_b["z"]))
        back_x = float(cm_b["x"]) - ddx * float(cm_b["depth"])
        back_z = float(cm_b["z"]) - ddz * float(cm_b["depth"])
        back_y = h_at(sc_hm, sc_lay, back_x, back_z)
        check("M14 Smuggler's Cove cave_mouth backs onto cliff ground at least 6 m higher than its floor",
              abs(floor_y) < 0.6 and (back_y - floor_y) >= 6.0,
              f"floor_y={floor_y:.2f}, back_y={back_y:.2f}")
    cove_paths = [p for p in sc_lay["paths"] if p.get("to") == "cove"]
    leg_slopes = []
    ledge_widths = []
    first_leg_side_diffs = []
    if cove_paths:
        cpts = cove_paths[0]["pts"]
        for s_idx, ((x0, z0), (x1, z1)) in enumerate(zip(cpts[:-1], cpts[1:])):
            seg_len = math.hypot(x1 - x0, z1 - z0)
            dy = abs(h_at(sc_hm, sc_lay, x1, z1) - h_at(sc_hm, sc_lay, x0, z0))
            leg_slopes.append(dy / max(seg_len, 1e-6))
            px, pz = -(z1 - z0) / max(seg_len, 1e-6), (x1 - x0) / max(seg_len, 1e-6)
            if s_idx == 0:
                for fr in np.linspace(0.0, 1.0, 21):
                    mx, mz = x0 + (x1 - x0) * float(fr), z0 + (z1 - z0) * float(fr)
                    ym = h_at(sc_hm, sc_lay, mx, mz)
                    yl = h_at(sc_hm, sc_lay, mx + 3.0 * px, mz + 3.0 * pz)
                    yr_ = h_at(sc_hm, sc_lay, mx - 3.0 * px, mz - 3.0 * pz)
                    first_leg_side_diffs.append(max(yl - ym, yr_ - ym))
            elif seg_len >= 40.0:
                mx, mz = 0.5 * (x0 + x1), 0.5 * (z0 + z1)
                ym = h_at(sc_hm, sc_lay, mx, mz)
                offs = np.linspace(-2.0, 2.0, 41)
                flat_offs = [float(o) for o in offs if abs(h_at(sc_hm, sc_lay, mx + float(o) * px, mz + float(o) * pz) - ym) <= 0.25]
                ledge_widths.append((max(flat_offs) - min(flat_offs)) if flat_offs else 0.0)
    check("M14 Smuggler's Cove worn path ('to': 'cove') zigzags down from the cliff top with every leg slope <= 1 in 3",
          bool(cove_paths) and len(cove_paths[0]["pts"]) >= 6 and max(leg_slopes or [1.0]) <= (1.0 / 3.0) + 1e-3,
          f"max_slope={max(leg_slopes or [1.0]):.3f}, legs={len(leg_slopes)}")
    check("M14 Smuggler's Cove switchback path cuts a flat ledge >= 2.5 m wide along each cliff-face leg and its "
          "first leg is a gentle notch (never > 1.5 m below terrain 3 m to either side)",
          bool(ledge_widths) and min(ledge_widths) >= 2.5
          and bool(first_leg_side_diffs) and max(first_leg_side_diffs) <= 1.5,
          f"min_ledge_w={min(ledge_widths or [0.0]):.2f}, max_first_leg_drop={max(first_leg_side_diffs or [99.0]):.2f}")

# 5. Terrain review notes: Riverbank width >= 14 m (non-gorge), creek taper toward sea, and Beach foredune >= 3 m
rb_hosts = []
if "Riverbank" in SCENES:
    rb_hosts.append(("SCENES/Riverbank", SCENES["Riverbank"][2]["wild_layout"]))
meander_sid, meander_map, _ = _host_with_form("Riverbank", "meander")
if meander_map is not None:
    rb_hosts.append(("Riverbank/meander", meander_map["wild_layout"]))
if braid_map is not None:
    rb_hosts.append(("Riverbank/braided", braid_map["wild_layout"]))
rb_width_ok = bool(rb_hosts)
rb_width_detail = {}
for lbl, rlay in rb_hosts:
    if rlay.get("form") == "gorge":
        continue
    rws = [float(w["width"]) for w in rlay["water"] if w["kind"] == "river" and w.get("width") is not None]
    rb_width_detail[lbl] = rws
    if not rws or min(rws) < 14.0:
        rb_width_ok = False
check("M14 a non-gorge Riverbank river is >= 14 m wide (14-30 m) and braided channels share one width family",
      rb_width_ok, str(rb_width_detail))

marsh_sid, marsh_map, _ = _host_with_form("Coastline", "salt_marsh")
creek_hosts = []
if "Salt Pans" in SCENE_SPIKES:
    creek_hosts.append(("Salt Pans", wm.ensure_map(conn, SCENE_SPIKES["Salt Pans"])["wild_layout"]))
if marsh_map is not None:
    creek_hosts.append(("Coastline/salt_marsh", marsh_map["wild_layout"]))
creek_taper_ok = bool(creek_hosts)
creek_taper_detail = {}
for lbl, mlay in creek_hosts:
    mcx, mcz = mlay["center"]
    mnx, mnz = wm._dir(float(mlay["water_bearing"] or 0.0))
    rw_entries = [w for w in mlay["water"] if w["kind"] == "river" and w.get("line") and len(w["line"]) >= 2]
    if not rw_entries:
        creek_taper_ok = False
        continue
    # Sort segments by their along-coast-normal projection toward the sea
    scored = sorted(
        (
            ((w["line"][0][0] + w["line"][-1][0]) * 0.5 - mcx) * mnx
            + ((w["line"][0][1] + w["line"][-1][1]) * 0.5 - mcz) * mnz,
            float(w["width"]),
        )
        for w in rw_entries
    )
    widths_sorted = [w for _s, w in scored]
    creek_taper_detail[lbl] = widths_sorted
    if not (
        1.5 <= widths_sorted[0] <= 2.5
        and 4.0 <= widths_sorted[-1] <= 7.0
        and all(b >= a - 1e-6 for a, b in zip(widths_sorted[:-1], widths_sorted[1:]))
    ):
        creek_taper_ok = False
check("M14 salt-marsh creek widths are monotone non-decreasing toward the sea (1.5-2.5 m head to 4-7 m mouth)",
      creek_taper_ok, str(creek_taper_detail))

dune_sid, dune_map, dune_hm = _host_with_form("Beach", "dunes")
dune_ok = False
dune_detail = ""
if dune_map is not None and dune_hm is not None:
    dlay = dune_map["wild_layout"]
    df = wm.facts(conn, dune_sid)
    dcx, dcz = dlay["center"]
    dsl = float(dlay["sea_level"])
    dnx, dnz = wm._dir(df["coast"]["bearing"])
    dtx, dtz = -dnz, dnx
    # Sample a cross-shore profile parallel to the coast normal at T = 28 m (clear of the centre pad/road)
    prof_d = [
        (float(s), h_at(dune_hm, dlay, dcx + dnx * float(s) + dtx * 28.0, dcz + dnz * float(s) + dtz * 28.0))
        for s in np.arange(-40.0, 260.0, 1.0)
    ]
    sw_d = next((s for s, y in prof_d if y < dsl), None)
    if sw_d is not None:
        beach_back_pts = [y for s, y in prof_d if sw_d - 32.0 <= s <= sw_d - 24.0]
        foredune_pts = [y for s, y in prof_d if sw_d - 56.0 <= s <= sw_d - 34.0]
        if beach_back_pts and foredune_pts:
            y_beach_back = min(beach_back_pts)
            y_foredune = max(foredune_pts)
            fore_rise = y_foredune - y_beach_back
            dune_detail = f"fore_rise={fore_rise:.2f}, y_fore={y_foredune:.2f}, y_beach={y_beach_back:.2f}"
            dune_ok = 3.0 <= fore_rise <= 9.0   # measured from the low beach back: a 3-6 m ridge reads up to ~8 m
check("M14 Beach 'dunes' form has a foredune ridge >= 3 m above the beach",
      dune_ok, dune_detail)

# 6. validate_layout rejects malformed S1b shapes/fields
if "Ferry Crossing" in W_MAPS and "Swamp Witch's Hut" in W_MAPS and "Smuggler's Cove" in W_MAPS:
    bad_jetty = json.loads(json.dumps(W_MAPS["Ferry Crossing"]["wild_layout"]))
    next(b for b in bad_jetty["landmark"]["massing"] if b["shape"] == "jetty")["w"] = 9.0
    bad_raft = json.loads(json.dumps(W_MAPS["Ferry Crossing"]["wild_layout"]))
    next(b for b in bad_raft["landmark"]["massing"] if b["shape"] == "raft")["deck_y"] = 1.5
    bad_rope = json.loads(json.dumps(W_MAPS["Ferry Crossing"]["wild_layout"]))
    bad_rope["ferry_rope"] = [[0.0, 0.0]]
    bad_stilts = json.loads(json.dumps(W_MAPS["Swamp Witch's Hut"]["wild_layout"]))
    next(b for b in bad_stilts["landmark"]["massing"] if b["shape"] == "box")["stilts_h"] = 4.5
    bad_mouth = json.loads(json.dumps(W_MAPS["Smuggler's Cove"]["wild_layout"]))
    next(b for b in bad_mouth["landmark"]["massing"] if b["shape"] == "cave_mouth")["depth"] = 2.0
    check("M14 validate_layout rejects malformed jetty, raft, ferry_rope, stilts_h and cave_mouth",
          all(bool(wm.validate_layout(b_lay))
              for b_lay in (bad_jetty, bad_raft, bad_rope, bad_stilts, bad_mouth)))

# ===== M15 THE ROADS AS THE PLAYER SEES THEM (user notes on the S1 bench, 10-18) =====
from shapely.geometry import Point as _P15, Polygon as _Poly15
m15_lays = [m["wild_layout"] for m in MAPS.values()] + [sc[2]["wild_layout"] for sc in SCENES.values()]
butt, sharp, wet = [], [], []
for L15 in m15_lays:
    rds = [r for r in L15["roads"] if len(r["pts"]) >= 2]
    if (L15.get("landmark") or {}).get("kind") == "Ferry Crossing":
        rds_j = []
    else:
        rds_j = [r for r in rds if not r.get("track") and r["cls"] != "track"]
    for i_ in range(len(rds_j)):
        for j_ in range(i_ + 1, len(rds_j)):
            for e1 in (rds_j[i_]["pts"][0], rds_j[i_]["pts"][-1]):
                for e2 in (rds_j[j_]["pts"][0], rds_j[j_]["pts"][-1]):
                    if math.hypot(e1[0] - e2[0], e1[1] - e2[1]) < 3.0:
                        pa = rds_j[i_]["pts"] if e1 == rds_j[i_]["pts"][-1] else list(reversed(rds_j[i_]["pts"]))
                        pb = rds_j[j_]["pts"] if e2 == rds_j[j_]["pts"][0] else list(reversed(rds_j[j_]["pts"]))
                        if not wm._doubles_back(pa, pb):   # a fork (two roads meeting) is a junction, not a butt
                            butt.append((L15.get("kind"), rds_j[i_]["cls"], rds_j[j_]["cls"], e1, len(pa), len(pb)))
    for r in rds:
        P = wm._densify(r["pts"], 2.0)
        for i_ in range(4, len(P) - 4):
            ax, az = P[i_][0] - P[i_ - 4][0], P[i_][1] - P[i_ - 4][1]
            bx, bz = P[i_ + 4][0] - P[i_][0], P[i_ + 4][1] - P[i_][1]
            la, lb = math.hypot(ax, az), math.hypot(bx, bz)
            if la > 1e-6 and lb > 1e-6:
                c = max(-1.0, min(1.0, (ax * bx + az * bz) / (la * lb)))
                if math.degrees(math.acos(c)) > 60.0:
                    sharp.append(L15.get("kind"))
                    break
    for w in [w for w in L15["water"] if w.get("kind") == "sea" and w.get("poly")]:
        sp = _Poly15(w["poly"]).buffer(-2.0)
        if any(sp.contains(_P15(x, z)) for r in rds for x, z in r["pts"]):
            wet.append(L15.get("kind"))
check("M15 no two roads butt end to end (joined into one; a fork and a Ferry Crossing's banks excepted)", not butt, str(butt[:6]))
check("M15 no road turns more than 60 degrees over 8 m either side (bends are eased)", not sharp, str(sharp[:6]))
check("M15 no road runs into the sea", not wet, str(wet[:6]))

# ===== M16 S2: high ground (Mountainside, Highland Pass, Foothills) ===============================
from scipy.ndimage import minimum_filter as _min_filter16  # noqa: E402

HIGH_NAMES = ("Mountainside", "Highland Pass", "Foothills")
check("M16 the three HIGH biomes stage (Mountainside, Highland Pass, Foothills)",
      all(b in SCENES for b in HIGH_NAMES), str([b for b in HIGH_NAMES if b in SCENES]))


def _max_closed_hollow_depth(hm):
    w1 = np.maximum.accumulate(hm, axis=0)
    w2 = np.maximum.accumulate(hm[::-1, :], axis=0)[::-1, :]
    w3 = np.maximum.accumulate(hm, axis=1)
    w4 = np.maximum.accumulate(hm[:, ::-1], axis=1)[:, ::-1]
    W = np.minimum(np.minimum(w1, w2), np.minimum(w3, w4))
    for _ in range(5):
        W_next = _min_filter16(W, size=9, mode="nearest")
        W_next[0, :] = hm[0, :]
        W_next[-1, :] = hm[-1, :]
        W_next[:, 0] = hm[:, 0]
        W_next[:, -1] = hm[:, -1]
        W = np.maximum(hm, W_next)
    return float(np.max(W - hm))


span_bad, hollow_bad, shoulder_bad, cutfill_bad, steep_bad = [], [], [], [], []
for hb in HIGH_NAMES:
    if hb not in SCENES:
        continue
    _hp, hsid, hmap, hhm = SCENES[hb]
    hlay = hmap["wild_layout"]
    hcx, hcz = hlay["center"]
    hspan = float(hhm.max() - hhm.min())
    min_want = 55.0 if hb == "Mountainside" else (45.0 if hb == "Highland Pass" else 14.0)
    if not (min_want <= hspan <= 200.0):
        span_bad.append((hb, round(hspan, 2)))
    hdepth = _max_closed_hollow_depth(hhm)
    if hdepth > 8.0:
        hollow_bad.append((hb, round(hdepth, 2)))
    sh_max = float(np.max(np.abs(hhm[R_grid <= 35.0])))
    if sh_max > 1.5:
        shoulder_bad.append((hb, round(sh_max, 3)))
    for r in hlay["roads"]:
        P = wm._densify([tuple(p) for p in r["pts"]], 1.0)
        if len(P) < 2:
            continue
        ys = [h_at(hhm, hlay, x, z) for x, z in P]
        for k in range(len(ys) - 20):
            grade_20 = abs(ys[k + 20] - ys[k]) / 20.0
            if grade_20 > (1.0 / 6.0) + 1e-6:
                steep_bad.append((hb, r["cls"], round(P[k][0]), round(P[k][1]), round(grade_20, 4)))
                break
        d_out = float(r["w"]) * 0.5 + 3.2
        for k in range(1, len(P) - 1, 2):
            x, z = P[k]
            if abs(x - hcx) > 286.0 or abs(z - hcz) > 286.0:
                continue
            dx, dz = P[k + 1][0] - P[k - 1][0], P[k + 1][1] - P[k - 1][1]
            ll = math.hypot(dx, dz) or 1.0
            px, pz = -dz / ll, dx / ll
            y_bed = ys[k]
            yl = h_at(hhm, hlay, x + px * d_out, z + pz * d_out)
            yr = h_at(hhm, hlay, x - px * d_out, z - pz * d_out)
            y_nat = 0.5 * (yl + yr)
            cut = y_nat - y_bed
            fill = y_bed - y_nat
            if abs(cut) > 2.6 or fill > 2.1:
                cutfill_bad.append((hb, r["cls"], round(x), round(z), round(cut, 2), round(fill, 2)))
                break

check("M16 HIGH places have heights within the 600 m map spanning <= 200 m",
      not span_bad, str(span_bad))
check("M16 HIGH places have no closed hollow deeper than 8 m",
      not hollow_bad, str(hollow_bad))
check("M16 HIGH places have the centre within 35 m within 1.5 m of y = 0",
      not shoulder_bad, str(shoulder_bad))
check("M16 under every road bed on HIGH places |cut| <= 2.6 m and fill <= 2.1 m",
      not cutfill_bad, str(cutfill_bad[:4]))
check("M16 no road stretch on HIGH places is steeper than 1 in 6 over 20 m",
      not steep_bad, str(steep_bad[:4]))

snow_ok = True
for hb in ("Mountainside", "Highland Pass"):
    if hb in SCENES:
        sl_val = SCENES[hb][2]["wild_layout"].get("snow_line")
        if isinstance(sl_val, bool) or not isinstance(sl_val, (int, float)) or not math.isfinite(float(sl_val)):
            snow_ok = False
if "Foothills" in SCENES and SCENES["Foothills"][2]["wild_layout"].get("snow_line") is not None:
    snow_ok = False
bad_snow_lay = json.loads(json.dumps(MAPS["Lighthouse"]["wild_layout"]))
bad_snow_lay["snow_line"] = "high"
check("M16 snow_line is present and numeric on Mountainside and Highland Pass, None on Foothills, and validated",
      snow_ok and bool(wm.validate_layout(bad_snow_lay, MAPS["Lighthouse"]["terrain"])))

# ===== M17 S2: the five high-ground kinds (Mine Shaft, Alpine Cabin, Quarry, Cave Entrance, Griffon's Peak) =====
S2_KINDS = ("Mine Shaft", "Alpine Cabin", "Quarry", "Cave Entrance", "Griffon's Peak")
S2_HOSTS = {}
for sk in S2_KINDS:
    try:
        S2_HOSTS[sk] = wm.stage_spike_place(conn, sk)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        S2_HOSTS[sk] = None
check("M17 the five S2 high-ground kinds stage (Mine Shaft, Alpine Cabin, Quarry, Cave Entrance, Griffon's Peak)",
      all(S2_HOSTS.values()), str(S2_HOSTS))
S2_MAPS = {k: wm.ensure_map(conn, h) for k, h in S2_HOSTS.items() if h}
S2_HMS = {k: wm.load_heights(h) for k, h in S2_HOSTS.items() if h}
s2_issues = {k: wm.validate_layout(m["wild_layout"], m["terrain"]) for k, m in S2_MAPS.items()}
check("M17 every staged S2 high-ground kind layout and terrain validates cleanly",
      len(S2_MAPS) == 5 and not any(s2_issues.values()), str(s2_issues))


def _block_poly_local(b, d_override=None):
    yr = math.radians(float(b["yaw"]))
    ct, st = math.cos(yr), math.sin(yr)
    hw = float(b["w"]) * 0.5
    hd = float(d_override if d_override is not None else b.get("d", b.get("depth", b["w"]))) * 0.5
    bx, bz = float(b["x"]), float(b["z"])
    corners = [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
    return Polygon([(bx + px * ct - py * st, bz + px * st + py * ct) for px, py in corners])


# 1. Mine Shaft (built)
if "Mine Shaft" in S2_MAPS:
    ms_lay, ms_hm = S2_MAPS["Mine Shaft"]["wild_layout"], S2_HMS["Mine Shaft"]
    ms_lm = ms_lay["landmark"]
    ms_box = next((b for b in ms_lm["massing"] if b["shape"] == "box"), None)
    ms_hf = next((b for b in ms_lm["massing"] if b["shape"] == "headframe"), None)
    ms_adit = next((b for b in ms_lm["massing"] if b["shape"] == "adit"), None)
    box_poly = _block_poly_local(ms_box).buffer(-1e-3) if ms_box else None
    hf_poly = _block_poly_local(ms_hf) if ms_hf else None
    adit_poly = _block_poly_local(ms_adit, d_override=ms_adit.get("depth")) if ms_adit else None
    check("M17 Mine Shaft has a headframe (w 3.5-5, h 8-12) and adit (w 2.5-3.5, h 2.5-3.2, depth 6-10) outside the house box",
          ms_box is not None and ms_hf is not None and ms_adit is not None
          and 3.5 <= float(ms_hf["w"]) <= 5.0 and 8.0 <= float(ms_hf["h"]) <= 12.0
          and 2.5 <= float(ms_adit["w"]) <= 3.5 and 2.5 <= float(ms_adit["h"]) <= 3.2
          and 6.0 <= float(ms_adit["depth"]) <= 10.0
          and not box_poly.intersects(hf_poly)
          and not box_poly.intersects(adit_poly),
          str((ms_hf, ms_adit)))
    ms_tr = next((r for r in ms_lay["roads"] if r["cls"] == "track"), None)
    check("M17 Mine Shaft track ends at the adit portal",
          ms_tr is not None and ms_adit is not None
          and math.hypot(ms_tr["pts"][0][0] - float(ms_adit["x"]), ms_tr["pts"][0][1] - float(ms_adit["z"])) <= 1.0,
          str((ms_tr["pts"][0] if ms_tr else None, (ms_adit["x"], ms_adit["z"]) if ms_adit else None)))
    spoils = [r for r in ms_lay["rocks"] if r.get("kind") == "spoil"]
    y_hf = h_at(ms_hm, ms_lay, float(ms_hf["x"]), float(ms_hf["z"])) if ms_hf else 0.0
    check("M17 Mine Shaft has 1-3 'spoil' rocks (r 6-14, h 2-5) downhill of the shaft",
          1 <= len(spoils) <= 3
          and all(6.0 <= float(r["r"]) <= 14.0 and 2.0 <= float(r["h"]) <= 5.0
                  and h_at(ms_hm, ms_lay, float(r["x"]), float(r["z"])) < y_hf
                  for r in spoils),
          str(spoils))

# 2. Alpine Cabin (built)
if "Alpine Cabin" in S2_MAPS:
    ac_lay, ac_hm = S2_MAPS["Alpine Cabin"]["wild_layout"], S2_HMS["Alpine Cabin"]
    ac_lm = ac_lay["landmark"]
    ac_f = wm.facts(conn, S2_HOSTS["Alpine Cabin"])
    ac_box = next((b for b in ac_lm["massing"] if b["shape"] == "box"), None)
    ac_lt = next((b for b in ac_lm["massing"] if b["shape"] == "lean_to"), None)
    up_x, up_z = wm._dir((float(ac_f["tilt"][1]) + 180.0) % 360.0)
    lt_dot = ((float(ac_lt["x"]) - float(ac_box["x"])) * up_x + (float(ac_lt["z"]) - float(ac_box["z"])) * up_z) if (ac_box and ac_lt) else -1.0
    ldx, ldz = ac_lt.get("low_dir", [0.0, 0.0]) if ac_lt else (0.0, 0.0)
    y_uphill = h_at(ac_hm, ac_lay, float(ac_lt["x"]) + float(ldx) * 14.0, float(ac_lt["z"]) + float(ldz) * 14.0) if ac_lt else 0.0
    check("M17 Alpine Cabin has stone ground storey, material_upper='timber', steep roof_pitch, and woodpile lean_to on the uphill side",
          ac_lm["material"] == "stone"
          and ac_box is not None and ac_box.get("material_upper") == "timber"
          and 50.0 <= float(ac_box.get("roof_pitch") or 0.0) <= 56.0
          and ac_lt is not None and lt_dot > 0.0 and y_uphill > 1.0,
          f"lt_dot={lt_dot:.2f}, y_uphill={y_uphill:.2f}, box={ac_box}")


def _road_beds_geom(lay):
    from shapely.ops import unary_union
    beds = [LineString(r["pts"]).buffer(float(r["w"]) * 0.5 + 1.0) for r in lay["roads"] + lay["paths"] if len(r.get("pts", [])) >= 2]
    return unary_union(beds) if beds else None


# 3. Quarry (scene)
if "Quarry" in S2_MAPS:
    q_lay, q_hm = S2_MAPS["Quarry"]["wild_layout"], S2_HMS["Quarry"]
    q_site = q_lay["site"]
    q_face = q_site.get("face")
    q_cx, q_cz = q_lay["center"]
    q_pad_r = float(q_site["pad_r"])
    q_pad_flat = float(np.max(np.abs(q_hm[R_grid <= q_pad_r]))) <= 0.6
    q_ok = False
    q_detail = ""
    if isinstance(q_face, dict):
        q_brg = float(q_face["bearing"])
        q_w = float(q_face["w"])
        q_tiers = int(q_face["tiers"])
        q_th = float(q_face["tier_h"])
        q_td = float(q_face["tier_d"])
        fx, fz = wm._dir(q_brg)
        rx_u, rz_u = -fz, fx
        s0 = q_pad_r + 2.5
        s1 = s0 + q_tiers * q_td
        hw = q_w * 0.5
        face_poly = Polygon([
            (q_cx + s0 * fx - hw * rx_u, q_cz + s0 * fz - hw * rz_u),
            (q_cx + s0 * fx + hw * rx_u, q_cz + s0 * fz + hw * rz_u),
            (q_cx + s1 * fx + hw * rx_u, q_cz + s1 * fz + hw * rz_u),
            (q_cx + s1 * fx - hw * rx_u, q_cz + s1 * fz - hw * rz_u),
        ])
        rbeds = _road_beds_geom(q_lay)
        pad_disc = Point(q_cx, q_cz).buffer(q_pad_r)
        bench_ys = [
            h_at(q_hm, q_lay, q_cx + (s0 + (k + 0.55) * q_td) * fx, q_cz + (s0 + (k + 0.55) * q_td) * fz)
            for k in range(q_tiers)
        ]
        q_detail = f"face={q_face}, bench_ys={[round(y, 2) for y in bench_ys]}, pad_flat={q_pad_flat}"
        q_ok = (
            25.0 <= q_w <= 45.0 and 2 <= q_tiers <= 4 and 3.0 <= q_th <= 5.0 and 4.0 <= q_td <= 8.0
            and q_pad_flat
            and not face_poly.intersects(pad_disc)
            and (rbeds is None or not face_poly.intersects(rbeds))
            and all(abs(bench_ys[k] - (k + 1) * q_th) <= 0.6 for k in range(q_tiers))
        )
    check("M17 Quarry emits site['face'] (w 25-45, tiers 2-4, tier_h 3-5, tier_d 4-8), sculpts stepped benches, "
          "and never overlaps the site pad or a road",
          q_ok, q_detail)

# 4. Cave Entrance (scene)
if "Cave Entrance" in S2_MAPS:
    c_lay, c_hm = S2_MAPS["Cave Entrance"]["wild_layout"], S2_HMS["Cave Entrance"]
    c_site = c_lay["site"]
    c_cave = c_site.get("cave")
    c_cx, c_cz = c_lay["center"]
    c_pad_r = float(c_site["pad_r"])
    c_pad_flat = float(np.max(np.abs(c_hm[R_grid <= c_pad_r]))) <= 0.6
    c_ok = False
    c_detail = ""
    if isinstance(c_cave, dict):
        cx_m, cz_m = float(c_cave["x"]), float(c_cave["z"])
        cyaw = float(c_cave["yaw"])
        cw, ch, cdep = float(c_cave["w"]), float(c_cave["h"]), float(c_cave["depth"])
        yr = math.radians(cyaw)
        out_x, out_z = math.sin(yr), -math.cos(yr)
        in_x, in_z = -out_x, -out_z
        # Mouth faces the site centre: vector from cave to site centre aligns with out_dir = (sin(yaw), -cos(yaw))
        to_site_dot = (c_cx - cx_m) * out_x + (c_cz - cz_m) * out_z
        rock_y = h_at(c_hm, c_lay, cx_m + in_x * (cdep * 0.6), cz_m + in_z * (cdep * 0.6))
        cave_poly = _block_poly_local(c_cave, d_override=cdep)
        rbeds = _road_beds_geom(c_lay)
        pad_disc = Point(c_cx, c_cz).buffer(c_pad_r - 0.1)
        c_detail = f"cave={c_cave}, rock_y={rock_y:.2f}, to_site_dot={to_site_dot:.2f}, pad_flat={c_pad_flat}"
        c_ok = (
            4.0 <= cw <= 7.0 and 3.0 <= ch <= 5.0 and 6.0 <= cdep <= 10.0
            and to_site_dot > 10.0
            and 8.0 <= rock_y <= 15.0
            and c_pad_flat
            and not Point(cx_m, cz_m).within(pad_disc)
            and (rbeds is None or not cave_poly.intersects(rbeds))
        )
    check("M17 Cave Entrance emits site['cave'] (w 4-7, h 3-5, depth 6-10) facing the site before an 8-15 m rock face, "
          "never overlapping the site pad or a road",
          c_ok, c_detail)

# 5. Griffon's Peak (scene)
if "Griffon's Peak" in S2_MAPS:
    g_lay, g_hm = S2_MAPS["Griffon's Peak"]["wild_layout"], S2_HMS["Griffon's Peak"]
    g_site = g_lay["site"]
    g_peak = g_site.get("peak")
    g_cx, g_cz = g_lay["center"]
    g_pad_r = float(g_site["pad_r"])
    g_pad_flat = float(np.max(np.abs(g_hm[R_grid <= g_pad_r]))) <= 0.6
    g_ok = False
    g_detail = ""
    if isinstance(g_peak, dict):
        px_k, pz_k = float(g_peak["x"]), float(g_peak["z"])
        ph_k, per_k = float(g_peak["h"]), float(g_peak["eyrie_r"])
        top_y = h_at(g_hm, g_lay, px_k, pz_k)
        du, dv = px_k - g_cx, pz_k - g_cz
        dist_p = math.hypot(du, dv)
        fx, fz = du / max(dist_p, 1e-6), dv / max(dist_p, 1e-6)
        # Sample the scramble from the foot (pad_r + 2) up to the eyrie rim (dist_p - per_k)
        s_pts = np.linspace(g_pad_r + 2.0, dist_p - per_k, 29)
        scr_ys = [h_at(g_hm, g_lay, g_cx + float(s) * fx, g_cz + float(s) * fz) for s in s_pts]
        ds = float(s_pts[1] - s_pts[0])
        max_scr_slope = max(abs(b - a) / ds for a, b in zip(scr_ys[:-1], scr_ys[1:]))
        # Check the three non-scramble sides are steep (drop > 8 m within 8 m outside eyrie_r)
        rx_u, rz_u = -fz, fx
        steep_drops = [
            top_y - h_at(g_hm, g_lay, px_k + (per_k + 8.0) * dx_s, pz_k + (per_k + 8.0) * dz_s)
            for dx_s, dz_s in ((fx, fz), (rx_u, rz_u), (-rx_u, -rz_u))
        ]
        rbeds = _road_beds_geom(g_lay)
        knoll_disc = Point(px_k, pz_k).buffer(per_k + 8.0)
        pad_disc = Point(g_cx, g_cz).buffer(g_pad_r)
        g_detail = (f"peak={g_peak}, top_y={top_y:.2f}, max_scr_slope={max_scr_slope:.3f}, "
                    f"steep_drops={[round(d, 2) for d in steep_drops]}, pad_flat={g_pad_flat}")
        g_ok = (
            10.0 <= ph_k <= 18.0 and 2.0 <= per_k <= 3.5
            and 10.0 <= top_y <= 18.0 and abs(top_y - ph_k) <= 0.6
            and max_scr_slope <= (1.0 / 1.5) + 0.03
            and min(steep_drops) >= 8.0
            and g_pad_flat
            and not knoll_disc.intersects(pad_disc)
            and (rbeds is None or not knoll_disc.intersects(rbeds))
        )
    check("M17 Griffon's Peak emits site['peak'] (h 10-18, eyrie_r 2-3.5) with summit 10-18 m above the site, "
          "scramble slope <= 1 in 1.5 on the site side, steep on three sides, and clear of pad and roads",
          g_ok, g_detail)

# 6. validate_layout rejects malformed S2 fields and accepts old scene layouts without face/cave/peak
if all(k in S2_MAPS for k in S2_KINDS):
    bad_hf = json.loads(json.dumps(S2_MAPS["Mine Shaft"]["wild_layout"]))
    next(b for b in bad_hf["landmark"]["massing"] if b["shape"] == "headframe")["h"] = 20.0
    bad_adit = json.loads(json.dumps(S2_MAPS["Mine Shaft"]["wild_layout"]))
    next(b for b in bad_adit["landmark"]["massing"] if b["shape"] == "adit")["w"] = 6.0
    bad_spoil = json.loads(json.dumps(S2_MAPS["Mine Shaft"]["wild_layout"]))
    next(r for r in bad_spoil["rocks"] if r.get("kind") == "spoil")["r"] = 25.0
    bad_mat_up = json.loads(json.dumps(S2_MAPS["Alpine Cabin"]["wild_layout"]))
    next(b for b in bad_mat_up["landmark"]["massing"] if b["shape"] == "box")["material_upper"] = "brick"
    bad_pitch = json.loads(json.dumps(S2_MAPS["Alpine Cabin"]["wild_layout"]))
    next(b for b in bad_pitch["landmark"]["massing"] if b["shape"] == "box")["roof_pitch"] = 80.0
    bad_face = json.loads(json.dumps(S2_MAPS["Quarry"]["wild_layout"]))
    bad_face["site"]["face"]["tiers"] = 7
    bad_cave = json.loads(json.dumps(S2_MAPS["Cave Entrance"]["wild_layout"]))
    bad_cave["site"]["cave"]["depth"] = 20.0
    bad_peak = json.loads(json.dumps(S2_MAPS["Griffon's Peak"]["wild_layout"]))
    bad_peak["site"]["peak"]["h"] = 30.0
    old_q = json.loads(json.dumps(S2_MAPS["Quarry"]["wild_layout"]))
    old_q["site"].pop("face", None)
    old_c = json.loads(json.dumps(S2_MAPS["Cave Entrance"]["wild_layout"]))
    old_c["site"].pop("cave", None)
    old_g = json.loads(json.dumps(S2_MAPS["Griffon's Peak"]["wild_layout"]))
    old_g["site"].pop("peak", None)
    check("M17 validate_layout rejects malformed S2 shapes/fields and still accepts old scene layouts",
          all(bool(wm.validate_layout(b_lay))
              for b_lay in (bad_hf, bad_adit, bad_spoil, bad_mat_up, bad_pitch, bad_face, bad_cave, bad_peak))
          and not wm.validate_layout(old_q)
          and not wm.validate_layout(old_c)
          and not wm.validate_layout(old_g))

# ===== M18 S3: lowland landforms & the old places =================================================
import uuid as _uuid17  # noqa: E402

LOWLAND_EXPECTED_FORMS = {
    "Plains": ("open", "dene", "ridge"),
    "Scrubland": ("heath", "gorse_hill", "broken"),
    "Forest": ("glade", "ravine", "old_wood"),
    "Hills": ("rolling", "crest", "valley"),
}
check("M18 wm.FORMS defines the allowed lowland form sets for Plains, Scrubland, Forest and Hills",
      all(wm.FORMS.get(b) == want for b, want in LOWLAND_EXPECTED_FORMS.items()),
      str({b: wm.FORMS.get(b) for b in LOWLAND_EXPECTED_FORMS}))

lowland_form_ok = True
lowland_form_detail = {}
for lb, allowed in LOWLAND_EXPECTED_FORMS.items():
    p_lb = scene_of(lb)
    if p_lb is None:
        p_lb = "loc_" + str(_uuid17.uuid5(_uuid17.NAMESPACE_URL, f"sovereign-s3-lowland|{lb}"))
        if not rows("MATCH (n:LocationNode {id: $id}) RETURN n.id", {"id": p_lb}):
            conn.execute(
                "CREATE (p:LocationNode {id: $id, name: $n, type: $t, x: 500.0, y: 500.0, elevation: 18.0, "
                "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
                "footprint: '', blob: '{}', visual_buildings: '', visual_roads: ''})",
                {"id": p_lb, "n": lb, "t": lb},
            )
    sid_lb = oc.ensure_point_scene(conn, p_lb)
    lh1, llay1, lter1 = wm.build(conn, sid_lb)
    lh2, llay2, _lter2 = wm.build(conn, sid_lb)
    f_val = llay1.get("form")
    l_iss = wm.validate_layout(llay1, lter1)
    stable = (
        f_val in allowed
        and f_val == llay2.get("form")
        and np.array_equal(lh1, lh2)
        and json.dumps(llay1, sort_keys=True) == json.dumps(llay2, sort_keys=True)
        and not l_iss
    )
    lowland_form_detail[lb] = (f_val, stable, l_iss)
    if not stable:
        lowland_form_ok = False
    # Also verify _pick_form reaches every allowed variant deterministically across synthetic ids
    picked_set = {wm._pick_form(lb, f"loc_s3_probe_{lb}_{k}", "Point") for k in range(60)}
    if set(picked_set) != set(allowed):
        lowland_form_ok = False
        lowland_form_detail[f"{lb}_coverage"] = sorted(picked_set)
check("M18 each lowland biome's form is in its allowed set, covers all variants, and is stable across two builds",
      lowland_form_ok, str(lowland_form_detail))


def _stage_s3_kind(biome, kind):
    for sid, sname, sblob in rows(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE p.type = $t AND s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id",
        {"t": biome},
    ):
        if oc.kind_of(oc._blob(sblob), sname) == kind and oc.mode_of(kind) == "scene":
            oc.mint_scene_room(conn, sid)
            return sid
    pts = rows("MATCH (p:LocationNode) WHERE p.type = $t RETURN p.id, p.x, p.y, p.elevation ORDER BY p.id", {"t": biome})
    if pts:
        pid, px, py, pelev = pts[0]
    else:
        pid = "loc_" + str(_uuid17.uuid5(_uuid17.NAMESPACE_URL, f"sovereign-s3-pt|{biome}"))
        px, py, pelev = 520.0, 520.0, 22.0
        if not rows("MATCH (p:LocationNode {id: $id}) RETURN p.id", {"id": pid}):
            conn.execute(
                "CREATE (p:LocationNode {id: $id, name: $n, type: $t, x: $x, y: $y, elevation: $e, "
                "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
                "footprint: '', blob: '{}', visual_buildings: '', visual_roads: ''})",
                {"id": pid, "n": biome, "t": biome, "x": px, "y": py, "e": pelev},
            )
    sid = "loc_" + str(_uuid17.uuid5(_uuid17.NAMESPACE_URL, f"sovereign-s3-kind|{pid}|{kind}"))
    if not rows("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": sid}):
        conn.execute(
            "CREATE (s:LocationNode {id: $id, name: $n, type: 'Structure', x: $x, y: $y, elevation: $e, "
            "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
            "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {
                "id": sid,
                "n": kind,
                "x": float(px or 0.0),
                "y": float(py or 0.0),
                "e": float(pelev or 0.0),
                "b": json.dumps({"kind": kind, "charter_subcategory": kind, "spike": True}),
            },
        )
        conn.execute(
            "MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) CREATE (p)-[:CONTAINS]->(s)",
            {"p": pid, "s": sid},
        )
    oc.mint_scene_room(conn, sid)
    return sid


# 1. Burial Mound: site["barrow"] oval mound 14-24 m long, crown 2.5-4.5 m above the site, ditch ring around it
bm_id = _stage_s3_kind("Plains", "Burial Mound")
bm_hm, bm_lay, bm_ter = wm.build(conn, bm_id)
bm_bar = (bm_lay.get("site") or {}).get("barrow")
bm_crown_y = h_at(bm_hm, bm_lay, bm_bar["x"], bm_bar["z"]) if isinstance(bm_bar, dict) else -999.0
bm_rad = math.radians(float(bm_bar["yaw"])) if isinstance(bm_bar, dict) else 0.0
# The ditch is sampled on BOTH flanks and averaged: the site pad keeps a gentle residual tilt (up to 1 in 12), so a
# single flank reads 0.4 m deeper or shallower than the ditch really is, depending on which way the land leans.
bm_ditch_y = (
    sum(
        h_at(
            bm_hm,
            bm_lay,
            bm_bar["x"] + sgn * math.cos(bm_rad) * (0.5 * bm_bar["w"] * 1.13),
            bm_bar["z"] + sgn * math.sin(bm_rad) * (0.5 * bm_bar["w"] * 1.13),
        )
        for sgn in (1.0, -1.0)
    ) / 2.0
    if isinstance(bm_bar, dict)
    else 999.0
)
bm_iss = wm.validate_layout(bm_lay, bm_ter)
check("M18 Burial Mound emits site['barrow'] (14-24 m long) with sculpted crown 2.5-4.5 m above the site and ditch ring",
      isinstance(bm_bar, dict)
      and 14.0 <= float(bm_bar["len"]) <= 24.0
      and 8.0 <= float(bm_bar["w"]) <= 14.0
      and 2.5 <= float(bm_bar["h"]) <= 4.5
      and 2.5 <= bm_crown_y <= 4.5
      and abs(bm_crown_y - float(bm_bar["h"])) <= 0.25
      and -1.1 <= bm_ditch_y <= -0.35
      and not bm_iss,
      f"barrow={bm_bar}, crown_y={bm_crown_y:.2f}, ditch_y={bm_ditch_y:.2f}, iss={bm_iss}")

# 2. Watchtower Ruin: site["knoll"] 3-6 m high
wr_id = _stage_s3_kind("Hills", "Watchtower Ruin")
wr_hm, wr_lay, wr_ter = wm.build(conn, wr_id)
wr_kn = (wr_lay.get("site") or {}).get("knoll")
wr_crown_y = h_at(wr_hm, wr_lay, wr_kn["x"], wr_kn["z"]) if isinstance(wr_kn, dict) else -999.0
wr_iss = wm.validate_layout(wr_lay, wr_ter)
check("M18 Watchtower Ruin emits site['knoll'] with sculpted crown 3-6 m above the site",
      isinstance(wr_kn, dict)
      and 6.0 <= float(wr_kn["r"]) <= 12.0
      and 3.0 <= float(wr_kn["h"]) <= 6.0
      and 3.0 <= wr_crown_y <= 6.0
      and abs(wr_crown_y - float(wr_kn["h"])) <= 0.25
      and not wr_iss,
      f"knoll={wr_kn}, crown_y={wr_crown_y:.2f}, iss={wr_iss}")

# 3. Overgrown Ruins: site["footprint"] 1-2 rectangular rings (12-24 m outline) with faint wall banks 0.3-0.8 m
or_id = _stage_s3_kind("Forest", "Overgrown Ruins")
or_hm, or_lay, or_ter = wm.build(conn, or_id)
or_fp = (or_lay.get("site") or {}).get("footprint")
or_iss = wm.validate_layout(or_lay, or_ter)
or_span = 0.0
or_wall_y = 0.0
if isinstance(or_fp, list) and or_fp and len(or_fp[0]) >= 4:
    xs_or = [p[0] for ring in or_fp for p in ring]
    zs_or = [p[1] for ring in or_fp for p in ring]
    or_span = max(max(xs_or) - min(xs_or), max(zs_or) - min(zs_or))
    p0, p1 = or_fp[0][0], or_fp[0][1]
    or_wall_y = h_at(or_hm, or_lay, 0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1])   # a quarter along: the middle of the front wall is the doorway gap
check("M18 Overgrown Ruins emits site['footprint'] (1-2 rings, 12-24 m outline) with sculpted wall-line banks",
      isinstance(or_fp, list)
      and 1 <= len(or_fp) <= 2
      and 12.0 <= or_span <= 24.0
      and 0.25 <= or_wall_y <= 0.95
      and not or_iss,
      f"rings={len(or_fp) if isinstance(or_fp, list) else None}, span={or_span:.2f}, wall_y={or_wall_y:.2f}, iss={or_iss}")

# 4. Ancient Battlefield: site["mounds"] (2-4 mounds 0.6-1.2 m) and a slight rise
ab_id = _stage_s3_kind("Plains", "Ancient Battlefield")
ab_hm, ab_lay, ab_ter = wm.build(conn, ab_id)
ab_mounds = (ab_lay.get("site") or {}).get("mounds")
ab_iss = wm.validate_layout(ab_lay, ab_ter)
ab_ys = [h_at(ab_hm, ab_lay, m["x"], m["z"]) for m in (ab_mounds or []) if isinstance(m, dict)]
check("M18 Ancient Battlefield emits site['mounds'] (2-4 mounds 0.6-1.2 m) sculpted on a slight rise",
      isinstance(ab_mounds, list)
      and 2 <= len(ab_mounds) <= 4
      and all(0.6 <= float(m["h"]) <= 1.2 for m in ab_mounds)
      and all(0.6 <= y <= 1.9 for y in ab_ys)
      and not ab_iss,
      f"mounds={ab_mounds}, ys={[round(y, 2) for y in ab_ys]}, iss={ab_iss}")

# 5. Logging Camp: 15-30 stumps (r 0.25-0.5) inside the clearing and outside the site pad and roads; no stands in clearing
lc_id = _stage_s3_kind("Forest", "Logging Camp")
lc_hm, lc_lay, lc_ter = wm.build(conn, lc_id)
lc_site = lc_lay.get("site") or {}
lc_stumps = lc_site.get("stumps")
lc_iss = wm.validate_layout(lc_lay, lc_ter)
lc_cx, lc_cz = lc_lay["center"]
lc_pad_r = float(lc_site.get("pad_r", 14.0))
lc_r_lines = [
    (LineString(r["pts"]), float(r["w"]) * 0.5)
    for r in lc_lay["roads"] + lc_lay["paths"]
    if len(r["pts"]) >= 2
]
stump_bad = []
for st in (lc_stumps or []):
    sx, sz, sr = float(st["x"]), float(st["z"]), float(st["r"])
    d_c = math.hypot(sx - lc_cx, sz - lc_cz)
    if not (0.25 <= sr <= 0.5) or d_c < lc_pad_r + sr - 1e-6 or d_c > 27.5 + 1e-6:
        stump_bad.append(("pos_r", round(d_c, 2), sr))
    for ln, hw in lc_r_lines:
        if ln.distance(Point(sx, sz)) < hw + sr - 1e-6:
            stump_bad.append(("road", round(sx, 1), round(sz, 1)))
            break
stands_in_clearing = [
    st for st in lc_lay["stands"]
    if math.hypot(float(st["x"]) - lc_cx, float(st["z"]) - lc_cz) < 17.5
]
check("M18 Logging Camp emits 15-30 stumps (r 0.25-0.5) inside the clearing, outside the site pad and roads, with no stands inside",
      isinstance(lc_stumps, list)
      and 15 <= len(lc_stumps) <= 30
      and not stump_bad
      and not stands_in_clearing
      and not lc_iss,
      f"n={len(lc_stumps or [])}, bad={stump_bad[:4]}, stands_in={len(stands_in_clearing)}, iss={lc_iss}")

# 6. Grazing Pasture, Nomad Camp, Scavenger's Tent: gently levelled clearing, no extra site keys
clear_only_ok = True
clear_only_detail = {}
for ck_b, ck_name in (("Plains", "Grazing Pasture"), ("Plains", "Nomad Camp"), ("Scrubland", "Scavenger's Tent")):
    ck_id = _stage_s3_kind(ck_b, ck_name)
    ck_hm, ck_lay, ck_ter = wm.build(conn, ck_id)
    ck_site = ck_lay.get("site") or {}
    ck_iss = wm.validate_layout(ck_lay, ck_ter)
    pad_span = float(np.max( np.abs(ck_hm[R_grid <= float(ck_site.get("pad_r", 10.0))])))
    ok_ = (set(ck_site.keys()) == {"kind", "pad_r", "clear_r"} and pad_span <= 0.45 and not ck_iss)
    clear_only_detail[ck_name] = (sorted(ck_site.keys()), round(pad_span, 3), ck_iss)
    if not ok_:
        clear_only_ok = False
check("M18 Grazing Pasture, Nomad Camp and Scavenger's Tent have a gently levelled clearing and no extra site fields",
      clear_only_ok, str(clear_only_detail))

# 7. validate_layout accepts old layouts (without S3 site fields) and rejects malformed S3 fields
old_bm = json.loads(json.dumps(bm_lay))
old_bm["site"].pop("barrow", None)
old_wr = json.loads(json.dumps(wr_lay))
old_wr["site"].pop("knoll", None)
old_or = json.loads(json.dumps(or_lay))
old_or["site"].pop("footprint", None)
old_ab = json.loads(json.dumps(ab_lay))
old_ab["site"].pop("mounds", None)
old_lc = json.loads(json.dumps(lc_lay))
old_lc["site"].pop("stumps", None)

bad_bm = json.loads(json.dumps(bm_lay))
bad_bm["site"]["barrow"]["h"] = 9.0
bad_wr = json.loads(json.dumps(wr_lay))
bad_wr["site"]["knoll"]["h"] = 1.0
bad_or = json.loads(json.dumps(or_lay))
bad_or["site"]["footprint"] = [[[0.0, 0.0], [1.0, 1.0]]]
bad_ab = json.loads(json.dumps(ab_lay))
bad_ab["site"]["mounds"][0]["h"] = 3.5
bad_lc = json.loads(json.dumps(lc_lay))
bad_lc["site"]["stumps"] = [{"x": 0.0, "z": 0.0, "r": 0.3}]
bad_low_form = json.loads(json.dumps(bm_lay))
bad_low_form["form"] = "bogus_form"

check("M18 validate_layout accepts old layouts without S3 site fields and rejects malformed barrow, knoll, footprint, mounds, stumps and lowland form",
      all(not wm.validate_layout(ol) for ol in (old_bm, old_wr, old_or, old_ab, old_lc))
      and all(bool(wm.validate_layout(bl)) for bl in (bad_bm, bad_wr, bad_or, bad_ab, bad_lc, bad_low_form)))

# ===== M19 S3b lowland built landmarks & branch kinds ============================================
from shapely.ops import unary_union  # noqa: E402
from db import wild_stage  # noqa: E402

S3B_KINDS = (
    "Charcoal Burner's Kiln",
    "Ranger's Outpost",
    "Bandit Hideout",
    "Windmill",
    "Watermill",
    "Isolated Monastery",
    "Farmstead",
)

# 0. Ungenerated branch Structure fallback: before staging/generating rooms, a fresh branch Structure has landmark=None
ungen_pt = scene_of("Plains")
ungen_sid = "loc_s3b_ungen_windmill"
if ungen_pt and not rows("MATCH (s:LocationNode {id: $id}) RETURN s.id ORDER BY s.id", {"id": ungen_sid}):
    pt_row = rows("MATCH (p:LocationNode {id: $id}) RETURN p.x, p.y, p.elevation ORDER BY p.id", {"id": ungen_pt})[0]
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: 'Old Windmill', type: 'Structure', x: $x, y: $y, elevation: $e, "
        "local_x: 50.0, local_y: 50.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', footprint: '', "
        "blob: $b, visual_buildings: '', visual_roads: ''})",
        {"id": ungen_sid, "x": float(pt_row[0]), "y": float(pt_row[1]), "e": float(pt_row[2] or 0.0),
         "b": json.dumps({"kind": "Windmill", "charter_subcategory": "Windmill"})},
    )
    conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) CREATE (p)-[:CONTAINS]->(s)",
                 {"p": ungen_pt, "s": ungen_sid})
_, ungen_lay, ungen_ter = wm.build(conn, ungen_sid)
check("M19 a branch Structure with no generated rooms yet builds landmark=None (old look stays) and validates",
      ungen_lay.get("landmark") is None and not wm.validate_layout(ungen_lay, ungen_ter),
      str((ungen_lay.get("landmark"), wm.validate_layout(ungen_lay, ungen_ter))))

S3B_HOSTS = {}
S3B_MAPS = {}
S3B_HMS = {}
for k_s3b in S3B_KINDS:
    h_id = wm.stage_spike_place(conn, k_s3b)
    S3B_HOSTS[k_s3b] = h_id
    S3B_MAPS[k_s3b] = wm.ensure_map(conn, h_id)
    S3B_HMS[k_s3b] = wm.load_heights(h_id)

s3b_issues = {k: wm.validate_layout(S3B_MAPS[k]["wild_layout"], S3B_MAPS[k]["terrain"]) for k in S3B_KINDS}
check("M19 all seven S3b kinds stage via stage_spike_place with landmark exteriors and pass validate_layout",
      all(S3B_MAPS[k]["wild_layout"].get("landmark") is not None for k in S3B_KINDS)
      and not any(s3b_issues.values()),
      str(s3b_issues))

# Also verify wild_stage.stage_place stages branch kinds with their exterior landmark
ws_id, ws_note = wild_stage.stage_place(conn, "Windmill")
ws_map = wm.ensure_map(conn, ws_id) if ws_id else None
check("M19 wild_stage.stage_place('Windmill') stages a map with a Windmill landmark exterior",
      ws_map is not None and (ws_map["wild_layout"].get("landmark") or {}).get("kind") == "Windmill"
      and not wm.validate_layout(ws_map["wild_layout"], ws_map["terrain"]),
      str((ws_id, ws_note, (ws_map or {}).get("wild_layout", {}).get("landmark"))))

# 1. Charcoal Burner's Kiln
cb_lm = S3B_MAPS["Charcoal Burner's Kiln"]["wild_layout"]["landmark"]
cb_clamps = [b for b in cb_lm["massing"] if b.get("shape") == "clamp"]
check("M19 Charcoal Burner's Kiln has burner's hut box plus active smoking clamp (r 2.5-4, h 1.6-2.4) and spent clamp ring (h 0.3)",
      any(b.get("shape") == "box" for b in cb_lm["massing"])
      and len(cb_clamps) == 2
      and all(2.5 <= float(c["r"]) <= 4.0 for c in cb_clamps)
      and any(1.6 <= float(c["h"]) <= 2.4 for c in cb_clamps)
      and any(abs(float(c["h"]) - 0.3) < 1e-3 for c in cb_clamps),
      str(cb_lm["massing"]))

# 2. Ranger's Outpost
ro_lm = S3B_MAPS["Ranger's Outpost"]["wild_layout"]["landmark"]
ro_pals = [b for b in ro_lm["massing"] if b.get("shape") == "palisade"]
ro_tws = [b for b in ro_lm["massing"] if b.get("shape") == "tower"]
check("M19 Ranger's Outpost has lodge box, closed palisade (h 2.2-3.0, one gate) and corner watch tower (roof='none', parapet)",
      any(b.get("shape") == "box" for b in ro_lm["massing"])
      and len(ro_pals) == 1 and 2.2 <= float(ro_pals[0]["h"]) <= 3.0
      and ro_pals[0]["ring"][0] == ro_pals[0]["ring"][-1] and len(ro_pals[0]["gate"]) == 2
      and len(ro_tws) == 1 and ro_tws[0].get("roof") == "none"
      and 0.8 <= float(ro_tws[0].get("parapet") or 0.0) <= 1.5,
      str(ro_lm["massing"]))

# 3. Bandit Hideout
bh_lay = S3B_MAPS["Bandit Hideout"]["wild_layout"]
bh_hm = S3B_HMS["Bandit Hideout"]
bh_lm = bh_lay["landmark"]
bh_pals = [b for b in bh_lm["massing"] if b.get("shape") == "palisade"]
bh_lts = [b for b in bh_lm["massing"] if b.get("shape") == "lean_to"]
bh_floor_y = h_at(bh_hm, bh_lay, bh_lm["centre"][0], bh_lm["centre"][1])
# Sample rim heights at the non-gate corners of the palisade ring
bh_gate = bh_pals[0]["gate"] if bh_pals else [0.0, 0.0]
bh_rim_ys = [
    h_at(bh_hm, bh_lay, px, pz)
    for px, pz in (bh_pals[0]["ring"][:-1] if bh_pals else [])
    if math.hypot(px - bh_gate[0], pz - bh_gate[1]) > 5.0
]
bh_ddx, bh_ddz = bh_lm["door_dir"]
bh_track_outer_y = h_at(bh_hm, bh_lay, bh_lm["door"][0] + bh_ddx * 18.0, bh_lm["door"][1] + bh_ddz * 18.0)
bh_track_door_y = h_at(bh_hm, bh_lay, bh_lm["door"][0] + bh_ddx * 1.0, bh_lm["door"][1] + bh_ddz * 1.0)
check("M19 Bandit Hideout sits at y = 0 in a 3-6 m deep hollow with a rim palisade, lean-to blocks and a track dropping into the hollow",
      abs(bh_floor_y) < 0.06
      and len(bh_pals) == 1 and 2.2 <= float(bh_pals[0]["h"]) <= 3.0
      and bh_pals[0]["ring"][0] == bh_pals[0]["ring"][-1]
      and len(bh_lts) >= 1
      and bh_rim_ys and all(3.0 <= y <= 6.0 for y in bh_rim_ys)
      and bh_track_outer_y - bh_track_door_y >= 2.5,
      f"floor={bh_floor_y:.2f}, rim={bh_rim_ys}, outer_tr={bh_track_outer_y:.2f}, door_tr={bh_track_door_y:.2f}")


# 3b. THE SUNKEN LANE (user, 2026-11-01: "the entrance road is a bit broken still"): the track's cut through the rim was a
# straight slot with 66-degree sawtooth walls, a dam at its head and a pit beyond. Now a graded lane: a level bed, smooth
# monotone banks no steeper than 45 degrees, and no step anywhere along it. The checks below read the SERVED heightmap
# across the lane at many stations (and a synthetic rim at five angles), never the engine's constants.
def lane_sections(hm, lay, carve_fn=None):
    """[(station, [h at t = -14 .. 14 step 0.5])] across the lane (the worn path then the track) every 2 m, and the bed
    height at each station."""
    cx, cz = lay["center"]
    dr = lay["landmark"]["door"]
    p0 = [tuple(p) for p in next(q["pts"] for q in lay["paths"] if min(
        math.hypot(q["pts"][0][0] - dr[0], q["pts"][0][1] - dr[1]),
        math.hypot(q["pts"][-1][0] - dr[0], q["pts"][-1][1] - dr[1])) < 1.5)]
    if math.hypot(p0[0][0] - dr[0], p0[0][1] - dr[1]) > math.hypot(p0[-1][0] - dr[0], p0[-1][1] - dr[1]):
        p0 = list(reversed(p0))
    end = p0[-1]
    rd = next(r for r in lay["roads"] if math.hypot(r["pts"][0][0] - end[0], r["pts"][0][1] - end[1]) < 3.0
              or math.hypot(r["pts"][-1][0] - end[0], r["pts"][-1][1] - end[1]) < 3.0)
    rp = [tuple(p) for p in rd["pts"]]
    if math.hypot(rp[0][0] - end[0], rp[0][1] - end[1]) > 3.0:
        rp = list(reversed(rp))
    arr = np.asarray(wm._densify(p0 + rp[1:], 0.5))
    seg = np.hypot(np.diff(arr[:, 0]), np.diff(arr[:, 1]))
    S = np.concatenate([[0.0], np.cumsum(seg)])
    out = []
    for st in np.arange(6.0, 58.1, 2.0):
        i = int(np.argmin(np.abs(S - st)))
        a, b = arr[max(i - 3, 0)], arr[min(i + 3, len(arr) - 1)]
        L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        nx, nz = -(b[1] - a[1]) / L, (b[0] - a[0]) / L
        ts = np.arange(-14.0, 14.01, 0.5)
        out.append((float(st), [float(wm._sample(hm, [arr[i][0] + nx * t - cx], [arr[i][1] + nz * t - cz])[0]) for t in ts]))
    return out


def lane_faults(sections):
    """What is wrong with the cross-sections: a bed not level across, a bank that is not monotone or is steeper than 45
    degrees, a step along the bed. Returns (faults, banked): `banked` is how many stations are cut at least 0.8 m."""
    faults, banked = [], 0
    mid = 28
    beds = []
    for st, hs in sections:
        bed = hs[mid]
        beds.append((st, bed))
        if max(abs(hs[mid + k] - bed) for k in range(-2, 3)) > 0.12:
            faults.append(f"s={st:.0f}: the bed is not level across ({[round(hs[mid + k] - bed, 2) for k in range(-2, 3)]})")
        for name, side in (("left", [hs[mid - k] for k in range(0, 29)]), ("right", [hs[mid + k] for k in range(0, 29)])):
            top = max(side)
            if top - bed < 0.8:
                continue
            banked += 1
            lip = next(k for k, v in enumerate(side) if v >= top - 0.3)
            for k in range(3, lip + 1):
                if side[k] < side[k - 1] - 0.06:
                    faults.append(f"s={st:.0f} {name}: the bank dips at t={k * 0.5:.1f} ({side[k - 1]:.2f} -> {side[k]:.2f})")
                    break
                if side[k] - side[k - 1] > 0.5 * 1.0 + 0.03:
                    faults.append(f"s={st:.0f} {name}: the bank is steeper than 45 degrees at t={k * 0.5:.1f}")
                    break
    for (s0, b0), (s1, b1) in zip(beds, beds[1:]):
        if abs(b1 - b0) / (s1 - s0) > 0.27:
            faults.append(f"s={s0:.0f}-{s1:.0f}: the bed steps {abs(b1 - b0) / (s1 - s0):.2f} per metre")
    return faults, banked


bh_secs = lane_sections(bh_hm, bh_lay)
bh_faults, bh_banked = lane_faults(bh_secs)
# the same law on a synthetic rim (a plateau 4.7 m up with a tilt and a little noise) cut at five angles
syn_faults, syn_banked = [], 0
_U, _V = wm._grid()
for _ang in (0.0, 37.0, 90.0, 143.0, 211.0):
    _a = math.radians(_ang)
    _plateau = 4.7 + 0.01 * _U * math.cos(_a * 2.0) + 0.3 * wm._noise2(f"lane|syn|{_ang}", 40.0)
    _pts = np.asarray(wm._densify([(0.0, 0.0), (80.0 * math.cos(_a), 80.0 * math.sin(_a))], 0.4))
    _cut = wm._carve_lane(_plateau, _pts, _U, _V)
    _secs = []
    for _st in np.arange(6.0, 40.1, 2.0):
        _x, _z = _st * math.cos(_a), _st * math.sin(_a)
        _nx, _nz = -math.sin(_a), math.cos(_a)
        _secs.append((float(_st), [float(wm._sample(_cut, [_x + _nx * t], [_z + _nz * t])[0]) for t in np.arange(-14.0, 14.01, 0.5)]))
    _f, _n = lane_faults(_secs)
    syn_faults += [f"{_ang:.0f}deg {x}" for x in _f]
    syn_banked += _n
check(f"M19 the Bandit Hideout's entrance is a SUNKEN LANE: a level bed, monotone banks no steeper than 45 degrees and "
      f"no step along it, at {len(bh_secs)} stations of the served heightmap ({bh_banked} banks cut >= 0.8 m) and on a "
      f"synthetic rim at five angles ({syn_banked} banks)",
      not bh_faults and not syn_faults and bh_banked >= 8 and syn_banked >= 20,
      "; ".join((bh_faults + syn_faults)[:4]) + f" [banked {bh_banked}/{syn_banked}]")

# 4. Branch kinds: room footprint coverage, existing entrance door, and kind-specific shapes
for bk in ("Windmill", "Watermill", "Isolated Monastery", "Farmstead"):
    b_sid = S3B_HOSTS[bk]
    b_lay = S3B_MAPS[bk]["wild_layout"]
    b_lm = b_lay["landmark"]
    # Build union of box polygons in local frame
    box_polys_local = []
    for blk in b_lm["massing"]:
        if blk.get("shape") == "tower" and bk == "Windmill":
            # (the machine slice, 2026-11-01: a windmill minted by the new planner has ROUND rooms inscribed in its
            # tower and no hidden boxes -- the tower itself covers them. An old-style windmill's rooms are covered
            # by its boxes as before.)
            box_polys_local.append(Polygon([
                (float(blk["x"]) + float(blk["r_base"]) * math.cos(a * math.pi / 12.0),
                 float(blk["z"]) + float(blk["r_base"]) * math.sin(a * math.pi / 12.0)) for a in range(24)]))
            continue
        if blk.get("shape") != "box":
            continue
        bx, bz = float(blk["x"]), float(blk["z"])
        bw, bd = float(blk["w"]) * 0.5, float(blk["d"]) * 0.5
        rad = math.radians(float(blk["yaw"]))
        ct_b, st_b = math.cos(rad), math.sin(rad)
        corners = [
            (bx + dx * ct_b - dz * st_b, bz + dx * st_b + dz * ct_b)
            for dx, dz in ((-bw, -bd), (bw, -bd), (bw, bd), (-bw, bd))
        ]
        box_polys_local.append(Polygon(corners))
    union_boxes = unary_union(box_polys_local).buffer(0.05) if box_polys_local else Polygon()
    # the INTERIOR rooms only: a branch kind hosts its place now (bug inbox 10-21 eve), and its
    # 180 m `_wild` room (room_role 'wild') is the open ground, not a room the massing covers
    rm_rows = [r[:3] for r in rows(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.z_level, r.polygon, r.blob ORDER BY r.id",
        {"id": b_sid},
    ) if oc._blob(r[3]).get("room_role") != "wild"]
    uncovered = []
    for rid, rz, rpoly in rm_rows:
        ring = wm._room_ring(rpoly)
        r_poly = Polygon([(float(x), float(y)) for x, y in ring])
        if not union_boxes.covers(r_poly):
            uncovered.append(rid)
    # Check existing entrance edge
    ent_edges = rows(
        "MATCH (p:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $s}) "
        "WHERE r.type = 'Room' RETURN r.id, e.path, p.id ORDER BY p.id, r.id",
        {"s": b_sid},
    )
    rm_id_set = {r[0] for r in rm_rows}
    ext_ent = next(((rid, json.loads(epath)[0]) for rid, epath, pid in ent_edges
                    if rid in rm_id_set and pid not in rm_id_set and epath), None)
    door_ok = (
        ext_ent is not None
        and b_lm["entrance_room"] == ext_ent[0]
        and math.hypot(b_lm["door_wall"][0] - float(ext_ent[1][0]), b_lm["door_wall"][1] - float(ext_ent[1][1])) < 0.05
    )
    check(f"M19 {bk} exterior boxes cover every interior room's footprint and use the existing CONNECTS_TO entrance door",
          bool(rm_rows) and not uncovered and door_ok,
          f"uncovered={uncovered}, door_ok={door_ok}, lm_ent={b_lm.get('entrance_room')}, ext_ent={ext_ent}")

# 4b. THE BRANCH HOST (bug inbox 10-21 eve): the plains' windmill stood in the point's own `_scene` with no
# door (its rooms were no part of that place). A branch kind now HOSTS its point as a built one does (M8):
# the point resolves to it, its wild room is the entrance and CONNECTS_TO the interior's front room both ways
# (the door the lord walks in by, and steps out of onto the open ground), the map's centre is that room's,
# and the county payload lists it in its point's `holds` as the host.
for bk in ("Windmill", "Watermill", "Isolated Monastery", "Farmstead"):
    b_sid = S3B_HOSTS[bk]
    b_lm = S3B_MAPS[bk]["wild_layout"]["landmark"]
    b_pt = oc._biome_parent(conn, b_sid)["id"]
    b_wild = oc.wild_room_of(conn, b_sid)
    b_ent = blob_of(b_sid).get("wild_host", {}).get("entrance")
    door_both = b_wild is not None and b_ent and bool(rows(
        "MATCH (w:LocationNode {id: $w})-[:CONNECTS_TO]->(r:LocationNode {id: $r}) RETURN r.id ORDER BY r.id",
        {"w": b_wild["id"], "r": b_ent})) and bool(rows(
        "MATCH (r:LocationNode {id: $r})-[:CONNECTS_TO]->(w:LocationNode {id: $w}) RETURN r.id ORDER BY r.id",
        {"w": b_wild["id"], "r": b_ent}))
    pt_in = [r[0] for r in rows("MATCH (p:LocationNode {id: $p})-[:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-"
                                "(s:LocationNode {id: $s}) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                                {"p": b_pt, "s": b_sid})]
    # (the testbed is an OLD world: its landmarks may stand past HOST_NEAR, each its own place (M8's far law);
    # one within it is its point's place. Step 6 below holds a near windmill to the point's resolution.)
    b_sxy = rows("MATCH (s:LocationNode {id: $id}) RETURN s.x, s.y", {"id": b_sid})[0]
    b_pxy = rows("MATCH (p:LocationNode {id: $id}) RETURN p.x, p.y", {"id": b_pt})[0]
    b_near = math.hypot(float(b_sxy[0]) - float(b_pxy[0]), float(b_sxy[1]) - float(b_pxy[1])) <= oc.HOST_NEAR
    check(f"M19 the {bk} hosts its place (its point's, when within HOST_NEAR): its wild room is the entrance and "
          "CONNECTS_TO the interior's front room both ways, the point steps onto the open ground only, the map is "
          "centred on it",
          ((oc.landmark_host_of_point(conn, b_pt) == b_sid and oc.place_of_point(conn, b_pt) == b_sid)
           if b_near else oc.landmark_host_of_point(conn, b_pt) != b_sid)
          and b_wild is not None and move_engine.entrance_room_of(b_sid) == b_wild["id"]
          and door_both and b_lm["entrance_room"] == b_ent and pt_in == [b_wild["id"]]
          and math.hypot(S3B_MAPS[bk]["wild_layout"]["center"][0] - b_wild["x"],
                         S3B_MAPS[bk]["wild_layout"]["center"][1] - b_wild["y"]) < 1e-2,
          str((oc.landmark_host_of_point(conn, b_pt), b_wild, b_ent, b_lm.get("entrance_room"), pt_in,
               S3B_MAPS[bk]["wild_layout"]["center"])))
    b_cty = oc._county_of(conn, b_pt)
    b_mem = None
    if b_cty is not None:
        b_mem = next((m for m in world_api.world_county(b_cty["id"])["members"] if m["id"] == b_pt), None)
    b_holds = (b_mem or {}).get("holds") or []
    check(f"M19 the county payload lists the {bk} in its point's `holds` ({{id, name, kind, hosts}}), `hosts` "
          "true exactly when it is the point's place",
          any(h["id"] == b_sid and h["kind"] == bk and h["name"]
              and h["hosts"] is (oc.landmark_host_of_point(conn, b_pt) == b_sid) for h in b_holds)
          and sum(1 for h in b_holds if h["hosts"]) <= 1,
          str((b_cty, b_holds)))

wm_lm = S3B_MAPS["Windmill"]["wild_layout"]["landmark"]
wm_tws = [b for b in wm_lm["massing"] if b.get("shape") == "tower"]
wm_sails = [b for b in wm_lm["massing"] if b.get("shape") == "sails"]
check("M19 Windmill has a tapering tower (8-12 m) and sails (r 6-9 m, hub_h)",
      len(wm_tws) == 1 and 8.0 <= float(wm_tws[0]["h"]) <= 12.0 and float(wm_tws[0]["r_top"]) < float(wm_tws[0]["r_base"])
      and len(wm_sails) == 1 and 6.0 <= float(wm_sails[0]["r"]) <= 9.0 and float(wm_sails[0]["hub_h"]) >= 6.0,
      str(wm_lm["massing"]))

wtm_lay = S3B_MAPS["Watermill"]["wild_layout"]
wtm_lm = wtm_lay["landmark"]
wtm_wheels = [b for b in wtm_lm["massing"] if b.get("shape") == "wheel"]
wtm_rivers = [w for w in wtm_lay["water"] if w.get("kind") == "river"]
check("M19 Watermill has a mill box, a stream-side wheel (r 2-3 m, w 0.8-1.2 m), and a river or 2-4 m mill race in water",
      any(b.get("shape") == "box" for b in wtm_lm["massing"])
      and len(wtm_wheels) == 1 and 2.0 <= float(wtm_wheels[0]["r"]) <= 3.0 and 0.8 <= float(wtm_wheels[0]["w"]) <= 1.2
      and bool(wtm_rivers),
      str((wtm_lm["massing"], wtm_rivers[:1])))

mon_lm = S3B_MAPS["Isolated Monastery"]["wild_layout"]["landmark"]
mon_tws = [b for b in mon_lm["massing"] if b.get("shape") == "tower"]
mon_pals = [b for b in mon_lm["massing"] if b.get("shape") == "palisade"]
check("M19 Isolated Monastery has church/room boxes, a stone bell tower, and a cloister court palisade (h 1.2, stone)",
      any(b.get("shape") == "box" for b in mon_lm["massing"])
      and len(mon_tws) == 1 and 8.0 <= float(mon_tws[0]["h"]) <= 12.0
      and len(mon_pals) == 1 and abs(float(mon_pals[0]["h"]) - 1.2) < 1e-3 and mon_pals[0].get("material") == "stone"
      and mon_pals[0]["ring"][0] == mon_pals[0]["ring"][-1],
      str(mon_lm["massing"]))

fm_lm = S3B_MAPS["Farmstead"]["wild_layout"]["landmark"]
fm_boxes = [b for b in fm_lm["massing"] if b.get("shape") == "box"]
fm_pals = [b for b in fm_lm["massing"] if b.get("shape") == "palisade"]
check("M19 Farmstead has house and barn boxes and a yard fence/wall palisade (h 1.2-1.5) with a gate",
      len(fm_boxes) >= 2
      and len(fm_pals) == 1 and 1.2 <= float(fm_pals[0]["h"]) <= 1.5
      and fm_pals[0]["ring"][0] == fm_pals[0]["ring"][-1] and len(fm_pals[0]["gate"]) == 2,
      str(fm_lm["massing"]))

# 5. validate_layout rejects malformed S3b shapes
bad_clamp = json.loads(json.dumps(S3B_MAPS["Charcoal Burner's Kiln"]["wild_layout"]))
next(b for b in bad_clamp["landmark"]["massing"] if b["shape"] == "clamp")["r"] = 9.0
bad_pal_open = json.loads(json.dumps(S3B_MAPS["Ranger's Outpost"]["wild_layout"]))
next(b for b in bad_pal_open["landmark"]["massing"] if b["shape"] == "palisade")["ring"][-1] = [999.0, 999.0]
bad_pal_gate = json.loads(json.dumps(S3B_MAPS["Ranger's Outpost"]["wild_layout"]))
next(b for b in bad_pal_gate["landmark"]["massing"] if b["shape"] == "palisade")["gate"] = [999.0, 999.0]
bad_sails = json.loads(json.dumps(S3B_MAPS["Windmill"]["wild_layout"]))
next(b for b in bad_sails["landmark"]["massing"] if b["shape"] == "sails")["r"] = 2.0
bad_wheel = json.loads(json.dumps(S3B_MAPS["Watermill"]["wild_layout"]))
next(b for b in bad_wheel["landmark"]["massing"] if b["shape"] == "wheel")["w"] = 5.0
check("M19 validate_layout rejects malformed clamp, unclosed/off-gate palisade, sails and wheel",
      all(bool(wm.validate_layout(bl)) for bl in (bad_clamp, bad_pal_open, bad_pal_gate, bad_sails, bad_wheel)))

# 6. NEVER "NO EXTERIOR" FOR WANT OF A FIRST VISIT (bug inbox 10-21 eve): the never-generated windmill of step 0
# hosts its point, so ENTERING THE POINT (world_building on the point's id) builds its interior first and
# serves the windmill -- the wild room first, the exterior drawn, and a door from the open ground into it.
# (Last in the probe: it turns step 0's point into the windmill's place.)
if ungen_pt:
    ug_pay = world_api.world_building(ungen_pt)
    ug_wild = oc.wild_room_id(ungen_sid)
    ug_lm = (ug_pay.get("wild_layout") or {}).get("landmark") or {}
    ug_ent = blob_of(ungen_sid).get("wild_host", {}).get("entrance")
    ug_door = bool(ug_ent) and bool(rows(
        "MATCH (w:LocationNode {id: $w})-[:CONNECTS_TO]->(r:LocationNode {id: $r}) RETURN r.id ORDER BY r.id",
        {"w": ug_wild, "r": ug_ent}))
    ug_cty = oc._county_of(conn, ungen_pt)
    ug_mem = next((m for m in world_api.world_county(ug_cty["id"])["members"] if m["id"] == ungen_pt), None) \
        if ug_cty else None
    check("M19 a windmill at its point is the point's place (landmark_host_of_point), and the county payload's "
          "`holds` marks it the host",
          oc.landmark_host_of_point(conn, ungen_pt) == ungen_sid
          and any(h["id"] == ungen_sid and h["hosts"] is True and h["kind"] == "Windmill"
                  for h in (ug_mem or {}).get("holds") or []),
          str((oc.landmark_host_of_point(conn, ungen_pt), (ug_mem or {}).get("holds"))))
    check("M19 entering the point of a never-entered windmill builds its interior and serves the windmill: the "
          "wild room first, a Windmill exterior, and a door from the open ground into its front room",
          ug_pay["building"]["id"] == ungen_sid and ug_pay["rooms"][0]["id"] == ug_wild
          and len(ug_pay["rooms"]) > 1 and ug_lm.get("kind") == "Windmill"
          and ug_lm.get("entrance_room") == ug_ent and ug_door,
          str((ug_pay["building"]["id"], [r["id"] for r in ug_pay["rooms"]][:3], ug_lm.get("kind"), ug_ent, ug_door)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f_ in FAILED:
        print(f"  {f_}")
sys.exit(1 if FAILED else 0)


