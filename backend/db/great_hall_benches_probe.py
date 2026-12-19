"""great_hall_benches_probe.py — Bug 2 regression guard (facing-aware seat tuck,
coherent 2-rank Great Hall placement, idempotent runtime doctor).
Run: backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe great_hall_benches_probe
"""
import json, os, sys, uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""), flush=True)


import main  # noqa: E402
from db import castle_plan as cp, pose_book, pose_store, room_catalog as rc, world_doctors as wd  # noqa: E402

conn = main.conn


def q_rows(q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out


# 1. room_catalog.pair_allowance: facing-aware seat-board tuck
tbl = rc.footprint("Refectory Table", 0.0, 0.0, (0.0, 1.0))
bench_away = rc.footprint("Bench", 0.0, 0.52, (0.0, 1.0))
bench_toward = rc.footprint("Bench", 0.0, 0.52, (0.0, -1.0))
check("pair_allowance.bench_facing_away_no_tuck", rc.pair_allowance(bench_away, tbl) == rc.FIT_TOL)
check("pair_allowance.bench_facing_away_symmetric", rc.pair_allowance(tbl, bench_away) == rc.FIT_TOL)
check("pair_allowance.bench_facing_toward_keeps_tuck", rc.pair_allowance(bench_toward, tbl) == rc._TUCK)
check("pair_allowance.chair_toward_keeps_tuck",
      rc.pair_allowance(rc.footprint("Chair", 0.0, 0.75, (0.0, -1.0)), tbl) == rc._TUCK)
check("pair_allowance.chair_unfaced_keeps_tuck",
      rc.pair_allowance(rc.footprint("Chair", 0.0, 0.75, None), tbl) == rc._TUCK)
check("pair_allowance.trundle_bed_keeps_tuck",
      rc.pair_allowance(rc.footprint("Trundle Bed", 0.0, 1.7, (0.0, 1.0)),
                        rc.footprint("Bed", 0.0, 0.0, (0.0, 1.0))) == rc._TUCK)


# 2. Synthetic Great Hall layouts (Briarcliff 20x10.24 w/ 5 N grand doors, tight 20.5x8.2, h_plan 22.2x9.0)
def _check_synth(tag, rect, doors_spec, expect_tables=None):
    x1, y1, x2, y2 = rect
    kos, avoid = [], []
    for side, pos, kind in doors_spec:
        cr, hw = {"normal": (1.3, 0.95), "grand": (2.0, 1.15), "portal": (2.5, 1.3)}[kind]
        px, py, nx, ny = {"N": (pos, y2, 0.0, -1.0), "S": (pos, y1, 0.0, 1.0), "E": (x2, pos, -1.0, 0.0)}[side]
        kos.append(rc.keepout_box(px, py, nx, ny, hw, cr))
        avoid.append((px, py, cr))
    emitted = []
    cp._furnish_fixed("great_hall", {"key": "great_hall", "kind": "great_hall", "rect": list(rect), "z": 0},
                      rect, 0, "gh", x2 - x1, y2 - y1, cp._MidDraws(),
                      lambda nm, x, y, _z, _r, facing=None: emitted.append((nm, x, y, facing)),
                      avoid=avoid, quiet=True, fit=rc.Fitter(rect, kos))
    ts = [rc.footprint(nm, x, y, fc) for nm, x, y, fc in emitted if nm == "Refectory Table"]
    bs = [rc.footprint(nm, x, y, fc) for nm, x, y, fc in emitted if nm == "Bench"]
    chs = [nm for nm, *_ in emitted if nm == "Chair"]
    bad_bt = [round(rc.penetration(b, t), 3) for b in bs for t in ts if rc.penetration(b, t) > rc.FIT_TOL]
    min_bg = min((-rc.penetration(bs[i], bs[j]) for i in range(len(bs)) for j in range(i + 1, len(bs))), default=9.0)
    check(f"synth.{tag}.table_bench_ratio", len(ts) >= 2 and len(bs) == 2 * len(ts), f"T={len(ts)} B={len(bs)}")
    check(f"synth.{tag}.zero_bench_in_table", not bad_bt, f"overlaps={bad_bt}")
    check(f"synth.{tag}.min_bench_aisle", min_bg >= rc.AISLE - 0.02, f"min_gap={min_bg:.3f}m")
    if expect_tables is not None:
        check(f"synth.{tag}.expected_tables_chairs", len(ts) == expect_tables and len(chs) == 2 * expect_tables,
              f"T={len(ts)} Ch={len(chs)}")


_check_synth("briarcliff", (-12.198, -7.697, 7.802, 2.543),
             [("N", -10.494, "grand"), ("N", -7.186, "grand"), ("N", -3.879, "grand"),
              ("N", 0.829, "grand"), ("N", 5.817, "grand"), ("S", -6.059, "grand"), ("E", 1.274, "normal")],
             expect_tables=6)
_check_synth("tight_8_2", (0.0, 0.0, 20.5, 8.2), [("N", 5.0, "grand"), ("N", 15.5, "grand")])
_check_synth("h_plan_9_0", (0.0, 0.0, 22.22, 9.0), [("N", 11.11, "grand")])


# 3. Runtime doctor registration, live-DB repair, pose cleanup, Law #10/#13 & idempotency
doc = next((d for d in wd.REGISTRY if d.name == "great-hall-benches"), None)
check("doctor.registered_runtime", doc is not None and doc.phase == wd.RUNTIME)

halls = q_rows(
    "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
    "WHERE f.type = 'Fortification' AND b.type = 'Structure' AND r.type = 'Room' "
    "AND r.blob CONTAINS 'great_hall' RETURN f.id, b.id, b.blob, r.id ORDER BY b.id, r.id")
target = halls[0] if halls else None
check("doctor.substrate_great_hall_found", target is not None, f"halls={len(halls)}")
if target:
    fid, kid, kblob0, rid = target

    def _assets():
        return [(a, n, float(x or 0.0), float(y or 0.0), int(z or 0), json.loads(bs or "{}")) for a, n, x, y, z, bs in q_rows(
            "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' "
            "RETURN a.id, a.name, a.local_x, a.local_y, a.z_level, a.blob ORDER BY a.id", {"r": rid})]

    check("doctor.clean_after_boot", not cp._hall_needs_bench_heal(_assets()))
    a0 = _assets()
    lights0 = sorted(a for a, n, *_ in a0 if n in rc._WALL_HUNG or n in rc.CEILING_HUNG)
    sleepers0 = sorted(r[0] for r in q_rows("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) RETURN c.id ORDER BY c.id", {"r": rid}))
    valet_id = f"loc_{uuid.uuid4()}"
    conn.execute("CREATE (a:LocationNode {id: $id, name: 'Straw Pallet', type: 'AssetPoint', x: 0.0, y: 0.0, elevation: 0.0, "
                 "local_x: 0.0, local_y: 0.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
                 "footprint: '', blob: '{\"valet\": true}', visual_buildings: '', visual_roads: ''})", {"id": valet_id})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)", {"r": rid, "a": valet_id})

    t0, b0 = next(x for x in a0 if x[1] == "Refectory Table"), next(x for x in a0 if x[1] == "Bench")
    conn.execute("MATCH (a:LocationNode {id: $a}) SET a.local_x = $lx, a.local_y = $ly, a.blob = $b",
                 {"a": b0[0], "lx": t0[2], "ly": t0[3] + 0.52, "b": json.dumps({"yaw": 0.0})})
    check("doctor.corrupted_detected", cp._hall_needs_bench_heal(_assets()))

    pose_book.ensure_column(conn)
    pose_store.ensure_column(conn)
    book = pose_book._load(conn)
    book["probe_gh_npc"] = {"station": f"{b0[0]}:a", "room": rid, "name": "Bench", "since": 1, "until": None}
    book["probe_other_npc"] = {"station": "other_bench:a", "room": "other_room", "name": "Bench", "since": 1, "until": None}
    pose_book._save(conn, book)
    poses = pose_store.load_poses(conn)
    poses["probe_gh_player"] = {"kind": "room", "ref": rid, "x": b0[2], "z": b0[3], "station": f"{b0[0]}:b"}
    poses["probe_standing_player"] = {"kind": "room", "ref": rid, "x": 1.0, "z": 1.0}
    pose_store.save_poses(conn, poses)

    h1, h2 = cp.heal_great_hall_benches(conn), cp.heal_great_hall_benches(conn)
    a1 = _assets()
    kblob1 = q_rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob ORDER BY b.id LIMIT 1", {"b": kid})[0][0]
    lights1 = sorted(a for a, n, *_ in a1 if n in rc._WALL_HUNG or n in rc.CEILING_HUNG)
    sleepers1 = sorted(r[0] for r in q_rows("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) RETURN c.id ORDER BY c.id", {"r": rid}))
    nulls = [(r[0], c) for r in q_rows(
        "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' "
        "RETURN a.id, a.name, a.type, a.polygon, a.footprint, a.blob, a.visual_buildings, a.visual_roads ORDER BY a.id", {"r": rid})
        for c, v in zip(("name", "type", "polygon", "footprint", "blob", "visual_buildings", "visual_roads"), r[1:]) if v is None]
    book1, poses1 = pose_book._load(conn), pose_store.load_poses(conn)
    ts1, bs1 = [a for a in a1 if a[1] == "Refectory Table"], [a for a in a1 if a[1] == "Bench"]

    check("doctor.healed_once_and_idempotent", h1 == 1 and h2 == 0, f"h1={h1} h2={h2}")
    check("doctor.healed_geometry_clean", not cp._hall_needs_bench_heal(a1) and len(bs1) == 2 * len(ts1), f"T={len(ts1)} B={len(bs1)}")
    check("doctor.preserves_lights_sleepers_valet_and_struct_blob",
          lights1 == lights0 and sleepers1 == sleepers0 and any(a[0] == valet_id for a in a1) and kblob1 == kblob0)
    check("doctor.clears_stale_poses_keeps_others",
          "probe_gh_npc" not in book1 and "probe_other_npc" in book1 and "probe_gh_player" not in poses1 and "probe_standing_player" in poses1)
    check("doctor.kuzu_law10_no_null_strings", not nulls, f"nulls={nulls[:3]}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
sys.exit(1 if FAILED else 0)
