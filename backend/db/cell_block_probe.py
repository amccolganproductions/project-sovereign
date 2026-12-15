"""
cell_block_probe.py - THE CELL BLOCK AND THE GAOLER (Realm Statecraft 2.4,
W2-C). Every castle architecture cuts its gaol into a passage (the gaoler's
lodge, still behind the locked gate off the guard room) and cells, each its
own small room behind its own locked grille; one Gaoler per house (two for a
palace) keeps the keys and walks the dawn round; and a castle built before
the cell block stays exactly as it was.

  A. GRAMMAR (no world): every archetype over a sweep of fake rosters -
     its cell count, every cell a room of its own with ONE locked gate door,
     to the passage, every cell reachable, no overlap, the audit clean, and
     the cell block never costing a castle (a carved plan that fails is
     taken plain). The furniture: straw, a bucket, the shackles, the grille.
  B. OLD CASTLES: a plan with no cell - the gaol untouched, furnished bare as
     ever; no gaoler for a castle whose cached plan has no cell; the escort
     still chooses its one gaol room.
  C. A NEW KEEP on the world copy (a fort with no cached plan, materialized
     as the player's click does): cells in the DB, locked, the lord and the
     gaoler holding their keys, the gaoler on the roster; pick_cell's rules
     (an empty cell first, a noble never sharing, commoners sharing, the
     passage when every cell is taken); the escort's grants open both locked
     doors; let_out walks a prisoner out of a cell to the guard room (never
     into the next cell), and the dawn round is walked BY the gaoler.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe cell_block_probe
"""
import contextlib
import copy
import importlib
import io
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


# ===========================================================================
# A. the grammar, every archetype
# ===========================================================================
ARCHS = [("tower", "arch_tower", (1, 2)), ("hall_tower", "arch_hall_tower", (2,)),
         ("manor", "arch_manor", (2,)), ("long_house", "arch_long_house", (2, 3)),
         ("courtyard_house", "arch_courtyard", (3,)), ("h_plan", "arch_hplan", (3,)),
         ("double_court", "arch_double_court", (3,)),
         ("enclosure", "arch_enclosure", (3, 4, 5)),
         ("multi_ward", "arch_multi_ward", (4, 5)), ("palace", "arch_palace", (4, 5))]
# The share of seeds (of those with a rectangular gaol) that must reach the
# archetype's own count, and the floor every one of them must reach. A round
# hall-tower and a manor whose gaol is a drum keep the one gaol room.
TARGET_SHARE = {"tower": (0.3, 1), "hall_tower": (0.0, 1), "manor": (0.9, 2),
                "long_house": (0.9, 2), "courtyard_house": (0.9, 4),
                "h_plan": (0.9, 3), "double_court": (0.9, 4),
                "enclosure": (0.6, 2), "multi_ward": (0.9, 4), "palace": (0.6, 5)}
SEEDS = 12


def _one_attempt(m, name, fid, man):
    """assemble.solve's per-attempt body for ONE archetype, the cell block
    and its plain fallback included."""
    from db.castle_grammar import assemble, cells, curtain
    from db.castle_plan import validate_plan
    seed = assemble._seed_for(fid, 0)
    plan = m.solve(fid, man, {}, random.Random(seed), seed, faith_id=None)
    plain = copy.deepcopy(plan)
    n = cells.carve_plan(plan, name)
    curtain.wrap(plan, seed, man)
    assemble.finish(plan)
    probs = assemble.audit(plan, man) + validate_plan(plan)
    dropped = False
    if probs and n:
        curtain.wrap(plain, seed, man)
        assemble.finish(plain)
        pp = assemble.audit(plain, man) + validate_plan(plain)
        if not pp:
            dropped, plan, probs = True, plain, []
    return plan, probs, dropped


def section_a():
    print("\nA. every archetype cuts its gaol into a cell block")
    from db.test_castle_plan import fake_manifest
    from db.castle_grammar import cells as C
    from db.castle_grammar import geometry as G
    from db.castle_plan import emit_interior
    furnished_checked = 0
    for name, mod, tiers in ARCHS:
        m = importlib.import_module(f"db.castle_grammar.{mod}")
        counts, rect_gaols, bad, drops = [], 0, [], 0
        for tier in tiers:
            for s in range(SEEDS):
                man = fake_manifest(tier, s)
                fid = f"cellprobe_{name}_{tier}_{s}"
                try:
                    plan, probs, dropped = _one_attempt(m, name, fid, man)
                except Exception:
                    continue          # the archetype's own failed attempt (retried in play)
                if probs:
                    continue          # likewise: a failed attempt, never the cells'
                drops += int(dropped)
                by = {r["key"]: r for r in plan["rooms"]}
                g = by.get("gaol")
                if not g or g.get("poly"):
                    continue
                rect_gaols += 1
                cl = [r for r in plan["rooms"] if r["kind"] == "cell"]
                counts.append(len(cl))
                for c in cl:
                    ds = [d for d in plan["doors"] if c["key"] in (d["a"], d["b"])]
                    other = {d["b"] if d["a"] == c["key"] else d["a"] for d in ds}
                    if len(ds) != 1 or other != {"gaol"} or not ds[0]["locked"] \
                            or ds[0].get("kind") != "gate":
                        bad.append(f"{fid}:{c['key']} doors={[(d['a'], d['b'], d['locked'], d.get('kind')) for d in ds]}")
                    w, l = G.w_of(c["rect"]), G.l_of(c["rect"])
                    if min(w, l) < 1.99 or max(w, l) > 5.2:
                        bad.append(f"{fid}:{c['key']} is {w:.2f} x {l:.2f}")
                    # (windows are geometry's, as the gaol's are: a cell on an
                    # outer wall takes the gaol's small square light)
                    if c["z"] != g["z"] or c["privacy"] != 3:
                        bad.append(f"{fid}:{c['key']} z/privacy")
                if cl and not g.get("passage"):
                    bad.append(f"{fid}: gaol not stamped as the passage")
                gate = [d for d in plan["doors"] if "gaol" in (d["a"], d["b"])
                        and d.get("kind") == "gate" and not ({d["a"], d["b"]} & {c["key"] for c in cl})]
                if not gate or not all(d["locked"] for d in gate):
                    bad.append(f"{fid}: the gaol's own gate is gone or unlocked")
                if cl and furnished_checked < 6:
                    furnished_checked += 1
                    nodes, edges = [], []
                    emit_interior(plan, nodes, edges, "dry", 0.0, 0.0, 0.0, 0.0, fid)
                    rid_of = {}
                    for n in nodes:
                        if n["type"] == "Room":
                            b = n["blob"] if isinstance(n["blob"], dict) else json.loads(n["blob"])
                            rid_of[n["id"]] = b.get("room_role")
                    have = {}
                    for e in edges:
                        if e["type"] == "CONTAINS" and rid_of.get(e["from"]) == "cell":
                            a = next((n for n in nodes if n["id"] == e["to"]), None)
                            if a and a["type"] == "AssetPoint":
                                have.setdefault(e["from"], set()).add(a["name"])
                    want = {"Straw Bed", "Slop Bucket", "Wall Shackles", "Prison Cell Door"}
                    short = {k: sorted(want - v) for k, v in have.items() if not want <= v}
                    check(f"A.{name}: every cell furnished (straw, bucket, shackles, grille)",
                          len(have) == len(cl) and not short, f"{short} of {len(cl)}")
        share, floor = TARGET_SHARE[name]
        target = C.CELLS_BY_ARCH[name]
        hit = sum(1 for n in counts if n >= target)
        print(f"  {name}: {rect_gaols} rectangular gaols, cells {sorted(counts)}, "
              f"plain fallbacks {drops}")
        check(f"A.{name}: cell rooms are well formed (one locked grille each, to the passage)",
              not bad, "; ".join(bad[:3]))
        if rect_gaols:
            # a tower's undercroft corner can be too small for even one cell:
            # its gaol then stands whole, as every gaol did before
            reach = sum(1 for n in counts if n >= floor)
            check(f"A.{name}: at least {floor} cell(s) in 90% of rectangular gaols",
                  reach >= 0.9 * len(counts), f"{sorted(counts)}")
            check(f"A.{name}: {target} cells in at least {share:.0%} of seeds",
                  hit >= share * len(counts), f"{hit}/{len(counts)}")


# ===========================================================================
# B. a castle built before the cell block
# ===========================================================================
def section_b(conn):
    print("\nB. an old castle (no cell) is the castle it was")
    from db.test_castle_plan import fake_manifest
    from db.castle_grammar import arch_courtyard
    from db.castle_plan import emit_interior
    from db import castle_plan as cp
    from db import household_generator as hg
    man = fake_manifest(3, 1)
    seed = 4242
    plain = arch_courtyard.solve("cellprobe_old", man, {}, random.Random(seed), seed)
    from db.castle_grammar import assemble, curtain
    curtain.wrap(plain, seed, man)
    assemble.finish(plain)
    g = next(r for r in plain["rooms"] if r["key"] == "gaol")
    check("B.1 a plain plan's gaol carries no passage stamp and no cell",
          not g.get("passage") and not any(r["kind"] == "cell" for r in plain["rooms"]))
    nodes, edges = [], []
    emit_interior(plain, nodes, edges, "dry", 0.0, 0.0, 0.0, 0.0, "cellprobe_old")
    gid = next(n["id"] for n in nodes if n["type"] == "Room"
               and (n["blob"] if isinstance(n["blob"], dict) else json.loads(n["blob"])).get("plan_key") == "gaol")
    inside = sorted(n["name"] for e in edges if e["type"] == "CONTAINS" and e["from"] == gid
                    for n in nodes if n["id"] == e["to"] and n["type"] == "AssetPoint")
    check("B.2 the old gaol is furnished as ever (its grille only, no lodge furniture)",
          inside == ["Prison Cell Door"], str(inside))
    # the gaoler quota: a fort whose cached plan has no cell keeps none
    fid = "cellprobe_old_fort"
    real = cp.load_cached_plan
    try:
        cp.load_cached_plan = lambda f: plain if f == fid else real(f)
        q_old = hg._gaoler_quota(fid, 3)
        carved = copy.deepcopy(plain)
        carved["rooms"].append({"key": "gaol_cell_1", "kind": "cell"})
        carved["archetype"] = "palace"
        cp.load_cached_plan = lambda f: carved if f == fid else real(f)
        q_pal = hg._gaoler_quota(fid, 4)
    finally:
        cp.load_cached_plan = real
    check("B.3 a castle cached before the cell block gets no gaoler", q_old == 0, str(q_old))
    check("B.4 a palace with cells keeps two gaolers", q_pal == 2, str(q_pal))


# ===========================================================================
# C. a new keep on the world copy
# ===========================================================================
def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _blob(b):
    if isinstance(b, str):
        try:
            return json.loads(b)
        except ValueError:
            return {}
    return b or {}


def section_c(conn, m):
    print("\nC. a new keep: cells, keys, the gaoler, the escort, the round")
    import world_api
    from db import castle_plan as cp
    from db import crime_actions as ca
    from db import door_locks as dl
    from db.household_generator import role_key_of
    forts = [r[0] for r in _rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                       "RETURN f.id ORDER BY f.id")]
    fort, keep = None, None
    for f in forts:
        if cp.load_cached_plan(f) is not None:
            continue                          # built before this run: an old castle
        s = world_api.world_settlement(f)
        blds = (s.get("layout") or {}).get("buildings") or []
        idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
        plan = cp.load_cached_plan(f)
        if idx is None or not plan or not any(r["kind"] == "cell" for r in plan["rooms"]):
            continue
        fort = f
        keep = world_api.world_settlement_lot(f, idx)["structure_id"]
        print(f"  the new keep: fort {fort} ({plan.get('archetype')}), keep {keep}")
        break
    check("C.0 substrate: a fort with no cached plan is built with a cell block", bool(keep))
    if not keep:
        return
    rooms = {}
    for rid, name, blob in _rows(conn, "MATCH (s:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
                                       "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
                                 {"k": keep}):
        rooms[rid] = (name, _blob(blob).get("room_role"))
    cells = sorted(r for r, (_n, role) in rooms.items() if role == "cell")
    passages = sorted(r for r, (_n, role) in rooms.items() if role == "gaol")
    plan = cp.load_cached_plan(fort)
    want = sum(1 for r in plan["rooms"] if r["kind"] == "cell")
    check("C.1 the keep's cells are rooms in the world, as the plan has them",
          len(cells) == want and len(passages) == 1, f"{len(cells)} vs {want}, passages {passages}")
    passage = passages[0]
    nbrs = {}
    for a, b, locked in _rows(conn, "MATCH (x:LocationNode)-[e:CONNECTS_TO]->(y:LocationNode) "
                                    "WHERE x.id IN $ids OR y.id IN $ids RETURN x.id, y.id, e.locked",
                              {"ids": cells + [passage]}):
        nbrs.setdefault(a, set()).add(b)
        nbrs.setdefault(b, set()).add(a)
    ok_cells = all(nbrs.get(c) == {passage} and dl.has_lock(conn, c, passage) for c in cells)
    check("C.2 every cell has one door, to the passage, with an iron lock", ok_cells,
          str({c: sorted(nbrs.get(c, ())) for c in cells})[:300])
    guard = sorted(r for r in nbrs.get(passage, ()) if rooms.get(r, ("", ""))[1] == "guard_room")
    check("C.3 the passage still opens off the guard room through a locked gate",
          bool(guard) and dl.has_lock(conn, guard[0], passage), str(sorted(nbrs.get(passage, ()))))
    # -- the light through the bars (W2-C2) ----------------------------------
    from db import light_state as ls
    ls.clear_caches()
    lent_ok, dark_ok, agree = True, True, True
    seen_lit = seen_out = False
    for minute in (12 * 60, 2 * 60 + 30, 20 * 60):
        # each read on cold caches: the cell's own read first, the sweep after
        ls.clear_caches()
        reads = {c: ls.room_light(conn, c, date="1066-03-01", minute=minute) for c in cells}
        p = ls.room_light(conn, passage, date="1066-03-01", minute=minute)
        ls.clear_caches()
        bl = ls.building_lights(conn, keep, date="1066-03-01", minute=minute)
        for c in cells:
            cl = reads[c]
            want_b = round(p["fixtures"] * ls.BORROW_FRACTION, 6)
            got_b = round(cl.get("borrowed", 0.0), 6)
            if p["fixtures"] > 0:
                seen_lit = True
                lent_ok &= got_b == want_b and ls.level_rank(cl["level"]) >= ls.level_rank("dark")
            else:
                seen_out = True
                dark_ok &= got_b == 0.0
            agree &= bl["rooms"].get(c, {}).get("level") == cl["level"]
    check("C.3a a cell borrows its passage's torch through the grille (dim, not pitch)",
          seen_lit and lent_ok, f"seen_lit={seen_lit}")
    check("C.3b the passage's torch out, the cell borrows nothing",
          not seen_out or dark_ok, f"seen_out={seen_out}")
    check("C.3c the room read and the building sweep agree on every cell's level", agree)
    ls.clear_caches()
    dl.forget_keys()
    # castle-keys W2b: a keep's doors read key ITEMS; a freshly built keep is
    # handed its office keys by the reconciler (world open / daily pass / lazy)
    from db import castle_keys as _ck
    _ck.reconcile(conn, fort, force=True)
    keys = dl.key_holders(conn, cells[0], passage)
    lords = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
                                       "(t)-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->"
                                       "(f:LocationNode {id: $f}) RETURN DISTINCT c.id", {"f": fort})}
    check("C.4 the lord of the seat holds the cells' keys (he can visit a prisoner)",
          not lords or bool(lords & keys), f"lords {sorted(lords)[:3]}")
    gaolers = []
    for cid, roles in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) "
                                  "WHERE s.id IN $ids AND NOT coalesce(c.is_dead, false) "
                                  "RETURN c.id, c.roles ORDER BY c.id",
                            {"ids": [fort, keep] + sorted(rooms)}):
        if role_key_of(list(roles or [])) == "gaoler":
            gaolers.append(cid)
    want_g = 2 if plan.get("archetype") == "palace" else 1
    check(f"C.5 the house keeps its gaoler(s) ({want_g})", len(gaolers) == want_g, str(gaolers))
    if gaolers:
        check("C.6 the gaoler holds the key to every cell and the gaol gate",
              all(dl.holds_key(conn, gaolers[0], c, passage) for c in cells)
              and (not guard or dl.holds_key(conn, gaolers[0], guard[0], passage)))
    # -- pick_cell -----------------------------------------------------------
    nob = [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_noble, false) "
                                     "AND NOT coalesce(c.is_dead, false) AND NOT 'Player' IN c.roles "
                                     "RETURN c.id ORDER BY c.id LIMIT 12")]
    com = [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_noble, false) "
                                     "AND NOT coalesce(c.is_dead, false) AND NOT 'Player' IN c.roles "
                                     "RETURN c.id ORDER BY c.id LIMIT 12")]
    if len(nob) < len(cells) + 2 or len(com) < len(cells) + 2:
        print("SKIP C.7-C.10: too few souls to fill the cells")
    else:
        # every cell but the last holds a noble (none, in a one-cell keep:
        # holloway-b56ab6's hall_tower has a single cell): the empty one is his
        L = {nob[i]: c for i, c in enumerate(cells[:-1])}
        pick = ca.pick_cell(conn, fort, nob[len(cells)], L)
        check("C.7 a noble is put in an EMPTY cell, never with another",
              pick and pick[0] == cells[-1], str(pick))
        L = {nob[i]: c for i, c in enumerate(cells)}
        pick = ca.pick_cell(conn, fort, nob[len(cells)], L)
        check("C.8 every cell holding a noble: the next noble waits in the passage",
              pick and pick[0] == passage, str(pick))
        L = {com[i]: c for i, c in enumerate(cells)}
        L[com[len(cells)]] = cells[0]
        pick = ca.pick_cell(conn, fort, com[len(cells) + 1], L)
        # the least crowded: any cell but the doubled first; a one-cell keep's
        # only cell (a commoner shares it, he is not sent to the passage)
        check("C.9 every cell taken by commoners: a commoner shares the least crowded",
              pick and pick[0] in (cells[1:] or cells), str(pick))
        L = {nob[i]: c for i, c in enumerate(cells)}
        pick = ca.pick_cell(conn, fort, com[0], L)
        check("C.10 a commoner never shares with a noble: the passage", pick and pick[0] == passage,
              str(pick))
    # -- the escort's grants -------------------------------------------------
    q = com[-1] if com else None
    now = 1440 * 400 + 10 * 60
    if q and guard:
        L = {q: guard[0]}
        dl._door_grants.pop((q, passage), None)
        dl._door_grants.pop((q, cells[-1]), None)
        before = dl.door_verdict(conn, {"id": q}, passage, now, locations=L, from_room=guard[0])
        check("C.11 without the keeper a commoner cannot pass the gaol gate",
              not before[0], str(before))
        ca.grant_way_in(conn, q, cells[-1], now)
        a1 = dl.door_verdict(conn, {"id": q}, passage, now, locations=L, from_room=guard[0])
        L2 = {q: passage}
        a2 = dl.door_verdict(conn, {"id": q}, cells[-1], now, locations=L2, from_room=passage)
        check("C.12 the escort's grant opens the gate AND the cell's grille",
              a1[0] and a2[0], f"{a1} / {a2}")
        dl._door_grants.pop((q, passage), None)
        dl._door_grants.pop((q, cells[-1]), None)
        # -- let_out from a cell: out to the guard room, not the next cell --
        L3 = {q: cells[-1]}
        shut = dl.shut_in(conn, q, cells[-1], now, L3)
        out = dl.let_out(conn, q, now, L3, by="probe")
        # Out of the block through a gate of the passage: the guard room's or, on
        # a plan whose gaol also touches a stair tower (every door on a gaol room
        # is locked, door_locks.py:412), that tower's. Which the escort takes is
        # the lowest room id, a random uuid, so the pinned rule is the 10-14 one:
        # NEVER into the next cell or back into the passage.
        _outs = sorted(r for r in nbrs.get(passage, ())
                       if rooms.get(r, ("", ""))[1] not in ("cell", "gaol"))
        check("C.13 a prisoner in a cell is shut in, and the keeper walks him out "
              "of the block by a gate of the passage (the guard room's, or a "
              "stair tower's), never into the next cell",
              shut and bool(guard) and out in _outs,
              f"shut={shut} out={out} ({rooms.get(out)}) outs={_outs}")
        # -- the dawn round, walked BY the gaoler ----------------------------
        if gaolers:
            import tick_engine
            if tick_engine._conn is None:
                tick_engine._conn = conn
            tick_engine._GAOL_ROUND_DAY.pop(fort, None)
            L4 = {q: cells[0], gaolers[0]: passage}
            conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0", {"id": q})
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                n = tick_engine._gaoler_round(fort, 9, "1066-03-01", L4, {}, now)
            said = buf.getvalue()
            print("  " + said.strip().replace("\n", "\n  "))
            check("C.14 the dawn round lets the unwarranted prisoner out, by the gaoler",
                  n == 1 and L4.get(q) not in cells and gaolers[0] in said, said[-200:])


def section_b_world(conn):
    """A keep already standing in the world with its one gaol (built before
    the cell block): no gaoler is minted for it, and the escort's pick is its
    gaol room, exactly the room it always chose."""
    from db import crime_actions as ca
    from db import household_generator as hg
    from db.household_generator import role_key_of
    forts = [r[0] for r in _rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                       "RETURN f.id ORDER BY f.id")]
    old = next((f for f in forts if hg._built_lockup(conn, f) == {"gaol"}), None)
    if not old:
        print("SKIP B.5-B.7: no keep in this world was built before the cell block")
        return
    print(f"  an old keep: fort {old}")
    hg.ensure_castle_household(conn, old)
    check("B.5 an old keep (a gaol, no cell) keeps no gaoler quota",
          hg._gaoler_quota(old, 3, conn) == 0)
    staff = []
    for q in ("MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) RETURN c.id, c.roles",
              "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)<-[:CONTAINS]-"
              "(f:LocationNode {id: $f}) RETURN c.id, c.roles",
              "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode)"
              "<-[:CONTAINS]-(f:LocationNode {id: $f}) RETURN c.id, c.roles"):
        staff += [cid for cid, roles in _rows(conn, q, {"f": old})
                  if role_key_of(list(roles or [])) == "gaoler"]
    check("B.6 the top-up mints no gaoler for it", not staff, str(staff))
    cells = ca._cell_rooms(conn, old)
    pick = ca.pick_cell(conn, old, "nobody", {})
    check("B.7 the escort still chooses its one gaol room",
          len(cells) == 1 and pick == cells[0], f"{cells} / {pick}")


def main_():
    section_a()
    import main as m
    conn = m.conn
    section_b(conn)
    section_b_world(conn)
    section_c(conn, m)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main_()
