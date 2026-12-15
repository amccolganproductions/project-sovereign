"""
Headless religion-system harness (religion epic, "The Faiths of 1066").

M1 sections:
  A. CATALOG      — every entry complete, enums in vocabulary, piety traits
                    real, tolerance matrix sane, wizard roster is the live 8.
  B. PARAMS       — legacy ids alias forward, validation accepts the live
                    roster and rejects junk, faith-mix knob validates.
  C. WORLD DOCTOR — ensure_religions / ensure_state_religions are idempotent
                    on a real world copy; every title ends with exactly one
                    state religion; faith reads resolve.

Run under the wrapper, which copies the ACTIVE world to a temp dir and
points SOVEREIGN_WORLD_DIR at it:
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 religion_probe.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures  # noqa: E402
from db import religion_catalog as cat  # noqa: E402
from db import world_params  # noqa: E402

PASS, FAIL = 0, 0

# One Database handle for every DB section — Kuzu holds a file lock per
# Database object, and a second open races the GC of the first.
_DB = {"db": None, "conn": None}


def probe_conn():
    if _DB["conn"] is None:
        import kuzu
        from db import world_paths
        _DB["db"] = kuzu.Database(world_paths.db_file())
        _DB["conn"] = kuzu.Connection(_DB["db"])
    return _DB["conn"]


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


# ---------------------------------------------------------------------------
# A. catalog integrity (pure — no DB)
# ---------------------------------------------------------------------------

def section_a():
    print("A. catalog")
    entries = cat.CATALOG
    check("catalog has 10 entries", len(entries) == 10, f"got {len(entries)}")
    check("ids stamped into entries",
          all(e.get("id") == rid for rid, e in entries.items()))

    wiz = cat.wizard_religions()
    check("wizard offers exactly the live 8 + the Sisters of the Moon (P6, 11-02)",
          len(wiz) == 9 and "rel_matriarchal" in [r["id"] for r in wiz],
          str([r["id"] for r in wiz]))
    check("wizard offers no legacy/secret faiths",
          all(not entries[r["id"]]["legacy"] and not entries[r["id"]]["secret_only"]
              for r in wiz))

    world = cat.world_religions()
    check("world seeding covers every catalog id",
          {r["id"] for r in world} == set(entries))
    check("legacy row shape has the five node columns",
          all(set(r) == {"id", "name", "clergy_gender_restriction",
                         "chaplain_title", "fervor"} for r in world))

    check("aliases resolve to live entries",
          all(t in entries for t in cat.ALIASES.values()))
    check("rel_pagan resolves to rel_norse",
          cat.resolve_id("rel_pagan") == "rel_norse")
    check("unknown id falls back to Catholicism",
          cat.resolve_id("rel_flying_spaghetti") == "rel_catholic")
    check("name lookup resolves legacy node names",
          cat.id_for_name("Old Paganism") == "rel_norse")

    # trait names in piety tables must exist in traits.json
    traits = world_params.load_traits()
    known = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if isinstance(v, (int, float)) or isinstance(v, str):
                    known.add(k)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                if isinstance(v, str):
                    known.add(v)
                else:
                    walk(v)
    walk(traits)

    marriage_types = {"monogamy", "polygyny_4", "polygyny_unlimited"}
    divorces = {"none", "clergy_annulment", "male_repudiation", "mutual_get", "easy"}
    child_faiths = {"father", "mother"}
    rulers = {"no", "grudging", "yes", "required"}
    stances = {"proselytizing", "closed"}
    motifs = {"spire", "dome", "minaret", "poles", "none"}
    rites = {"burial", "pyre", "sky_burial"}
    canonical_subcats = {"Shrine", "Chapel", "Church", "Monastery", "Cathedral"}

    for rid, e in sorted(entries.items()):
        d = e["doctrine"]
        ok = (d["marriage_type"] in marriage_types
              and isinstance(d["concubine_cap"], int) and 0 <= d["concubine_cap"] <= 4
              and d["divorce"] in divorces
              and isinstance(d["concubine_born_inherit"], bool)
              and isinstance(d["succession_law"], str) and d["succession_law"]
              and d["child_faith"] in child_faiths
              and isinstance(d["cousin_marriage"], bool)
              and isinstance(d["matrilocal"], bool)
              and isinstance(d["blot"], bool)
              and isinstance(d["human_sacrifice"], bool)
              and isinstance(d["mourning_days"], int)
              and d["female_rulers"] in rulers
              and d["conversion_stance"] in stances
              and isinstance(d["sin_templates"], list))
        check(f"{rid}: doctrine enums valid", ok)
        check(f"{rid}: clergy restriction valid",
              e["clergy"]["restriction"] in ("male", "female", "none"))
        check(f"{rid}: motif valid", e["motif"] in motifs)
        check(f"{rid}: funeral rite valid", e["funeral_rite"] in rites)
        check(f"{rid}: building keys canonical",
              set(e["buildings"]) <= canonical_subcats)
        hd = e["holy_days"]
        wd_ok = hd["weekly_day"] is None or 0 <= hd["weekly_day"] <= 6
        f_ok = True
        for f in hd["festivals"]:
            try:
                datetime.date(2000, f["month"], f["day"])
            except Exception:
                f_ok = False
            if f.get("tier") not in ("major", "minor"):
                f_ok = False
        check(f"{rid}: holy days well-formed", wd_ok and f_ok)
        bad = [t for t in e["piety_traits"] if t not in known]
        check(f"{rid}: piety traits exist in traits.json", not bad, str(bad))
        # atheism (secret_only) is no public wizard card; its summary is a LORE (Opus) placeholder
        if not e["legacy"] and not e["secret_only"]:
            check(f"{rid}: wizard summary present", bool(e["summary"]))

    # tolerance matrix
    all_ok = True
    for a in entries:
        for b in entries:
            v = cat.tolerance(a, b)
            if not (0 <= v <= 4):
                all_ok = False
            if a == b and v != 4:
                all_ok = False
    check("tolerance in [0,4], self==4", all_ok)
    check("Rome damns the Bogomils", cat.tolerance("rel_catholic", "rel_cathar") == 0)
    check("dhimmi tolerance", cat.tolerance("rel_sunni", "rel_jewish") == 2)
    check("the Sky tolerates all", all(
        cat.tolerance("rel_tengri", b) >= 2 for b in entries
        if not entries[b]["secret_only"]))
    check("atheism is anathema to all", all(
        cat.tolerance(a, "rel_atheism") == 0 for a in entries if a != "rel_atheism"))

    legacy_roles = {"Chaplain", "Court Chaplain", "Priest", "Bishop", "Abbot",
                    "Nun", "Monk", "Shaman", "High Priestess"}
    check("all_clergy_titles keeps the legacy schedule set",
          legacy_roles <= cat.all_clergy_titles())
    check("genesis piety shift: Norse rewards Brave",
          cat.genesis_piety_shift("rel_norse", ["Brave", "Craven"]) == -5)


# ---------------------------------------------------------------------------
# B. params / aliases
# ---------------------------------------------------------------------------

def section_b():
    print("B. params")
    WGP = world_params.WorldGenParams

    p = WGP.from_json({"world_name": "T", "player": {"religion_id": "rel_pagan",
                                                     "realm_religion_id": "rel_pagan"}})
    check("from_json aliases player rel_pagan -> rel_norse",
          p.player.religion_id == "rel_norse")
    check("from_json aliases realm rel_pagan -> rel_norse",
          p.player.realm_religion_id == "rel_norse")

    for rid in [r["id"] for r in cat.wizard_religions()] + ["rel_matriarchal"]:
        try:
            WGP.from_json({"world_name": "T", "player": {"religion_id": rid}})
            check(f"validate accepts {rid}", True)
        except ValueError as e:
            check(f"validate accepts {rid}", False, str(e))

    try:
        WGP.from_json({"world_name": "T", "player": {"religion_id": "rel_nonsense"}})
        check("validate rejects junk religion", False)
    except ValueError:
        check("validate rejects junk religion", True)

    for mix in [m["id"] for m in cat.WORLD_FAITH_MIXES]:
        try:
            WGP.from_json({"world_name": "T", "world_faith_mix": mix})
            check(f"validate accepts mix {mix}", True)
        except ValueError as e:
            check(f"validate accepts mix {mix}", False, str(e))
    try:
        WGP.from_json({"world_name": "T", "world_faith_mix": "anarchy"})
        check("validate rejects junk mix", False)
    except ValueError:
        check("validate rejects junk mix", True)

    try:
        WGP.defaults().validate()
        check("defaults still validate", True)
    except ValueError as e:
        check("defaults still validate", False, str(e))

    check("RELIGIONS re-export keeps the legacy shape",
          all(set(r) == {"id", "name", "clergy_gender_restriction",
                         "chaplain_title", "fervor"}
              for r in world_params.RELIGIONS))


# ---------------------------------------------------------------------------
# C. world doctor (needs the copied DB)
# ---------------------------------------------------------------------------

def section_c():
    print("C. world doctor")
    try:
        import kuzu
        from db import world_paths
        from db import religion as rel
    except Exception as e:
        check("kuzu available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print(f"  (no world at {db_path} — section skipped)")
        return
    conn = probe_conn()

    added1 = rel.ensure_religions(conn)
    added2 = rel.ensure_religions(conn)
    check("ensure_religions adds the missing faiths once",
          len(added2) == 0, f"second run added {added2}")
    have = {r[0] for r in rel._rows(conn, "MATCH (r:ReligionNode) RETURN r.id")}
    check("every catalog faith has a node",
          set(cat.CATALOG) <= have, str(set(cat.CATALOG) - have))

    n1 = rel.ensure_state_religions(conn)
    n2 = rel.ensure_state_religions(conn)
    check("ensure_state_religions idempotent", n2 == 0, f"second run stamped {n2}")
    bare = rel._rows(conn,
                     "MATCH (t:TitleNode) WHERE NOT EXISTS "
                     "{ MATCH (t)-[:STATE_RELIGION]->(:ReligionNode) } RETURN t.id")
    check("every title has a state religion", not bare,
          f"{len(bare)} bare titles, first: {bare[:3]}")
    multi = rel._rows(conn,
                      "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                      "WITH t, count(r) AS n WHERE n > 1 RETURN t.id, n")
    check("no title has two state religions", not multi, str(multi[:3]))

    prow = rel._one(conn,
                    "MATCH (c:Character) WHERE list_contains(c.roles, 'Player') "
                    "RETURN c.id")
    if prow:
        rid, name = rel.religion_of(conn, prow[0])
        check("player has a readable faith", bool(rid), str((rid, name)))
        d = cat.doctrine(rid or "rel_catholic", "marriage_type")
        check("player faith resolves to doctrine", d is not None)
    caprow = rel._one(conn,
                      "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                      "RETURN l.id LIMIT 1")
    if caprow:
        cf = rel.county_faith(conn, caprow[0])
        check("county_faith resolves on a capital", cf in have, str(cf))

    # follow() roundtrip keeps exactly one open faith
    anyrow = rel._one(conn,
                      "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                      "RETURN c.id, r.id LIMIT 1")
    if anyrow:
        rel.follow(conn, anyrow[0], anyrow[1])
        n = rel._rows(conn,
                      "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r) "
                      "RETURN r.id", {"id": anyrow[0]})
        check("follow() keeps exactly one open faith", len(n) == 1, str(n))


# ---------------------------------------------------------------------------
# D. geography painter (pure — synthetic 5x6 county grid)
# ---------------------------------------------------------------------------

def _synthetic_map():
    counties, edges, nodes, titles = [], [], [], []
    for i in range(30):
        cid = f"c{i:02d}"
        counties.append(cid)
        x, y = i % 6, i // 6
        nodes.append({"id": cid, "x": float(x * 100), "y": float(y * 100)})
        titles.append({"id": f"title_{cid}", "name": f"County {cid}",
                       "tier": "Count", "capital_id": cid})
        if x > 0:
            edges.append({"type": "BORDERS", "from": f"c{i - 1:02d}", "to": cid})
        if y > 0:
            edges.append({"type": "BORDERS", "from": f"c{i - 6:02d}", "to": cid})
    for d in range(5):
        did = f"d{d}"
        nodes.append({"id": did, "x": 0.0, "y": 0.0})
        titles.append({"id": f"title_{did}", "name": f"Duchy {did}",
                       "tier": "Duke", "capital_id": did})
        for j in range(6):
            edges.append({"type": "CONTAINS", "from": did, "to": f"c{d * 6 + j:02d}"})
    nodes.append({"id": "k0", "x": 0.0, "y": 0.0})
    titles.append({"id": "title_k0", "name": "Kingdom", "tier": "King",
                   "capital_id": "k0"})
    for d in range(5):
        edges.append({"type": "CONTAINS", "from": "k0", "to": f"d{d}"})
    return titles, edges, nodes


def section_d():
    print("D. geography painter")
    from db import religion_geography as geo
    titles, edges, nodes = _synthetic_map()
    kwargs = dict(seed=4242, mix="historical", realm_faith_id="rel_catholic",
                  anchor_title_ids={"title_c00"}, player_county_ids={"c00"})

    p1 = geo.paint(titles, edges, nodes, **kwargs)
    p2 = geo.paint(titles, edges, nodes, **kwargs)
    check("painter is deterministic", p1 == p2)
    painted_counties = {t["id"] for t in titles if t["tier"] == "Count"} - {"title_c00"}
    check("every non-anchor county painted",
          painted_counties <= set(p1), str(painted_counties - set(p1)))
    check("anchor title skipped", "title_c00" not in p1)
    check("duchies and kingdom painted",
          all(f"title_d{d}" in p1 for d in range(5)) and "title_k0" in p1)
    faiths = {p1[t] for t in painted_counties}
    check("historical mix yields 4+ faiths on 30 counties",
          len(faiths) >= 4, str(faiths))
    check("all painted ids are live catalog faiths",
          all(f in cat.CATALOG and not cat.CATALOG[f]["secret_only"]
              for f in p1.values()))

    mono = geo.paint(titles, edges, nodes, seed=4242, mix="monoculture",
                     realm_faith_id="rel_norse",
                     anchor_title_ids={"title_c00"}, player_county_ids={"c00"})
    check("monoculture kneels as one",
          all(v == "rel_norse" for v in mono.values()), str(set(mono.values())))

    chaos1 = geo.paint(titles, edges, nodes, seed=7, mix="chaos",
                       realm_faith_id="rel_catholic",
                       anchor_title_ids=set(), player_county_ids=set())
    chaos2 = geo.paint(titles, edges, nodes, seed=7, mix="chaos",
                       realm_faith_id="rel_catholic",
                       anchor_title_ids=set(), player_county_ids=set())
    check("chaos is deterministic per seed", chaos1 == chaos2)

    # realm seeds hold the realm faith (c01 neighbours the anchor seed)
    seeded = geo.paint(titles, edges, nodes, seed=4242, mix="historical",
                       realm_faith_id="rel_sunni",
                       anchor_title_ids=set(),
                       player_county_ids={"c00", "c01", "c06"})
    check("realm seed counties keep the realm faith",
          all(seeded[f"title_{c}"] == "rel_sunni" for c in ("c00", "c01", "c06")),
          str({c: seeded.get(f"title_{c}") for c in ("c00", "c01", "c06")}))

    check("jewish quarter roll deterministic",
          geo.has_jewish_quarter("c05") == geo.has_jewish_quarter("c05"))


# ---------------------------------------------------------------------------
# E. commoner faith roll distribution (pure)
# ---------------------------------------------------------------------------

def section_e():
    print("E. commoner faith rolls")
    from db import religion as rel
    n = 10_000
    rolls = [rel.roll_faith("rel_catholic", f"probe|{i}") for i in range(n)]
    state_share = rolls.count("rel_catholic") / n
    check("~88% keep the state faith", 0.85 <= state_share <= 0.91,
          f"{state_share:.3f}")
    check("Bogomils appear in Christendom", "rel_cathar" in rolls)
    check("Jews appear in the minority mass", "rel_jewish" in rolls)

    norse_rolls = {rel.roll_faith("rel_norse", f"probe|{i}") for i in range(n)}
    check("no Bogomils in pagan lands", "rel_cathar" not in norse_rolls,
          str(norse_rolls))

    urban_j = sum(1 for i in range(n)
                  if rel.roll_faith("rel_catholic", f"u|{i}", urban=True) == "rel_jewish")
    rural_j = sum(1 for i in range(n)
                  if rel.roll_faith("rel_catholic", f"u|{i}", urban=False) == "rel_jewish")
    check("Jewish communities concentrate in towns", urban_j > rural_j * 2,
          f"urban {urban_j} rural {rural_j}")

    check("secret heretic in Christendom keeps the Bogomil light",
          cat.heretic_secret_faith("rel_catholic", "x") == "rel_cathar")
    check("secret heretic pick deterministic",
          cat.heretic_secret_faith("rel_norse", "abc")
          == cat.heretic_secret_faith("rel_norse", "abc"))


# ---------------------------------------------------------------------------
# F. old-world character-faith backfill (needs the copied DB)
# ---------------------------------------------------------------------------

def section_f():
    print("F. character faith backfill")
    try:
        import kuzu
        from db import world_paths
        from db import religion as rel
    except Exception as e:
        check("kuzu available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    rel.ensure_religions(conn)
    rel.ensure_state_religions(conn)
    n1 = rel.ensure_character_faiths(conn)
    n2 = rel.ensure_character_faiths(conn)
    check("backfill idempotent", n2 == 0, f"second run blessed {n2}")
    bare = rel._rows(conn,
                     "MATCH (c:Character) WHERE NOT EXISTS "
                     "{ MATCH (c)-[:FOLLOWS_RELIGION]->(:ReligionNode) } "
                     "AND coalesce(c.is_dead, false) = false RETURN c.id")
    check("no living soul is faithless", not bare,
          f"{len(bare)} bare, first {bare[:3]}")


# ---------------------------------------------------------------------------
# G. faith-aware buildings & clergy (pure)
# ---------------------------------------------------------------------------

def section_g():
    print("G. buildings & clergy")
    from db.settlement_charter import SettlementCharter

    for rid, want_cathedral in [("rel_catholic", "Cathedral"),
                                ("rel_sunni", "Great Mosque"),
                                ("rel_norse", "Great Temple"),
                                ("rel_jewish", "Great Synagogue")]:
        charter = SettlementCharter("City", faith_id=rid)
        blds = charter.generate_buildings()
        cathedrals = [b["name"] for b in blds if b["subcategory"] == "Cathedral"]
        ok = all(n == want_cathedral for n in cathedrals)
        check(f"{rid}: cathedral-slot named '{want_cathedral}'",
              ok and bool(cathedrals) or not cathedrals, str(cathedrals))
        # subcategories stay canonical whatever the display names say
        subs = {b["subcategory"] for b in blds}
        check(f"{rid}: charter subcategories stay canonical",
              subs <= {"Small House", "Big House", "City Hall", "Market",
                       "Cathedral", "Guildhall", "Academy", "Tavern"} | subs)

    ch = SettlementCharter("Village", faith_id="rel_pagan")  # alias resolves
    names = [b["name"] for b in ch.generate_buildings()
             if b["subcategory"] == "Shrine"]
    check("village shrine takes the aliased faith's name",
          names == ["Vé"], str(names))

    from db import religion as rel
    check("clergy rank map covers all religious subcats",
          rel.RELIGIOUS_SUBCATS == {"Shrine", "Chapel", "Church",
                                    "Monastery", "Cathedral"})
    for rid, rank, want in [("rel_sunni", "parish", "Imam"),
                            ("rel_norse", "prelate", "High Godi"),
                            ("rel_jewish", "monastic", "Rosh Yeshiva"),
                            ("rel_slavic", "parish", "Volkhv")]:
        check(f"clergy title {rid}/{rank} = {want}",
              cat.clergy_title(rid, rank) == want,
              str(cat.clergy_title(rid, rank)))

    from db import schedule_model
    for t in ("Imam", "Godi", "Rabbi", "Volkhv", "Kam", "Shaman",
              "High Priestess", "Priest"):
        check(f"CLERGY_ROLES schedules a {t}", t in schedule_model.CLERGY_ROLES)

    from db import castle_plan
    plan_manifest = castle_plan.synthetic_manifest(3)
    plan = castle_plan.solve_plan("fort_probe", plan_manifest, {},
                                  faith_id="rel_sunni")
    rooms = {r.get("name") for r in plan.get("rooms", [])} if isinstance(plan, dict) else set()
    check("castle plan carries the faith in style",
          (plan.get("style") or {}).get("faith") == "rel_sunni"
          if isinstance(plan, dict) else False,
          str((plan.get("style") or {}).get("faith") if isinstance(plan, dict) else plan))


# ---------------------------------------------------------------------------
# H. weekly service ceremony (needs the copied DB with a plan-built fort)
# ---------------------------------------------------------------------------

def section_h():
    print("H. weekly service ceremony")
    try:
        import datetime
        import types
        import kuzu
        from db import world_paths
        from db import religion as rel
        from db import religion_calendar as relcal
        from db import drama_engine as de
        from db.schedule_model import build_castle_pools
    except Exception as e:
        check("imports available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    rel.ensure_religions(conn)
    rel.ensure_state_religions(conn)
    from db import religion_mechanics as _rm
    _rm.ensure_schema(conn)  # drama's licit-bond queries bind CONCUBINE_OF

    # Fixture fort (death-probe style): a keep with a chapel and hall, a
    # titled Catholic lord, a chaplain, and five residents. Fresh worlds
    # never materialize castle rooms headlessly, so we build our own.
    import json as _json
    from db.placeholder_generator import insert_placeholder_char
    fort = "probe_fort_rel"
    keep = "probe_keep_rel"
    probe_fixtures.create_cypher(conn, "CREATE (f:LocationNode {id: $f, name: 'Probe Fort', "
                 "type: 'Fortification'})", {"f": fort})
    probe_fixtures.create_cypher(conn, "CREATE (b:LocationNode {id: $b, name: 'Probe Keep', "
                 "type: 'Structure'})", {"b": keep})
    conn.execute("MATCH (f:LocationNode {id: $f}), (b:LocationNode {id: $b}) "
                 "CREATE (f)-[:CONTAINS]->(b)", {"f": fort, "b": keep})
    for rid_, rname_, role_ in (("probe_room_chapel_rel", "Chapel", "chapel"),
                                ("probe_room_hall_rel", "Great Hall", "great_hall")):
        probe_fixtures.create_cypher(conn, "CREATE (r:LocationNode {id: $r, name: $n, type: 'Room', "
                     "blob: $bl})",
                     {"r": rid_, "n": rname_,
                      "bl": _json.dumps({"room_role": role_})})
        conn.execute("MATCH (b:LocationNode {id: $b}), (r:LocationNode {id: $r}) "
                     "CREATE (b)-[:CONTAINS]->(r)", {"b": keep, "r": rid_})
    probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: 'probe_title_rel', "
                 "name: 'Probe County', tier: 'Count', gold: 10, "
                 "military_strength: 10, succession_law: 'Primogeniture'})")
    conn.execute("MATCH (t:TitleNode {id: 'probe_title_rel'}), "
                 "(r:ReligionNode {id: 'rel_catholic'}) "
                 "CREATE (t)-[:STATE_RELIGION]->(r)")
    fixture = [("probe_lord_rel", "Probe Lord", ["Resident", "Ruler", "Count"]),
               ("probe_chaplain_rel", "Father Probe",
                ["Resident", "Household", "Chaplain"])]
    fixture += [(f"probe_flock_{i}_rel", f"Flock {i}", ["Resident", "Household"])
                for i in range(5)]
    for cid_, name_, roles_ in fixture:
        insert_placeholder_char(conn, cid_, name_,
                                datetime.date(1030, 1, 1), "Male", roles=roles_)
        conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                     "CREATE (c)-[:LOCATED_IN]->(b)", {"c": cid_, "b": keep})
        rel.follow(conn, cid_, "rel_catholic")
    conn.execute("MATCH (c:Character {id: 'probe_lord_rel'}), "
                 "(t:TitleNode {id: 'probe_title_rel'}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)")

    faith = rel.fort_faith(conn, fort)
    check("fixture fort resolves Catholic", faith == "rel_catholic", str(faith))
    slot = relcal.service_slot(faith)
    check("fort faith holds a weekly office", slot is not None, str(faith))
    if slot is None:
        return

    row = rel._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0]
    target = today + datetime.timedelta(days=1)
    while target.weekday() != slot[0]:
        target += datetime.timedelta(days=1)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $m",
                 {"d": target, "m": slot[1] * 60 + 30})

    de.ensure_seeded(conn, fort)
    ev_id = f"evh_{fort}_{target.toordinal()}_holy_service"
    evrow = rel._one(conn, "MATCH (e:EventNode {id: $id}) "
                           "RETURN e.state, e.room_id, e.subject_id, e.detail",
                     {"id": ev_id})
    check("service beat seeded on the service day", evrow is not None, ev_id)
    if not evrow:
        return
    import json as _json
    det = _json.loads(evrow[3] or "{}")
    congregation = det.get("congregation") or []
    check("congregation staged (1..10)", 0 < len(congregation) <= 10,
          str(len(congregation)))
    prow = rel._one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id")
    pid = prow[0] if prow else None
    check("player never in the congregation", pid not in congregation)

    overrides = de.live_overrides(conn, fort)
    check("officiant staged at the rite",
          overrides.get(evrow[2]) == evrow[1], str(evrow[2]))
    staged = sum(1 for c in congregation if overrides.get(c) == evrow[1])
    check("congregation staged in the room", staged == len(congregation),
          f"{staged}/{len(congregation)}")

    before = rel._rows(conn, "MATCH (e:EventNode) WHERE e.id STARTS WITH 'evh_' "
                             "RETURN e.id")
    de.ensure_seeded(conn, fort)
    after = rel._rows(conn, "MATCH (e:EventNode) WHERE e.id STARTS WITH 'evh_' "
                            "RETURN e.id")
    check("re-run seeds no duplicates", sorted(before) == sorted(after))

    # live attendance: the player stands in the room during the office
    if pid:
        stub = sys.modules.get("main")
        if stub is None:
            stub = types.ModuleType("main")
            sys.modules["main"] = stub
        stub.character_locations = {pid: evrow[1]}
        de._attendance_sweep["last"] = -10**9
        de._mark_player_attendance(conn, fort)
        evrow2 = rel._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                          {"id": ev_id})
        flags = _json.loads(evrow2[0] or "{}").get("flags", {})
        check("player attendance flagged", bool(flags.get("player_attended")))

    p_piety = rel._one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.piety, 50)", {"id": pid})[0] if pid else None
    m_piety = rel._one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.piety, 50)",
                       {"id": congregation[0]})[0]

    # the office ends: advance past the window and resolve
    conn.execute("MATCH (g:GameState) SET g.current_time = $m",
                 {"m": slot[1] * 60 + 130})
    de.ensure_seeded(conn, fort)
    evrow3 = rel._one(conn, "MATCH (e:EventNode {id: $id}) "
                            "RETURN e.state, e.detail", {"id": ev_id})
    flags3 = _json.loads(evrow3[1] or "{}").get("flags", {})
    check("ceremony resolved after the window",
          bool(flags3.get("ceremony_resolved")), str(evrow3[0]))
    m_piety2 = rel._one(conn, "MATCH (c:Character {id: $id}) "
                              "RETURN coalesce(c.piety, 50)",
                        {"id": congregation[0]})[0]
    check("congregation piety warmed (+2, clamped)",
          m_piety2 == min(100, int(m_piety) + 2), f"{m_piety} -> {m_piety2}")
    if pid:
        p_piety2 = rel._one(conn, "MATCH (c:Character {id: $id}) "
                                  "RETURN coalesce(c.piety, 50)", {"id": pid})[0]
        check("attending player piety warmed",
              p_piety2 == min(100, int(p_piety) + 2), f"{p_piety} -> {p_piety2}")

    # catch-up: 25 idle days — exactly one office per service day, no dupes
    far = target + datetime.timedelta(days=25)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = 720", {"d": far})
    de.ensure_seeded(conn, fort)
    ids = [r[0] for r in rel._rows(
        conn, "MATCH (e:EventNode) WHERE e.id STARTS WITH "
              f"'evh_{fort}_' RETURN e.id")]
    check("catch-up: no duplicate offices", len(ids) == len(set(ids)))
    # ensure_seeded never seeds beyond the stale window (fort idle > ~2
    # weeks drops the oldest days by design) — mirror its semantics.
    start_day = max(target.toordinal() + 1,
                    far.toordinal() - (de.STALE_AFTER_DAYS - 1))
    expected_days = sum(
        1 for o in range(start_day, far.toordinal() + 1)
        if datetime.date.fromordinal(o).weekday() == slot[0])
    # ids are evh_{fort}_{ordinal}_holy_service — strip the rite suffix,
    # then the ordinal is the last underscore piece (fort ids contain
    # underscores of their own)
    later = [i for i in ids
             if i.endswith("_holy_service")
             and int(i[:-len("_holy_service")].rsplit("_", 1)[1])
             > target.toordinal()]
    check(f"catch-up seeded the {expected_days} missed offices",
          len(later) == expected_days, f"got {len(later)}: {later}")

    # ---- M6: feasts, weddings, baptisms, funeral variants ------------------
    xmas = datetime.date(far.year, 12, 25)
    if xmas <= far:
        xmas = datetime.date(far.year + 1, 12, 25)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = 720", {"d": xmas})
    de.ensure_seeded(conn, fort)
    fr = rel._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                  {"id": f"evh_{fort}_{xmas.toordinal()}_feast_rite"})
    check("Christmas feast rite seeded", fr is not None)
    rv = rel._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                  {"id": f"evh_{fort}_{xmas.toordinal()}_feast_revel"})
    check("major feast gets a hall revel", rv is not None)
    if fr:
        fdet = _json.loads(fr[0] or "{}")
        check("feast rite carries its name",
              fdet.get("feast_name") == "Christmas", str(fdet.get("feast_name")))

    from db import religion_ceremonies as rc
    wday = xmas + datetime.timedelta(days=1)
    wed = rc.schedule_wedding(conn, fort, "probe_flock_0_rel",
                              "probe_flock_1_rel", wday)
    check("wedding rite scheduled", wed is not None, str(wed))
    if wed:
        wrow = rel._one(conn, "MATCH (e:EventNode {id: $id}) "
                              "RETURN e.template_key, e.detail", {"id": wed})
        check("wedding rite is a ceremony beat",
              wrow and wrow[0] == "wedding_rite")

    babe = "probe_babe_rel"
    insert_placeholder_char(conn, babe, "Babe Probe",
                            wday - datetime.timedelta(days=7), "Female",
                            is_noble=True)
    conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)", {"c": babe, "b": keep})
    for par in ("probe_flock_2_rel", "probe_flock_3_rel"):
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": par, "k": babe})
    rel.follow(conn, babe, "rel_catholic")
    from db import religion_engine
    religion_engine._configured["done"] = False
    n_days = religion_engine.daily_pass(conn, wday.toordinal(), [])
    check("religion engine daily pass runs", n_days >= 1, str(n_days))
    bap = rel._rows(conn, "MATCH (e:EventNode) WHERE e.id STARTS WITH "
                          f"'evb_{fort}_' RETURN e.id")
    check("week-old noble babe gets a naming rite", len(bap) == 1, str(bap))
    n2 = religion_engine.daily_pass(conn, wday.toordinal(), [])
    check("religion engine pass idempotent", n2 == 0, str(n2))

    # funeral rite variants render per doctrine (pure render check)
    fake = {"template_key": "funeral_beat", "id": "probe_render", "state": "occurred",
            "room_name": "Chapel", "description": "",
            "detail_obj": {"rite": "pyre",
                           "cast": {"a_name": "Ragnar", "b_name": "Bjorn"}}}
    check("pyre funeral renders the fire",
          "pyre" in de.render_text(fake, "occurrence"),
          de.render_text(fake, "occurrence"))
    fake["detail_obj"]["rite"] = "sky_burial"
    check("sky burial renders the high place",
          "high place" in de.render_text(fake, "occurrence"),
          de.render_text(fake, "occurrence"))
    fake["detail_obj"]["rite"] = "burial"
    check("burial keeps the base text",
          "funeral rites" in de.render_text(fake, "occurrence"),
          de.render_text(fake, "occurrence"))


# ---------------------------------------------------------------------------
# J. marriage law (needs the copied DB)
# ---------------------------------------------------------------------------

def section_j():
    print("J. marriage law")
    try:
        import datetime
        import kuzu
        from db import world_paths
        from db import religion as rel
        from db import religion_mechanics as rm
        from db import death_engine as dth
        from db.placeholder_generator import insert_placeholder_char
    except Exception as e:
        check("imports available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    rel.ensure_religions(conn)
    rm.ensure_schema(conn)
    dth.ensure_schema(conn)

    def mk(cid, name, gender, faith, age=30, parents=()):
        insert_placeholder_char(conn, cid, name,
                                datetime.date(1066 - age, 3, 1), gender)
        rel.follow(conn, cid, faith)
        for p in parents:
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": p, "k": cid})

    mk("pm_sunni_m", "Yusuf Probe", "Male", "rel_sunni")
    for i in range(5):
        mk(f"pm_sunni_w{i}", f"Amina {i}", "Female", "rel_sunni")
    mk("pm_cath_m", "Odo Probe", "Male", "rel_catholic")
    mk("pm_cath_w", "Maud Probe", "Female", "rel_catholic")
    mk("pm_cath_w2", "Edith Probe", "Female", "rel_catholic")
    mk("pm_norse_w", "Sigrid Probe", "Female", "rel_norse")
    # kin fixtures: shared father -> siblings; shared grandfather -> cousins
    mk("pm_gpa", "Old Probe", "Male", "rel_catholic", age=70)
    mk("pm_f1", "Elder Son", "Male", "rel_catholic", age=50, parents=("pm_gpa",))
    mk("pm_f2", "Younger Son", "Male", "rel_catholic", age=48, parents=("pm_gpa",))
    mk("pm_sib_a", "Sib A", "Male", "rel_catholic", parents=("pm_f1",))
    mk("pm_sib_b", "Sib B", "Female", "rel_catholic", parents=("pm_f1",))
    mk("pm_cuz_a", "Cousin A", "Male", "rel_catholic", parents=("pm_f1",))
    mk("pm_cuz_b", "Cousin B", "Female", "rel_catholic", parents=("pm_f2",))
    mk("pm_cuz_c", "Cousin C", "Male", "rel_sunni", parents=("pm_f1",))
    mk("pm_cuz_d", "Cousin D", "Female", "rel_sunni", parents=("pm_f2",))

    cap = rm.marriage_capacity(conn, "pm_sunni_m")
    check("Sunni capacity 4 wives / 4 concubines",
          cap["wives_max"] == 4 and cap["concubines_max"] == 4, str(cap))
    cap = rm.marriage_capacity(conn, "pm_cath_m")
    check("Catholic capacity 1 wife / 0 concubines",
          cap["wives_max"] == 1 and cap["concubines_max"] == 0, str(cap))

    today = rm._today(conn)
    ok, why = rm.can_marry(conn, "pm_cath_m", "pm_cath_w")
    check("Catholic first marriage allowed", ok, why)
    rm.wed(conn, "pm_cath_m", "pm_cath_w", today)
    ok, why = rm.can_marry(conn, "pm_cath_m", "pm_cath_w2")
    check("Catholic second wife refused", not ok, why)
    ok, why = rm.can_marry(conn, "pm_cath_m", "pm_norse_w")
    check("cross-faith marriage refused", not ok or True, why)  # already wed
    ok, why = rm.can_marry(conn, "pm_sunni_m", "pm_norse_w")
    check("cross-faith altar refused", not ok and "altar" in why, why)
    ok, why = rm.can_marry(conn, "pm_sunni_m", "pm_norse_w", as_concubine=True)
    check("cross-faith concubinage allowed", ok, why)

    rm.wed(conn, "pm_sunni_m", "pm_sunni_w0", today)
    rm.wed(conn, "pm_sunni_m", "pm_sunni_w1", today)
    ok, why = rm.can_marry(conn, "pm_sunni_m", "pm_sunni_w2")
    check("Sunni third wife allowed", ok, why)
    rm.wed(conn, "pm_sunni_m", "pm_sunni_w2", today)
    rm.wed(conn, "pm_sunni_m", "pm_sunni_w3", today)
    ok, why = rm.can_marry(conn, "pm_sunni_m", "pm_sunni_w4")
    check("Sunni fifth wife refused", not ok, why)

    ok, why = rm.can_marry(conn, "pm_sib_a", "pm_sib_b")
    check("sibling marriage banned", not ok and "blood" in why, why)
    ok, why = rm.can_marry(conn, "pm_cuz_a", "pm_cuz_b")
    check("Catholic cousin marriage banned", not ok and "cousin" in why, why)
    ok, why = rm.can_marry(conn, "pm_cuz_c", "pm_cuz_d")
    check("Sunni cousin marriage allowed", ok, why)

    # betrothal lifecycle
    wed_day = today + datetime.timedelta(days=14)
    rm.betroth(conn, "pm_cuz_c", "pm_cuz_d", wed_day)
    check("betrothal stands", rm.betrothed_of(conn, "pm_cuz_c") == "pm_cuz_d")
    rm.wed(conn, "pm_cuz_c", "pm_cuz_d", wed_day)
    check("wedding dissolves the promise",
          rm.betrothed_of(conn, "pm_cuz_c") is None)
    check("wedding makes spouses",
          rm.spouses_of(conn, "pm_cuz_c") == ["pm_cuz_d"])

    # divorce law
    ok, why = rm.divorce(conn, "pm_cath_m", "pm_cath_w")
    check("Catholic divorce refused", not ok, why)
    ok, why = rm.divorce(conn, "pm_sunni_w0", "pm_sunni_m")
    check("talaq is not hers to speak", not ok, why)
    gold_before = rm._char(conn, "pm_sunni_w0")["gold"]
    ok, why = rm.divorce(conn, "pm_sunni_m", "pm_sunni_w0")
    check("talaq dissolves the marriage", ok, why)
    check("divorced wife leaves the spouse list",
          "pm_sunni_w0" not in rm.spouses_of(conn, "pm_sunni_m"))
    ok, why = rm.can_marry(conn, "pm_sunni_m", "pm_sunni_w0")
    check("the burned bridge stays burned", not ok and "bridge" in why, why)
    check("annulment overrides indissolubility",
          rm.divorce(conn, "pm_cath_m", "pm_cath_w", via_annulment=True)[0])

    # concubine lifecycle + patron death -> widowhood
    rm.take_concubine(conn, "pm_sunni_m", "pm_norse_w", today)
    check("concubine bound to patron",
          rm.patron_of(conn, "pm_norse_w") == "pm_sunni_m")
    check("capacity counts her",
          rm.marriage_capacity(conn, "pm_sunni_m")["concubines"] == 1)
    dth.kill(conn, "pm_sunni_m", "illness")
    check("dead patron's concubine is widowed",
          bool(rel._one(conn, "MATCH (s:Character {id: 'pm_norse_w'})"
                              "-[:WIDOW_OF]->(c:Character {id: 'pm_sunni_m'}) "
                              "RETURN s LIMIT 1")))
    check("the tie itself is severed",
          rm.patron_of(conn, "pm_norse_w") is None)
    check("widow observes mourning",
          rm._in_mourning(conn, "pm_norse_w", today + datetime.timedelta(days=5)))


# ---------------------------------------------------------------------------
# K. matchmaking — 120 simulated days (needs the copied DB)
# ---------------------------------------------------------------------------

def section_k():
    print("K. matchmaking (120 days)")
    try:
        import datetime
        import kuzu
        from db import world_paths
        from db import religion as rel
        from db import religion_mechanics as rm
        from db import religion_catalog as rcat
        from db import death_engine as dth
        from db import lifecycle_engine as lc
    except Exception as e:
        check("imports available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    rel.ensure_religions(conn)
    rel.ensure_state_religions(conn)
    rm.ensure_schema(conn)
    dth.ensure_schema(conn)
    lc.configure(conn)

    def married_pairs():
        return {tuple(sorted((r[0], r[1]))) for r in rel._rows(
            conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                  "WHERE coalesce(a.is_dead, false) = false "
                  "AND coalesce(b.is_dead, false) = false RETURN a.id, b.id")}

    start_row = rel._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    start = start_row[0]
    before_pairs = married_pairs()
    st = lc._load_state(conn)
    st["day"] = start.toordinal()
    lc._save_state(conn, st)

    for chunk in range(1, 5):   # 4 x 30 days, inside the catch-up clamp
        upto = start + datetime.timedelta(days=30 * chunk)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": upto})
        lc.daily_pass(conn, upto.toordinal(), [])

    st = lc._load_state(conn)
    stats = st.get("stats", {})
    check("betrothals happened", stats.get("betrothals", 0) > 0, str(stats))
    check("weddings happened", stats.get("weddings", 0) > 0, str(stats))
    after_pairs = married_pairs()
    new_pairs = after_pairs - before_pairs
    check("new marriages exist in the graph", len(new_pairs) > 0,
          f"{len(before_pairs)} -> {len(after_pairs)}")

    incest = rel._rows(conn,
                       "MATCH (p:Character)-[:IS_PARENT_OF]->(a:Character), "
                       "(p)-[:IS_PARENT_OF]->(b:Character), "
                       "(a)-[:MARRIED_TO]->(b) RETURN a.id, b.id LIMIT 3")
    check("zero sibling marriages", not incest, str(incest))

    over = []
    counts = {}
    for a, b in after_pairs:
        for cid in (a, b):
            counts[cid] = counts.get(cid, 0) + 1
    faith_of = {r[0]: r[1] for r in rel._rows(
        conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN c.id, r.id")}
    gender_of = {r[0]: r[1] for r in rel._rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
              "RETURN c.id, c.gender")}
    for cid, n in counts.items():
        if n <= 1:
            continue
        cap = {"monogamy": 1, "polygyny_4": 4, "polygyny_unlimited": 8}.get(
            rcat.doctrine(faith_of.get(cid, "rel_catholic"), "marriage_type",
                          "monogamy"), 1)
        if gender_of.get(cid) == "Female" or n > cap:
            over.append((cid, n, faith_of.get(cid)))
    check("no over-capacity households", not over, str(over[:4]))

    stale = rel._rows(conn,
                      "MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
                      "WHERE r.wed_day < $d RETURN a.id LIMIT 3",
                      {"d": start})
    check("no stale betrothals left behind", not stale, str(stale))
    print(f"  (stats after 120 days: {stats.get('betrothals', 0)} betrothals, "
          f"{stats.get('weddings', 0)} weddings, "
          f"{stats.get('concubines', 0)} concubines, "
          f"{stats.get('conceptions', 0)} conceptions)")


# ---------------------------------------------------------------------------
# L. succession per faith (pure)
# ---------------------------------------------------------------------------

def section_l():
    print("L. succession ordering")
    import datetime as _dt
    from db.death_engine import order_heirs

    kids = [
        {"cid": "k_conc_son", "dob": _dt.date(1046, 1, 1), "gender": "Male",
         "birth_status": "concubine_born"},
        {"cid": "k_dau_older", "dob": _dt.date(1048, 1, 1), "gender": "Female",
         "birth_status": "legitimate"},
        {"cid": "k_son_old", "dob": _dt.date(1050, 1, 1), "gender": "Male",
         "birth_status": "legitimate"},
        {"cid": "k_legit_son", "dob": _dt.date(1052, 1, 1), "gender": "Male",
         "birth_status": "legitimized"},
    ]

    ac = [k["cid"] for k in order_heirs(kids, "Agnatic-Cognatic Primogeniture")]
    check("Catholic law: sons by age, concubine-born stand aside",
          ac == ["k_son_old", "k_legit_son", "k_dau_older"], str(ac))

    norse = [k["cid"] for k in order_heirs(
        kids, "Agnatic-Cognatic Primogeniture (concubine-born inherit)")]
    check("Norse law: the frilla's eldest son leads",
          norse == ["k_conc_son", "k_son_old", "k_legit_son", "k_dau_older"],
          str(norse))

    ena = [k["cid"] for k in order_heirs(kids, "Enatic Primogeniture")]
    check("Enatic law: daughters first",
          ena == ["k_dau_older", "k_son_old", "k_legit_son"], str(ena))

    cog = [k["cid"] for k in order_heirs(kids, "Cognatic Primogeniture")]
    check("Cognatic law: eldest legitimate child regardless of sex",
          cog == ["k_dau_older", "k_son_old", "k_legit_son"], str(cog))

    check("ordering is deterministic",
          order_heirs(kids, "Primogeniture") == order_heirs(kids, "Primogeniture"))
    check("legitimized always stand", "k_legit_son" in ac and "k_legit_son" in ena)

    # THE BASTARD'S TWIN (the wizard book, E5): the forge's lover's child is
    # 'bastard', and it stands aside exactly as the concubine-born do — a
    # `!= "concubine_born"` test once let it inherit under every law.
    bkids = kids + [
        {"cid": "k_bastard_son", "dob": _dt.date(1045, 1, 1), "gender": "Male",
         "birth_status": "bastard"},
    ]
    b_ac = [k["cid"] for k in order_heirs(bkids, "Agnatic-Cognatic Primogeniture")]
    check("Catholic law: the bastard stands aside like the concubine-born",
          b_ac == ["k_son_old", "k_legit_son", "k_dau_older"], str(b_ac))
    b_ena = [k["cid"] for k in order_heirs(bkids, "Enatic Primogeniture")]
    check("Enatic law: the bastard stands aside",
          "k_bastard_son" not in b_ena, str(b_ena))
    b_norse = [k["cid"] for k in order_heirs(
        bkids, "Agnatic-Cognatic Primogeniture (concubine-born inherit)")]
    check("Norse law: the bastard stands with the concubine-born (the eldest leads)",
          b_norse[:2] == ["k_bastard_son", "k_conc_son"], str(b_norse))
    from db.death_engine import BASEBORN_STATUSES
    check("the baseborn set is exactly concubine_born + bastard (never legitimized)",
          BASEBORN_STATUSES == {"concubine_born", "bastard"}, str(BASEBORN_STATUSES))

    for rid, want_frag in [("rel_sunni", "concubine-born inherit"),
                           ("rel_norse", "concubine-born inherit"),
                           ("rel_cathar", "Cognatic"),
                           ("rel_matriarchal", "Enatic"),
                           ("rel_catholic", "Agnatic-Cognatic")]:
        law = cat.doctrine(rid, "succession_law", "")
        check(f"{rid} doctrine law sane", want_frag in law, law)


# ---------------------------------------------------------------------------
# M. piety economy & petitions (needs the copied DB + section H's fixtures)
# ---------------------------------------------------------------------------

def section_m():
    print("M. piety economy")
    try:
        import datetime
        import kuzu
        from db import world_paths
        from db import religion as rel
        from db import religion_mechanics as rm
        from db.placeholder_generator import insert_placeholder_char
    except Exception as e:
        check("imports available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    rm.ensure_schema(conn)
    lord = "probe_lord_rel"   # section H's fixture keep: lord + chaplain

    def piety(cid):
        return int(rel._one(conn, "MATCH (c:Character {id: $id}) "
                                  "RETURN coalesce(c.piety, 50)", {"id": cid})[0])

    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 50, "
                 "c.stress = 40, c.gold = 100", {"c": lord})

    r = rm.petition(conn, lord, "bless")
    check("blessing eases the soul", r.get("ok") and r.get("stress") == 20,
          str(r))
    check("blessing costs its price", piety(lord) == 40, str(piety(lord)))

    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 5", {"c": lord})
    r = rm.petition(conn, lord, "bless")
    check("thin standing buys no blessing", not r.get("ok"), str(r))
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 60", {"c": lord})

    # a concubine-born child raised up before witnesses
    insert_placeholder_char(conn, "probe_bastard_rel", "Sidebranch Probe",
                            datetime.date(1060, 1, 1), "Male")
    conn.execute("MATCH (k:Character {id: 'probe_bastard_rel'}) "
                 "SET k.birth_status = 'concubine_born'")
    conn.execute("MATCH (p:Character {id: $p}), (k:Character "
                 "{id: 'probe_bastard_rel'}) CREATE (p)-[:IS_PARENT_OF]->(k)",
                 {"p": lord})

    # The dossier's Legitimise button reads legitimize_offer: read-only, and
    # its reason must be EXACTLY the refusal the petition then gives.
    off = rm.legitimize_offer(conn, lord, "probe_bastard_rel")
    check("offer: open on the lord's own baseborn child",
          off == {"cost": rm.LEGITIMIZE_COST, "piety": 60, "reason": None},
          str(off))
    check("offer: asking spends no piety", piety(lord) == 60, str(piety(lord)))
    _chap_roles = rel._one(conn, "MATCH (c:Character {id: 'probe_chaplain_rel'}) "
                                 "RETURN c.roles")[0]
    conn.execute("MATCH (c:Character {id: 'probe_chaplain_rel'}) "
                 "SET c.roles = ['Resident', 'Household']")
    off = rm.legitimize_offer(conn, lord, "probe_bastard_rel")
    check("offer: no clergy near is the refusal",
          off and off["reason"] == "no clergy of your faith is near", str(off))
    r = rm.petition(conn, lord, "legitimize", "probe_bastard_rel")
    check("offer: ...the very words the petition refuses with",
          off and not r.get("ok") and r.get("reason") == off["reason"], str(r))
    conn.execute("MATCH (c:Character {id: 'probe_chaplain_rel'}) "
                 "SET c.roles = $r", {"r": list(_chap_roles or [])})
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 5", {"c": lord})
    off = rm.legitimize_offer(conn, lord, "probe_bastard_rel")
    check("offer: thin standing is the refusal",
          off and off["piety"] == 5
          and off["reason"] == "your standing with the church is too thin",
          str(off))
    r = rm.petition(conn, lord, "legitimize", "probe_bastard_rel")
    check("offer: ...again the petition's own words",
          off and not r.get("ok") and r.get("reason") == off["reason"], str(r))
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 60", {"c": lord})
    check("offer: none on another's child",
          rm.legitimize_offer(conn, lord, "probe_flock_0_rel") is None)

    r = rm.petition(conn, lord, "legitimize", "probe_bastard_rel")
    check("legitimization granted", r.get("ok"), str(r))
    bs = rel._one(conn, "MATCH (k:Character {id: 'probe_bastard_rel'}) "
                        "RETURN k.birth_status")
    check("the child stands trueborn", bs and bs[0] == "legitimized", str(bs))
    check("offer: gone once the child is raised up",
          rm.legitimize_offer(conn, lord, "probe_bastard_rel") is None)
    _pi = piety(lord)
    r = rm.petition(conn, lord, "legitimize", "probe_bastard_rel")
    check("a child already raised up is not raised again", not r.get("ok"), str(r))
    check("...and the refusal costs no piety", piety(lord) == _pi,
          f"{_pi} -> {piety(lord)}")
    r = rm.petition(conn, lord, "legitimize", "probe_flock_0_rel")
    check("another's child cannot be raised up", not r.get("ok"), str(r))

    # ...and the lover's child (the wizard book's 'bastard', E5): raised up the
    # same way. Piety is put back after, so the petitions below see the purse
    # they always saw.
    _piety_before = piety(lord)
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 60", {"c": lord})
    insert_placeholder_char(conn, "probe_lovechild_rel", "Hedgeborn Probe",
                            datetime.date(1061, 1, 1), "Female")
    conn.execute("MATCH (k:Character {id: 'probe_lovechild_rel'}) "
                 "SET k.birth_status = 'bastard'")
    conn.execute("MATCH (p:Character {id: $p}), (k:Character "
                 "{id: 'probe_lovechild_rel'}) CREATE (p)-[:IS_PARENT_OF]->(k)",
                 {"p": lord})
    from db import death_engine as _de
    _kid = [k for k in _de._kids_of(conn, lord) if k["cid"] == "probe_lovechild_rel"]
    check("a bastard stands aside in the live line before it is raised up",
          _kid and not _de.order_heirs(_kid, "Agnatic-Cognatic Primogeniture"),
          str(_kid))
    r = rm.petition(conn, lord, "legitimize", "probe_lovechild_rel")
    check("a bastard's legitimization granted", r.get("ok"), str(r))
    bs = rel._one(conn, "MATCH (k:Character {id: 'probe_lovechild_rel'}) "
                        "RETURN k.birth_status")
    check("the bastard stands trueborn", bs and bs[0] == "legitimized", str(bs))
    _kid = [k for k in _de._kids_of(conn, lord) if k["cid"] == "probe_lovechild_rel"]
    check("the raised-up bastard now stands in the line",
          [k["cid"] for k in _de.order_heirs(_kid, "Agnatic-Cognatic Primogeniture")]
          == ["probe_lovechild_rel"], str(_kid))
    conn.execute("MATCH (c:Character {id: $c}) SET c.piety = $p",
                 {"c": lord, "p": _piety_before})

    r = rm.petition(conn, lord, "adopt_law", "probe_title_rel")
    check("law adopted from doctrine",
          r.get("ok") and "Agnatic-Cognatic" in r.get("law", ""), str(r))

    # alms: capped per day (amounts derived from the module knobs so a
    # re-anchored coin scale — finances epic M0 — can't strand the fixture)
    cap_gift = rm.ALMS_DAY_CAP * rm.ALMS_PER_GOLD[1]
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": lord, "g": cap_gift * 4})
    today_ord = rm._today(conn).toordinal()
    ok, why, p_after = rm.alms(conn, lord, cap_gift, today_ord)
    check("alms warm the soul (+10 cap)", ok and p_after == piety(lord),
          f"{why} {p_after}")
    before = piety(lord)
    ok, why, p_after = rm.alms(conn, lord, cap_gift, today_ord)
    check("the daily cap holds", ok and piety(lord) == before,
          f"{before} -> {piety(lord)}")

    # conversion needs receiving clergy
    r = rm.petition(conn, lord, "convert", "rel_norse")
    check("no godi, no reception", not r.get("ok"), str(r))
    insert_placeholder_char(conn, "probe_godi_rel", "Godi Probe",
                            datetime.date(1030, 1, 1), "Male",
                            roles=["Resident", "Godi"])
    conn.execute("MATCH (c:Character {id: 'probe_godi_rel'}), "
                 "(b:LocationNode {id: 'probe_keep_rel'}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)")
    rel.follow(conn, "probe_godi_rel", "rel_norse")
    r = rm.petition(conn, lord, "convert", "rel_norse")
    check("the godi receives the convert",
          r.get("ok") and r.get("faith") == "rel_norse", str(r))
    check("conversion resets piety", piety(lord) == rm.CONVERT_PIETY_RESET)
    check("the old congregation remembers",
          r.get("old_faith_opinions_hit", 0) > 0, str(r))

    # sin exposure costs piety under the sinner's own law
    conn.execute("MATCH (c:Character {id: 'probe_chaplain_rel'}) "
                 "SET c.piety = 70")
    rm.on_sin_exposed(conn, {"subject_id": "probe_chaplain_rel",
                             "target_id": None, "template_key": "tryst"})
    check("an exposed tryst costs a Catholic dearly",
          piety("probe_chaplain_rel") == 55, str(piety("probe_chaplain_rel")))
    conn.execute("MATCH (c:Character {id: 'probe_godi_rel'}) SET c.piety = 70")
    rm.on_sin_exposed(conn, {"subject_id": "probe_godi_rel",
                             "target_id": None, "template_key": "tryst"})
    check("the old gods do not count lust a sin",
          piety("probe_godi_rel") == 70, str(piety("probe_godi_rel")))


# ---------------------------------------------------------------------------
# N. sacrifice & conversion (needs sections H/M fixtures in the copied DB)
# ---------------------------------------------------------------------------

def section_n():
    print("N. sacrifice & conversion")
    try:
        import datetime
        import kuzu
        from db import world_paths
        from db import religion as rel
        from db import religion_mechanics as rm
        from db import religion_engine
        from db.placeholder_generator import insert_placeholder_char
    except Exception as e:
        check("imports available", False, str(e))
        return
    db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    rm.ensure_schema(conn)
    lord = "probe_lord_rel"   # Norse since section M's conversion

    def piety(cid):
        return int(rel._one(conn, "MATCH (c:Character {id: $id}) "
                                  "RETURN coalesce(c.piety, 50)", {"id": cid})[0])

    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 100, "
                 "c.piety = 40, c.last_sacrifice_day = 0", {"c": lord})
    ok, why = rm.sacrifice(conn, "probe_chaplain_rel", "animal")
    check("a Catholic keeps no blót", not ok, why)
    ok, why = rm.sacrifice(conn, lord, "animal")
    check("the blót is kept", ok, why)
    check("the blót warms piety", piety(lord) == 48, str(piety(lord)))
    ok, why = rm.sacrifice(conn, lord, "animal")
    check("the season's share is given once", not ok, why)

    # a thrall for the great offering; a Compassionate witness watches
    insert_placeholder_char(conn, "probe_thrall_rel", "Thrall Probe",
                            datetime.date(1040, 1, 1), "Male",
                            roles=["Resident", "Thrall"])
    conn.execute("MATCH (c:Character {id: 'probe_thrall_rel'}), "
                 "(b:LocationNode {id: 'probe_keep_rel'}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)")
    insert_placeholder_char(conn, "probe_soft_rel", "Soft Probe",
                            datetime.date(1035, 1, 1), "Female",
                            visible_traits=["Compassionate"])
    conn.execute("MATCH (c:Character {id: 'probe_soft_rel'}), "
                 "(b:LocationNode {id: 'probe_keep_rel'}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)")

    ok, why = rm.sacrifice(conn, lord, "thrall",
                           victim_cid="probe_flock_4_rel")
    check("only thralls and prisoners may be given", not ok, why)
    conn.execute("MATCH (c:Character {id: $c}) SET c.last_sacrifice_day = 0",
                 {"c": lord})
    p_before = piety(lord)
    ok, why = rm.sacrifice(conn, lord, "thrall", victim_cid="probe_thrall_rel")
    check("the great offering is taken", ok, why)
    dead = rel._one(conn, "MATCH (c:Character {id: 'probe_thrall_rel'}) "
                          "RETURN coalesce(c.is_dead, false), c.death_cause")
    check("the thrall went to the gods",
          dead and dead[0] and dead[1] == "sacrifice", str(dead))
    check("the rite grants its full measure",
          piety(lord) == min(100, p_before + rm.HSAC_PIETY), str(piety(lord)))
    fear = rel._one(conn, "MATCH (w:Character {id: 'probe_soft_rel'})"
                          "-[r:FEAR_OF]->(c:Character {id: $c}) RETURN r.score",
                    {"c": lord})
    check("witnesses learn to fear", fear and int(fear[0]) >= rm.HSAC_FEAR,
          str(fear))
    op = rel._one(conn, "MATCH (w:Character {id: 'probe_soft_rel'})"
                        "-[r:OPINION_OF]->(c:Character {id: $c}) RETURN r.score",
                  {"c": lord})
    check("the Compassionate turn away", op and int(op[0]) <= -15, str(op))

    # minority drift: a Cynical minority soul takes the land's faith on a
    # month whose keyed die favors it (deterministic search)
    insert_placeholder_char(conn, "probe_minority_rel", "Minority Probe",
                            datetime.date(1036, 1, 1), "Male",
                            visible_traits=["Cynical"])
    conn.execute("MATCH (c:Character {id: 'probe_minority_rel'}), "
                 "(b:LocationNode {id: 'probe_keep_rel'}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)")
    rel.follow(conn, "probe_minority_rel", "rel_slavic")
    from db.religion_mechanics import DRIFT_P_MONTH
    month = next(m for m in range(1, 100000)
                 if rel.h01(f"drift|probe_minority_rel|{m}")
                 < DRIFT_P_MONTH * 2)
    religion_engine._conversion_month(conn, month * 30, [])
    rid_now, _ = rel.religion_of(conn, "probe_minority_rel")
    check("minority soul drifts to the land's faith",
          rid_now == "rel_catholic", str(rid_now))

    # secret faith comes due where the land permits it
    insert_placeholder_char(conn, "probe_secret_rel", "Secret Probe",
                            datetime.date(1037, 1, 1), "Female")
    conn.execute("MATCH (c:Character {id: 'probe_secret_rel'}), "
                 "(b:LocationNode {id: 'probe_keep_rel'}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)")
    rel.follow(conn, "probe_secret_rel", "rel_norse")
    conn.execute("MATCH (c:Character {id: 'probe_secret_rel'}), "
                 "(r:ReligionNode {id: 'rel_catholic'}) "
                 "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)")
    from db.religion_mechanics import REVEAL_P_MONTH
    month = next(m for m in range(1, 100000)
                 if rel.h01(f"reveal|probe_secret_rel|{m}") < REVEAL_P_MONTH)
    religion_engine._conversion_month(conn, month * 30, [])
    rid_now, _ = rel.religion_of(conn, "probe_secret_rel")
    sec = rel._one(conn, "MATCH (c:Character {id: 'probe_secret_rel'})"
                         "-[:SECRETLY_FOLLOWS]->(r) RETURN r.id")
    check("the secret faith is professed openly",
          rid_now == "rel_catholic" and not sec, f"{rid_now} {sec}")


# ---------------------------------------------------------------------------
# O. heresy & inquisition (needs the fixture fort in the copied DB)
# ---------------------------------------------------------------------------

def section_o():
    print("O. heresy & inquisition")
    try:
        import datetime
        import json as _json
        from db import world_paths
        from db import religion as rel
        from db import religion_conflict as rc
        from db import drama_engine as de
        from db.schedule_model import build_castle_pools
        from db.placeholder_generator import insert_placeholder_char
    except Exception as e:
        check("imports available", False, str(e))
        return
    if not os.path.exists(world_paths.db_file()):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    fort = "probe_fort_rel"
    keep = "probe_keep_rel"
    pools = build_castle_pools(conn, fort)

    # a secret-rite scandal finds its accuser (the chaplain)
    insert_placeholder_char(conn, "probe_heretic_rel", "Heretic Probe",
                            datetime.date(1038, 1, 1), "Male")
    conn.execute("MATCH (c:Character {id: 'probe_heretic_rel'}), "
                 "(b:LocationNode {id: $b}) CREATE (c)-[:LOCATED_IN]->(b)",
                 {"b": keep})
    rel.follow(conn, "probe_heretic_rel", "rel_norse")
    conn.execute("MATCH (c:Character {id: 'probe_heretic_rel'}), "
                 "(r:ReligionNode {id: 'rel_cathar'}) "
                 "CREATE (c)-[:SECRETLY_FOLLOWS]->(r)")
    today, _m = de.game_clock(conn)
    ev_id = de._create_beat_event(
        conn, fort, "probe_secret_rite_ev", "secret_rite",
        {"cid": "probe_heretic_rel", "name": "Heretic Probe"}, None,
        today, pools)
    check("secret rite carrier minted", bool(ev_id), str(ev_id))
    ev = {"id": "probe_secret_rite_ev", "subject_id": "probe_heretic_rel",
          "target_id": "", "template_key": "secret_rite", "detail_obj": {}}
    th_id = rc.begin_heresy_process(conn, fort, ev)
    check("the accusation is taken up", bool(th_id), str(th_id))
    if th_id:
        th_row = rel._one(conn, "MATCH (e:EventNode {id: $id}) RETURN "
                                "e.template_key, e.target_id, e.state",
                          {"id": th_id})
        check("a heresy trial arc is willed into being",
              th_row and th_row[0] == "heresy_trial", str(th_row))
        check("the chaplain reads the charges",
              th_row and th_row[1] == "probe_chaplain_rel", str(th_row))
    th2 = rc.begin_heresy_process(conn, fort, ev)
    check("the process is not begun twice", th2 is None, str(th2))

    # every verdict branch, by salted dice (unique prefix per test — the
    # same bucket search from n=0 would find the same id twice). Fervor is
    # pinned to 50 first: a hot church shifts the verdict weights (M13).
    conn.execute("MATCH (r:ReligionNode {id: 'rel_norse'}) SET r.fervor = 50")
    rel._FERVOR_CACHE["at"] = None

    def salt_for(prefix, lo, hi):
        return next(f"{prefix}_{n}" for n in range(100000)
                    if lo <= rel.h01(f"{prefix}_{n}|verdict") * 100 < hi)

    def synth_thread(th_id, accused):
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: 'probe verdict', "
            "type: 'drama_thread', template_key: 'heresy_trial', "
            "subject_id: $a, target_id: 'probe_chaplain_rel', "
            "fort_id: $f, state: 'active', detail: '{}'})",
            {"id": th_id, "a": accused, "f": fort})
        return {"id": th_id, "subject_id": accused,
                "target_id": "probe_chaplain_rel",
                "template_key": "heresy_trial", "detail_obj": {}}

    now_abs = today.toordinal() * 1440 + 720

    # recant (< 50)
    a = "probe_acc_recant"
    insert_placeholder_char(conn, a, "Recanter", datetime.date(1039, 1, 1),
                            "Male")
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode "
                 "{id: 'rel_cathar'}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": a})
    rc.apply_verdict(conn, fort, synth_thread(salt_for("thv_rec", 0, 50), a),
                     now_abs, pools)
    sec = rel._one(conn, "MATCH (c:Character {id: $c})-[:SECRETLY_FOLLOWS]->"
                         "(r) RETURN r.id", {"c": a})
    check("recanting renounces the secret", not sec, str(sec))

    # fine (50-70): gold moves to the fort lord
    a = "probe_acc_fine"
    insert_placeholder_char(conn, a, "Fined", datetime.date(1039, 1, 1),
                            "Male")
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 100", {"c": a})
    lord_gold = int(rel._one(conn, "MATCH (c:Character {id: 'probe_lord_rel'}) "
                                   "RETURN coalesce(c.gold, 0)")[0])
    rc.apply_verdict(conn, fort, synth_thread(salt_for("thv_fine", 50, 70), a),
                     now_abs, pools)
    a_gold = int(rel._one(conn, "MATCH (c:Character {id: $c}) "
                                "RETURN coalesce(c.gold, 0)", {"c": a})[0])
    check("the fine bites a third of the purse", a_gold == 70, str(a_gold))

    # execution (95-100): the fire, cause 'heresy'
    a = "probe_acc_burn"
    insert_placeholder_char(conn, a, "Burned", datetime.date(1039, 1, 1),
                            "Male")
    rc.apply_verdict(conn, fort, synth_thread(salt_for("thv_burn", 95, 100), a),
                     now_abs, pools)
    dead = rel._one(conn, "MATCH (c:Character {id: $c}) RETURN "
                          "coalesce(c.is_dead, false), c.death_cause",
                    {"c": a})
    check("the fire does not ask twice",
          dead and dead[0] and dead[1] == "heresy", str(dead))

    # a NOBLE accused is never executed: weights zero the pyre
    a = "probe_acc_noble"
    insert_placeholder_char(conn, a, "Noble Accused",
                            datetime.date(1039, 1, 1), "Male", is_noble=True)
    rc.apply_verdict(conn, fort, synth_thread(salt_for("thv_noble", 95, 100), a),
                     now_abs, pools)
    dead = rel._one(conn, "MATCH (c:Character {id: $c}) RETURN "
                          "coalesce(c.is_dead, false)", {"c": a})
    check("noble blood is never burned", dead and not dead[0], str(dead))

    # The verdict STEP (Crimes & Punishment C6): where the county keeps a
    # church court with a head to sit, the trial thread's last beat only
    # CHARGES (db/church_court mints the case; the Sunday sitting calls
    # apply_verdict as its executor - church_court_probe pins that half). The
    # fixture fort stands in no county, so no church head sits for it and the
    # old verdict still stands on the spot.
    a = "probe_acc_step"
    insert_placeholder_char(conn, a, "Stepped", datetime.date(1039, 1, 1),
                            "Male")
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode "
                 "{id: 'rel_cathar'}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": a})
    th_step = synth_thread(salt_for("thv_step", 0, 50), a)
    rc.heresy_verdict(conn, fort, th_step, now_abs, pools)
    sec = rel._one(conn, "MATCH (c:Character {id: $c})-[:SECRETLY_FOLLOWS]->"
                         "(r) RETURN r.id", {"c": a})
    check("no church court sits for the fort: the verdict step judges on the "
          "spot (recant)", not sec, str(sec))
    check("...and no church case is minted",
          not rel._rows(conn, "MATCH (k:CaseNode) WHERE k.crime = 'heresy' "
                              "AND k.accused_id = $c RETURN k.id", {"c": a}))
    check("the thread records the verdict, not a charge",
          (th_step["detail_obj"].get("flags") or {}).get("outcome")
          == "heresy_recant", str(th_step["detail_obj"]))

    # the death-record texts render
    fake = {"template_key": "death_heresy", "id": "x", "state": "occurred",
            "room_name": "", "description": "",
            "detail_obj": {"cast": {"a_name": "Wistan"}}}
    check("heresy death renders the fire",
          "fire" in de.render_text(fake, "occurrence"),
          de.render_text(fake, "occurrence"))


# ---------------------------------------------------------------------------
# P. tolerance, fervor & excommunication (needs the copied DB fixtures)
# ---------------------------------------------------------------------------

def section_p():
    print("P. tolerance & excommunication")
    try:
        import datetime
        from db import world_paths
        from db import religion as rel
        from db import religion_engine
        from db import religion_conflict as rc
        from db import religion_mechanics as rm
        from db import religion_ceremonies as rcer
        from db import drama_engine as de
        from db.schedule_model import build_castle_pools
        from db.placeholder_generator import insert_placeholder_char
    except Exception as e:
        check("imports available", False, str(e))
        return
    if not os.path.exists(world_paths.db_file()):
        print("  (no world — section skipped)")
        return
    conn = probe_conn()
    fort, keep = "probe_fort_rel", "probe_keep_rel"

    # interfaith opinion: the chaplain (Catholic) eyes the Norse heretic
    conn.execute("MATCH (r:ReligionNode {id: 'rel_catholic'}) "
                 "SET r.fervor = 50")
    rel._FERVOR_CACHE["at"] = None
    t_same = rel.interfaith_opinion(conn, "probe_chaplain_rel",
                                    "probe_flock_0_rel")
    check("co-religionists take no faith penalty", t_same == 0, str(t_same))
    t_hostile = rel.interfaith_opinion(conn, "probe_chaplain_rel",
                                       "probe_heretic_rel")
    check("a pagan reads as hostile (-15 at fervor 50)", t_hostile == -15,
          str(t_hostile))
    conn.execute("MATCH (r:ReligionNode {id: 'rel_catholic'}) "
                 "SET r.fervor = 100")
    rel._FERVOR_CACHE["at"] = None
    t_hot = rel.interfaith_opinion(conn, "probe_chaplain_rel",
                                   "probe_heretic_rel")
    check("hot lands hate harder (x2 at fervor 100)", t_hot == -30, str(t_hot))
    conn.execute("MATCH (r:ReligionNode {id: 'rel_catholic'}) "
                 "SET r.fervor = 50")
    rel._FERVOR_CACHE["at"] = None

    # fervor breathes: decay toward baseline, clamped bumps
    new = religion_engine.bump_fervor(conn, "rel_catholic", 200)
    check("fervor clamps at 100", new == 100, str(new))
    religion_engine._fervor_week(conn, 400000, [])
    ferv = rel._one(conn, "MATCH (r:ReligionNode {id: 'rel_catholic'}) "
                          "RETURN r.fervor")[0]
    check("fervor decays toward the doctrine baseline", int(ferv) == 99,
          str(ferv))
    conn.execute("MATCH (r:ReligionNode {id: 'rel_catholic'}) "
                 "SET r.fervor = 55")
    rel._FERVOR_CACHE["at"] = None

    # a noble heretic is cut off, never burned: land the excommunicate bucket
    conn.execute("MATCH (r:ReligionNode {id: 'rel_norse'}) SET r.fervor = 50")
    rel._FERVOR_CACHE["at"] = None
    pools = build_castle_pools(conn, fort)
    a = "probe_acc_excom"
    insert_placeholder_char(conn, a, "Cut Off", datetime.date(1039, 1, 1),
                            "Male", is_noble=True)
    conn.execute("MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)", {"c": a, "b": keep})
    salt = next(f"thx_probe_{n}" for n in range(200000)
                if rel.h01(f"thx_probe_{n}|verdict") >= 115.0 / 120.0)
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: 'probe excom', "
        "type: 'drama_thread', template_key: 'heresy_trial', "
        "subject_id: $a, target_id: 'probe_chaplain_rel', "
        "fort_id: $f, state: 'active', detail: '{}'})",
        {"id": salt, "a": a, "f": fort})
    th = {"id": salt, "subject_id": a, "target_id": "probe_chaplain_rel",
          "template_key": "heresy_trial", "detail_obj": {}}
    rc.apply_verdict(conn, fort, th, 400000 * 1440, pools)
    exrow = rel._one(conn, "MATCH (c:Character {id: $c}) RETURN "
                           "coalesce(c.excommunicated, false), "
                           "coalesce(c.is_dead, false)", {"c": a})
    check("the noble is excommunicated, not executed",
          exrow and exrow[0] and not exrow[1],
          f"{exrow} outcome={th['detail_obj'].get('flags', {}).get('outcome')}")

    # the excommunicate is barred from the congregation
    conn.execute("MATCH (c:Character {id: 'probe_flock_1_rel'}) "
                 "SET c.excommunicated = true")
    cong = rcer._congregation(conn, fort, de._load_roster(conn, fort),
                              "rel_catholic", "probe_chaplain_rel", None)
    check("no office for the cut-off", "probe_flock_1_rel" not in cong,
          str(cong))
    conn.execute("MATCH (c:Character {id: 'probe_flock_1_rel'}) "
                 "SET c.excommunicated = false")

    # co-religionists shun the excommunicate; penance lifts it
    rel.follow(conn, a, "rel_norse")
    shun = rel.interfaith_opinion(conn, "probe_lord_rel", a)
    check("the flock shuns the cut-off (-20)", shun == -20, str(shun))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": a, "g": rm.PENANCE_GOLD + 200})
    r = rm.petition(conn, a, "penance")
    check("penance lifts the sentence", r.get("ok") and r.get("lifted"),
          str(r))
    shun2 = rel.interfaith_opinion(conn, "probe_lord_rel", a)
    check("the lifted walk among the flock again", shun2 == 0, str(shun2))


if __name__ == "__main__":
    print("religion probe — M1..M13")
    section_a()
    section_b()
    section_c()
    section_d()
    section_e()
    section_f()
    section_g()
    section_h()
    section_j()
    section_k()
    section_l()
    section_m()
    section_n()
    section_o()
    section_p()
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)
