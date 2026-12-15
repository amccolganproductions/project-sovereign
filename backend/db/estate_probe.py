"""ESTATE PROBE (PLAN_ESTATES E10; weekly tier). On a COPY of the world, never the live one: lone forts are found BY
SHAPE (a Fortification under a County with a setting, no town joint, no fit pre-joint, not a joined/citadel seat, not
the player's seat), marked as an estate ON THE COPY (estate_rule 2, estate_m, crown_rule 2 - what fort_setting stamps at
a forge) with the forge's own estate mill raised where the estate's ground has one (poi_generator._estate_streams +
estate_mill.forge_site, the point and the Watermill as _raise_estate_mill shapes them), their tier3 files cleared, then:

  estate.ensure (synchronous, the planner worker) -> world_settlement (kind estate, features, ground patches, hamlet
  lots, mill, terrain) -> the hamlet (its Hamlet node under the County, cottages, households, roles) -> world_building
  for a cottage and for the estate mill (parent = the fort, with a door) -> raise_castle_walls (after_built) and a
  stale re-derive keeping the walls; the layout's invariants (fields / extras / hamlet off the moat, the ward, the
  castle lots, the ways and the water; fishponds fed and level), an idempotent second ensure (a cache hit), and no
  planner worker of ours left after. Prints 'N passed, M failed'."""
import glob
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from db import probe_harness as ph  # noqa: E402

N_ESTATES, MILL_TRIES = 2, 6
OK = []


def check(name, cond, info=""):
    OK.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (("  -- " + str(info)[:400]) if info not in ("", None) else ""), flush=True)


SRC = ph.resolve_src_db()                     # (read BEFORE the world dir below is pointed at our own copy)
_own_tmp = not os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="estate_probe_")
WD = os.path.join(WORK, "estate_world")        # (always our own dir: the tier3 files written are the copy's)
shutil.rmtree(WD, ignore_errors=True)
os.makedirs(WD)
os.environ["SOVEREIGN_WORLD_DIR"] = WD
DST = os.path.join(WD, "world.kuzu")
for sfx in ("", ".wal"):
    if os.path.exists(SRC + sfx):
        shutil.copyfile(SRC + sfx, DST + sfx)
db, conn = ph.open_world(DST)
R = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
import numpy as np  # noqa: E402
from db import estate, estate_mill, settlement_setting as ss, siting, world_paths  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db.poi_generator import POIGenerator  # noqa: E402
import world_api  # noqa: E402
world_api.configure(conn)
estate.BACKGROUND = False
T3 = world_paths.tier3_dir()


def workers():
    """Planner workers whose parent is THIS process (another session's are none of ours)."""
    cmd = ("Get-CimInstance Win32_Process -Filter \"name='python.exe'\" | Where-Object { $_.CommandLine -like "
           "'*estate_worker*' -and $_.ParentProcessId -eq %d } | ForEach-Object { $_.ProcessId }" % os.getpid())
    try:
        return [int(p) for p in subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True,
                                               text=True, timeout=60).stdout.split()]
    except Exception:  # noqa: BLE001
        return []


def U(geoms):
    g = [x for x in geoms if x is not None and not x.is_empty]
    return unary_union(g) if g else None


def poly(c, holes=False):
    return Polygon(c[0], c[1:] if holes else None).buffer(0) if c else None


# --- the lone forts, by shape ---------------------------------------------------------------------------------------
pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")
home = ""
if pid:
    from db import word
    home = word.seat_of(conn, str(pid[0][0])) or ""
lone, why = [], {}
for fid, fx, fy, raw, cid in R("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode) WHERE f.type = "
                               "'Fortification' RETURN f.id, f.x, f.y, f.blob, c.id ORDER BY f.id"):
    try:
        b = json.loads(raw) if raw else {}
    except ValueError:
        continue
    b = b if isinstance(b, dict) else {}
    no = ("home" if fid == home else "joint" if b.get("town_joint") or b.get("town_fit_pre") else "seat form"
          if b.get("seat_form") in ("joined", "citadel") else "no place" if fx is None else None)
    if no:
        why[no] = why.get(no, 0) + 1
        continue
    lone.append((fid, float(fx), float(fy), b, cid))
lone.sort(key=lambda f: not isinstance(f[3].get("setting"), dict))     # (a fort with its own forge setting first)
# a world forged before fort settings (P4c C1) has none: the fort is given a lone castle FIXTURE's forge setting and
# envelope on the copy (castle_fixtures: relative records - bearings and distances - so any fort can stand on them)
from db import castle_fixtures as cfx  # noqa: E402
FIX = [f for f in cfx.load()["forts"] if not f.get("town_joint") and isinstance(f.get("setting"), dict)]
print(f"lone forts on this world: {len(lone)} ({sum(1 for f in lone if isinstance(f[3].get('setting'), dict))} with "
      f"their own setting); passed over: {why}; lone fixture settings: {len(FIX)}")
check("the world holds lone forts", len(lone) >= 1, len(lone))

# --- marked on the COPY, the forge's mill raised where the ground has one ------------------------------------------
picked, have_mill, tried = [], False, 0
for fid, fx, fy, b, cid in lone:
    if len(picked) >= N_ESTATES or (not isinstance(b.get("setting"), dict) and not FIX):
        break
    if not isinstance(b.get("setting"), dict):
        fx_ = FIX[(len(picked) * 7 + tried * 3) % len(FIX)]
        import copy  # noqa: E402
        b["setting"], b["envelope"] = copy.deepcopy(fx_["setting"]), copy.deepcopy(fx_.get("envelope") or b.get("envelope") or {})
        b.setdefault("kind", "Fortification")
    st = b["setting"]
    if not estate.marked(st):
        st.update(estate_rule=2, estate_m=ss.estate_m(int(st.get("tier") or 2)), crown_rule=max(2, int(st.get("crown_rule") or 0)))
    rec = st.get("estate_mill") if isinstance(st.get("estate_mill"), dict) else None
    if rec is None and not have_mill and tried < MILL_TRIES:
        tried += 1
        key = f"estate_mill|{round(fx, 3)}|{round(fy, 3)}"
        src, wet, keep = POIGenerator._estate_streams({"id": fid}, st, fx, fy)
        rec = estate_mill.forge_site(fx, fy, float(st["estate_m"]), lambda lab, key=key: siting.unit(f"{key}|{lab}"),
                                     None, src, wet, keep)
        if rec is None and len(picked) == N_ESTATES - 1 and not have_mill and tried < MILL_TRIES:
            continue                # (the last place kept for an estate with a mill, while grounds are left to look at)
        if rec is not None:
            p_id, m_id = f"loc_estprobe_pt_{fid[-8:]}", f"loc_estprobe_mill_{fid[-8:]}"
            common = {"elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "z_level": 0}
            god._insert_nodes_edges(conn, [
                {"id": p_id, "name": "Probe Riverbank", "type": "Riverbank", "x": rec["x"], "y": rec["y"], "width": 30.0,
                 "height": 30.0, "blob": {"setting": {}, "estate_of": fid}, **common},
                {"id": m_id, "name": "Probe Watermill", "type": "Structure", "x": rec["x"], "y": rec["y"], "width": 10.0,
                 "height": 10.0, "blob": {"kind": "Watermill", "charter_subcategory": "Watermill", "hidden_at_forge": False,
                                          "worked_at_birth": True, "estate_of": fid, "estate_mill": rec["mode"]}, **common}],
                [{"type": "CONTAINS", "from": cid, "to": p_id}, {"type": "CONTAINS", "from": p_id, "to": m_id},
                 {"type": "HAS_ROAD", "from": p_id, "to": fid, "travel_cost": 2, "path": ""},
                 {"type": "HAS_ROAD", "from": fid, "to": p_id, "travel_cost": 2, "path": ""}])
            rec["point_id"], rec["mill_id"] = p_id, m_id
            st["estate_mill"] = rec
    have_mill = have_mill or rec is not None
    conn.execute("MATCH (f:LocationNode {id: $id}) SET f.blob = $b", {"id": fid, "b": json.dumps(b)})
    picked.append((fid, cid, st))
print(f"marked {len(picked)} estates on the copy; a mill on {sum(1 for p in picked if p[2].get('estate_mill'))}"
      f" ({tried} grounds looked at for one)")
if not have_mill:
    print("NOTE: no picked fort's ground holds a mill site on this world - the mill checks are not made")


def overlaps(lay):
    """{pair: m2 (or count)} of what must never overlap on a stored estate layout."""
    cf = estate.castle_feature(lay) or {}
    wt, pat = lay.get("water") or {}, (lay.get("ground") or {}).get("patches") or []
    moat = U([poly(g, True) for g in cf.get("moat_band") or []])
    ward = U([poly(g) for g in cf.get("ward") or []] + ([Polygon(cf["poly"]).buffer(0)] if cf.get("poly") else []))
    lots = U([Polygon(q["footprint"]).buffer(0) for q in cf.get("lots") or [] if len(q.get("footprint") or ()) >= 3])
    ways = U([LineString(w["pts"]).buffer(float(w.get("width") or 3) / 2) for w in cf.get("ways") or [] if len(w["pts"]) > 1])
    water = U([LineString(q["line"]).buffer(float(q.get("width") or 2) / 2) for q in
               ([wt["river"]] if (wt.get("river") or {}).get("line") else []) + list(wt.get("streams") or []) if len(q["line"]) > 1]
              + ([Polygon(wt["coast"]["poly"]).buffer(0)] if (wt.get("coast") or {}).get("poly") else []))
    fields = U([Polygon(p["poly"]).buffer(0) for p in pat if p["kind"] in ("fields", "pasture", "orchard")])
    hm = lay.get("hamlet") or {}
    ham = U([Polygon(q[k]).buffer(0) for q in hm.get("lots") or [] for k in ("footprint", "garden") if q.get(k)])
    extras = {}
    for f in lay.get("features") or []:
        if f.get("kind") == "fishponds":
            extras["ponds"] = U([Polygon(p["poly"]).buffer(0) for p in f["ponds"]])
        elif f.get("kind") == "dovecote":
            extras["dovecote"] = Point(f["x"], f["z"]).buffer(f["r"])
        elif f.get("kind") == "quarry":
            extras["quarry"] = Polygon(f["poly"]).buffer(0)
    keep = {"moat": moat, "ward": ward, "castle lots": lots, "ways": ways, "water": water}
    out = {}
    for nm, g in [("fields", fields), ("hamlet", ham)] + list(extras.items()):
        for k, kg in list(keep.items()) + ([("fields", fields)] if nm != "fields" else []) + \
                ([("hamlet", ham)] if nm not in ("hamlet", "fields") else []):
            if g is None or kg is None:
                continue
            a = g.intersection(kg).area
            if a > 0.5:
                out[f"{nm}/{k}"] = round(a, 1)
    seen = [k for k, v in list(keep.items()) + [("fields", fields), ("hamlet", ham)] + list(extras.items()) if v is not None]
    return out, seen


def ponds_ok(lay, hf):
    """Every fishpond level, fed from above and drained below (estate._fishponds' own rules), POND_FREEBOARD_M under
    the ground round it (its feed's and outfall's cuts aside) and its feed taking off at a water of its source."""
    bad = []
    cf = estate.castle_feature(lay) or {}
    srcs = estate._sources(lay, cf, hf)
    for f in lay.get("features") or []:
        if f.get("kind") != "fishponds":
            continue
        for p in f["ponds"]:
            s, fl, ol = float(p["level"]), p["feed"]["levels"], p["outfall"]["levels"]
            if not (fl[1] == s and ol[0] == s and fl[0] >= s + estate.POND_HEAD_M - 1e-6 and ol[1] <= s - estate.POND_HEAD_M + 1e-6):
                bad.append(("levels", s, fl, ol))
            g = Polygon(p["poly"])
            cuts = U([LineString(p[k]["line"]).buffer(2.5) for k in ("feed", "outfall")])
            ring = g.buffer(3.0).exterior
            pts = [ring.interpolate(t).coords[0] for t in np.arange(0, ring.length, 1.0)]
            pts = [q for q in pts if cuts is None or not cuts.contains(Point(q))]
            if pts and float(estate._hs(hf, pts).min()) < s + estate.POND_FREEBOARD_M - 0.05:
                bad.append(("bank under the water", s, round(float(estate._hs(hf, pts).min()), 2)))
            hd = Point(p["feed"]["line"][0])
            near = [ln.distance(hd) - w / 2 for kind, ln, _lv, w in srcs if kind == f.get("source")]
            if not near or min(near) > 0.6:
                bad.append(("feed off its water", f.get("source"), round(min(near), 2) if near else None))
    return bad


# --- each estate, end to end ---------------------------------------------------------------------------------------
for fid, cid, st in picked:
    tag = fid[-6:]
    print(f"--- estate {fid} (tier {st.get('tier')}, {st.get('estate_m')} m, mill: {bool(st.get('estate_mill'))})")
    for p in glob.glob(os.path.join(T3, f"*{fid}*")):
        os.remove(p)
    t0 = time.perf_counter()
    ans = estate.ensure(conn, fid)
    t_build = time.perf_counter() - t0
    check(f"[{tag}] estate.ensure builds it", ans == "built", f"{ans} in {t_build:.1f} s")
    lay = estate.load_layout(fid)
    if not isinstance(lay, dict):
        check(f"[{tag}] the estate layout is stored", False)
        continue
    side = int(round(math.sqrt(os.path.getsize(estate.heightmap_path(fid)) / 4)))
    hf = np.fromfile(estate.heightmap_path(fid), dtype=np.float32).reshape(side, side)
    rec = st.get("estate_mill")
    ham = lay.get("hamlet") or {}
    lots = ham.get("lots") or []
    # served
    try:
        sv = world_api.world_settlement(fid)
        L = sv.get("layout") or {}
        feats = [f.get("kind") for f in L.get("features") or [] if isinstance(f, dict)]
        check(f"[{tag}] world_settlement serves the estate", L.get("kind") == "estate" and "castle" in feats, (L.get("kind"), feats))
        check(f"[{tag}]   ... its ground patches as stored", len((L.get("ground") or {}).get("patches") or [])
              == len((lay.get("ground") or {}).get("patches") or []) > 0)
        check(f"[{tag}]   ... its hamlet lots as stored", len((L.get("hamlet") or {}).get("lots") or []) == len(lots))
        check(f"[{tag}]   ... its terrain", bool(sv.get("terrain")))
        if rec:
            check(f"[{tag}]   ... its mill, with the mill's id", (L.get("mill") or {}).get("mill_id") == rec["mill_id"], L.get("mill"))
    except Exception as exc:  # noqa: BLE001
        check(f"[{tag}] world_settlement serves the estate", False, repr(exc))
        L = {}
    # the hamlet's people
    hid = estate.hamlet_place_id(fid)
    hn = R("MATCH (c:LocationNode)-[:CONTAINS]->(h:LocationNode {id: $h}) RETURN h.type, c.id", {"h": hid})
    cots = [r[0] for r in R("MATCH (:LocationNode {id: $h})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' "
                            "RETURN s.id ORDER BY s.id", {"h": hid})]
    if lots:
        check(f"[{tag}] the Hamlet place stands under the fort's County", bool(hn) and hn[0][0] == estate.HAMLET_TYPE and hn[0][1] == cid, hn)
        check(f"[{tag}]   ... a cottage per lot, written back", len(cots) == len(lots) and {q.get("structure_id") for q in lots} == set(cots),
              (len(cots), len(lots)))
        homes = {}
        roles = set()
        for c_id, home_id, rl, at in R("MATCH (:LocationNode {id: $h})-[:CONTAINS]->(s:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                                       "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.home_id, c.roles, s.id", {"h": hid}):
            homes.setdefault(at, []).append(home_id)
            roles |= set(rl or [])
        check(f"[{tag}]   ... every cottage a household at home in it", all(cc in homes and all(h == cc for h in homes[cc]) for cc in cots),
              {k[-6:]: len(v) for k, v in homes.items()})
        check(f"[{tag}]   ... its work (Farmer / Farmhand / Shepherd)", bool(roles & {"Farmer", "Farmhand", "Shepherd"}), sorted(roles)[:8])
        if cots:
            pb = world_api.world_building(cots[0]).get("parent") or {}
            check(f"[{tag}] world_building(cottage): out onto the estate at its door",
                  pb.get("id") == fid and pb.get("fort_id") == fid and bool((pb.get("door") or {}).get("sill")), pb)
    else:
        print(f"[{tag}] NOTE: this estate rolls no hamlet")
    if rec:
        mb = world_api.world_building(rec["mill_id"])
        pb = mb.get("parent") or {}
        check(f"[{tag}] world_building(estate mill): rooms of its own", len(mb.get("rooms") or []) >= 2, len(mb.get("rooms") or []))
        check(f"[{tag}]   ... out onto the estate at the mill's door", pb.get("id") == fid and pb.get("fort_id") == fid
              and pb.get("door") == estate.mill_door(lay, rec) and pb.get("door") is not None, pb)
        orig = world_api._fort_besieged
        world_api._fort_besieged = lambda f: True
        try:
            pb2 = world_api.world_building(rec["mill_id"]).get("parent") or {}
        finally:
            world_api._fort_besieged = orig
        check(f"[{tag}]   ... besieged: out to its point on the county map", pb2.get("id") == rec["point_id"] and pb2.get("type") == "County", pb2)
    # the invariants on the stored layout
    ov, seen = overlaps(lay)
    check(f"[{tag}] nothing laid over the moat, the ward, the castle's lots, its ways or the water", not ov and
          {"ward", "fields"} <= set(seen), ov or f"shapes read: {seen}")
    pb = ponds_ok(lay, hf)
    n_ponds = sum(len(f["ponds"]) for f in lay.get("features") or [] if f.get("kind") == "fishponds")
    check(f"[{tag}] fishponds fed and level ({n_ponds})", not pb, pb)
    # idempotent: a second ensure is a cache hit, nothing rewritten, no house raised
    mt = os.path.getmtime(estate.layout_path(fid))
    t0 = time.perf_counter()
    again = estate.ensure(conn, fid)
    t_again = time.perf_counter() - t0
    check(f"[{tag}] a second ensure is a cache hit", again == "cached" and t_again < 5.0 and os.path.getmtime(estate.layout_path(fid)) == mt,
          f"{again} in {t_again:.2f} s")
    hk = estate.hamlet_hook(conn, fid) if lots else {"houses": 0}
    check(f"[{tag}]   ... the hamlet hook again raises no house", (hk or {}).get("houses", 0) == 0, hk)
    # walls: the works' after_built path, then a stale view re-derived keeps them
    cf = estate.castle_feature(L) or {}
    if cf.get("walled") is False:
        n0 = len(cf.get("lots") or [])
        # the county's walls work recorded built, as finance_works.after_built leaves it (a re-derive reads it back)
        cb = json.loads((R("MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": cid}) or [[None]])[0][0] or "{}")
        cb.setdefault("works", {}).setdefault("built", {})["walls"] = {"level": 1}
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b", {"c": cid, "b": json.dumps(cb)})
        okw = god.raise_castle_walls(conn, fid, 1)
        cf3 = estate.castle_feature(world_api.world_settlement(fid).get("layout") or {}) or {}
        check(f"[{tag}] raise_castle_walls: the curtain raised on the estate", okw and cf3.get("walled") is not False
              and int(cf3.get("curtain_level") or 0) >= 1 and len(cf3.get("lots") or []) >= n0,
              (okw, cf3.get("walled"), cf3.get("curtain_level"), n0, len(cf3.get("lots") or [])))
        gl = god.load_cached_layout(fid)
        gl["derived_from"] = {"estate": "stale"}
        god.save_layout(fid, gl)
        gl2, gen = god.ensure_poi_grounds_layout(conn, fid)
        check(f"[{tag}]   ... a stale view re-derived keeps the walls", int(gl2.get("curtain_level") or 0) >= 1 and not estate.is_stale(fid, gl2),
              (gen, gl2.get("curtain_level")))
    else:
        print(f"[{tag}] NOTE: walled at birth - the walls works path is not taken")
    print(f"[{tag}] built in {t_build:.1f} s; the second visit {t_again:.2f} s", flush=True)

check("no estate planning left running", not estate.busy())
estate._stop_worker()
time.sleep(1.0)
left = workers()
check("no planner worker of ours left after", not left, left)
ph.close_world(db, conn)
if _own_tmp:
    shutil.rmtree(WORK, ignore_errors=True)
else:
    shutil.rmtree(WD, ignore_errors=True)
n_ok = sum(OK)
print(f"{n_ok} passed, {len(OK) - n_ok} failed")
sys.exit(0 if all(OK) else 1)
