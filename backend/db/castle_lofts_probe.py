"""CASTLE LOFTS probe (one castle, inside and out — Phase A1, logs/unify/PLAN_LOFTS.md A9/R11).

Over the castle fixture forts (db/castle_fixtures, planned on their ground) and a spread of
synthetic forts at every tier, each plan solved twice — with the loft pass (plan v12) and without
it (the v11 layout: the seed reads PLAN_SEED_VERSION 11):

  L1  every block the pass changed (lofted, or a stairhead risen with its shaft) agrees inside and
      out: its body top (keep_dims._body_top: a drum's parapet stands over it, R1) is level_y of
      its walk storey (a walk block) or of the storey over its top (a roofed one), and keep_dims
      grows nothing.
  L2  every other block — curtains, open roofs, blocks no stair reaches — keeps its v11 h exactly
      (the orchestrator 11-21: no trims in A1; they wait for A2 and the user's A/B).
  L3  every loft and every walk is reachable from the entrance within move_engine.ROOM_PATH_CAP.
  L4  every door joins two rooms of one storey (R3); every plan["stairs"] pair is two stacked
      stairs rooms one storey apart.
  L5  a loft is nobody's bed (no beds, no owners, never reserved, privacy 3) and emit_interior
      furnishes it with no bed asset (R6).
  L6  the open roofs (keep_dims.open_roof_rooms) are the v11 plan's, their blocks at their v11 h (R2).
  L7  every room of the v11 plan is in the v12 plan unchanged (a raised walk differs in z only),
      in the same order, the new rooms after them (R9); the seed is the v11 seed.
  L8  validate_plan and (grammar tiers) the grammar audit find nothing the v11 plan lacked.
  L9  the registries know the loft (R5-R10) and the catalog validates.
  L10 deterministic: the same fort solved twice is the same plan.
  L11 no two lofts of one keep share a name.
  M   a save from before (the runner's world copy only): the lord's keep stamped back to v11,
      the KEEPS doctor band (castle-upgrade, revision 24) re-emits it; everyone who stood in a
      room stands in the new entrance room alone, every bed held is held again.
  L0  the cases saw lofts and a raised walk (else the probe checked too little).

The plan checks are the pure plan path; M opens only SOVEREIGN_PROBE_SRC_DB (skipped without it).

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe castle_lofts_probe
"""
import collections
import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
if not WORK:
    import atexit
    import shutil
    WORK = tempfile.mkdtemp(prefix="castle_lofts_probe_")
    atexit.register(shutil.rmtree, WORK, True)      # run alone, its scratch goes with it
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)

from db import castle_fixtures as cfx  # noqa: E402
from db import castle_lofts as cl  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import keep_dims as kd  # noqa: E402
from db.castle_grammar import assemble  # noqa: E402

PASSED, FAILED = [], []
EPS = 1e-6


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    if not cond:
        print(f"FAIL {name}" + (f" -- {detail}" if detail else ""))


REAL = cl.loft_pass


def solve(fid, tier, env, src, lofts=True):
    cl.loft_pass = REAL if lofts else (lambda plan, **k: {})
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return cp.solve_plan(fid, cp.synthetic_manifest(tier), {}, envelope=env, site_src=src)
    finally:
        cl.loft_pass = REAL


FX = cfx.load()
CASES = [(f["id"], int(f["setting"]["tier"]), dict(f["envelope"]), {"setting": f["setting"], "joint": f["town_joint"]})
         for f in FX["forts"][:: max(1, len(FX["forts"]) // 14)][:14]]
CASES += [(f"lofts_{t}_{k}", t, None, None) for t in (1, 2, 3, 4, 5) for k in range(3)]
seen = collections.Counter()

for fid, tier, env, src in CASES:
    tag = f"{fid[:12]}/t{tier}"
    p0 = solve(fid, tier, env, src, lofts=False)
    p1 = solve(fid, tier, env, src)
    seen[f"t{tier} {p1.get('archetype') or '?'}"] += 1
    seen["plans"] += 1
    rooms_of = kd.assign_rooms(p1)
    open1 = kd.open_roof_rooms(p1, rooms_of)
    level_y, _g = kd.storey_heights(p1, open1)
    by = {r["key"]: r for r in p1["rooms"]}
    lofts = [r for r in p1["rooms"] if r["kind"] == "loft"]
    seen["lofts"] += len(lofts)

    # L1 / L2: a block the pass changed (its top storey rose: lofted, or a stairhead risen with its
    # shaft) agrees inside and out; every other block, curtains included, is at its v11 h
    dims = kd.keep_dims(p1)
    tops0 = cl._tops(kd.assign_rooms(p0))
    for i, b in enumerate(p1["massing"]):
        rs = rooms_of.get(i) or []
        t = max((r["z"] for r, _k in rs), default=None)
        if t is None or t == tops0.get(i):
            seen["blocks as is"] += 1
            check(f"L2 {tag} b{i} ({b.get('kind')}) left at its v11 h", b["h"] == p0["massing"][i]["h"],
                  f"{b['h']} vs {p0['massing'][i]['h']}")
            continue
        walk = any(k in kd.WALK_KINDS and r["z"] == t for r, k in rs)
        want = level_y(t) if walk else level_y(t + 1)
        if (tops0.get(i) is not None and b["h"] == p0["massing"][i]["h"] and all(r["kind"] == "stairs" for r, _k in rs if r["z"] > tops0[i])
                and want <= kd._body_top(b) + kd.EPS):
            seen["neighbours holding a risen shaft"] += 1     # R3: a stair tower's shaft rose within its own top
            continue
        seen["blocks lofted or risen"] += 1
        seen["raised blocks"] += walk
        check(f"L1 {tag} b{i} ({b.get('kind')}) body top == its {'walk' if walk else 'deck'}",
              b.get("kind") != "wall" and abs(kd._body_top(b) - want) < 1e-3, f"{kd._body_top(b):.3f} vs {want:.3f}")
        check(f"L1 {tag} b{i} keep_dims grows nothing", not dims["blocks"][i]["grown"])

    # L3
    dist = cl._hops(p1)
    try:
        import move_engine
        cap = move_engine.ROOM_PATH_CAP
    except Exception:
        cap = cl.ROOM_PATH_CAP
    for r in p1["rooms"]:
        if r["kind"] in ("loft", "battlements"):
            check(f"L3 {tag} {r['key']} within {cap} rooms of the entrance", dist.get(r["key"], 999) <= cap,
                  str(dist.get(r["key"])))

    # L4
    for d in p1["doors"]:
        if d["a"] in by and d["b"] in by:
            check(f"L4 {tag} door {d['a']}-{d['b']} on one storey", by[d["a"]]["z"] == by[d["b"]]["z"])
    for a, b in p1["stairs"]:
        ra, rb = by.get(a), by.get(b)
        check(f"L4 {tag} stairs {a}-{b} stacked one storey apart",
              ra is not None and rb is not None and abs(ra["z"] - rb["z"]) == 1
              and (ra["kind"] == rb["kind"] == "stairs" or not assemble.handles(tier))
              and all(abs(float(x) - float(y)) < 0.011 for x, y in zip(ra["rect"], rb["rect"])))

    # L5
    nodes, edges = [], []
    with contextlib.redirect_stdout(io.StringIO()):
        cp.emit_interior(p1, nodes, edges, "probe_keep", 0.0, 0.0, 0.0, 0.0, "probe_fort")
    loft_ids = {n["id"] for n in nodes if n["type"] == "Room" and n["blob"].get("room_role") == "loft"}
    names = {n["id"]: n["name"] for n in nodes}
    in_loft = [names[e["to"]] for e in edges if e["type"] == "CONTAINS" and e["from"] in loft_ids]
    seen["loft pieces"] += len(in_loft)
    for r in lofts:
        check(f"L5 {tag} {r['key']} nobody's bed",
              not r["beds"] and not r["owner_cids"] and not r["reserved"] and r["privacy"] == 3)
    bad = [nm for nm in in_loft if nm in cp.BED_ASSET_CAPACITY or nm == "Cradle"]
    check(f"L5 {tag} no bed stands in a loft", not bad, str(bad[:4]))

    # L6
    open0 = kd.open_roof_rooms(p0)
    check(f"L6 {tag} the open roofs are v11's", open1 == open0, f"{sorted(open1)} vs {sorted(open0)}")
    for k, i in open1.items():
        check(f"L6 {tag} open-roof b{i} keeps its h", p1["massing"][i]["h"] == p0["massing"][i]["h"])

    # L7
    old = [r["key"] for r in p0["rooms"]]
    check(f"L7 {tag} the v11 rooms first, in order", [r["key"] for r in p1["rooms"][:len(old)]] == old)
    raised = 0
    for r0, r1 in zip(p0["rooms"], p1["rooms"]):
        if r0["z"] != r1["z"]:
            raised += 1
            check(f"L7 {tag} {r0['key']} only a walk rises", r0["kind"] == "battlements" and r1["z"] > r0["z"])
        same = json.dumps({**r0, "z": 0}, sort_keys=True) == json.dumps({**r1, "z": 0}, sort_keys=True)
        check(f"L7 {tag} {r0['key']} unchanged", same)
    seen["raised walks"] += raised
    check(f"L7 {tag} the v11 seed", p1["seed"] == p0["seed"] and p1["version"] == cp.PLAN_VERSION == 12)

    # L8
    def issues(p):
        out = set(cp.validate_plan(p))
        if assemble.handles(tier):
            out |= set(assemble.audit(p))
        return out
    new = issues(p1) - issues(p0)
    check(f"L8 {tag} no new plan problem", not new, str(sorted(new)[:3]))

    # L11 (fix round L8): no two lofts of one keep share a name
    nm = [r["name"] for r in lofts]
    check(f"L11 {tag} every loft has its own name", len(nm) == len(set(nm)), str(sorted(nm)[:6]))

    # L10
    again = solve(fid, tier, env, src)
    check(f"L10 {tag} deterministic", json.dumps(again, sort_keys=True) == json.dumps(p1, sort_keys=True))

# L9
from db import door_locks, light_state, noble_lodging, npc_scene  # noqa: E402
from db import castle_windows, castle_tier, drama_engine  # noqa: E402
from db.castle_grammar import catalog, strips  # noqa: E402
check("L9 loft is never barred", "loft" in door_locks.NO_BAR_ROLES)
check("L9 loft is dim both ways", cp.light_class("loft") == light_state.schedule_class("loft") == "none")
check("L9 loft takes slits", "loft" in castle_windows.SLIT_ROOMS)
check("L9 loft is a known role", "loft" in castle_tier.ROOM_ROLES)
check("L9 loft is narrow-exempt", "loft" in strips.NARROW_EXEMPT and "loft" in strips.ASPECT_EXEMPT)
check("L9 loft is no noble's lodging", "loft" in noble_lodging._FORBIDDEN_ROLES)
check("L9 loft is a private place", "loft" in npc_scene._PRIVATE_EXTRA_ROLES)
check("L9 trysts and plots may meet in a loft",
      all("loft" in drama_engine.TEMPLATES[k]["rooms"] for k in ("tryst", "plot_brood", "plot_procure")))
_cat = [m for m in catalog.validate_catalog() if "loft" in m.lower()]    # ('bay' has its own, older complaint)
check("L9 the catalog takes the loft", "loft" in catalog.ROOM_CATALOG and not _cat, str(_cat[:3]))
check("L9 the seed version stays 11", cp.PLAN_SEED_VERSION == 11)

# M (fix round L1-L3, L14): a save from before the lofts, booted after them. On the runner's world
# copy ONLY (never the live world): the lord's keep stamped back to plan v11 and the world to the
# revision before, the KEEPS doctor band run as boot runs it; everyone who stood in a razed room
# stands in the new entrance room, nobody stands in two places, and every bed held is held again.
from db import world_doctors as wd  # noqa: E402
check("M castle-upgrade is the KEEPS band at the lofts revision",
      any(d.name == "castle-upgrade" and d.phase == wd.KEEPS and d.revision == wd.CASTLE_LOFTS_REVISION
          and wd.WORLD_REVISION >= wd.CASTLE_LOFTS_REVISION for d in wd.REGISTRY))
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
if not SRC_DB:
    print("  (M on a world: skipped - run through run_probes.py, which hands the probe a world copy)")
else:
    import kuzu  # noqa: E402

    def rows(q, p=None):
        res, out = conn.execute(q, p or {}), []
        while res.has_next():
            out.append(res.get_next())
        return out

    mdb = kuzu.Database(SRC_DB)
    conn = kuzu.Connection(mdb)
    got = rows("MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)<-[:CONTAINS]-(b:LocationNode)"
               "<-[:CONTAINS]-(f:LocationNode) WHERE 'Player' IN c.roles AND r.type = 'Room' "
               "AND f.type = 'Fortification' RETURN b.id, b.blob, f.id ORDER BY b.id LIMIT 1")
    check("M the lord wakes in a room of his keep on the booted copy", bool(got))
    if got:
        kid, kblob, fort = got[0]
        in_rooms = "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)<-[:CONTAINS]-(b:LocationNode {id: $k}) " \
                   "WHERE r.type = 'Room' RETURN c.id, r.id ORDER BY c.id"
        # the household in its beds, as a save taken at night has it: up to six anchored souls
        # stood in the rooms they sleep in (no tick has run on the copy to stand them up)
        for cid, rid in rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $k}), "
                             "(c)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(b) WHERE r.type = 'Room' "
                             "RETURN c.id, r.id ORDER BY c.id LIMIT 6", {"k": kid}):
            conn.execute("MATCH (c:Character {id: $c})-[l:LOCATED_IN]->(:LocationNode) DELETE l", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
                         {"c": cid, "r": rid})
        occ = dict(rows(in_rooms, {"k": kid}))
        anchored = [c for (c,) in rows("MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $k}) RETURN c.id",
                                       {"k": kid})]
        beds_q = "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(b:LocationNode {id: $k}) RETURN DISTINCT c.id"
        bedded = {c for (c,) in rows(beds_q, {"k": kid})} & (set(occ) | set(anchored))
        blob = json.loads(kblob)
        blob["castle_plan_version"] = 11
        conn.execute("MATCH (b:LocationNode {id: $k}) SET b.blob = $b", {"k": kid, "b": json.dumps(blob)})
        conn.execute("MATCH (g:GameState) SET g.world_revision = $r", {"r": wd.CASTLE_LOFTS_REVISION - 1})
        failed = []
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ran = wd.run(conn, wd.KEEPS, wd.world_revision(conn), failed=failed)
        check("M the KEEPS band ran castle-upgrade cleanly", [n for n, _s in ran] == ["castle-upgrade"] and not failed,
              f"{ran} {failed} {out.getvalue()[-300:]}")
        now_blob = json.loads(rows("MATCH (b:LocationNode {id: $k}) RETURN b.blob", {"k": kid})[0][0])
        check("M the keep is on plan v12, lodged again", now_blob.get("castle_plan_version") == cp.PLAN_VERSION
              and now_blob.get("noble_lodging_v") is not None, str({k: now_blob.get(k) for k in
                                                                   ("castle_plan_version", "noble_lodging_v")}))
        plan = cp.load_cached_plan(fort) or {}
        ent = {r for (r, b) in rows("MATCH (b:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
                                    "WHERE r.type = 'Room' RETURN r.id, r.blob", {"k": kid})
               if json.loads(b or "{}").get("plan_key") == (plan.get("entrance") or {}).get("room")}
        after = dict(rows(in_rooms, {"k": kid}))
        seen["migrated occupants"] += len(occ)
        seen["migrated beds"] += len(bedded)
        check("M people stood in the keep's rooms before the upgrade", len(occ) >= 2, str(len(occ)))
        for cid in sorted(occ):
            n_at = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": cid})
            check(f"M {cid[:14]} stands in one place, the new entrance room",
                  len(n_at) == 1 and after.get(cid) in ent, f"{n_at} {sorted(ent)}")
        rebedded = {c for (c,) in rows(beds_q, {"k": kid})}
        check("M every bed held before is held again", bedded <= rebedded and bool(bedded),
              f"{len(bedded - rebedded)} of {len(bedded)} lost")
    conn.close()
    mdb.close()

# L0
check("L0 the cases saw lofts, a raised walk and blocks to agree",
      seen["lofts"] > 0 and seen["raised walks"] > 0 and seen["blocks lofted or risen"] > 0, str(dict(seen)))
print("  seen: " + ", ".join(f"{k} {v}" for k, v in sorted(seen.items(), key=str) if v))
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
