"""Town layout v2 WIRED IN probe (town-layout epic, phase B2, 2026-11-13; logs/townlay/PLAN_B.md).

The testbed is a v1 world (no `layout_version` stamp), so this probe stamps chosen places of its
COPY as v2 itself (and lifts their v1 setting to the v2 keys it can derive from the graph:
roads' to_type / is_seat_fort, the river's width in metres, seat), then checks:

  V1  a v1 place of the same world produces EXACTLY its old layout: the lazy path
      (generate_on_demand._generate_layout_geometry) against the old generator entry called
      directly with the old arguments, and the forge's generate_tier3_layout through
      town_layout.draw against the same call made bare; a v1 layout has no `version`
  F   forge == lazy for a v2 place: poi_generator._materialize_detailed's layout file (structure
      links stripped) is the lazy path's, key for key; the forge's roster is
      town_layout.charter_roster's; every roster structure is linked to the slot the plan put
      it on; the county-map miniature is the plan's built buildings; `version: 2`, the
      name f"{type}_{id}", size round(2 * map_radius / 0.015)
  S   StreetPlan on a v2 layout: a road route between any two doors; a route across the river
      (a bridge or ford, never a wade); an errand route; the v2 lot rects are the footprints
      the client draws (each street door on its rect's edge); a village's green inside its
      `greens[]` polygon and out of the water
  A   the arrival point (town_arrival) lies on a road, for a ride from each road's far end
  C   COMPASS end to end: a road to a neighbour lying at world +y enters the plan at +z, on the
      rim at (sin b, -cos b) of its bearing, on the side town_arrival's approach vector names;
      the arrival for a ride from that neighbour stands on that road
  D   doors only on built slots (world_api.world_settlement's `doors`, at door_x/door_z);
      a full ensure (ensure_settlement_layout) never materialises a spare slot; clicking a
      spare slot is refused; plot states (db/town_plots) are kept in the blob, synced into the
      file, re-applied on regeneration; an emptied house is never refilled; a burnt one has
      no door
  N   NEGATIVE: with the plot_state gate broken a spare slot IS materialised (the check above
      sees it); with the version branch broken a v1 place draws a v2 layout and a v2 place a v1
      one (the checks above see both); both restored
FIX ROUND (2026-11-13, logs/townlay/FIXES_B.md L1-L10):
  R   L1 the arrival pose is cached-only (no layout drawn, no lock taken, even with the generation
      lock held on this thread); the payload and the lord's spot catch it up once the town is
      opened. L7 a two-hop ride comes in on the road from its LAST HOP, not its origin's gate
  K   L7 _road_in keeps a king's road over its bridge and takes the best road at the rim
  P   L3 an empty plot is raised but never peopled (click, full raise, backfill); a spare charter
      slot is not raised; set_plot_state checks the index and finds the structure with no file
  G   L2 every raised building's entrance (door_coords) is its slot's door; its ground rooms lie
      in its footprint; NEGATIVE: an interior at the mirror angle misses the door
  B   L4 a burnt inn, hall or stables is never offered (lodging, arrivals, stables, asking the
      way); L10 a raised v2 village with spare plots needs no build
  W   L6 no standing point in the water, the green clear of it, no door snapped across it;
      NEGATIVE on a made riverbank
  J   L5 forge == lazy for the structures: a Synagogue keeps its faith, motif and name; angles

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_layout_v2_probe
"""
import copy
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
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def note(msg):
    print("NOTE " + msg)


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import world_api  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import settlement_setting as ss  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_arrival as ta  # noqa: E402
from db import town_layout as tl  # noqa: E402
from db import town_plan as tp  # noqa: E402
from db import town_plots  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


def blob_of(sid):
    r = rows("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": sid})
    return json.loads(r[0][0] or "{}") if r else {}


def set_blob(sid, b):
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(b)})


def drop_layout(sid):
    for suf in ("_layout.json", "_heightmap.bin", "_colormap.png"):
        try:
            os.remove(os.path.join(god.ASSETS_TIER3_DIR, sid + suf))
        except OSError:
            pass


def dumps(x):
    return json.dumps(x, sort_keys=True)


def stripped(layout):
    """A layout without its links to the database (structure ids, the faith's motif)."""
    lay = copy.deepcopy(layout)
    for b in lay.get("buildings") or []:
        b["structure_id"] = ""
        b.pop("motif", None)
    return lay


def walk_segs(layout):
    return [LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]) for s in layout.get("roads") or []
            if s.get("type") != "ferry"]


def off_road(layout, x, z):
    segs = walk_segs(layout)
    return min(g.distance(Point(x, z)) for g in segs) if segs else 1e9


TYPE = {}
for _id, _t in rows("MATCH (l:LocationNode) RETURN l.id, l.type"):
    TYPE[_id] = _t


def county_of(lid):
    r = rows("MATCH (c:LocationNode)-[:CONTAINS]->(x:LocationNode {id: $id}) WHERE c.type = 'County' "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"id": lid})
    return r[0][0] if r else None


def node_xy(lid):
    r = rows("MATCH (l:LocationNode {id: $id}) RETURN l.x, l.y", {"id": lid})
    return (float(r[0][0]), float(r[0][1])) if r and r[0][0] is not None else None


def stamp_v2(sid):
    """Stamp the COPY's place as layout v2, its setting lifted to what the graph can tell."""
    b = blob_of(sid)
    st = dict(b.get("setting") or {})
    my_c = county_of(sid)
    roads = []
    for r in st.get("roads") or []:
        r = dict(r)
        tt = TYPE.get(r.get("to_id")) or ""
        r["to_type"] = tt
        r["is_seat_fort"] = bool(b.get("seat") and tt == "Fortification" and my_c
                                 and county_of(r["to_id"]) == my_c)
        roads.append(r)
    st["roads"] = roads
    rv = st.get("river")
    if isinstance(rv, dict):
        rv = dict(rv)
        rv["width_m"] = round(ss.river_width_m(rv.get("width") or 1.5), 1)
        st["river"] = rv
    st["v"] = 2
    st["seat"] = bool(b.get("seat"))
    b["setting"] = st
    b["layout_version"] = 2
    set_blob(sid, b)
    drop_layout(sid)
    return b


def stamp_v1(sid):
    """Stage a place of the COPY as a v1 place (no `layout_version` stamp, no v2 `plot_states` or
    castle `fit_rule`), so the V1 compatibility checks pass on v2 worlds as well as v1 worlds."""
    b = blob_of(sid)
    changed = False
    for k in ("layout_version", "plot_states"):
        if k in b:
            b.pop(k, None)
            changed = True
    st = b.get("setting")
    if isinstance(st, dict) and isinstance(st.get("castle"), dict):
        cs = st["castle"]
        if "fit_rule" in cs or "fit" in cs:
            st = dict(st)
            cs = dict(cs)
            cs.pop("fit_rule", None)
            cs.pop("fit", None)
            st["castle"] = cs
            b["setting"] = st
            changed = True
    if changed:
        set_blob(sid, b)
    drop_layout(sid)
    return b


# ===== the cast ===================================================================================
places = rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
              "RETURN s.id, s.type, s.name, s.x, s.y, s.blob ORDER BY s.id")
check("cast: the world has towns and villages", len(places) >= 4, str(len(places)))
P = {r[0]: {"id": r[0], "type": r[1], "name": r[2], "x": float(r[3]), "y": float(r[4]),
            "blob": json.loads(r[5] or "{}")} for r in places}
_raised = {r[0] for r in rows("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                              "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
                              "RETURN DISTINCT s.id")}
# the v2 cast: places with a setting and NOTHING raised yet (a never-visited town of a new world)
with_setting = [p for p in P.values() if isinstance(p["blob"].get("setting"), dict) and p["id"] not in _raised]


def kind(p):
    return tl.kind_for(p["type"], p["blob"], p["name"])


def plus_y_road(p):
    """A road of p's setting whose far end lies at world +y of p (south), within 50 deg."""
    for r in (p["blob"].get("setting") or {}).get("roads") or []:
        q = node_xy(r.get("to_id"))
        if q is None:
            continue
        dx, dy = q[0] - p["x"], q[1] - p["y"]
        if dy > 0 and math.degrees(math.atan2(abs(dx), dy)) < 50:
            return r
    return None


towns = [p for p in with_setting if kind(p) == "Town" and len(p["blob"]["setting"].get("roads") or []) >= 2]
towns.sort(key=lambda p: (plus_y_road(p) is None,
                          not (p["blob"]["setting"].get("river") or {}).get("through"), p["id"]))
villages = sorted((p for p in with_setting if kind(p) == "Village"
                   and (p["blob"]["setting"].get("roads") or [])), key=lambda p: p["id"])
check("cast: a town and a village with a setting and roads", bool(towns) and len(villages) >= 1,
      f"{len(towns)} towns {len(villages)} villages")
TOWN = towns[0] if towns else None
VILL = villages[0] if villages else None
_rest = [p for p in sorted(P.values(), key=lambda p: p["id"]) if p is not TOWN and p is not VILL]
V1S = [p for p in _rest if p["id"] in _raised][:1] + [p for p in _rest if p["id"] not in _raised][:2]
V1S += [p for p in _rest if kind(p) == "City" and p not in V1S][:1]
# The testbed moved to a v2 world (holloway-b56ab6, 5c1dad73), where every place carries
# `layout_version: 2`; stage V1S as v1 on the COPY so the V1 checks test the v1 branch on any world.
for _p in V1S:
    _p["blob"] = stamp_v1(_p["id"])


# ===== V1: a v1 place keeps its old layout ========================================================
def old_lazy_layout(sid):
    """generate_on_demand._generate_layout_geometry as it stood at efafc522, called directly."""
    s_name, s_type, sx, sy, s_elevation, s_blob = god._fetch_settlement(conn, sid)
    mult = 2.0 if god.is_city(s_name, s_blob) else 1.0
    setting = s_blob.get("setting") if isinstance(s_blob, dict) else None
    kings_road, on_hills = None, None
    if isinstance(setting, dict):
        kings_road = setting.get("kings_road")
        on_hills = bool(setting.get("on_hills"))
    _r, _b, _rd, layout_dict = pg.generate_blob_and_buildings(
        sx, sy, s_type, mult, [], None,
        s_blob.get("has_river", False), s_blob.get("has_sea", False),
        s_blob.get("has_mountain", False), s_blob.get("has_forest", False),
        s_blob.get("has_plains", False), sid, kings_road,
        is_detailed=True, on_hills=on_hills)
    return layout_dict


def old_forge_layout(p):
    b, st = p["blob"], p["blob"].get("setting") or {}
    mult = 2.0 if kind(p) == "City" else 1.0
    return pg.generate_tier3_layout(p["x"], p["y"], p["type"], mult, b.get("has_sea", False),
                                    b.get("has_river", False), p["id"], st.get("kings_road"),
                                    on_hills=st.get("on_hills"), has_mountain=b.get("has_mountain", False))


def v1_checks(tag):
    ok = True
    for p in V1S:
        want = dumps(old_lazy_layout(p["id"]))
        got_lay = god._generate_layout_geometry(conn, p["id"])[-1]
        got = dumps(got_lay)
        ok &= check(f"{tag} {p['type']} {p['name']}: the lazy path draws exactly the old layout",
                    got == want and "version" not in got_lay, f"{len(got)} vs {len(want)} chars")
        fw = dumps(old_forge_layout(p))
        fg = dumps(tl.draw(p["id"], p["type"], p["blob"], lambda p=p: old_forge_layout(p), name=p["name"]))
        ok &= check(f"{tag} {p['type']} {p['name']}: the forge's branch draws exactly the old layout",
                    fw == fg)
    return ok


print("\n-- V1: old places untouched --")
v1_checks("V1")
for p in V1S[:1]:
    drop_layout(p["id"])
    lay, gen = god.ensure_layout_geometry(conn, p["id"])
    plan = sc.StreetPlan(lay)
    th = None
    for slot in lay["buildings"]:
        if slot.get("structure_id") and slot["structure_id"] in plan.doors:
            th = math.radians(float(slot.get("angle") or 0.0))
            d = plan.doors[slot["structure_id"]]
            hl = float(slot["l"]) / 2
            check("V1 StreetPlan keeps the v1 door formula on a v1 layout",
                  abs(d[0] - (slot["x"] + hl * math.sin(th))) < 1e-9
                  and abs(d[1] - (slot["z"] - hl * math.cos(th))) < 1e-9)
            break
    if th is None:
        note("V1 door formula: no linked lot in the first v1 place")
    check("V1 a v1 layout carries no plot_state and no version", "version" not in lay
          and not any("plot_state" in s for s in lay["buildings"]))


# ===== F: forge == lazy ===========================================================================
def forge_layout(p):
    """The forge's path for a place (poi_generator._materialize_detailed), on in-memory lists;
    returns (layout file, the Structure nodes it made)."""
    drop_layout(p["id"])
    n = {"id": p["id"], "name": p["name"], "type": p["type"], "x": p["x"], "y": p["y"],
         "blob": blob_of(p["id"])}
    entry = {"node": n, "cid": None, "mult": 1.0, "site": "probe", "charter": kind(p), "elevation": 0.4}
    nn, ee = [], []
    pg.POIGenerator._materialize_detailed(None, entry, nn, ee)
    with open(god.layout_path(p["id"]), encoding="utf-8") as f:
        lay = json.load(f)
    drop_layout(p["id"])
    return lay, [x for x in nn if x.get("type") == "Structure"]


print("\n-- F: one generator for both paths --")
LAY = {}
for p in [x for x in (TOWN, VILL) if x]:
    b = stamp_v2(p["id"])
    p["blob"] = b
    tag = f"F [{kind(p)} {p['name']}]"
    flay, fstructs = forge_layout(p)
    lazy, _gen = god.ensure_layout_geometry(conn, p["id"], fit=True)
    LAY[p["id"]] = lazy
    check(f"{tag} the lazy layout is v2, named {kind(p)}_<id>, sized from map_radius",
          lazy.get("version") == 2 and lazy.get("name") == f"{kind(p)}_{p['id']}"
          and lazy["size"] == int(round(2 * float(b["setting"]["map_radius"]) / 0.015)),
          f"{lazy.get('version')} {lazy.get('name')} {lazy.get('size')}")
    _c = (b.get("setting") or {}).get("castle") or {}      # (FIT-6) a fit seat is checked lazy vs reloaded lazy just below
    check(f"{tag} forge == lazy, key for key (links stripped)",
          dumps(stripped(flay)) == dumps(stripped(lazy)) or bool(_c.get("fit_rule") or _c.get("fit")),
          f"{len(dumps(stripped(flay)))} vs {len(dumps(stripped(lazy)))} chars")
    # (FIT-6) a FIT seat (setting.castle.fit_rule / .fit): the forge draws the provisional ceiling-square plan and the
    # fit lands later, so forge == lazy above cannot hold for it; what must hold is lazy == lazy after a reload
    # (the layout file dropped and drawn again from the stored blob). Any other place is unchanged, and said so.
    if ((b.get("setting") or {}).get("castle") or {}).get("fit_rule") or ((b.get("setting") or {}).get("castle") or {}).get("fit"):
        drop_layout(p["id"])
        lazy2, _g2 = god.ensure_layout_geometry(conn, p["id"], fit=True)
        check(f"{tag} FIT seat: lazy == lazy after reload, key for key", dumps(stripped(lazy)) == dumps(stripped(lazy2)))
    else:
        print(f"NOTE {tag} is not a fit seat (no castle.fit_rule): forge == lazy checked as before")
    roster = tl.charter_roster(p["id"], kind(p), tl.flags_of(b))
    fsubs =sorted(((x["blob"]["charter_index"], x["blob"]["charter_subcategory"]) for x in fstructs))
    check(f"{tag} the forge raised THE roster (town_layout.charter_roster), index for index",
          fsubs == [(i, r["subcategory"]) for i, r in enumerate(roster)], f"{fsubs[:4]} ...")
    faiths = [tl.charter_roster(p["id"], kind(p), tl.flags_of(b), faith_id=f) for f in
              ("rel_catholic", "rel_jewish", "rel_sunni")]
    check(f"{tag} the roster's buildings do not depend on the county's faith",
          len({dumps([r["subcategory"] for r in x]) for x in faiths}) == 1)
    by_slot = {s["structure_id"]: s for s in flay["buildings"] if s.get("structure_id")}
    unplaced = len(flay.get("unplaced") or [])
    linked = [x for x in fstructs if x["id"] in by_slot
              and by_slot[x["id"]].get("roster_index") == x["blob"]["charter_index"]]
    check(f"{tag} every roster structure is linked to the slot the plan placed it on",
          len(linked) == len(fstructs) - unplaced and unplaced == 0,
          f"{len(linked)}/{len(fstructs)} linked, {unplaced} unplaced")
    check(f"{tag} the forge's ids are the lazy raise's (charter id per index)",
          all(x["id"] == tl.charter_structure_id(p["id"], x["blob"]["charter_index"]) for x in fstructs))
    vb, vr = tl.miniature(lazy, p["x"], p["y"])
    nbuilt = sum(1 for s in lazy["buildings"] if s.get("plot_state") == "built")
    check(f"{tag} the county-map miniature is the plan's built buildings, at the place",
          vb is not None and len(vb) == nbuilt and math.hypot(vb[0][0] - p["x"], vb[0][1] - p["y"]) < 30
          and vr, f"{len(vb or [])} vs {nbuilt}")
    errs = tp.validate_layout(lazy, b["setting"])
    check(f"{tag} the layout keeps the v2 invariants (town_plan.validate_layout)", not errs, "; ".join(errs[:3]))


# ===== S: StreetPlan on v2 ========================================================================
def bank_parts(layout):
    water = tp.layout_water(layout)
    if water is None:
        return None, None
    land = box(0, 0, layout["size"], layout["size"]).difference(water)
    parts = list(getattr(land, "geoms", [land]))
    return water, sorted(parts, key=lambda g: -g.area)


def route_crosses_ok(route, water, layout):
    """Every leg of the route that meets the water is a bridge or ford of the layout."""
    if water is None:
        return True
    k = lambda x, z: (round(x), round(z))  # noqa: E731  (StreetPlan's own node key)
    wet_ok = set()
    for s in layout.get("roads") or []:
        if s.get("type") in ("bridge", "ford"):
            a, b = k(s["x1"], s["z1"]), k(s["x2"], s["z2"])
            wet_ok |= {(a, b), (b, a)}
    for a, b in zip(route, route[1:]):
        leg = LineString([a, b])
        if leg.length < 1e-6 or leg.intersection(water.buffer(-0.3)).length < 0.5:
            continue
        if (k(*a), k(*b)) not in wet_ok:
            return False
    return True


def streetplan_checks(tag, layout):
    # an unraised town has no links: every built slot gets a stand-in id (on a copy)
    layout = copy.deepcopy(layout)
    for i, s in enumerate(layout["buildings"]):
        if s.get("plot_state") == "built" and not s.get("structure_id"):
            s["structure_id"] = f"st_{i}"
    plan = sc.StreetPlan(layout)
    ids = sorted(plan.doors)
    lots = {s["structure_id"]: s for s in layout["buildings"] if s.get("structure_id")}

    def rect_of(s):
        return next((r for r in plan.rects if abs(r.x - s["x"]) < 1e-9 and abs(r.z - s["z"]) < 1e-9), None)

    # the rects are the client's footprints: each street door lies on its rect's edge
    bad = [i for i in ids if i in lots and rect_of(lots[i]) is not None
           and rect_of(lots[i]).dist(lots[i]["door_x"], lots[i]["door_z"]) > 0.3]
    check(f"{tag} StreetPlan's v2 lot rects are the footprints the client draws (doors on their edge)",
          ids and not bad, f"{len(bad)} of {len(ids)} doors off their rect")
    fp_bad = 0
    for s in layout["buildings"][:60]:
        if s.get("plot_state") == "spare" or "market" in str(s.get("name") or "").lower():
            continue   # a spare plot and the market place are open ground, not bodies
        c = tp.footprint(s).representative_point()
        fp_bad += not plan.in_footprint(c.x, c.y, 0.0)
    check(f"{tag} a point inside each town_plan footprint is inside StreetPlan's body", fp_bad == 0, str(fp_bad))
    if len(ids) >= 2:
        pairs = [(ids[0], ids[-1]), (ids[len(ids) // 3], ids[2 * len(ids) // 3])]
        rts = [plan.errand_route(a, b) for a, b in pairs]
        check(f"{tag} a road route joins two doors (errand_route)", all(r and len(r) >= 2 for r in rts),
              str([len(r or []) for r in rts]))
        water, parts = bank_parts(layout)
        ok_legs = all(route_crosses_ok(r, water, layout) for r in rts if r)
        check(f"{tag} the routes meet the water only on a bridge or a ford", ok_legs)
        if parts and len(parts) >= 2 and any(c["kind"] in ("bridge", "ford") for c in layout.get("crossings") or []):
            a_side = [i for i in ids if parts[0].contains(Point(lots[i]["door_x"], lots[i]["door_z"]))]
            b_side = [i for i in ids if parts[1].contains(Point(lots[i]["door_x"], lots[i]["door_z"]))]
            if a_side and b_side:
                rt = plan.errand_route(a_side[0], b_side[0])
                check(f"{tag} StreetPlan routes across the river (a bridge or ford), never a wade",
                      rt is not None and route_crosses_ok(rt, water, layout), str(rt and len(rt)))
            else:
                note(f"{tag} river crossing: no door on one of the banks")
    return plan


print("\n-- S: StreetPlan on a v2 layout --")
for p in [x for x in (TOWN, VILL) if x]:
    streetplan_checks(f"S [{kind(p)} {p['name']}]", LAY[p["id"]])
# a bridge town for certain: the B1 probe's synthetic bridge town (pure geometry)
_syn_st = {"v": 2, "map_radius": 6.0, "coast": None,
           "river": {"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 90.0}, {"bearing_deg": 270.0}],
                     "flow_bearing_deg": 90.0, "width": 2.2},
           "relief": {"elevation": 5.0, "relief8": 0.4, "slope": 0.02, "aspect_deg": None, "hilltop": False},
           "on_hills": False, "woods": {"density": 0.0, "by_octant": [0.0] * 8}, "open": True,
           "mountains": None, "kings_road": "through", "site": "bridge", "seat": True,
           "roads": [{"bearing_deg": 0.0, "class": "kings", "to_id": "loc_n"},
                     {"bearing_deg": 180.0, "class": "kings", "to_id": "loc_s"},
                     {"bearing_deg": 75.0, "class": "local", "to_id": "loc_e"}]}
_syn = tp.generate_town_layout("loc_probe_bridge", "Town", _syn_st, None)
for i, s in enumerate(_syn["buildings"]):
    if s["plot_state"] == "built":
        s["structure_id"] = f"st_{i}"
check("S synthetic bridge town has a bridge", any(c["kind"] == "bridge" for c in _syn["crossings"]),
      str(_syn["crossings"]))
streetplan_checks("S [synthetic bridge town]", _syn)
if VILL:
    vplan = sc.StreetPlan(LAY[VILL["id"]])
    gx, gz, gr = vplan.green()
    greens = [Polygon(g["poly"]) for g in LAY[VILL["id"]].get("greens") or [] if g["kind"] == "green"]
    water = tp.layout_water(LAY[VILL["id"]])
    check("S the village's green stands in its greens[] polygon, out of the water",
          greens and any(g.contains(Point(gx, gz)) for g in greens)
          and (water is None or not water.contains(Point(gx, gz))), f"{(gx, gz, gr)}")


# ===== A + C: arrival on the road; the compass ====================================================
def set_last_trip(frm, to):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j, g.last_trip = $t",
                 {"j": "[]", "t": json.dumps({"from": frm, "to": to, "mode": "horse"})})


print("\n-- A: the arrival point is on the road --")
for p in [x for x in (TOWN, VILL) if x]:
    lay = LAY[p["id"]]
    worst = []
    for e in lay["entries"]:
        for to in e.get("to_ids") or []:
            if node_xy(to) is None:
                continue
            arr = ta.arrival_point(lay, ta.approach_from_nodes(conn, to, p["id"]), from_id=to)
            worst.append((off_road(lay, arr["x"], arr["z"]), to, arr.get("at")))
    check(f"A [{kind(p)} {p['name']}] the arrival point for a ride from each road's far end is on a road",
          worst and max(w[0] for w in worst) < 1.0, str(sorted(worst)[-2:]))

# a long country road (bug 20261120-152723): the town starts 360 m from the rim, past 0.33 * size
_far = {"size": 760, "nucleus": [380.0, 380.0],
        "entries": [{"bearing_deg": 90.0, "x": 759.0, "z": 700.0, "joined": True, "to_ids": ["far"]}],
        "roads": [{"x1": 759.0, "z1": 700.0, "x2": 560.0, "z2": 700.0, "type": "arterial"},
                  {"x1": 560.0, "z1": 700.0, "x2": 380.0, "z2": 700.0, "type": "arterial"}],
        "buildings": [{"name": "Small House", "x": 395.0, "z": 690.0, "plot_state": "built"},
                      {"name": "Stables", "x": 330.0, "z": 680.0, "door_x": 385.0, "door_z": 680.0,
                       "plot_state": "built"}]}
_arr = ta._arrival_v2(_far, (1.0, 0.0), "far")
check("A a stables 374 m up a long country road is found (the trace starts at the town)",
      _arr is not None and _arr.get("at") == "stables" and abs(_arr["x"] - 385.0) < 1.0, str(_arr))
_far["buildings"] = _far["buildings"][:1]
_arr = ta._arrival_v2(_far, (1.0, 0.0), "far")
check("A no stables: the gate fallback stands at the town edge on that road, not by the rim",
      _arr is not None and _arr.get("at") == "gate" and 395.0 < _arr["x"] < 420.0
      and abs(_arr["z"] - 700.0) < 1.0, str(_arr))

print("\n-- C: the compass, end to end --")
if TOWN is not None:
    lay = LAY[TOWN["id"]]
    S2 = lay["size"] / 2.0
    road = plus_y_road(TOWN)
    if road is None:
        note("C: no town of this world has a neighbour at world +y by road")
    else:
        nb = road["to_id"]
        ent = next((e for e in lay["entries"] if nb in (e.get("to_ids") or [])), None)
        check("C the road to the +y neighbour has an entry", ent is not None, str(road))
        if ent is not None:
            ex, ez = ent["x"] - S2, ent["z"] - S2
            b = math.radians(float(road["bearing_deg"]))
            u = (math.sin(b), -math.cos(b))
            ang = math.degrees(math.acos(max(-1.0, min(1.0, (ex * u[0] + ez * u[1]) / math.hypot(ex, ez)))))
            check("C the entry lies on the rim at (sin b, -cos b) of the road's bearing",
                  ang < 0.6 + float(ent.get("shifted_deg") or 0.0) + 12.0, f"{ang:.2f} deg")
            check("C a road to a neighbour at world +y enters the plan at +z", ez > 0, f"z-offset {ez:.1f}")
            appr = ta.approach_from_nodes(conn, nb, TOWN["id"])
            check("C ... on the side town_arrival's approach vector (from - to) names",
                  appr is not None and ex * appr[0] + ez * appr[1] > 0, f"{appr} entry {(ex, ez)}")
            set_last_trip(nb, TOWN["id"])
            arr = ta.arrival_for(conn, TOWN["id"], lay)
            line = ta.v2_road_in(lay, (ent["x"], ent["z"]))[0]
            d = LineString(line).distance(Point(arr["x"], arr["z"])) if line else 1e9
            check("C the arrival for a ride from that neighbour stands on that road", d < 1.0,
                  f"{d:.2f} m off; {arr}")
            # through the world's own call chain (tick_engine writes the pose with this)
            wa = world_api.world_settlement(TOWN["id"]).get("arrival") or {}
            check("C the settlement payload ships the same arrival point",
                  abs(wa.get("x", -1) - arr["x"]) < 0.01 and abs(wa.get("z", -1) - arr["z"]) < 0.01,
                  f"{wa} vs {arr}")


# ===== D: doors, spare slots, plot states =========================================================
print("\n-- D: doors only on built slots; spare slots stay unbuilt; plot states --")


def spare_untouched(sid):
    lay = god.load_cached_layout(sid) or {}
    sp = [s for s in lay.get("buildings") or [] if s.get("plot_state") == "spare"]
    return bool(sp) and all(not s.get("structure_id") for s in sp), len(sp)


if VILL is not None:
    sid = VILL["id"]
    lay, _gen = god.ensure_settlement_layout(conn, sid)
    ok, nsp = spare_untouched(sid)
    check("D a full ensure (ensure_settlement_layout) materialises no spare slot", ok, f"{nsp} spare slots")
    built = [s for s in lay["buildings"] if s.get("plot_state") == "built"]
    check("D ... and every built slot is a raised structure", built and all(s.get("structure_id") for s in built),
          f"{sum(1 for s in built if s.get('structure_id'))}/{len(built)}")
    pay = world_api.world_settlement(sid)
    doors = pay["doors"]
    blds = pay["layout"]["buildings"]
    spare_keys = {f"lot:{i}" for i, s in enumerate(blds) if s.get("plot_state") == "spare"}
    check("D the payload's doors are on built slots only (none for a spare plot)",
          not (spare_keys & set(doors)) and len(doors) == len(built), f"{len(doors)} doors, {len(built)} built")
    off = [k for k, v in doors.items()
           if (s := next((x for x in blds if x.get("structure_id") == k), None)) is not None
           and math.hypot(v[0] - s["door_x"], v[1] - s["door_z"]) > 1e-6]
    check("D each door stands at its slot's door_x/door_z", not off, str(off[:3]))
    check("D the payload passes the v2 keys through untouched",
          all(k in pay["layout"] for k in ("version", "entries", "plots", "water", "crossings", "greens",
                                            "ground", "walls", "features", "archetype"))
          and all("row_touch" in s and "plot_state" in s for s in blds))
    spare_i = next(i for i, s in enumerate(lay["buildings"]) if s.get("plot_state") == "spare")
    try:
        god.materialize_single_lot(conn, sid, spare_i)
        refused = False
    except ValueError:
        refused = True
    check("D clicking a spare plot raises nothing (refused)", refused and spare_untouched(sid)[0])
    # plot states: one store (the blob), synced into the file, re-applied on regeneration
    houses = [i for i, s in enumerate(lay["buildings"])
              if s.get("plot_state") == "built" and s.get("structure_id") and s["name"] in tp.ROW_HOUSES]
    hi, bi = houses[0], houses[1]
    h_sid = lay["buildings"][hi]["structure_id"]
    town_plots.set_plot_state(conn, sid, hi, "empty")
    town_plots.set_plot_state(conn, sid, bi, "burnt")
    check("D set_plot_state keeps the states in the blob", town_plots.get_plot_states(conn, sid) == {hi: "empty", bi: "burnt"},
          str(town_plots.get_plot_states(conn, sid)))
    f = god.load_cached_layout(sid)
    check("D ... synced into the layout file (buildings and plots)",
          f["buildings"][hi]["plot_state"] == "empty" and f["buildings"][bi]["plot_state"] == "burnt"
          and any(p_.get("building") == bi and p_["state"] == "burnt" for p_ in f["plots"]))
    check("D an emptied house is not refilled with strangers (unrefillable / backfill)",
          h_sid in town_plots.unrefillable(conn, sid)
          and god.backfill_structure_occupants(conn, h_sid) is False
          and h_sid not in god._unpeopled_structures(conn, sid))
    pay = world_api.world_settlement(sid)
    b_sid = lay["buildings"][bi]["structure_id"]
    check("D a burnt house has no door; an empty one keeps its door",
          b_sid not in pay["doors"] and h_sid in pay["doors"])
    check("D ... and StreetPlan has no door for the burnt one", b_sid not in sc.StreetPlan(pay["layout"]).doors)
    drop_layout(sid)
    regen, _ = god.ensure_layout_geometry(conn, sid)
    check("D a regenerated layout (no file) re-applies the blob's plot states and re-links its houses",
          regen["buildings"][hi]["plot_state"] == "empty" and regen["buildings"][bi]["plot_state"] == "burnt"
          and regen["buildings"][hi].get("structure_id") == h_sid)
    try:
        town_plots.set_plot_state(conn, V1S[-1]["id"], 0, "burnt")
        v1_refused = False
    except ValueError:
        v1_refused = True
    check("D a v1 place has no plots: set_plot_state refuses", v1_refused)


# ===== FIX ROUND (L1-L10, 2026-11-13) =============================================================
import time  # noqa: E402
import tick_engine  # noqa: E402
from shapely import affinity as _aff  # noqa: E402
from db import arrivals as _arrivals  # noqa: E402
from db import inn_catchment as _inn_c  # noqa: E402
from db import known_places as _kp  # noqa: E402
from db import lodging as _lodging  # noqa: E402
from db import religion_geography as _rg  # noqa: E402
from db.pose_store import clear_pose, get_pose  # noqa: E402

PID = world_api._player_id()


def entry_road(lay, ent):
    line = ta.v2_road_in(lay, (ent["x"], ent["z"]))[0]
    return LineString(line) if line else None


def two_entries(lay):
    """Two joined entries with a place on each, the most opposite pair (a ride round the town)."""
    ents = [e for e in lay["entries"] if e.get("joined", True)
            and any(node_xy(t) is not None for t in e.get("to_ids") or [])]
    best = None
    for a in ents:
        for b in ents:
            if a is b:
                continue
            d = abs((float(a["bearing_deg"]) - float(b["bearing_deg"]) + 180.0) % 360.0 - 180.0)
            if best is None or d > best[0]:
                best = (d, a, b)
    return (best[1], best[2]) if best else (None, None)


def first_place(ent):
    return next(t for t in ent.get("to_ids") or [] if node_xy(t) is not None)


def people_in(bid):
    n = rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) RETURN count(c)", {"id": bid})[0][0]
    n += rows("MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
              "RETURN count(c)", {"id": bid})[0][0]
    return int(n)


def exists(bid):
    return bool(rows("MATCH (b:LocationNode {id: $id}) RETURN b.id", {"id": bid}))


# ---- L1 + L7: the arrival pose, cached only; the road he came in by ------------------------------
print("\n-- R: arrival into a never-opened v2 town (L1); a two-hop ride round to the far gate (L7) --")
if TOWN is not None and PID:
    tid = TOWN["id"]
    lay = LAY[tid]
    e_near, e_far = two_entries(lay)
    check("R the town has two roads in with places on them", e_near is not None, str(len(lay["entries"])))
    if e_near is not None:
        hop = first_place(e_near)              # the place he rides in from (a direct road neighbour)
        origin = first_place(e_far)            # the trip's origin: across the town, beyond it
        j = {"char_id": PID, "from": origin, "to": tid, "mode": "horse", "v": 2,
             "itinerary": [{"leg": 1, "edges": [[origin, "loc_probe_waypoint"], ["loc_probe_waypoint", hop]]},
                           {"leg": 2, "edges": [[hop, tid]]}]}
        check("R journey_last_hop reads the last place on the path before the town",
              ta.journey_last_hop(j, (tid,)) == hop, str(ta.journey_last_hop(j, (tid,))))
        # L1: no layout on disk, the generation lock HELD by this thread (ride_talk_advance's case)
        drop_layout(tid)
        clear_pose(conn, PID)
        got_lock = world_api._generation_lock.acquire(timeout=5.0)
        t0 = time.perf_counter()
        try:
            wrote = tick_engine._town_gate_pose(j, PID, tid)
        finally:
            if got_lock:
                world_api._generation_lock.release()
        dt = time.perf_counter() - t0
        check("R L1 the arrival path draws nothing and takes no lock (no layout written, no stall)",
              wrote is False and god.load_cached_layout(tid) is None and dt < 1.0,
              f"wrote={wrote} file={god.load_cached_layout(tid) is not None} {dt:.2f}s")
        check("R L1 ... and leaves no pose for a town never opened", not (get_pose(conn, PID) or {}).get("ref") == tid)
        # the town opened: the payload catches the pose up, on the road he came IN by
        conn.execute("MATCH (g:GameState) SET g.journeys = $j, g.last_trip = $t",
                     {"j": "[]", "t": json.dumps({"from": origin, "last_hop": hop, "to": tid, "mode": "horse"})})
        pay = world_api.world_settlement(tid)
        arr = pay.get("arrival") or {}
        lay2 = pay["layout"]
        rd = entry_road(lay2, e_near)
        d_near = rd.distance(Point(arr.get("x", -1e4), arr.get("z", -1e4))) if rd else 1e9
        check("R L1 once opened, the payload's arrival stands on the road from the last place he passed",
              d_near < 1.0, f"{d_near:.1f} m off; {arr}")
        spot = world_api._lord_spot(tid, lay2, lay2["size"], PID)
        check("R L1 ... and the lord's spot (no pose) is that arrival",
              abs(spot[0] - arr.get("x", 0)) < 0.01 and abs(spot[1] - arr.get("z", 0)) < 0.01, f"{spot} vs {arr}")
        # L7 through the tick: the cached layout now exists, the pose is written on the near road
        wrote = tick_engine._town_gate_pose(j, PID, tid)
        pose = get_pose(conn, PID) or {}
        d_pose = rd.distance(Point(pose.get("x", -1e4), pose.get("z", -1e4))) if rd else 1e9
        check("R L7 a two-hop ride's pose is on the road from its last hop, not the origin's gate",
              wrote and d_pose < 1.0, f"{d_pose:.1f} m; {pose}")
        rd_far = entry_road(lay2, e_far)
        old_way = ta.arrival_point(lay2, ta.approach_from_nodes(conn, origin, tid), from_id=origin)
        check("R L7 (the check bites: by the trip's origin he would have come in at the far gate)",
              rd_far is not None and rd_far.distance(Point(old_way["x"], old_way["z"])) < 1.0
              and d_pose < rd_far.distance(Point(pose["x"], pose["z"])), str(old_way))
        clear_pose(conn, PID)


# ---- L7: _road_in by rank ------------------------------------------------------------------------
print("\n-- K: the road in keeps its rank over a bridge; the best road wins at the rim (L7) --")
_k = {"version": 2, "size": 200, "roads": [
    {"x1": 0, "z1": 100, "x2": 40, "z2": 100, "type": "kings_road"},
    # at the junction (40, 100): the king's road turns over its bridge; a lane runs straight on
    {"x1": 40, "z1": 100, "x2": 60, "z2": 120, "type": "bridge", "carries": "kings_road"},
    {"x1": 60, "z1": 120, "x2": 100, "z2": 120, "type": "kings_road"},
    {"x1": 40, "z1": 100, "x2": 100, "z2": 100, "type": "lane"},
    # at the rim (0, 100) a track also leaves, lower in z (it would win the old coordinate tie)
    {"x1": 0, "z1": 100, "x2": 30, "z2": 60, "type": "track"}]}
_line = ta._road_in(_k, (0, 100), 500)
check("K at the rim the king's road is taken over a track", _line and _line[1] == (40.0, 100.0), str(_line))
check("K the king's road is followed over its bridge, not down the straight bankside lane",
      _line and (60.0, 120.0) in _line and (100.0, 100.0) not in _line, str(_line))


# ---- L3: an empty plot is never peopled; a spare charter slot is not raised -----------------------
print("\n-- P: plot states hold on every path (L3) --")
if TOWN is not None:
    tid = TOWN["id"]
    lay, _ = god.ensure_layout_geometry(conn, tid, fit=True)
    rows_ = [i for i, s in enumerate(lay["buildings"]) if s.get("plot_state") == "built"
             and s.get("roster_index") is not None and not s.get("structure_id") and s["name"] in tp.ROW_HOUSES]
    i_click, i_raise, i_spare = rows_[0], rows_[1], rows_[2]
    ri_spare = lay["buildings"][i_spare]["roster_index"]
    town_plots.set_plot_state(conn, tid, i_click, "empty")
    town_plots.set_plot_state(conn, tid, i_raise, "empty")
    town_plots.set_plot_state(conn, tid, i_spare, "spare")
    try:
        town_plots.set_plot_state(conn, tid, len(lay["buildings"]) + 5, "empty")
        oob = False
    except ValueError:
        oob = True
    check("P set_plot_state refuses a slot out of range", oob)
    c_sid, _made = god.materialize_single_lot(conn, tid, i_click)
    check("P clicking an EMPTY plot raises the house (it has a door) with nobody in it",
          exists(c_sid) and people_in(c_sid) == 0, f"{people_in(c_sid)} souls")
    out = god.raise_town(conn, tid)
    lay = god.load_cached_layout(tid)
    r_sid = lay["buildings"][i_raise].get("structure_id")
    check("P a full raise builds an EMPTY charter plot's house and peoples nobody in it",
          bool(r_sid) and people_in(r_sid) == 0 and people_in(c_sid) == 0, f"{r_sid} {out}")
    spare_id = tl.charter_structure_id(tid, ri_spare)
    check("P a charter slot given back as SPARE is not raised (no lotless orphan)",
          not exists(spare_id) and not lay["buildings"][i_spare].get("structure_id"))
    god.ensure_settlement_layout(conn, tid)
    check("P ... nor peopled by the full ensure's backfill and keepers",
          people_in(r_sid) == 0 and people_in(c_sid) == 0 and not exists(spare_id))
    # no layout file: the structure on a slot is still found (its link is not on disk)
    drop_layout(tid)
    houses_t = [i for i, s in enumerate(lay["buildings"]) if s.get("structure_id") and s["name"] in tp.ROW_HOUSES
                and i not in (i_click, i_raise, i_spare)]
    i_cold = houses_t[0]
    cold_sid = lay["buildings"][i_cold]["structure_id"]
    town_plots.set_plot_state(conn, tid, i_cold, "empty")
    rec = town_plots.states_of_blob(blob_of(tid)).get(i_cold) or {}
    check("P with no layout on disk, set_plot_state finds the slot's structure (redrawn plan, by its lot)",
          rec.get("structure_id") == cold_sid and god.load_cached_layout(tid) is None, str(rec))
    b_ = blob_of(tid)
    b_["plot_states"][str(i_cold)]["structure_id"] = ""      # a state set before the raise
    set_blob(tid, b_)
    check("P ... and unrefillable resolves a state with no structure id, file or no file",
          cold_sid in town_plots.unrefillable(conn, tid) and god.load_cached_layout(tid) is None)
    lay, _ = god.ensure_layout_geometry(conn, tid)
    LAY[tid] = lay


# ---- L2 on a raised town: the interior's door IS the slot's door ---------------------------------
print("\n-- G: the raised town's interiors open on the street door (L2) --")


def ground_rooms(bid):
    return [Polygon(json.loads(p)[0]) for (p,) in rows(
        "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.z_level = 0 RETURN r.polygon ORDER BY r.id", {"id": bid}) if p]


def entrance_pts(sid, bid):
    out = []
    for (p,) in rows("MATCH (s:LocationNode {id: $s})-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-"
                     "(b:LocationNode {id: $b}) RETURN e.path ORDER BY e.path", {"s": sid, "b": bid}):
        try:
            pts = json.loads(p) if p else []
        except ValueError:
            pts = []
        if pts:
            out.append(pts[0])
    return out


def interior_checks(tag, sid, lay):
    bad_door, bad_room, n = [], [], 0
    kinds = {"oblique": 0, "both_sides": set(), "church": 0, "hall": 0}
    for i, s in enumerate(lay["buildings"]):
        bid = s.get("structure_id")
        if not bid or not tl.has_door(s) or s["name"] == "Market":
            continue
        ents = entrance_pts(sid, bid)
        if not ents:
            continue
        n += 1
        a = float(s["angle"]) % 90.0
        kinds["oblique"] += 5.0 < a < 85.0
        if s["name"] in tp.ROW_HOUSES:
            kinds["both_sides"].add(round(float(s["angle"]) / 90.0) % 4)
        kinds["church"] += s.get("role") in ("church", "chapel", "cathedral")
        kinds["hall"] += s["name"] in ("Town Hall", "City Hall")
        dmin = min(math.hypot(e[0] - s["door_x"], e[1] - s["door_z"]) for e in ents)
        if dmin > 0.5:
            bad_door.append((i, s["name"], round(dmin, 2)))
        fp = tp.footprint(s).buffer(0.3)
        out = [round(r.difference(fp).area, 2) for r in ground_rooms(bid) if r.difference(fp).area > 0.5]
        if out:
            bad_room.append((i, s["name"], out[:2]))
    check(f"{tag} every raised building's street entrance (door_coords) is its slot's door (0.5 m)",
          n > 5 and not bad_door, f"{len(bad_door)} of {n}: {bad_door[:4]}")
    check(f"{tag} every ground-floor room lies within its footprint",
          n > 5 and not bad_room, f"{len(bad_room)} of {n}: {bad_room[:3]}")
    check(f"{tag} the sample holds oblique lots, houses on both sides of a street, a church and the hall",
          kinds["oblique"] > 0 and len(kinds["both_sides"]) >= 2 and kinds["church"] > 0 and kinds["hall"] > 0,
          str(kinds))
    return n


if TOWN is not None:
    _glay = god.load_cached_layout(TOWN["id"])
    interior_checks(f"G [{kind(TOWN)} {TOWN['name']}]", TOWN["id"], _glay)

    # NEGATIVE: the interior laid at B1's mirror angle (the sign flipped back) misses the street
    # door on the oblique lots; at the slot's own angle it opens on it
    def _entrance_of(s, ang):
        nn, ee = [], []
        pg.generate_house_interior(nn, ee, "loc_probe_neg", s["name"], s["x"], s["z"], s["w"], s["l"], ang,
                                   0.0, "loc_probe_parent")
        e = next((x for x in ee if x.get("type") == "CONNECTS_TO" and x.get("from") == "loc_probe_parent"), None)
        return json.loads(e["path"])[0] if e else None

    _obl = [s for s in _glay["buildings"] if tl.has_door(s) and s["name"] in tp.ROW_HOUSES
            and 10.0 < float(s["angle"]) % 90.0 < 80.0][:8]
    _miss_neg = [math.hypot(p_[0] - s["door_x"], p_[1] - s["door_z"]) for s in _obl
                 if (p_ := _entrance_of(s, -float(s["angle"]))) is not None]
    _miss_pos = [math.hypot(p_[0] - s["door_x"], p_[1] - s["door_z"]) for s in _obl
                 if (p_ := _entrance_of(s, float(s["angle"]))) is not None]
    check("G NEGATIVE: an interior laid at the mirror angle misses the street door (the check bites)",
          _miss_neg and max(_miss_neg) > 0.5 and _miss_pos and max(_miss_pos) < 0.5,
          f"mirror {[round(x, 1) for x in _miss_neg]} own {[round(x, 2) for x in _miss_pos]}")


# ---- L4: a burnt inn, hall or stables is never offered -----------------------------------------
print("\n-- B: burnt venues are gone from lodging, arrivals, the stables and asking the way (L4) --")
if TOWN is not None:
    tid = TOWN["id"]
    lay = god.load_cached_layout(tid)
    venues_before = _lodging.venue_structures(conn, tid)
    hall_before = _arrivals.town_hall_of(conn, tid, build=False)
    idx_of = {s.get("structure_id"): i for i, s in enumerate(lay["buildings"]) if s.get("structure_id")}
    check("B the raised town has an inn and a hall to burn", bool(venues_before) and bool(hall_before),
          f"{venues_before} {hall_before}")
    if venues_before and hall_before:
        for vid, _nm in venues_before:
            town_plots.set_plot_state(conn, tid, idx_of[vid], "burnt")
        town_plots.set_plot_state(conn, tid, idx_of[hall_before], "burnt")
        stables = [i for i, s in enumerate(lay["buildings"]) if s["name"] == "Stables"]
        for i in stables:
            town_plots.set_plot_state(conn, tid, i, "burnt")
        check("B lodging.venue_structures offers no burnt inn", not _lodging.venue_structures(conn, tid),
              str(_lodging.venue_structures(conn, tid)))
        check("B lodging.halt_structure sleeps nobody in a burnt inn",
              _lodging.halt_structure(conn, {"type": "settlement", "poi_id": tid}) is None)
        check("B arrivals.town_hall_of (the DB branch) returns no burnt hall",
              _arrivals.town_hall_of(conn, tid, build=False) == "")
        lay_b = god.load_cached_layout(tid)
        st = ta.stables_near(lay_b, lay_b["size"] / 2, lay_b["size"] / 2)
        arr = ta.arrival_point(lay_b, (0.0, -1.0))
        check("B the stables of a town whose stables burnt are none (stables_near; no 'stables' arrival)",
              (not stables or st is None) and arr.get("at") != "stables", f"{st} {arr.get('at')}")
        _size, ens = _kp._enriched_slots(conn, tid)
        burnt_idx = {i for i, s in enumerate(lay_b["buildings"]) if s.get("plot_state") in ("burnt", "spare", "fallen")}
        check("B asking the way never sends him to a burnt or spare lot (known_places)",
              burnt_idx and not ({i for i, *_r in ens} & burnt_idx), f"{len(burnt_idx)} closed")
        # restore them for whatever runs after
        for vid, _nm in venues_before:
            town_plots.set_plot_state(conn, tid, idx_of[vid], "built")
        town_plots.set_plot_state(conn, tid, idx_of[hall_before], "built")
        for i in stables:
            town_plots.set_plot_state(conn, tid, i, "built")
        check("B ... restored, the inn and the hall are offered again",
              _lodging.venue_structures(conn, tid) == venues_before
              and _arrivals.town_hall_of(conn, tid, build=False) == hall_before)

if VILL is not None:
    check("B L10 inn_catchment.needs_build: a fully raised v2 village (spare plots kept) needs no build",
          _inn_c.needs_build(conn, VILL["id"]) is False)


# ---- L6: StreetPlan's standing points never in the water --------------------------------------
print("\n-- W: StreetPlan on the water (L6) --")


def water_checks(tag, layout):
    layout = copy.deepcopy(layout)
    for i, s in enumerate(layout["buildings"]):
        if s.get("plot_state") == "built" and not s.get("structure_id"):
            s["structure_id"] = f"st_{i}"
    plan = sc.StreetPlan(layout)
    if plan._water is None:
        note(f"{tag} has no water")
        return
    deck = plan._dry_ways
    wet = lambda p: p is not None and plan._water.contains(Point(p)) and not (deck is not None and deck.contains(Point(p)))  # noqa: E731
    pts = []
    for k, (sid, door) in enumerate(sorted(plan.doors.items())):
        for m in (0, 20, 40):
            pts.append(plan._door_stand(door, f"w{k}|{m}", m, True))
            pts.append(plan._queue_stand(door, f"q{k}|{m}"))
    for k in range(60):
        pts.append(plan._square_spot(f"sq{k}", 30.0))
        if plan.cookshops:
            pts.append(plan._cookshop_door(f"ck{k}", k % 60, True))
        if plan.market is not None:
            pts.append(plan._market_ground(f"mk{k}", k % 60, True))
        if plan.village:
            pts.append(plan._green_ground(f"gr{k}", "", k % 60, True))
    n_wet = sum(1 for p in pts if wet(p))
    check(f"{tag} no standing point (door, queue, square, cookshop, market, green) is in the water",
          n_wet == 0, f"{n_wet} of {len(pts)}")
    g = plan.green()
    check(f"{tag} the green's circle stays out of the water",
          plan._water.distance(Point(g[0], g[1])) >= g[2] - 0.05, str(g))
    ids = sorted(plan.doors)
    inner = plan._water.buffer(-0.3)
    if deck is not None:
        inner = inner.difference(deck)
    crossed = 0
    for i in ids:
        fx, fz, nx, nz, _tx, _tz = plan.doors[i]
        st = (fx + nx * 2.5, fz + nz * 2.5)
        k = plan._nearest_node(*st)
        q = plan._road_graph()[0][k]
        crossed += LineString([st, q]).intersects(inner)
    check(f"{tag} no door is snapped to a road node across the water (_nearest_node)", crossed == 0,
          f"{crossed} of {len(ids)}")
    # NEGATIVE: the water rule off, the same helpers do stand souls in the river (when the town's
    # doors reach it at all) - the check above sees it
    saved = (plan._water, plan._wet_geom if hasattr(plan, "_wet_geom") else None)
    plan._wet = lambda px, pz: False
    pts2 = [plan._door_stand(plan.doors[i], f"w{k}|0", 0, False) for k, i in enumerate(ids)]
    crossed2 = 0
    plan._water = None
    for i in ids:
        fx, fz, nx, nz, _tx, _tz = plan.doors[i]
        st = (fx + nx * 2.5, fz + nz * 2.5)
        q = plan._road_graph()[0][plan._nearest_node(*st)]
        crossed2 += LineString([st, q]).intersects(inner)
    plan._water = saved[0]
    del plan._wet
    note(f"{tag} NEGATIVE with the water rule off: {sum(1 for p in pts2 if wet(p))} door stands wet, "
         f"{crossed2} doors snapped across the water")
    return crossed2


_wet_negs = 0
_wet_negs += water_checks("W [synthetic bridge town]", _syn) or 0
for p in [x for x in (TOWN, VILL) if x]:
    if LAY.get(p["id"]) is not None:
        _wet_negs += water_checks(f"W [{kind(p)} {p['name']}]", LAY[p["id"]]) or 0
# a riverside village: the synthetic ford village of the B1 probe (its green by the bank)
_fv = {"v": 2, "map_radius": 4.8, "coast": None,
       "river": {"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 45.0}, {"bearing_deg": 225.0}],
                 "flow_bearing_deg": 225.0, "width": 1.6},
       "relief": {"elevation": 5.0, "relief8": 0.4, "slope": 0.02, "aspect_deg": None, "hilltop": False},
       "on_hills": False, "woods": {"density": 0.0, "by_octant": [0.0] * 8}, "open": True, "mountains": None,
       "kings_road": None, "site": "river", "seat": False,
       "roads": [{"bearing_deg": 0.0, "class": "local", "to_id": "loc_a"},
                 {"bearing_deg": 180.0, "class": "local", "to_id": "loc_b"}]}
_wet_negs += water_checks("W [synthetic ford village]", tp.generate_town_layout("loc_probe_fordv", "Village", _fv, None)) or 0
note(f"W the generated towns' doors snapped across the water with the rule off: {_wet_negs}")
# NEGATIVE on a made riverbank: a house whose door looks onto a 10 m river (x 96..106), a street just
# across it (x 110) and its own street 33 m behind it (x 60)
_bank = {"version": 2, "size": 200, "name": "Town_probe_bank",
         "roads": [{"x1": 110, "z1": 40, "x2": 110, "z2": 60, "type": "street"},
                   {"x1": 60, "z1": 30, "x2": 60, "z2": 70, "type": "street"}],
         "buildings": [{"x": 88.0, "z": 50.0, "w": 6.0, "l": 10.0, "angle": 90.0, "door_x": 93.0, "door_z": 50.0,
                        "name": "Small House", "shape": "rect", "structure_id": "st_bank", "plot_state": "built"}],
         "water": {"river": {"line": [[101, 0], [101, 200]], "width": 10.0}, "streams": [], "coast": None}}
_bp = sc.StreetPlan(_bank)
_door = _bp.doors["st_bank"]
_st = (_door[0] + _door[2] * 2.5, _door[1] + _door[3] * 2.5)
_dry = _bp._road_graph()[0][_bp._nearest_node(*_st)]
_stands = [_bp._door_stand(_door, f"b{k}", 0, False) for k in range(12)]
_wet_b = sum(1 for p_ in _stands if p_ is not None and 96.0 < p_[0] < 106.0)
_bp._water = None
_bp._wet = lambda px, pz: False
_across = _bp._road_graph()[0][_bp._nearest_node(*_st)]
_stands2 = [_bp._door_stand(_door, f"b{k}", 0, False) for k in range(12)]
check("W a riverbank door is snapped to its own street, not the one across the river", _dry[0] == 60.0, str(_dry))
check("W ... and no soul waits at that door standing in the river", _wet_b == 0, f"{_wet_b} of 12")
check("W NEGATIVE: with the water rule off the same door IS snapped across the river and its stands ARE wet",
      _across[0] == 110.0 and sum(1 for p_ in _stands2 if p_ is not None and 96.0 < p_[0] < 106.0) > 0,
      f"{_across} {_stands2[:3]}")


# ---- L5: forge == lazy for the structures: a Synagogue keeps its faith -------------------------
print("\n-- J: forge and lazy raise agree on the structures; a Synagogue keeps its faith (L5) --")
_jq = sorted(
    (p for p in with_setting if kind(p) in ("Town", "City") and _rg.has_jewish_quarter(p["id"])
     and p is not TOWN and p is not VILL and p not in V1S),
    # (PLAN_FIT F0-2, poi_generator.py:4834) the forge never calls _materialize_detailed on a fit_rule
    # seat (those wait for castle_fit.fit_town before raise); prefer a non-fit town here
    key=lambda p: (bool(((p["blob"].get("setting") or {}).get("castle") or {}).get("fit_rule")), p["id"]),
)
if not _jq:
    note("J: no unraised town with a Jewish quarter in this world")
else:
    from db import castle_fit as _cf
    from db import population_engine as _pe
    p = _jq[0]
    b = stamp_v2(p["id"])
    if _cf.pending_fort(conn, p["id"], b):
        # if every Jewish-quarter town is a pending fit seat, fit first so forge_layout and
        # raise_town (ensure_layout_geometry(..., fit=True)) draw the same fitted plan
        _cf.fit_town(conn, p["id"], b)
        b = blob_of(p["id"])
    p["blob"] = b
    flay, fstructs = forge_layout(p)
    syn_f = [x for x in fstructs if x["blob"].get("charter_subcategory") == "Chapel" and x["name"] == "Synagogue"]
    check("J the forge raises the Synagogue with the Jewish faith and its motif on its blob",
          len(syn_f) == 1 and syn_f[0]["blob"].get("faith") == "rel_jewish" and syn_f[0]["blob"].get("motif"),
          str([x["blob"] for x in syn_f]))
    check("J the forge's blob carries the lot's angle for every placed building",
          all("angle" in x["blob"] for x in fstructs))
    for rid in ("rel_orthodox", "rel_sunni", "rel_tengri"):
        check(f"J population_engine's county-faith rename leaves the Synagogue alone ({rid})",
              _pe.holy_house_rename(rid, "Chapel", "Synagogue", syn_f[0]["blob"] if syn_f else {}) is None)
    from db import religion_catalog as _rc
    _other = next((r for r in ("rel_orthodox", "rel_sunni", "rel_tengri", "rel_norse", "rel_shia")
                   if _rc.building_name(r, "Chapel") not in ("Chapel", "Synagogue")), None)
    check("J (the check bites: a Chapel with no faith of its own IS renamed in a county of another faith)",
          _other is not None and _pe.holy_house_rename(_other, "Chapel", "Synagogue", {}) is not None, str(_other))
    god.raise_town(conn, p["id"], charter_only=True)
    lz = rows("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
              "RETURN b.id, b.name, b.blob ORDER BY b.id", {"id": p["id"]})
    syn_l = [(i, n, json.loads(bb)) for i, n, bb in lz if n == "Synagogue"]
    check("J the lazy raise's Synagogue is the forge's: same id, name, faith and motif",
          len(syn_l) == 1 and syn_f and syn_l[0][0] == syn_f[0]["id"]
          and syn_l[0][2].get("faith") == "rel_jewish" and syn_l[0][2].get("motif") == syn_f[0]["blob"].get("motif"),
          str(syn_l))
    lz_angle = {i: json.loads(bb).get("angle") for i, _n, bb in lz}
    _bad_ang = [(x["id"], lz_angle.get(x["id"]), x["blob"]["angle"]) for x in fstructs
                if x["id"] in lz_angle
                and not (abs(float(lz_angle[x["id"]] if lz_angle[x["id"]] is not None else 1e9)
                             - float(x["blob"]["angle"])) < 1e-9)]
    check("J ... and every structure's angle is the forge's", not _bad_ang,
          f"{len(_bad_ang)} differ: {_bad_ang[:3]}")


# ===== N: negative tests ==========================================================================
print("\n-- N: break the gates, see the checks fail, restore --")
if VILL is not None:
    sid = VILL["id"]
    lay = god.load_cached_layout(sid)
    spare_i = next(i for i, s in enumerate(lay["buildings"]) if s.get("plot_state") == "spare")
    _real_has_door = tl.has_door
    tl.has_door = lambda s: True
    try:
        try:
            god.materialize_single_lot(conn, sid, spare_i)
        except ValueError:
            pass
        broke = not spare_untouched(sid)[0]
    finally:
        tl.has_door = _real_has_door
    check("N with the plot_state gate broken a spare slot IS materialised (the check sees it)", broke)
    check("N the gate restored", tl.has_door({"plot_state": "spare"}) is False)

_real_version_of = tl.version_of
tl.version_of = lambda b: 2
try:
    p = V1S[0]
    drop_layout(p["id"])
    lay_b = god._generate_layout_geometry(conn, p["id"])[-1]
    broke_v1 = dumps(lay_b) != dumps(old_lazy_layout(p["id"])) and lay_b.get("version") == 2
finally:
    tl.version_of = _real_version_of
    drop_layout(V1S[0]["id"])
check("N with the version branch broken a v1 place draws a v2 layout (the V1 check sees it)", broke_v1)
if TOWN is not None:
    tl.version_of = lambda b: 1
    try:
        drop_layout(TOWN["id"])
        lay_b = god._generate_layout_geometry(conn, TOWN["id"])[-1]
        broke_v2 = lay_b.get("version") != 2
    finally:
        tl.version_of = _real_version_of
        drop_layout(TOWN["id"])
    check("N ... and a v2 place a v1 layout (the F check sees it)", broke_v2)
check("N the version branch restored: the V1 checks pass again", v1_checks("N/V1"))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f_ in FAILED:
        print("  " + f_)
sys.exit(1 if FAILED else 0)
