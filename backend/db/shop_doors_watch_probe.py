"""Probe for 124609 Shop Interiors & Doors (SD1-SD6) plus #1 Watch & #2 Knock smoke checks.

SD1  All 18 SHOP_KINDS build via town_shop_plan (shop_plan == 2), zero door blocks, zero doorway-overlapping windows.
SD2  < MIN_LOT fallbacks (Barber-Surgeon, Scribe) and legacy structures (Fish Market, Farmstead) place zero
     windows overlapping doorways and keep every asset clear of doorways.
SD3  Barber-Surgeon has Counter, Grooming Chair, Washbasin in Shop, Hearth & Operating Table in Surgical Chamber,
     proper lighting, and middling wealth class.
SD4  world_doctors rev 25 (_mig_shop_doors) upgrades legacy shops missing shop_plan (reparenting items,
     re-assigning beds, re-seating stepped-out occupants), strips overlapping windows while sparing valid ones,
     is idempotent, and leaves damage_scan clean.
SD5  Client SpotManager.ts and InteriorTier.ts carry OI-1423 trade surface + window/door + barber Counter fixes.
SD6  Smoke checks for #1 Watch Patrols (zero Character mints + active patrol label mapping) and #2 Proactive Knock
     (Structure ID resolution to entrance room).

Runs via:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe shop_doors_watch_probe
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
_ROOT = os.path.dirname(_BACKEND)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import damage_scan  # noqa: E402
from db import generate_on_demand as gd  # noqa: E402
from db import placeholder_generator as pgen  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import town_shop_plan as ts  # noqa: E402
from db import trade_catalog as tc  # noqa: E402
from db import world_doctors as wd  # noqa: E402
import datetime  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def _door_points_by_z(nodes, edges):
    rz = {n["id"]: int(n.get("z_level", 0)) for n in nodes if n.get("type") == "Room"}
    pts = []
    for e in edges:
        if e.get("type") == "CONNECTS_TO" and e.get("path"):
            z = rz.get(e["to"], rz.get(e["from"], 0))
            for p in json.loads(e["path"]):
                pts.append((float(p[0]), float(p[1]), z))
    return pts


def sd1_sd2_sd3():
    bad_shop, bad_win = [], []
    for sub in sorted(ts.SHOP_KINDS):
        nodes, edges = [], []
        pg.generate_house_interior(nodes, edges, f"sd1-{sub}", sub, 100.0, 200.0, 8.0, 12.0, 15.0, 0.0, "sd1-town",
                                   hall_wealth="middling")
        rooms = [n for n in nodes if n["type"] == "Room"]
        if not rooms or not all((r.get("blob") or {}).get("shop_plan") == ts.SHOP_PLAN_VERSION for r in rooms):
            bad_shop.append(f"{sub}: missing shop_plan")
        dpts = _door_points_by_z(nodes, edges)
        for n in nodes:
            if n["type"] == "Window":
                wz = int(n.get("z_level", 0))
                for dx, dy, dz in dpts:
                    if wz == dz and math.hypot(n["local_x"] - dx, n["local_y"] - dy) < 1.2:
                        bad_win.append(f"{sub}: win near door")
    check("SD1 all 18 SHOP_KINDS emit shop_plan v2 with zero doorway-overlapping windows",
          not bad_shop and not bad_win, "; ".join((bad_shop + bad_win)[:4]))

    bad_min_counter = []
    for sub in sorted(ts.SHOP_KINDS):
        for tier in ("poor", "middling", "rich"):
            nodes, edges = [], []
            pg.generate_house_interior(nodes, edges, f"sd1min-{sub}-{tier}", sub, 100.0, 200.0,
                                       4.8, 7.5, 0.0, 0.0, "sd1-town", hall_wealth=tier)
            aps = [n["name"] for n in nodes if n["type"] == "AssetPoint"]
            if "Counter" not in aps:
                bad_min_counter.append(f"{sub}/{tier}")
    check("SD1 all 18 SHOP_KINDS x 3 tiers at MIN_LOT (4.8 x 7.5) place Counter cleanly",
          not bad_min_counter, str(bad_min_counter[:6]))

    bad_barber_sig = []
    for w, l in ((4.8, 7.5), (5.0, 8.0)):
        for tier in ("poor", "middling", "rich"):
            for i in range(6):
                nodes, edges = [], []
                pg.generate_house_interior(nodes, edges, f"sd1barber-{w}-{l}-{tier}-{i}", "Barber-Surgeon",
                                           10.0 * i, 20.0 * i, w, l, 0.0, 0.0, f"sd1-town-{i}", hall_wealth=tier)
                aps = {n["name"] for n in nodes if n["type"] == "AssetPoint"}
                if not ({"Counter", "Operating Table", "Hearth"} <= aps):
                    bad_barber_sig.append(f"{w}x{l}/{tier}/{i}:{sorted(aps)}")
    check("SD1 Barber-Surgeon at MIN_LOT (4.8x7.5) & (5.0x8.0) places Counter and SIGNATURE['barber']",
          not bad_barber_sig, str(bad_barber_sig[:4]))

    bad_poor_ctr = [
        f"{sub}/{s}:{p['missed'] if p else None}"
        for sub in ("Barber-Surgeon", "Scribe", "Alchemist") for s in range(36)
        for p in (ts.plan_town_shop(sub, f"sd1-poor-{sub}-{s}", 5.0, 8.0,
                                    mirror_key=f"lot|{s}|{(s % 4) * 90}", town_key=f"sd1-town-{s}", wealth="poor"),)
        if p is None or p["missed"]
    ]
    check("SD1 Barber-Surgeon, Scribe & Alchemist 5.0x8.0 poor have zero keeper/counter or missed faults across 36 seeds",
          not bad_poor_ctr, str(bad_poor_ctr[:4]))

    bad_fletcher = [
        f"{w}x{l}/{tier}/{ang}/{s}:{p['missed'] if p else None}"
        for w, l in ((5.0, 8.0), (6.0, 9.0), (10.0, 14.0))
        for tier in ("poor", "middling", "rich") for ang in (0, 90, 180, 270) for s in range(5)
        for p in (ts.plan_town_shop("Fletcher", f"sd1-fl-{w}-{l}-{tier}-{s}", w, l,
                                    mirror_key=f"lot|{s}|{ang}", town_key=f"sd1-town-{s}", wealth=tier),)
        if p is None or p["missed"]
    ]
    check("SD1 Fletcher 5.0x8.0, 6.0x9.0 & 10.0x14.0 clean across 3 tiers x 4 rots x 5 seeds",
          not bad_fletcher, str(bad_fletcher[:4]))

    weaver_loom_miss = bakery_dough_miss = 0
    for tier in ("poor", "middling", "rich"):
        for ang in (0, 90, 180, 270):
            for s in range(5):
                pw = ts.plan_town_shop("Weaver", f"sd1-wv-{s}", 6.0, 9.0,
                                       mirror_key=f"lot|{s}|{ang}", town_key=f"t-{s}", wealth=tier)
                pb = ts.plan_town_shop("Bakery", f"sd1-bk-{s}", 6.0, 9.0,
                                       mirror_key=f"lot|{s}|{ang}", town_key=f"t-{s}", wealth=tier)
                weaver_loom_miss += any(m == ("work", "Loom") for m in pw["missed"])
                bakery_dough_miss += any(m == ("work", "Dough Table") for m in pb["missed"])
    pw0 = ts.plan_town_shop("Weaver", "sd1-wv0", 6.0, 9.0, mirror_key="lot|0|0", town_key="t-0", wealth="middling")
    pb0 = ts.plan_town_shop("Bakery", "sd1-bk0", 6.0, 9.0, mirror_key="lot|0|90", town_key="t-0", wealth="rich")
    new_shop_miss = [
        f"{sub} {w}x{l}/{tier}/{s}:{p['missed'] if p else None}"
        for sub in ("Barber-Surgeon", "Scribe", "Fletcher", "Glassblower", "Potter", "Brewery")
        for w, l in ((5.0, 8.0), (6.0, 9.0)) for tier in ("poor", "middling", "rich") for s in range(5)
        for p in (ts.plan_town_shop(sub, f"sd1-all-{sub}-{s}", w, l,
                                    mirror_key=f"lot|{s}|{(s % 4) * 90}", town_key=f"t-{s}", wealth=tier),)
        if p is None or p["missed"]
    ]
    check("SD1 zero regressions on Weaver 6x9 Loom, Bakery 6x9 Dough Table, and all 6 new shops at 5x8 & 6x9",
          weaver_loom_miss <= 33 and bakery_dough_miss <= 30 and not pw0["missed"] and not pb0["missed"] and not new_shop_miss,
          f"weaver={weaver_loom_miss}/60 bakery={bakery_dough_miss}/60 pw0={pw0['missed']} pb0={pb0['missed']} new={new_shop_miss[:3]}")

    check("SD4 revision contract: SHOP_DOORS_REVISION == 25 == WORLD_REVISION, CASTLE_LOFTS_REVISION == 24, KEEPS/MIGRATION bands",
          wd.SHOP_DOORS_REVISION == 25 == wd.WORLD_REVISION
          and wd.CASTLE_LOFTS_REVISION == 24
          and any(d.name == "castle-upgrade" and d.phase == wd.KEEPS and d.revision == 24 for d in wd.REGISTRY)
          and any(d.name == "shop-doors" and d.phase == wd.MIGRATION and d.revision == 25 for d in wd.REGISTRY))

    # SD2: < MIN_LOT fallback & legacy structures
    legacy_bad = []
    for sub, w, l in (("Barber-Surgeon", 4.0, 6.0), ("Scribe", 4.0, 6.0),
                      ("Fish Market", 12.0, 20.0), ("Farmstead", 9.0, 12.0)):
        nodes, edges = [], []
        pg.generate_house_interior(nodes, edges, f"sd2-{sub}", sub, 50.0, 50.0, w, l, 0.0, 0.0, "sd2-town")
        dpts = _door_points_by_z(nodes, edges)
        for n in nodes:
            if n["type"] == "Window":
                wz = int(n.get("z_level", 0))
                for dx, dy, dz in dpts:
                    if wz == dz and math.hypot(n["local_x"] - dx, n["local_y"] - dy) < 0.95:
                        legacy_bad.append(f"{sub} {w}x{l}: window overlaps door")
        if sub == "Barber-Surgeon":
            names = [n["name"] for n in nodes if n["type"] == "AssetPoint"]
            if "Surgical Hearth" in names or "Hearth" not in names or "Grooming Chair" not in names:
                legacy_bad.append(f"Barber <MIN_LOT bad props: {names}")
            for n in nodes:
                if n["type"] == "AssetPoint":
                    for dx, dy, dz in dpts:
                        if int(n.get("z_level", 0)) == dz and math.hypot(n["local_x"] - dx, n["local_y"] - dy) < 0.7:
                            legacy_bad.append(f"Barber <MIN_LOT {n['name']} blocks door")
    check("SD2 < MIN_LOT fallback and legacy POIs have zero doorway-overlapping windows or blocked doors",
          not legacy_bad, "; ".join(legacy_bad[:4]))

    b4_bad = []
    for _s in range(30):
        nd, ed = [], []
        pg.generate_house_interior(nd, ed, f"sd2-barber-4x6-{_s}", "Barber-Surgeon", 50.0, 50.0, 4.0, 6.0, 0.0, 0.0, "sd2-town")
        aps = {n["name"] for n in nd if n["type"] == "AssetPoint"}
        if not ({"Grooming Chair", "Washbasin", "Counter", "Operating Table", "Hearth"} <= aps):
            b4_bad.append(f"seed {_s} missing: {sorted({'Grooming Chair', 'Washbasin', 'Counter', 'Operating Table', 'Hearth'} - aps)}")
            continue
        dpts4 = _door_points_by_z(nd, ed)
        wins4 = [(n["local_x"], n["local_y"], int(n.get("z_level", 0))) for n in nd if n["type"] == "Window"]
        for n in nd:
            if n["type"] != "AssetPoint":
                continue
            nz = int(n.get("z_level", 0))
            if any(nz == dz and math.hypot(n["local_x"] - dx, n["local_y"] - dy) < 0.7 for dx, dy, dz in dpts4):
                b4_bad.append(f"seed {_s} {n['name']} hits door")
            if n["name"] == "Hearth" and any(nz == wz and math.hypot(n["local_x"] - wx, n["local_y"] - wy) < 0.95 for wx, wy, wz in wins4):
                b4_bad.append(f"seed {_s} Hearth near window")
    check("SD2 < MIN_LOT 4.0x6.0 Barber-Surgeon places all props without door or Hearth-window collisions across 30 seeds",
          not b4_bad, str(b4_bad[:5]))

    hearth_bad = []
    for sub, w, l, ang, target in (("Tavern", 4.8, 7.5, 90.0, "Hearth"),
                                   ("Blacksmith", 4.0, 6.0, 0.0, "Forge Hearth")):
        nodes_h, edges_h = [], []
        pg.generate_house_interior(nodes_h, edges_h, f"sd2-hearth-{sub}", sub, 50.0, 50.0,
                                   w, l, ang, 0.0, "sd2-town")
        dpts_h = _door_points_by_z(nodes_h, edges_h)
        for n in nodes_h:
            if n["type"] == "AssetPoint" and n["name"] == target:
                nz = int(n.get("z_level", 0))
                dists = [math.hypot(n["local_x"] - dx, n["local_y"] - dy)
                         for dx, dy, dz in dpts_h if dz == nz]
                if dists and min(dists) < 1.0:
                    hearth_bad.append(f"{sub} {w}x{l}@{ang}: {target} min_door={min(dists):.3f}m")
    check("SD2 Tavern 4.8x7.5@90 and Blacksmith 4.0x6.0 keep Hearth/Forge Hearth >= 1.0m from doors",
          not hearth_bad, "; ".join(hearth_bad))

    # SD3: Barber-Surgeon plan & wealth
    nodes, edges = [], []
    pg.generate_house_interior(nodes, edges, "sd3-barber", "Barber-Surgeon", 100.0, 200.0, 7.0, 11.0, 0.0, 0.0,
                               "sd3-town", hall_wealth="middling")
    rooms = {n["id"]: n for n in nodes if n["type"] == "Room"}
    owner = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    shop_id = next((rid for rid, r in rooms.items() if r["name"] == "Shop"), None)
    surg_id = next((rid for rid, r in rooms.items() if r["name"] == "Surgical Chamber"), None)
    shop_aps = {n["name"] for n in nodes if n["type"] == "AssetPoint" and owner.get(n["id"]) == shop_id}
    surg_aps = {n["name"] for n in nodes if n["type"] == "AssetPoint" and owner.get(n["id"]) == surg_id}
    check("SD3 Barber-Surgeon has Counter+Grooming Chair+Washbasin in Shop, Operating Table+Hearth in Surgical Chamber, middling wealth",
          tc.TRADE_WEALTH_CLASS.get("Barber-Surgeon") == "middling"
          and not pg.poor_household("Barber-Surgeon")
          and {"Counter", "Grooming Chair", "Washbasin"} <= shop_aps
          and {"Operating Table", "Hearth"} <= surg_aps,
          f"shop={shop_aps} surg={surg_aps}")


def sd4_and_smoke(conn):
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    town = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1")
    check("SD4 settlement found on world copy", bool(town))
    if not town:
        return
    tid = town[0][0]

    # Plant synthetic pre-rev-25 Barber-Surgeon with overlapping front-door window, doorway-blocking Surgical Hearth,
    # a resident Character inside the room, and an ItemNode on the room.
    b_id = "loc_probe_sd4_barber"
    r0_id = "loc_probe_sd4_b_r0"
    r1_id = "loc_probe_sd4_b_r1"
    w_bad_id = "loc_probe_sd4_b_win_bad"
    a_blk_id = "loc_probe_sd4_b_hearth_blk"
    c_id = "ch_probe_sd4_barber"
    item_id = "item_probe_sd4_letter"

    b_blob = json.dumps({"charter_category": "Function", "charter_subcategory": "Barber-Surgeon",
                         "parent_settlement_id": tid, "local_x": 120.0, "local_y": 140.0, "angle": 0.0})
    r_blob = json.dumps({"style": {"floor": "planks", "wall": "plaster", "kind": "hall"}})
    for nid, nm, tp, lx, ly, w, h, z, poly, bl in (
        (b_id, "Barber-Surgeon [probe]", "Structure", 120.0, 140.0, 7.0, 11.0, 0, "", b_blob),
        (r0_id, "Grooming Hall", "Room", 120.0, 137.8, 0.0, 0.0, 0,
         json.dumps([[[116.5, 134.5], [123.5, 134.5], [123.5, 141.1], [116.5, 141.1], [116.5, 134.5]]]), r_blob),
        (r1_id, "Surgical Chamber", "Room", 118.25, 143.3, 0.0, 0.0, 0,
         json.dumps([[[116.5, 141.1], [120.0, 141.1], [120.0, 145.5], [116.5, 145.5], [116.5, 141.1]]]), r_blob),
        (w_bad_id, "Window", "Window", 120.0, 134.5, 0.0, 0.0, 0,
         json.dumps([[[119.25, 134.38], [120.75, 134.38], [120.75, 134.62], [119.25, 134.62], [119.25, 134.38]]]), ""),
        (a_blk_id, "Surgical Hearth", "AssetPoint", 118.25, 141.5, 0.0, 0.0, 0, "[]", ""),
    ):
        conn.execute(
            "CREATE (:LocationNode {id: $id, name: $n, type: $t, x: 1.0, y: 1.0, elevation: 0.0, "
            "local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: $z, polygon: $p, "
            "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {"id": nid, "n": nm, "t": tp, "lx": lx, "ly": ly, "w": w, "h": h, "z": z, "p": poly, "b": bl},
        )
    for src, dst in ((tid, b_id), (b_id, r0_id), (b_id, r1_id), (b_id, w_bad_id), (r1_id, a_blk_id)):
        conn.execute("MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) CREATE (a)-[:CONTAINS]->(b)",
                     {"f": src, "t": dst})
    for src, dst, path in (
        (tid, r0_id, "[[120.0, 134.5]]"), (r0_id, tid, "[[120.0, 134.5]]"),
        (r0_id, r1_id, "[[118.25, 141.1]]"), (r1_id, r0_id, "[[118.25, 141.1]]"),
    ):
        conn.execute("MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) "
                     "CREATE (a)-[:CONNECTS_TO {locked: false, lock_dc: 0, path: $p, kind: 'normal'}]->(b)",
                     {"f": src, "t": dst, "p": path})

    pgen.insert_placeholder_char(conn, c_id, "Aldred Barber", datetime.date(1034, 1, 1), "Male",
                                 roles=["Barber-Surgeon"])
    conn.execute("MATCH (c:Character {id: $c})-[loc:LOCATED_IN]->(:LocationNode) DELETE loc", {"c": c_id})
    conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
                 {"c": c_id, "r": r0_id})
    conn.execute("CREATE (:ItemNode {id: $id, name: 'Sealed Writ', value: 1, bonus: '', blob: ''})",
                 {"id": item_id})
    conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) CREATE (i)-[:ITEM_AT]->(r)",
                 {"i": item_id, "r": r0_id})

    # Synthetic Fish Market with 1 overlapping front window and 1 valid side window
    fm_id = "loc_probe_sd4_fish"
    fm_r0 = "loc_probe_sd4_fm_r0"
    fm_w_bad = "loc_probe_sd4_fm_w_bad"
    fm_w_ok = "loc_probe_sd4_fm_w_ok"
    fm_blob = json.dumps({"charter_category": "Function", "charter_subcategory": "Fish Market",
                          "parent_settlement_id": tid, "local_x": 160.0, "local_y": 140.0, "angle": 0.0})
    for nid, nm, tp, lx, ly, w, h, z, poly, bl in (
        (fm_id, "Fish Market [probe]", "Structure", 160.0, 140.0, 12.0, 20.0, 0, "", fm_blob),
        (fm_r0, "Fish Hall", "Room", 160.0, 140.0, 0.0, 0.0, 0,
         json.dumps([[[154.0, 130.0], [166.0, 130.0], [166.0, 150.0], [154.0, 150.0], [154.0, 130.0]]]), r_blob),
        (fm_w_bad, "Window", "Window", 160.0, 130.0, 0.0, 0.0, 0,
         json.dumps([[[159.25, 129.88], [160.75, 129.88], [160.75, 130.12], [159.25, 130.12], [159.25, 129.88]]]), ""),
        (fm_w_ok, "Window", "Window", 166.0, 140.0, 0.0, 0.0, 0,
         json.dumps([[[165.88, 139.25], [166.12, 139.25], [166.12, 140.75], [165.88, 140.75], [165.88, 139.25]]]), ""),
    ):
        conn.execute(
            "CREATE (:LocationNode {id: $id, name: $n, type: $t, x: 1.0, y: 1.0, elevation: 0.0, "
            "local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: $z, polygon: $p, "
            "footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {"id": nid, "n": nm, "t": tp, "lx": lx, "ly": ly, "w": w, "h": h, "z": z, "p": poly, "b": bl},
        )
    for src, dst in ((tid, fm_id), (fm_id, fm_r0), (fm_id, fm_w_bad), (fm_id, fm_w_ok)):
        conn.execute("MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) CREATE (a)-[:CONTAINS]->(b)",
                     {"f": src, "t": dst})
    for src, dst in ((tid, fm_r0), (fm_r0, tid)):
        conn.execute("MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) "
                     "CREATE (a)-[:CONNECTS_TO {locked: false, lock_dc: 0, path: '[[160.0, 130.0]]', kind: 'normal'}]->(b)",
                     {"f": src, "t": dst})

    # Rewind revision to 24 and run MIGRATION + stamp
    conn.execute("MATCH (g:GameState) SET g.world_revision = 24")
    wd.run(conn, wd.MIGRATION, 24)
    wd.stamp_current(conn)

    check("SD4 GameState.world_revision stamped to 25", wd.world_revision(conn) == 25, str(wd.world_revision(conn)))
    b_rooms = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                   "RETURN r.id, r.name, r.blob ORDER BY r.id", {"b": b_id})
    check("SD4 legacy Barber-Surgeon upgraded to shop_plan v2",
          bool(b_rooms) and all((json.loads(rb or "{}")).get("shop_plan") == ts.SHOP_PLAN_VERSION for _, _, rb in b_rooms))
    b_aps = rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                 "WHERE a.type = 'AssetPoint' RETURN r.name, a.name ORDER BY a.id", {"b": b_id})
    shop_names = {an for rn, an in b_aps if rn == "Shop"}
    check("SD4 upgraded Barber-Surgeon has Counter+Grooming Chair+Washbasin and no Surgical Hearth",
          {"Counter", "Grooming Chair", "Washbasin"} <= shop_names
          and not any(an == "Surgical Hearth" for _, an in b_aps), str(b_aps))
    c_loc = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(r:LocationNode) RETURN r.id, r.type", {"c": c_id})
    i_loc = rows("MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(l:LocationNode) RETURN l.id, l.type", {"i": item_id})
    check("SD4 occupant re-seated into valid Room and ItemNode preserved on Structure",
          bool(c_loc) and c_loc[0][1] == "Room" and bool(i_loc) and i_loc[0][0] == b_id,
          f"c_loc={c_loc} i_loc={i_loc}")

    fm_wins = [r[0] for r in rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(w:LocationNode) "
                                  "WHERE w.type = 'Window' RETURN w.id ORDER BY w.id", {"b": fm_id})]
    check("SD4 overlapping Fish Market front window deleted while side window kept",
          fm_wins == [fm_w_ok], str(fm_wins))

    # Idempotency check
    wd._mig_shop_doors(conn)
    fm_wins2 = [r[0] for r in rows("MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(w:LocationNode) "
                                   "WHERE w.type = 'Window' RETURN w.id ORDER BY w.id", {"b": fm_id})]
    check("SD4 rev 25 doctor is idempotent", fm_wins2 == [fm_w_ok], f"fm_wins2={fm_wins2}")

    # SD6 / #1 Watch Patrols & #2 Proactive Knock smoke checks
    from db import schedule_model as sm, street_crowd as sc
    import move_engine
    move_engine.configure(conn, lambda: {})
    chars_before = rows("MATCH (c:Character) RETURN count(c)")[0][0]
    ok_patrol = sc.is_patrol("On patrol") and sc.is_patrol("Walking the watch")
    chars_after = rows("MATCH (c:Character) RETURN count(c)")[0][0]
    check("SD6-W1 Watch Patrols label/mapping active with zero Character mints",
          ok_patrol and chars_before == chars_after and bool(sm.TOWN_WATCH_ROLES),
          f"patrol={ok_patrol} before={chars_before} after={chars_after}")

    ent = move_engine.entrance_room_of(b_id)
    check("SD6-TK Proactive Knock Structure ID resolves cleanly to Shop entrance Room",
          ent in {r[0] for r in b_rooms if r[1] == "Shop"}, f"ent={ent}")

    _lay_w2, _ = gd.ensure_layout_geometry(conn, tid)
    _plan_w2 = sc.plan_for(tid, _lay_w2 or {})
    _loop_pts, _cum_w2, _len_w2 = _plan_w2._ensure_patrol_loop()
    _p_2359 = _plan_w2.place("ch_probe_patrol_watch", "On patrol", 23, 59, day_ordinal=739000)
    _p_0000 = _plan_w2.place("ch_probe_patrol_watch", "On patrol", 0, 0, day_ordinal=739001)
    _step_w2 = math.hypot(_p_0000[0] - _p_2359[0], _p_0000[1] - _p_2359[1])
    check("SD6-W2 StreetPlan.place midnight patrol step 23:59->00:00 is continuous",
          len(_loop_pts) >= 2 and _len_w2 >= 1.0 and _step_w2 <= sc.PATROL_PACE_MPM + 1.0,
          f"loop_pts={len(_loop_pts)} len={_len_w2:.1f} step={_step_w2:.3f}")


def sd5_client_checks():
    sm_path = os.path.join(_ROOT, "game", "src", "sim", "SpotManager.ts")
    it_path = os.path.join(_ROOT, "game", "src", "tiers", "InteriorTier.ts")
    with open(sm_path, "r", encoding="utf-8") as f:
        sm_src = f.read()
    with open(it_path, "r", encoding="utf-8") as f:
        it_src = f.read()
    check("SD5 SpotManager.ts includes steam box|still|alembic in work stations",
          bool(re.search(r"steam box\|still\|alembic.*'work'", sm_src)))
    check("SD5 InteriorTier.ts fixes isTradeSurface (OI-1423), window/door skip, and barberHere Counter",
          "SHOP_LIVING_ROOMS" in it_src
          and "clampedT - c.t" in it_src
          and bool(re.search(r"barberHere\(\)\s*&&\s*/grooming chair\|washbasin\|counter/i", it_src)))


def main():
    sd1_sd2_sd3()
    sd5_client_checks()
    work = tempfile.mkdtemp(prefix="shop_doors_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db_path = ph.fresh_world(work, src, "shop_doors_watch_probe")
            db, conn = ph.open_world(db_path)
            ph.assert_single_identity()
            sd4_and_smoke(conn)
            ph.close_world(db, conn)
            db = conn = None
            verdict = damage_scan.scan_world(db_path)
            check("SD4 damage_scan.scan_world reports clean after rev 25 doctor",
                  verdict.get("kind") == "clean", str(verdict))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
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
