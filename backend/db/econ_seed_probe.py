"""Commodities P0 probe — catalog, state, seeding, doctor (db/econ_seed_probe.py).

A   Catalog sanity: all 16 goods, EAT_ORDER, every recipe's goods exist in
    GOODS, every face kind in INDUSTRIES is in placeholder_generator.OCCUPATIONS,
    and pure Village/Town/City/landmark/mine seeding follows the table.
B   World seed: every county has a record; industries seed at level 0 except the
    county's one terrain-native trade and a City's bakery and smith; every ore seeds
    a mine row; the coast keeps >= 2 active ports (harbour seeding); a January
    world's grain is ~8 months of the harvest / need.
C   Idempotence & invariants: seeding twice produces the exact same JSON;
    no Structure blob is written; market_stock folds and is deleted; store and
    barn helpers (take/give/barn_eat/price_d/surplus/wanted/add_industry_level)
    behave deterministically.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe econ_seed_probe
"""
import datetime
import json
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

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="econ_seed_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "econ_seed_probe"))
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


def run(conn):
    from db import econ
    from db import econ_catalog as ec
    from db import finance_engine as fe
    from db import manpower as mp
    from db.placeholder_generator import OCCUPATIONS
    from db import world_doctors as wd

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    # ---- A: Catalog sanity --------------------------------------------------
    # Wave 1's 16 goods plus the three outland luxuries (waves 2-5, A1).
    check("A 19 goods in catalog", len(ec.GOODS) == 19, f"got {len(ec.GOODS)}")
    check("A EAT_ORDER goods are all food goods in GOODS",
          all(g in ec.GOODS and ec.GOODS[g][2] > 0 for g in ec.EAT_ORDER))

    bad_recipes = []
    for kind, spec in ec.INDUSTRIES.items():
        for inputs, outputs in spec["recipes"]:
            for g in list(inputs.keys()) + list(outputs.keys()):
                if g not in ec.GOODS:
                    bad_recipes.append((kind, g))
    check("A every recipe's goods exist in GOODS", not bad_recipes, str(bad_recipes))

    bad_faces = []
    for kind, spec in ec.INDUSTRIES.items():
        for face in spec["faces"]:
            if face not in OCCUPATIONS:
                bad_faces.append((kind, face, "missing"))
            else:
                occ_role = OCCUPATIONS[face][0]
                if occ_role not in spec["master_roles"]:
                    bad_faces.append((kind, face, f"role {occ_role} not in {spec['master_roles']}"))
    check("A every industry face is in OCCUPATIONS with matching role",
          not bad_faces, str(bad_faces))

    # Pure seeding table checks for Village / Town / City / Mine / Landmark (scarcity v2.4:
    # level 0 except the county's one terrain-native trade and a City's bakery and smith)
    v_inds = ec.seed_industries(
        "c_test",
        [{"id": "s_vil", "type": "Village",
          "blob": {"has_river": True, "has_sea": True, "has_forest": True, "on_hills": True}}],
        {"wealth_mult": 1.0},
    )
    v_kinds = {i["kind"]: i["level"] for i in v_inds}
    check("A Village seeds every potential (mill, fishery, saltern, woodcutter, shepherds): the seat's mill and the native fishery at 1, rest 0",
          all(k in v_kinds for k in ("mill", "fishery", "saltern", "woodcutter", "shepherds"))
          and v_kinds["fishery"] == 1 and v_kinds["mill"] == 1
          and all(v_kinds[k] == 0 for k in ("saltern", "woodcutter", "shepherds")),
          str(v_kinds))

    t_inds = ec.seed_industries(
        "c_test",
        [{"id": "s_town", "type": "Settlement",
          "blob": {"has_river": True, "has_mountain": True}}],
        {"wealth_mult": 1.2},
    )
    t_kinds = {i["kind"]: i["level"] for i in t_inds}
    # tuning 2: the seat keeps SEAT_KEEP_CRAFTS of its crafts, staples first (a Town 2: smith, bakery)
    check("A Town seeds mill, bakery, smith, fishery, salter, quarry; the seat's mill, the native fishery and two crafts (smith, weaver: staples first) are built",
          all(k in t_kinds for k in ("mill", "bakery", "smith", "fishery", "salter", "quarry"))
          and t_kinds["fishery"] == 1 and t_kinds["mill"] == 1
          and t_kinds["smith"] == 1 and t_kinds.get("weaver") == 1
          and all(t_kinds[k] == 0 for k in ("bakery", "salter", "quarry")),
          str(t_kinds))

    c_inds = ec.seed_industries(
        "c_test",
        [{"id": "s_city", "type": "Settlement",
          "blob": {"has_plains": True}}],
        {"wealth_mult": 2.5},
        mines=[{"id": "m1", "name": "Test Iron Mine", "blob": {"ore": "Iron"}},
               {"id": "m2", "name": "Test Copper Mine", "blob": {"ore": "Copper"}}],
        landmarks=[{"id": "lm1", "name": "Test Logging Camp", "blob": {"kind": "Logging Camp"}}],
    )
    c_kinds = {(i["kind"], i["settlement_id"]): i["level"] for i in c_inds}
    check("A City: the seat's mill and four crafts (smith, weaver, brewery, bakery) built at 1, the logging camp is the native trade",
          c_kinds.get(("bakery", "s_city")) == 1
          and c_kinds.get(("smith", "s_city")) == 1
          and c_kinds.get(("brewery", "s_city")) == 1
          and c_kinds.get(("weaver", "s_city")) == 1
          and c_kinds.get(("mill", "s_city")) == 1
          and c_kinds.get(("woodcutter", "")) == 1,
          str(c_kinds))
    mine_rows = [i for i in c_inds if i["kind"] == "mine"]
    check("A every ore seeds a level-0 mine row carrying its ore and richness (iron + copper -> 2 rows)",
          len(mine_rows) == 2 and all(i["level"] == 0 for i in mine_rows)
          and sorted(i["ore"] for i in mine_rows) == ["copper", "iron"]
          and all(abs(i["richness"] - 0.1) < 1e-9 for i in mine_rows),
          str(mine_rows))
    gold_rows = ec.seed_industries("c_gold", [{"id": "s_v", "type": "Village", "blob": {}}], {},
                                   mines=[{"name": "X Gold Mine", "blob": {"ore": "Gold", "richness": 0.4}}])
    check("A a recorded richness is kept; an ore named only in the mine's name is read from it",
          [i for i in gold_rows if i["kind"] == "mine"][0]["richness"] == 0.4
          and ec.mine_ore_of({"name": "Hollowdale Gemstone Mine"}) == "gemstone"
          and ec.mine_ore_of({"name": "Hollowdale Silver Mine", "blob": {}}) == "silver"
          and ec.mine_ore_of({"name": "Quarry"}) is None
          and abs(ec.mine_richness_of_entry({"name": "A Gold Mine"}) - 0.4) < 1e-9)
    check("A mine_yield_mult: iron/copper x(1+richness), silver/gold/gemstone one ore a level a week",
          abs(ec.mine_yield_mult({"ore": "iron", "richness": 0.1}) - 1.1) < 1e-9
          and abs(ec.mine_yield_mult({"ore": "copper", "richness": 0.1}) - 1.1) < 1e-9
          and all(abs(ec.mine_yield_mult({"ore": o, "richness": r}) * ec.industry_cap("mine") - 1.0) < 1e-9
                  for o, r in (("silver", 0.2), ("gold", 0.4), ("gemstone", 0.5)))
          and ec.mine_yield_mult({"kind": "mine"}) == 1.0)

    # the county's signature trade follows the land: coast/river fishery, else forest woodcutter,
    # else hill shepherds, else a mill (made at the first settlement when no row would exist)
    def native_of(blob):
        rows_n = ec.seed_industries("c_n", [{"id": "s_n", "type": "Village", "blob": blob}], {})
        return sorted(i["kind"] for i in rows_n if i["level"] > 0)
    natives = [native_of({"has_sea": True, "has_forest": True}),
               native_of({"has_forest": True, "on_hills": True}),
               native_of({"on_hills": True}),
               native_of({"has_plains": True}),
               native_of({})]
    check("A every county has a mill at its seat; its native trade by terrain is fishery > woodcutter > shepherds, none for bare land",
          natives == [["fishery", "mill"], ["mill", "woodcutter"], ["mill", "shepherds"], ["mill"], ["mill"]],
          str(natives))
    seat_rows = ec.seed_industries("c_seat", [{"id": "s_a", "type": "Village", "blob": {"has_plains": True}},
                                              {"id": "s_b", "type": "Settlement", "blob": {}}], {"wealth_mult": 1.2})
    check("A the seat is the highest-ranked settlement: a Town's mill is built, the village's plains mill is not",
          {(i["kind"], i["settlement_id"]): i["level"] for i in seat_rows if i["kind"] == "mill"}
          == {("mill", "s_a"): 0, ("mill", "s_b"): 1},
          str([(i["kind"], i["settlement_id"], i["level"]) for i in seat_rows if i["kind"] == "mill"]))
    check("A seed_industries is deterministic",
          json.dumps(ec.seed_industries("c_x", [{"id": "s_a", "type": "Village", "blob": {"has_forest": True}}], {}))
          == json.dumps(ec.seed_industries("c_x", [{"id": "s_a", "type": "Village", "blob": {"has_forest": True}}], {})))

    # harbour seeding on a synthetic coast (pure): every City; the richest Town of a sea with
    # < 2 Cities; 25% of the other Towns by the keyed roll; always >= 2 active ports per sea
    pot = {}
    for i in range(12):
        pot[f"sea1_t{i}"] = {"county": f"c1_{i}", "component": "sea1", "rank": "Town", "wealth": 1.0 + i / 100.0}
    pot["sea2_c0"] = {"county": "c2_0", "component": "sea2", "rank": "City", "wealth": 2.5}
    pot["sea2_c1"] = {"county": "c2_1", "component": "sea2", "rank": "City", "wealth": 2.2}
    pot["sea2_t0"] = {"county": "c2_2", "component": "sea2", "rank": "Town", "wealth": 1.3}
    pot["sea3_t0"] = {"county": "c3_0", "component": "sea3", "rank": "Town", "wealth": 1.1}
    pot["sea3_t1"] = {"county": "c3_1", "component": "sea3", "rank": "Town", "wealth": 1.2}
    pot["sea4_t0"] = {"county": "c4_0", "component": "sea4", "rank": "Town", "wealth": 1.0}
    chosen = set(ec.plan_harbour_counties(pot))
    per_sea = {}
    for info in pot.values():
        per_sea.setdefault(info["component"], 0)
        per_sea[info["component"]] += 1 if (info["rank"] == "City" or info["county"] in chosen) else 0
    check("A harbour plan: every sea with >= 2 coastal settlements ends with >= 2 ports (the lone town of sea4 stays 1)",
          per_sea["sea1"] >= 2 and per_sea["sea2"] >= 2 and per_sea["sea3"] == 2 and per_sea["sea4"] == 1
          and "c1_11" in chosen,   # the richest town of the city-less sea1 is always chosen
          str(per_sea) + " " + str(sorted(chosen)))
    check("A harbour plan is deterministic and takes the other towns by the keyed quarter, not all of them",
          ec.plan_harbour_counties(pot) == sorted(chosen)
          and 1 <= len([c for c in chosen if c.startswith("c1_")]) <= 9,
          str(sorted(chosen)))

    # ---- B: Seed on a world copy --------------------------------------------
    econ.ensure_schema(conn)
    mp.ensure_schema(conn)
    mp_st = mp.load_state(conn)
    mp.ensure_all(conn, mp_st)
    mp.save_state(conn, mp_st)

    struct_before = {
        sid: blob
        for sid, blob in rows(
            "MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id"
        )
    }

    # Clear econ_state so we test a clean seed on January 1, 1066
    conn.execute("MATCH (g:GameState) SET g.econ_state = ''")
    st = econ.load(conn)
    d_jan = datetime.date(1066, 1, 1)
    jan_ord = d_jan.toordinal()
    did_seed = econ.ensure_seeded(conn, st, jan_ord, d_jan)
    econ.save(conn, st)

    n_counties = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN count(c)")[0][0]
    check("B ensure_seeded returns True and seeds every county",
          did_seed and len(st["counties"]) == n_counties and n_counties > 0,
          f"did_seed={did_seed}, counties={len(st['counties'])} vs {n_counties}")

    from db import manpower as _mp_f
    _mpst = _mp_f.load_state(conn)
    bad_folk = [cid for cid, c in st["counties"].items()
                if cid in (_mpst.get("counties") or {})
                and (int(c.get("folk_people") or -1) != int(_mpst["counties"][cid].get("total") or 0)
                     or int(c.get("folk_d") or 0) < econ.folk_reserve(st, cid))]
    check("B2 a fresh seed stocks the folk purse by HEADS (folk_people = adults + children, folk_d >= reserve)",
          not bad_folk, f"{bad_folk[:3]}")

    # Check Village/Town/City industries and January grain (~8 months of harvest/need)
    bad_grain = []
    no_live = []
    all_built = []
    n_with_sett = 0
    w_to_h = ec.weeks_to_harvest(d_jan)
    check("B January weeks_to_harvest is ~34.7 weeks (~8 months)",
          34.0 <= w_to_h <= 35.5, f"w_to_h={w_to_h}")

    for cid, c_rec in sorted(st["counties"].items()):
        p = mp_st["counties"][cid]
        fields_w = int(p["jobs"]["fields"])
        expected_grain = round(fields_w * ec.HARVEST_SACKS_PER_WORKER
                               * fe.harvest_mult(cid, d_jan, xy=c_rec.get("xy"))
                               * (w_to_h / 52.0), 2)
        got_grain = c_rec["stock"].get("grain_sack", 0.0)
        if abs(got_grain - expected_grain) > 0.05:
            bad_grain.append((cid, got_grain, expected_grain))
        inds_b = c_rec["industries"]
        if inds_b:
            n_with_sett += 1
            if not any(i["level"] > 0 for i in inds_b):
                no_live.append(cid)
            if all(i["level"] > 0 for i in inds_b):
                all_built.append(cid)

    check("B January world grain matches fields_workers * 10 * harvest_mult * weeks_to_harvest/52 (~8 months)",
          not bad_grain, str(bad_grain[:3]))
    check("B every county has a live mill on day 1 and none starts with everything built",
          n_with_sett > 0 and not no_live and not all_built
          and all(any(i["kind"] == "mill" and i["level"] > 0 for i in c_rec["industries"])
                  for c_rec in st["counties"].values() if c_rec["industries"]),
          f"no_live={no_live[:3]}, all_built={all_built[:3]}")
    total_rows = sum(len(c_rec["industries"]) for c_rec in st["counties"].values())
    built_rows = sum(1 for c_rec in st["counties"].values() for i in c_rec["industries"] if i["level"] > 0)
    check("B most of the potential stays unbuilt: built rows are under half of all rows",
          0 < built_rows < 0.5 * total_rows, f"built={built_rows} rows={total_rows}")
    mine_ore_ok = all(i.get("ore") in ec.ORE_RICHNESS and i.get("richness") is not None
                      for c_rec in st["counties"].values() for i in c_rec["industries"] if i["kind"] == "mine")
    # a vein Mine (blob "vein") seeds a deposit row, not a mine row (econ_catalog H4): count the others
    n_mines_world = sum(1 for (b_,) in rows("MATCH (m:LocationNode) WHERE m.type = 'Mine' RETURN m.blob")
                        if not json.loads(b_ or "{}").get("vein"))
    n_mine_rows = sum(1 for c_rec in st["counties"].values() for i in c_rec["industries"]
                      if i["kind"] == "mine" and not i.get("deposit"))
    n_deposits = sum(1 for c_rec in st["counties"].values() for i in c_rec["industries"]
                     if i["kind"] == "mine" and i.get("deposit"))
    check("B every Mine of the world seeded a mine row (all five ores), each with ore and richness",
          mine_ore_ok and n_mine_rows == n_mines_world, f"rows={n_mine_rows} mines={n_mines_world}")
    # scarcity tuning 1: bog iron in river counties and veins in the hills, where no iron or copper is
    check("B bog iron and hill veins give iron to counties without a mine of their own",
          n_deposits > 0 and all(i.get("ore") == "iron" for c_rec in st["counties"].values()
                                 for i in c_rec["industries"] if i.get("deposit")),
          f"deposits={n_deposits}")
    # tuning 3: bog iron is dug from the first day; a vein waits for the mine work
    deps = [i for c_rec in st["counties"].values() for i in c_rec["industries"] if i.get("deposit")]
    # P5a: a site hidden at the forge stays level 0 until found and worked, a bog too
    hidden_sites = {i_ for i_, b_ in rows("MATCH (n:LocationNode) WHERE n.blob CONTAINS 'hidden_at_forge' "
                                          "RETURN n.id, n.blob")
                    if json.loads(b_ or "{}").get("hidden_at_forge")}
    check("B visible bog iron rows start worked (level 1), veins and hidden sites unbuilt (level 0)",
          all(int(i["level"]) == (1 if i["deposit"] == "bog" and i.get("site_id") not in hidden_sites
                                  else 0) for i in deps),
          str([(i["deposit"], i["level"], i.get("site_id") in hidden_sites) for i in deps if
               int(i["level"]) != (1 if i["deposit"] == "bog" and i.get("site_id") not in hidden_sites
                                   else 0)][:6]))
    check("B a smith with no charcoal can smelt over wood (tuning 3)",
          any(set(inp) == {"ore_load", "timber_load"} and "iron_bar" in out
              for inp, out in ec.INDUSTRIES["smith"]["recipes"]))

    # the stores view hides level-0 sites and offers them as potentials (no "cold works" row)
    from db import econ_step as es
    some_cid = sorted(st["counties"])[0]
    view_rows = es.stores_view_for_counties(conn, st, [some_cid], d=d_jan)
    v0 = view_rows[0] if view_rows else {}
    check("B the stores view lists only built industries and offers the rest as `potential`",
          bool(v0) and all(r["level"] >= 1 for r in v0["industries"])
          and set(v0["potential"]).isdisjoint({r["kind"] for r in v0["industries"]})
          and v0["potential"] == econ.industries_split(st["counties"][some_cid])[1],
          str(v0.get("potential")))
    from db import sea_lanes as sl0
    pot0 = sl0.potential_ports(conn)
    coast_cids = sorted({i["county"] for i in pot0.values()})
    inland_cids = sorted(set(st["counties"]) - set(coast_cids))
    check("B harbour_status: a harbour-less coastal Town is 'potential', a port 'port', an inland county ''",
          all(econ.harbour_status(conn, i["county"]) == ("port" if i["active"] else "potential")
              for i in pot0.values() if sum(1 for j in pot0.values() if j["county"] == i["county"]) == 1)
          and (not inland_cids or econ.harbour_status(conn, inland_cids[0]) == "")
          and es.stores_view_for_counties(conn, st, coast_cids[:1], d=d_jan)[0]["harbour"] in ("port", "potential")
          if coast_cids else True)

    # harbours: every sea keeps >= 2 active ports (or all it has); City ports are free, towns await a work
    from db import sea_lanes as sl
    pot_w = sl.potential_ports(conn)
    act_w = sl.ports(conn)
    comp_n = {}
    for sid_w, info_w in pot_w.items():
        e_w = comp_n.setdefault(info_w["component"], [0, 0])
        e_w[0] += 1
        e_w[1] += 1 if sid_w in act_w else 0
    check("B every sea with coastal settlements has >= min(2, its settlements) active ports; ports are a subset of potential",
          bool(comp_n) and all(e[1] >= min(2, e[0]) for e in comp_n.values()) and set(act_w) <= set(pot_w),
          str(comp_n))
    check("B every City is an active port; a harbour-less coastal Town is potential only",
          all(sid_w in act_w for sid_w, i_w in pot_w.items() if i_w["rank"] == "City")
          and all((not i_w["active"]) == (sid_w not in act_w) for sid_w, i_w in pot_w.items()),
          f"potential={len(pot_w)} active={len(act_w)}")

    # ---- C: Idempotence, no Structure blob written, folding, helpers --------
    snap1 = json.dumps(st, sort_keys=True)
    did_seed_again = econ.ensure_seeded(conn, st, jan_ord, d_jan)
    snap2 = json.dumps(st, sort_keys=True)
    check("C idempotence: seed twice gives the exact same JSON",
          (not did_seed_again) and snap1 == snap2)

    wd._mig_econ_seed(conn)
    st_reloaded = econ.load(conn)
    check("C doctor _mig_econ_seed is idempotent on an already-seeded world",
          json.dumps(st_reloaded, sort_keys=True) == snap1)

    # A world seeded before harbours existed keeps every coastal Town a port (legacy top-up, once).
    import copy
    st_old = copy.deepcopy(st)
    st_old.pop("harbours_seeded", None)
    harbour_blobs = {}
    for cid_h, raw_h in rows("MATCH (c:LocationNode {type: 'County'}) RETURN c.id, c.blob ORDER BY c.id"):
        bl_h = json.loads(raw_h or "{}")
        harbour_blobs[cid_h] = raw_h
        if "harbour" in ((bl_h.get("works") or {}).get("built") or {}):
            del bl_h["works"]["built"]["harbour"]
            conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b", {"c": cid_h, "b": json.dumps(bl_h)})
    sl.invalidate(conn)
    ports_bare = len(sl.ports(conn))      # a world from before harbours: Cities only
    conn.__dict__.pop("_sov_harbours_legacy", None)
    did_old = econ.ensure_seeded(conn, st_old, jan_ord, d_jan)
    check("C an already-seeded world without the harbour stamp is topped up once: every potential port is active",
          (not did_old) and st_old.get("harbours_seeded") == 1
          and set(sl.potential_ports(conn)) == set(sl.ports(conn)),
          f"potential={len(sl.potential_ports(conn))} active={len(sl.ports(conn))} (bare {ports_bare})")
    st_old2 = copy.deepcopy(st_old)
    econ.ensure_seeded(conn, st_old2, jan_ord, d_jan)
    check("C the harbour top-up never repeats", json.dumps(st_old2, sort_keys=True) == json.dumps(st_old, sort_keys=True))
    # ... and a world seeded under the new rule that only lost its stamp is left as it is (no flag-everything)
    for cid_h, raw_h in harbour_blobs.items():
        conn.execute("MATCH (c:LocationNode {id: $c}) SET c.blob = $b", {"c": cid_h, "b": raw_h})
    sl.invalidate(conn)
    ports_new_rule = len(sl.ports(conn))
    st_lost = copy.deepcopy(st)
    st_lost.pop("harbours_seeded", None)
    conn.__dict__.pop("_sov_harbours_legacy", None)
    econ.ensure_seeded(conn, st_lost, jan_ord, d_jan)
    check("C a new-rule world that lost its harbour stamp keeps its ports (the top-up flags nothing more)",
          len(sl.ports(conn)) == ports_new_rule and ports_new_rule == len(act_w),
          f"{len(sl.ports(conn))} vs {ports_new_rule} vs {len(act_w)}")

    struct_after = {
        sid: blob
        for sid, blob in rows(
            "MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id"
        )
    }
    check("C no Structure blob written", struct_before == struct_after)

    # Test folding settlement market_stock and deleting it without touching Structure blobs
    sett_row = rows(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
        "RETURN c.id, s.id, s.blob ORDER BY c.id, s.id LIMIT 1"
    )[0]
    test_cid, test_sid, orig_sblob_raw = sett_row[0], sett_row[1], sett_row[2]
    sblob = json.loads(orig_sblob_raw or "{}")
    sblob["market_stock"] = {"wool_sack": 30, "salt_sack": 20}
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                 {"id": test_sid, "b": json.dumps(sblob)})
    base_wool = st["counties"][test_cid]["stock"].get("wool_sack", 0.0)
    base_salt = st["counties"][test_cid]["stock"].get("salt_sack", 0.0)
    st_fold = {}
    econ.ensure_seeded(conn, st_fold, jan_ord, d_jan)
    folded_wool = st_fold["counties"][test_cid]["stock"].get("wool_sack", 0.0)
    folded_salt = st_fold["counties"][test_cid]["stock"].get("salt_sack", 0.0)
    after_sblob = json.loads(
        rows("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": test_sid})[0][0] or "{}"
    )
    check("C settlement market_stock folded into county store and deleted from settlement blob",
          abs(folded_wool - (base_wool + 30.0)) < 0.05
          and abs(folded_salt - (base_salt + 20.0)) < 0.05
          and "market_stock" not in after_sblob,
          f"wool={folded_wool} vs {base_wool}+30, salt={folded_salt} vs {base_salt}+20")

    # Restore original econ_state
    econ.save(conn, st)

    # Test take, give, barn_eat, price_d, surplus_goods, wanted_goods, add_industry_level
    econ.give(st, test_cid, "tools_crate", 500.0)
    check("C surplus_goods includes heavily stocked good",
          "tools_crate" in econ.surplus_goods(st, test_cid))
    taken = econ.take(st, test_cid, "tools_crate", 10000.0)
    check("C take drains to 0 and wanted_goods includes drained good",
          taken >= 500.0
          and st["counties"][test_cid]["stock"]["tools_crate"] == 0.0
          and "tools_crate" in econ.wanted_goods(st, test_cid)
          and econ.price_d(st, test_cid, "tools_crate") > ec.good_base_d("tools_crate"))

    fort_id = "fort_probe_test"
    econ.barn_give(st, fort_id, "fresh_fish_load", 2.0)   # 30 pd (eaten 1st)
    econ.barn_give(st, fort_id, "grain_sack", 4.0)        # 100 pd (eaten last)
    check("C barn_food_pd sums food person-days",
          econ.barn_food_pd(st, fort_id) == 130)
    eaten = econ.barn_eat(st, fort_id, 55)
    check("C barn_eat consumes by EAT_ORDER (fresh fish before grain)",
          eaten == 55
          and "fresh_fish_load" not in econ.barn(st, fort_id)
          and econ.barn(st, fort_id).get("grain_sack") == 3.0
          and econ.barn_food_pd(st, fort_id) == 75)

    ind_up = econ.add_industry_level(st, test_cid, "bakery")
    check("C add_industry_level increments or adds industry",
          ind_up["kind"] == "bakery" and 1 <= ind_up["level"] <= 3)

    # ---- D: scarcity v2.2 - the price clamp, the self-want exclusion, the final consumers
    check("D price_mult clamps to 0.25..4.0 (was 0.5..3.0)",
          # an empty store is 10x short (stock floors at 0.1 x target): 10 ** 0.6 = 3.98, under the cap
          3.9 < ec.price_mult(0.0, 100.0) <= 4.0 and ec.price_mult(100000.0, 100.0) == 0.25
          and ec.PRICE_MULT_MIN == 0.25 and ec.PRICE_MULT_MAX == 4.0
          and ec.price_mult(0.0, 100.0, demanded=False) == 1.0
          and ec.price_mult(10000.0, 1.0, demanded=False) == 0.25)
    d_cid = test_cid
    d_rec = st["counties"][d_cid]
    d_rec["extra_want"] = {}
    d_rec["stock"]["salt_sack"] = 0.0
    econ.reprice_county(st, d_cid)
    p_plain = econ.price_d(st, d_cid, "salt_sack")
    t_plain = econ.target_of(st, d_cid, "salt_sack")
    econ.set_extra_want(st, d_cid, "work:ind:saltern", {"salt_sack": 200.0})
    check("D the county's own work:* want raises the target but not its own price",
          econ.target_of(st, d_cid, "salt_sack") == t_plain + 200.0
          and econ.price_d(st, d_cid, "salt_sack") == p_plain
          and "salt_sack" in econ.wanted_goods(st, d_cid))
    econ.clear_extra_want(st, d_cid, "work:ind:saltern")
    d_inds = [{"kind": "smith", "level": 1}]
    dem_none = ec.weekly_nonfood_demand(1000, 100)
    dem_weaver = ec.weekly_nonfood_demand(1000, 100, [{"kind": "weaver", "level": 1}])
    dem_works = ec.weekly_nonfood_demand(1000, 100, d_inds, works_n=4, month=1)
    dem_summer = ec.weekly_nonfood_demand(1000, 100, d_inds, works_n=4, month=7)
    check("D wool, iron, charcoal (winter only) and the works' stone and timber are all consumed",
          abs(dem_none["wool_sack"] - 3.0) < 1e-9 and dem_weaver["wool_sack"] == 0.0
          and abs(dem_none["iron_bar"] - 1.0) < 1e-9
          and abs(dem_works["charcoal_load"] - 5.0) < 1e-9 and dem_summer["charcoal_load"] == 0.0
          and abs(dem_works["stone_load"] - 2.0) < 1e-9
          and abs(dem_works["timber_load"] - (10.0 + 2.0)) < 1e-9
          and abs(dem_none["charcoal_load"] - 5.0 * 5 / 12) < 1e-9,
          str(dem_works))
    check("D every raw good now has a consumer in a built county's target",
          all(ec.raw_target(g, 1000, 100, [{"kind": "smith", "level": 1}], works_n=3) > 0.0
              for g in ("wool_sack", "stone_load", "timber_load", "charcoal_load", "ore_load", "iron_bar")))
    tg_s = econ.target_of(st, d_cid, "tools_crate")
    d_rec["stock"]["tools_crate"] = 1.1 * tg_s
    below = "tools_crate" in econ.surplus_goods(st, d_cid)
    d_rec["stock"]["tools_crate"] = 1.3 * tg_s
    above = "tools_crate" in econ.surplus_goods(st, d_cid)
    check("D a surplus starts at 1.2x target (the ceiling 1.5x keeps stock above it so trains export)",
          ec.SURPLUS_MULT == 1.2 and not below and above and ec.PROD_CEILING_MULT > ec.SURPLUS_MULT,
          f"below={below} above={above}")
    check("D every county's seed record carries arable_fields and a cap it feeds",
          all(p.get("arable_fields") is not None
              for p in mp.load_state(conn).get("counties", {}).values()))


if __name__ == "__main__":
    sys.exit(main())
