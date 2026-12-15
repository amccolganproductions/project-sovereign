"""Starting wife/concubine noble lineage & alliance probe (#15): A-F king/vassal/concubines/polygyny, G/H matrilineal & ages, I skin guards."""
import datetime, json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import alliances, generate_rulers as gr, knights, physique as ph  # noqa: E402
from db import placeholder_generator as pg, religion_mechanics as rm, starting_lineage as sl  # noqa: E402

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + int(bool(ok)), FAIL + int(not ok)
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok or not detail else f" -- {detail}"))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    return [res.get_next() for _ in iter(lambda: res.has_next(), False)]


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _forge(tag, params):
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
    wdir = tempfile.mkdtemp(prefix=f"sl_{tag}_", dir=work_root)
    os.makedirs(os.path.join(wdir, "gen"), exist_ok=True)
    ppath = os.path.join(wdir, "params.json")
    with open(ppath, "w", encoding="utf-8") as f:
        json.dump(params, f)
    env = {**os.environ, "SOVEREIGN_WORLD_DIR": wdir, "SOVEREIGN_NO_LLM": "1"}
    proc = subprocess.run([sys.executable, "-u", os.path.join(HERE, "population_engine.py"), "--params", ppath],
                          cwd=HERE, env=env, capture_output=True, text=True, timeout=780)
    return wdir, proc


def _copy_master():
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
    wdir = tempfile.mkdtemp(prefix="sl_copy_", dir=work_root)
    src = os.environ["SOVEREIGN_WORLD_DIR"]
    for fn in ("world.kuzu", "world.kuzu.wal"):
        if os.path.exists(os.path.join(src, fn)):
            shutil.copy2(os.path.join(src, fn), os.path.join(wdir, fn))
    return wdir


def _clear_marriages(conn, pid):
    conn.execute("MATCH (p:Character {id: $p})-[r:MARRIED_TO]->(:Character) DELETE r", {"p": pid})
    conn.execute("MATCH (:Character)-[r:MARRIED_TO]->(p:Character {id: $p}) DELETE r", {"p": pid})


def test_concubines_and_polygyny():
    print("\n[B, C & D] Count/vassal constraint, concubine roll & polygyny MAX_ALLIES cap")
    cdir = _copy_master()
    try:
        db = kuzu.Database(os.path.join(cdir, "world.kuzu"))
        conn = kuzu.Connection(db)
        pid = knights.player_id(conn)
        ptop = knights.top_title_of(conn, pid)
        st = alliances.load_state(conn)
        st["consents"] = {}
        alliances.save_state(conn, st)
        liege_row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id ORDER BY l.id LIMIT 1", {"t": ptop})
        temp_liege = None
        if not liege_row:
            cand_l = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id <> $p AND t.tier IN ['Duke', 'King', 'Empire'] RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid})
            if cand_l:
                temp_liege = cand_l[0]
                conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": ptop, "b": temp_liege})
                alliances.invalidate()
        w0 = _one(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]-(w:Character) RETURN w.id ORDER BY w.id LIMIT 1", {"p": pid})
        if w0:
            conn.execute("MATCH (c:Character {id: $c})-[r:IS_CHILD_OF]->(:Character) DELETE r", {"c": w0[0]})
            conn.execute("MATCH (:Character)-[r:IS_PARENT_OF]->(c:Character {id: $c}) DELETE r", {"c": w0[0]})
            pdyn0 = _one(conn, "MATCH (p:Character {id: $p}) RETURN coalesce(p.dynasty, '')", {"p": pid})[0]
            conn.execute("MATCH (c:Character {id: $c}) SET c.dynasty = $d", {"c": w0[0], "d": pdyn0})
        sl.ensure_starting_lineage(conn)
        allies_b = alliances.allies_of(conn, ptop)
        bad_rel = [a for a in allies_b if alliances.related(conn, ptop, a)]
        has_par_b = bool(w0 and _one(conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(:Character) RETURN c.id ORDER BY c.id LIMIT 1", {"c": w0[0]}))
        check("B: vassal/count wife gets outside lineage and any alliance is strictly non-related",
              has_par_b and not bad_rel and (not temp_liege or temp_liege not in allies_b),
              f"has_par={has_par_b} allies={allies_b} bad_rel={bad_rel}")
        if temp_liege:
            conn.execute("MATCH (a:TitleNode {id: $a})-[r:DE_FACTO_VASSAL_OF]->(b:TitleNode {id: $b}) DELETE r", {"a": ptop, "b": temp_liege})
            alliances.invalidate()

        st = alliances.load_state(conn)
        st["consents"] = {}
        alliances.save_state(conn, st)
        conc_ids = []
        for i in range(30):
            cid = f"ch_sl_conc_{i:02d}"
            pg.insert_placeholder_char(conn, cid, f"Tova Sur{i}", datetime.date(1042, 3, 1 + (i % 27)),
                                       "Female", is_noble=False, roles=["Resident", "Concubine"], dynasty=f"Sur{i}")
            conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)",
                         {"k": cid, "p": pid, "d": datetime.date(1065, 1, 1)})
            conc_ids.append(cid)
        sl.ensure_starting_lineage(conn)
        noble_concs = [cid for (cid,) in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_noble, false) = true RETURN c.id", {"ids": conc_ids})]
        conc_parents = {cid for (cid,) in _rows(conn, "MATCH (c:Character)-[:IS_CHILD_OF]->(:Character) WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": conc_ids})}
        check(f"C: concubines yield noble-born fraction ({len(noble_concs)}/30) with natal parents and 0 alliances",
              4 <= len(noble_concs) <= 20 and set(noble_concs) == conc_parents and len(alliances.allies_of(conn, ptop)) == 0,
              f"noble={len(noble_concs)} parents={len(conc_parents)} allies={alliances.allies_of(conn, ptop)}")

        wife_ids = []
        pdyn = _one(conn, "MATCH (p:Character {id: $p}) RETURN coalesce(p.dynasty, '')", {"p": pid})[0]
        for i in range(5):
            wid = f"ch_sl_wife_{i:02d}"
            pg.insert_placeholder_char(conn, wid, f"Wife{i} {pdyn}".strip(), datetime.date(1043, 4, 1 + i),
                                       "Female", is_noble=True, roles=["Resident"], dynasty=pdyn)
            conn.execute("MATCH (p:Character {id: $p}), (w:Character {id: $w}) CREATE (p)-[:MARRIED_TO]->(w), (w)-[:MARRIED_TO]->(p)", {"p": pid, "w": wid})
            wife_ids.append(wid)
        res_d = sl.ensure_starting_lineage(conn)
        w_dyns = [_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": wid})[0] for wid in wife_ids]
        w_par = sum(1 for wid in wife_ids if _one(conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(:Character) RETURN c.id ORDER BY c.id LIMIT 1", {"c": wid}))
        allies_now = alliances.allies_of(conn, ptop)
        check("D: 5 extra wives all get outside natal lineage, distinct houses, and <= MAX_ALLIES (4)",
              w_par == 5 and all(d and d != pdyn for d in w_dyns) and len(set(w_dyns)) == 5
              and res_d["alliances"] == alliances.MAX_ALLIES and len(allies_now) == alliances.MAX_ALLIES,
              f"w_par={w_par} dyns={w_dyns} res_d={res_d} allies={len(allies_now)}")
        conn.execute("MATCH (g:GameState) SET g.kin_marriages = true")
        gr.ensure_noble_matches(conn)
        wed_concs = _rows(conn, "MATCH (k:Character)-[:MARRIED_TO]-(:Character) WHERE k.id IN $ids RETURN DISTINCT k.id", {"ids": conc_ids})
        check("C2: ensure_noble_matches leaves 0 starting concubines married", not wed_concs, f"wed={wed_concs}")
        conn.close()
        db.close()
    finally:
        shutil.rmtree(cdir, ignore_errors=True)


def test_female_and_age_edges():
    print("\n[G & H] Female matrilineal consort & >45 maternal / >2 parent guards")
    cdir = _copy_master()
    try:
        db = kuzu.Database(os.path.join(cdir, "world.kuzu"))
        conn = kuzu.Connection(db)
        rm.ensure_schema(conn)
        pid = knights.player_id(conn)
        _clear_marriages(conn, pid)
        conn.execute("MATCH (p:Character {id: $p}) SET p.gender = 'Female', p.dynasty = 'of Northwatch'", {"p": pid})
        hid, cid_k = "ch_sl_husb", "ch_sl_fkid"
        pg.insert_placeholder_char(conn, hid, "Torstein of Northwatch", datetime.date(1034, 5, 1), "Male", is_noble=True, roles=["Resident"], dynasty="of Northwatch")
        pg.insert_placeholder_char(conn, cid_k, "Astrid of Northwatch", datetime.date(1062, 5, 1), "Female", is_noble=True, roles=["Resident"], dynasty="of Northwatch")
        conn.execute("MATCH (p:Character {id: $p}), (h:Character {id: $h}) CREATE (p)-[:MARRIED_TO]->(h), (h)-[:MARRIED_TO]->(p)", {"p": pid, "h": hid})
        for pr in (pid, hid):
            conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c), (c)-[:IS_CHILD_OF]->(p)", {"p": pr, "c": cid_k})
        sl.ensure_starting_lineage(conn)
        fwd = _one(conn, "MATCH (a:Character {id: $p})-[r:MARRIED_TO]->(b:Character {id: $h}) RETURN coalesce(r.matrilineal, false)", {"p": pid, "h": hid})
        rev = _one(conn, "MATCH (a:Character {id: $h})-[r:MARRIED_TO]->(b:Character {id: $p}) RETURN coalesce(r.matrilineal, false)", {"p": pid, "h": hid})
        hdyn = (_one(conn, "MATCH (h:Character {id: $h}) RETURN coalesce(h.dynasty, '')", {"h": hid}) or [""])[0]
        kdyn = (_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": cid_k}) or [""])[0]
        check("G: Female player consort gets outside house, both MARRIED_TO edges matrilineal=True, child keeps player dynasty",
              rm.marriage_is_matrilineal(conn, pid, hid) is True and bool(fwd and fwd[0]) and bool(rev and rev[0])
              and hdyn and hdyn != "of Northwatch" and kdyn == "of Northwatch",
              f"m={rm.marriage_is_matrilineal(conn, pid, hid)} fwd={fwd} rev={rev} hdyn={hdyn} kdyn={kdyn}")
        _clear_marriages(conn, pid)
        r_old = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id <> $p RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})[0]
        for (other_r,) in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id <> $p AND c.id <> $r RETURN c.id", {"p": pid, "r": r_old}):
            conn.execute("MATCH (c:Character {id: $r})-[h:HOLDS_TITLE]->(:TitleNode) DELETE h", {"r": other_r})
        for rel in ("MATCH (p:Character)-[e:IS_PARENT_OF]->(c:Character {id: $r}) DELETE e",
                    "MATCH (c:Character {id: $r})-[e:IS_CHILD_OF]->(p:Character) DELETE e"):
            conn.execute(rel, {"r": r_old})
        conn.execute("MATCH (c:Character {id: $r}) SET c.dob = $d, c.gender = 'Male'", {"r": r_old, "d": datetime.date(1041, 1, 1)})
        pg.insert_placeholder_char(conn, "ch_sl_epar", "Father of Ruler", datetime.date(1011, 1, 1), "Male", is_noble=True, roles=["Resident", "Elder"])
        conn.execute("MATCH (a:Character {id: 'ch_sl_epar'}), (b:Character {id: $r}) CREATE (a)-[:IS_PARENT_OF]->(b), (b)-[:IS_CHILD_OF]->(a)", {"r": r_old})
        pg.insert_placeholder_char(conn, "ch_sl_w45", "Bride W45", datetime.date(1021, 1, 1), "Female", is_noble=True, roles=["Resident"], dynasty="of Northwatch")
        conn.execute("MATCH (p:Character {id: $p}), (w:Character {id: 'ch_sl_w45'}) CREATE (p)-[:MARRIED_TO]->(w), (w)-[:MARRIED_TO]->(p)", {"p": pid})
        sl.ensure_starting_lineage(conn)
        _clear_marriages(conn, pid)
        for rel in ("MATCH (p:Character)-[e:IS_PARENT_OF]->(c:Character {id: $r}) DELETE e",
                    "MATCH (c:Character {id: $r})-[e:IS_CHILD_OF]->(p:Character) DELETE e"):
            conn.execute(rel, {"r": r_old})
        conn.execute("MATCH (c:Character {id: $r}) SET c.dob = $d, c.gender = 'Female'", {"r": r_old, "d": datetime.date(1001, 1, 1)})
        for wid_h, dob_h in (("ch_sl_w18", datetime.date(1048, 1, 1)), ("ch_sl_w36", datetime.date(1030, 1, 1))):
            pg.insert_placeholder_char(conn, wid_h, f"Bride {wid_h}", dob_h, "Female", is_noble=True, roles=["Resident"], dynasty="of Northwatch")
            conn.execute("MATCH (p:Character {id: $p}), (w:Character {id: $w}) CREATE (p)-[:MARRIED_TO]->(w), (w)-[:MARRIED_TO]->(p)", {"p": pid, "w": wid_h})
        sl.ensure_starting_lineage(conn)
        over2 = _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) WITH c, count(p) AS n WHERE n > 2 RETURN c.id, n")
        bad_m = [
            (m, c, (cd.year - md.year))
            for m, md, c, cd in _rows(
                conn, "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character) WHERE c.id IN ['ch_sl_w18', 'ch_sl_w36', 'ch_sl_w45'] "
                      "AND m.gender = 'Female' AND m.dob IS NOT NULL AND c.dob IS NOT NULL RETURN m.id, m.dob, c.id, c.dob"
            ) if (cd.year - md.year - ((cd.month, cd.day) < (md.month, md.day))) > 45
        ]
        check("H: <=2 parents per character and all mothers satisfy mother_age - child_age <= 45", not over2 and not bad_m, f"over2={over2} bad_m={bad_m}")
        conn.close()
        db.close()
    finally:
        shutil.rmtree(cdir, ignore_errors=True)


def test_skin_line_guards():
    print("\n[I] Non-placeholder SKIN_TANNED ruler/parent vs SKIN_LIGHT spouse guards")
    def _set_tan(conn, cid):
        sh = ph.roll_physique(cid, "Male", 50)
        sh.update({"skin_line": ph.SKIN_TANNED, "complexion": "tanned", "hair_colour": "brown"})
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.physical_description = 'Tanned lord.', c.physique = $p",
                     {"c": cid, "p": json.dumps(sh)})
    def _add_light_wife(conn, pid, wid, pdyn, picks):
        sh = ph.roll_physique(wid, "Female", 22)
        sh.update({"skin_line": ph.SKIN_LIGHT, "complexion": "fair", "hair_colour": "fair"})
        if picks:
            sh["picked"] = ["complexion", "hair_colour"]
        pg.insert_placeholder_char(conn, wid, f"Elswyth {pdyn}".strip(), datetime.date(1044, 1, 1), "Female", is_noble=True, roles=["Resident"], dynasty=pdyn)
        conn.execute("MATCH (c:Character {id: $w}) SET c.physique = $p", {"w": wid, "p": json.dumps(sh)})
        conn.execute("MATCH (p:Character {id: $p}), (w:Character {id: $w}) CREATE (p)-[:MARRIED_TO]->(w), (w)-[:MARRIED_TO]->(p)", {"p": pid, "w": wid})
    for mode in ("with_other", "alone_and_existing", "tan_ph_only"):
        for picks in (False, True):
            cdir = _copy_master()
            try:
                db = kuzu.Database(os.path.join(cdir, "world.kuzu"))
                conn = kuzu.Connection(db)
                ph.harmonise_skin_lines_db(conn)
                pid = knights.player_id(conn)
                pdyn = _one(conn, "MATCH (p:Character {id: $p}) RETURN coalesce(p.dynasty, '')", {"p": pid})[0]
                rs = [r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id <> $p RETURN DISTINCT c.id ORDER BY c.id", {"p": pid})]
                r_tan, r_yng = rs[0], rs[1]
                for target_r, dob_r in ((r_tan, datetime.date(1016, 1, 1)), (r_yng, datetime.date(1041, 1, 1))):
                    conn.execute("MATCH (c:Character {id: $r}) SET c.dob = $d", {"r": target_r, "d": dob_r})
                    for rel in ("MATCH (p:Character)-[e:IS_PARENT_OF]->(c:Character {id: $r}) DELETE e",
                                "MATCH (c:Character {id: $r})-[e:IS_CHILD_OF]->(p:Character) DELETE e"):
                        conn.execute(rel, {"r": target_r})
                _set_tan(conn, r_tan)
                pg.insert_placeholder_char(conn, "ch_sl_tpar", "Beorn Elder", datetime.date(1006, 1, 1), "Male", is_noble=True, roles=["Resident", "Elder"])
                _set_tan(conn, "ch_sl_tpar")
                conn.execute("MATCH (p:Character {id: 'ch_sl_tpar'}), (c:Character {id: $r}) CREATE (p)-[:IS_PARENT_OF]->(c), (c)-[:IS_CHILD_OF]->(p)", {"r": r_yng})
                if mode == "tan_ph_only":
                    tan_ph = [r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE c.id IN $ids AND coalesce(c.is_placeholder, true) = true RETURN DISTINCT c.id, c.physique ORDER BY c.id", {"ids": rs[2:]})
                              if ph.skin_line_of(ph.get_physique(r[1])) == ph.SKIN_TANNED]
                    keep = set(tan_ph[:1])
                else:
                    keep = set(rs) if mode == "with_other" else {r_tan, r_yng}
                for other_r in [r for r in rs if r not in keep]:
                    conn.execute("MATCH (c:Character {id: $r})-[h:HOLDS_TITLE]->(:TitleNode) DELETE h", {"r": other_r})
                ph.harmonise_skin_lines_db(conn)
                _clear_marriages(conn, pid)
                wid = f"ch_sl_wskin_{mode}_{int(picks)}"
                _add_light_wife(conn, pid, wid, pdyn, picks)
                sl.ensure_starting_lineage(conn)
                harm = ph.harmonise_skin_lines_db(conn)
                w_sk = ph.skin_line_of(ph.get_physique(_one(conn, "MATCH (c:Character {id: $c}) RETURN c.physique", {"c": wid})[0]))
                rt_sk = ph.skin_line_of(ph.get_physique(_one(conn, "MATCH (c:Character {id: $c}) RETURN c.physique", {"c": r_tan})[0]))
                tp_sk = ph.skin_line_of(ph.get_physique(_one(conn, "MATCH (c:Character {id: 'ch_sl_tpar'}) RETURN c.physique")[0]))
                w_has_par = bool(_one(conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(:Character) RETURN c.id ORDER BY c.id LIMIT 1", {"c": wid}))
                ok_par = (not w_has_par) if mode == "alone_and_existing" else w_has_par
                check(f"I ({mode}, picks={picks}): harmonise==0, skin lines preserved, ok_par={ok_par}",
                      harm == 0 and ok_par and w_sk == ph.SKIN_LIGHT and rt_sk == ph.SKIN_TANNED and tp_sk == ph.SKIN_TANNED,
                      f"harm={harm} ok_par={ok_par} w={w_sk} r_tan={rt_sk} tpar={tp_sk}")
                conn.close()
                db.close()
            finally:
                shutil.rmtree(cdir, ignore_errors=True)


def test_king_start():
    print("\n[A, E, F] King start lineage, alliance, family tree fog, harmonise & idempotency")
    params = {
        "world_name": "SLKing", "seed": 5101, "map": {"num_counties": 20, "num_duchies": 3, "num_kingdoms": 2},
        "player": {
            "first_name": "Malcolm", "gender": "Male", "age": 32, "religion_id": "rel_norse", "realm_religion_id": "rel_norse",
            "ruler_tier": "King", "capital_name": "Northwatch", "marital_status": "married", "spouse": {"first_name": "Gyda", "age": 24},
            "household": {"extra_wives": 0, "concubines": 1, "concubine_ages": [22]}, "family_preset": "custom",
            "family_custom": {"father": False, "mother": False, "brothers": 0, "sisters": 0,
                              "children": 2, "child_ages": [4, 2], "child_parents": ["spouse", "concubine:1"]},
            "tastes": {"body_type": "full", "hair": "fair", "age_min": 18, "age_max": 28},
        },
        "enrich": False, "portraits": False, "world_faith_mix": "historical",
    }
    wdir, proc = _forge("king", params)
    try:
        check("A: King world forge succeeds", proc.returncode == 0,
              (proc.stdout[-800:] + proc.stderr[-800:]) if proc.returncode else "")
        if proc.returncode:
            return
        db = kuzu.Database(os.path.join(wdir, "world.kuzu"))
        conn = kuzu.Connection(db)
        pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0]
        ptop = _one(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.tier = 'King' RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid})[0]
        pdyn = _one(conn, "MATCH (p:Character {id: $p}) RETURN coalesce(p.dynasty, '')", {"p": pid})[0]
        p_seat = _one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
        wid, wname, wdob, wdyn, wphys = _one(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]-(w:Character) "
                                                   "RETURN w.id, w.name, w.dob, coalesce(w.dynasty, ''), coalesce(w.physique, '') ORDER BY w.id LIMIT 1", {"p": pid})
        wpars = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) RETURN p.id ORDER BY p.id", {"c": wid})]
        sym = _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN p.id ORDER BY p.id", {"c": wid})
        par_locs = [_one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": p}) for p in wpars]
        kid_par = _one(conn, "MATCH (w:Character {id: $w})-[:IS_PARENT_OF]->(k:Character)<-[:IS_PARENT_OF]-(p:Character {id: $p}) RETURN k.id ORDER BY k.id LIMIT 1", {"w": wid, "p": pid})
        conc_kid = _one(conn, "MATCH (c:Character)-[:CONCUBINE_OF]->(p:Character {id: $p}), (c)-[:IS_PARENT_OF]->(k:Character) RETURN k.id ORDER BY k.id LIMIT 1", {"p": pid})
        allies_now = alliances.allies_of(conn, ptop)
        w_age_now = 1066 - wdob.year - ((1, 1) < (wdob.month, wdob.day))
        check("A: primary wife keeps first name 'Gyda', age 24, outside house, natal parents anchored away, children intact, valid alliance",
              wname.startswith("Gyda ") and w_age_now == 24 and wdyn and wdyn != pdyn and wpars and [r[0] for r in sym] == wpars
              and all(pl and (not p_seat or pl[0] != p_seat[0]) for pl in par_locs) and bool(kid_par) and bool(conc_kid)
              and len(allies_now) == 1 and not alliances.related(conn, ptop, allies_now[0]),
              f"w={(wname, wdob, w_age_now, wdyn)} wpars={wpars} par_locs={par_locs} allies={allies_now}")
        harm = ph.harmonise_skin_lines_db(conn)
        ws = ph.get_physique(wphys) or {}
        idem = sl.ensure_starting_lineage(conn)
        check("F: harmonise_skin_lines_db == 0, tastes preserved on spouse, ensure_starting_lineage idempotent",
              harm == 0 and ws.get("body_fat") in ("soft", "stout-fat") and ws.get("hair_colour") in ("fair", "flaxen")
              and idem == {"wives": 0, "concubines": 0, "alliances": 0},
              f"harm={harm} fat={ws.get('body_fat')} hair={ws.get('hair_colour')} idem={idem}")
        conn.close()
        db.close()
        os.environ["SOVEREIGN_WORLD_DIR"] = wdir
        import main as _main_app, player_api as _pa  # noqa: E402
        tree = _pa.character_tree(wid, debug=False)
        tnodes = {n["id"]: n for n in (tree.get("nodes") or [])}
        par_hit = any(p in tnodes and not tnodes[p].get("debug_only") and tnodes[p].get("house") for p in wpars)
        check("E: character_tree(spouse_id) opens natal house without debug=1", par_hit,
              f"tnodes={[(k, v.get('house'), v.get('debug_only')) for k, v in tnodes.items()]}")
        _main_app.conn.close()
        _main_app.db.close()
    finally:
        shutil.rmtree(wdir, ignore_errors=True)


if __name__ == "__main__":
    test_concubines_and_polygyny()
    test_female_and_age_edges()
    test_skin_line_guards()
    test_king_start()
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)
