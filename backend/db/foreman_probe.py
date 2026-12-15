"""FOREMAN probe (townlay P6 phase 5, 2026-11-16): the Master of Works, end to end.

Modelled on work_sites_probe.py / hidden_leak_probe.py: opens ONLY a private copy of the
runner's world (SOVEREIGN_PROBE_SRC_DB / SOVEREIGN_WORLD_DIR inside SOVEREIGN_PROBE_WORK_DIR), never
the live world, and stamps its own fixtures (a held county, three places, souls) through
probe_fixtures.create_full (Kuzu Law #10). Checks F1-F7 (see each check's name):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe foreman_probe
"""
import datetime, json, os, shutil, sys, tempfile, traceback  # noqa: E401

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures, probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def main():
    work = tempfile.mkdtemp(prefix="foreman_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("F0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "foreman_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst)
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        traceback.print_exc()
        check("probe_ran_without_crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import econ, finance_engine as fe, finance_works as fw, foreman, household_roles as hr
    from db import knights, prospect, schedule_model, sites, skills
    import dialogue_dynamic_prompts as ddp

    fe.ensure_schema(conn)
    knights._ensure_home_col(conn)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    pid = knights.player_id(conn)
    assert pid, "world copy has no Player character"
    seat = foreman.seat_of(conn, pid)
    assert seat, "the player has no seat fort in this world copy"
    ROLE = foreman.FOREMAN_ROLE

    def holders():
        """Every living soul in the world holding the foreman's role string."""
        return sorted(str(r[0]) for r in rows(
            "MATCH (c:Character) WHERE $r IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id", {"r": ROLE}))

    def roles_of(cid):
        r = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        return list(r[0][0] or []) if r else []

    # ---- a clean start: whoever the copy already holds as foreman is put out, the mint record wiped
    # (the mint's cid is a pure function of the fort, so a man the boot already minted is deleted outright:
    # hire_replacement would otherwise answer 'already hired' with his old, role-less node)
    old = foreman.of_lord(conn, pid)
    while old:
        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": old["cid"]})
        old = foreman.of_lord(conn, pid)
    st0 = fe._load_state(conn)
    st0["foreman"], st0["steward"], st0["steward_top"], st0["prospects"] = {}, {}, {}, {}
    fe._save_state(conn, st0)
    npc_forts_before = [r[0] for r in rows(
        "MATCH (c:Character) WHERE $r IN c.roles RETURN DISTINCT c.id", {"r": ROLE})]

    # =================== F1: the mint ===================
    m1 = foreman.ensure_player_foreman(conn)
    fm = foreman.of_lord(conn, pid)
    check("F1a_mints_exactly_one_master_of_works_at_the_seat",
          bool(m1) and fm and fm["cid"] == m1 and fm["fort_id"] == seat and holders() == sorted(npc_forts_before + [m1]),
          f"m1={m1} fm={fm} holders={holders()}")
    m2 = foreman.ensure_player_foreman(conn)
    check("F1b_second_call_mints_nothing", m2 == "" and holders() == sorted(npc_forts_before + [m1]), f"m2={m2}")
    other_forts = [r[0] for r in rows(
        "MATCH (f:LocationNode {type: 'Fortification'}) WHERE f.id <> $s RETURN f.id", {"s": seat})]
    npc_foremen = [c for f in other_forts if (c := hr._staff_holder(conn, f, foreman.FOREMAN_KEY)[0])]
    check("F1c_npc_forts_have_no_master_of_works", not npc_foremen, str(npc_foremen))
    bed = rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id", {"c": m1})
    stn = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": m1})
    check("F1d_he_has_a_bed_a_station_and_a_day_row",
          bool(bed) and bool(stn) and "foreman" in schedule_model.CASTLE_DAY and schedule_model.CASTLE_DAY["foreman"],
          f"bed={bed} stn={stn}")

    # ---- fixtures: a county the player holds, three places (home town, a sister town, a hill hamlet)
    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_full(conn, "LocationNode", {
            "id": lid, "name": name, "type": ltype, "x": 140.0, "y": 140.0, "elevation": 15.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0, "z_level": 0,
            "blob": json.dumps(blob) if blob else ""})
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    def mkcounty(cid, name, tid, holder):
        mkloc(cid, name, "County", {"wealth_mult": 1.0})
        probe_fixtures.create_full(conn, "TitleNode", {"id": tid, "name": f"County of {name}", "tier": "Count",
                                                       "gold": 30000, "military_strength": 1})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"c": holder, "t": tid})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                     {"t": tid, "l": cid})

    def mksoul(cid, name, home, roles=("Resident",), at=None):
        probe_fixtures.create_full(conn, "Character", {"id": cid, "name": name, "is_dead": False,
                                                       "roles": list(roles), "home_id": home})
        if at:
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": cid, "l": at})

    C1, C2, T1 = "fp_county", "fp_county_far", "fp_title_fc"
    mkcounty(C1, "Foremanshire", T1, pid)
    mkloc("fp_town", "Stonebridge", "Settlement", {"kind": "Town"}, parent=C1)
    mkloc("fp_town2", "Dunmere", "Settlement", {"kind": "Town"}, parent=C1)
    mkloc("fp_far_town", "Farholm", "Settlement", {"kind": "Town"}, parent=None)
    mkloc(C2, "Faraway", "County", {"wealth_mult": 1.0})
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                 {"a": C2, "b": "fp_far_town"})
    # a hidden quarry the player has not found, in the county the works lines will read
    mkloc("fp_pt_hid", "Secret Crag", "Hills", {}, parent=C1)
    mkloc("fp_site_hid", "Zzqx Hidden Quarry", "Structure",
          {"kind": "Quarry", "hidden_at_forge": True, "worked_at_birth": False}, parent="fp_pt_hid")
    conn.__dict__.pop("_sov_forged_sites_world", None)
    econ_st = econ.load(conn)
    rec = econ.county(econ_st, C1)
    rec["harvest_year"], rec["industries"] = 1066, []
    econ.save(conn, econ_st)

    def set_works(works):
        fw._save_works(conn, C1, works)

    def month_tidings(tid="fp_title_fc"):
        state = fe._load_state(conn)
        d = datetime.date(1066, 6, 8)
        ctx = {"day_ord": d.toordinal(), "date": d, "year": 1066, "month": 6, "week": 0, "is_player": True,
               "fort_id": None, "county_ids": [C1], "county_blobs": {C1: fw._county_blob(conn, C1)},
               "coin_render": {C1: 0}, "treasury_start": 30000, "expenses_est": 0, "steward": None,
               "marshal": None, "h01": fe.h01}
        title = {"id": tid, "tier": "Count", "gold": 30000, "holder_cid": pid, "is_player": True}
        return fw.month_step(conn, state, title, ctx).get("tidings") or []

    ACTIVE = {"key": "mill", "paid_half": 0, "weeks": 6, "weeks_done": 2, "place_id": "fp_town",
              "where_text": "at Stonebridge", "lacks": {"timber_load": 2, "stone_load": 1}, "stalled": 0, "due_d": 0}

    def works_with(active=None, built=None):
        w = fw.works_of(fw._county_blob(conn, C1))
        w["active"], w["built"] = active, dict(built or {})
        return w

    # =================== F2: the skill blend ===================
    conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 13", {"c": m1})
    f_skill = foreman.skill_of(conn, pid)
    st = fe._load_state(conn)
    top = fw._payers(conn, pid, T1, C1)[1] or T1
    snap = {"cid": "ch_fp_steward", "stw": 9}
    st["steward"] = {top: dict(snap), T1: dict(snap)}
    st["steward_top"] = {top: dict(snap)}
    eff = fw._eff_skill(conn, st, pid, T1, C1)
    check("F2a_player_skill_is_steward_and_foreman_averaged_rounding_up",
          f_skill > 0 and eff == (9 + f_skill + 1) // 2, f"foreman={f_skill} eff={eff}")
    npc_lord = "ch_fp_npc_lord"
    probe_fixtures.create_full(conn, "Character", {"id": npc_lord, "name": "Lord Osric", "is_dead": False,
                                                   "roles": ["Noble"]})
    eff_npc = fw._eff_skill(conn, st, npc_lord, T1, C1)
    stw_only = fw._eff_skill(conn, st, "", T1, C1)    # no holder: the steward alone, the same number an NPC lord sees
    check("F2b_npc_lord_unchanged_steward_alone", eff_npc == stw_only == 9, f"npc={eff_npc} alone={stw_only}")
    foreman.dismiss(conn, pid)
    eff_vac = fw._eff_skill(conn, st, pid, T1, C1)
    check("F2c_vacant_post_counts_zero_for_its_half", foreman.skill_of(conn, pid) == 0 and eff_vac == (9 + 0 + 1) // 2,
          f"eff={eff_vac}")
    st_clear = dict(st, steward={}, steward_top={})
    check("F2d_cleared_steward_still_gives_zero", fw._eff_skill(conn, st_clear, pid, T1, C1) == 0)

    # =================== F3: dismiss leaves it vacant; the tiding ===================
    check("F3a_dismiss_leaves_post_vacant_and_he_stays_a_resident",
          foreman.of_lord(conn, pid) is None and ROLE not in roles_of(m1) and roles_of(m1) != [], str(roles_of(m1)))
    re_m = foreman.ensure_player_foreman(conn)
    check("F3b_boot_does_not_refill_a_dismissed_post", re_m == "" and foreman.of_lord(conn, pid) is None, f"re={re_m}")
    set_works(works_with(active=dict(ACTIVE)))
    t_act = [t for t in month_tidings() if "works want a master" in t]
    check("F3c_account_carries_the_tiding_once_while_a_work_is_active", len(t_act) == 1, str(t_act))
    set_works(works_with(active=None))
    t_none = [t for t in month_tidings() if "works want a master" in t]
    check("F3d_no_tiding_when_no_work_is_active", not t_none, str(t_none))

    # =================== F4: appointing a works master vacates his industry row ===================
    m_cid = "ch_fp_works_master"
    mksoul(m_cid, "Wat the Quarryman", "fp_town")
    econ_st = econ.load(conn)
    econ_st["counties"][C1]["industries"] = [{
        "id": f"ind|{C1}|quarry|0", "kind": "quarry", "level": 1, "settlement_id": "fp_town", "worked": 0,
        "master_cid": m_cid, "vacant_since": 0}]
    econ.save(conn, econ_st)
    masters = [m["cid"] for m in foreman.works_masters(conn, pid)]
    post = {"post_key": "staff:foreman", "family": "staff", "role": ROLE, "label": "Master of Works",
            "skill": "stewardship", "seat": "", "fort_id": seat, "target_tids": []}
    day = datetime.date(1066, 6, 9).toordinal()
    try:
        res = hr.appoint_post(conn, pid, m_cid, post, day)
    except Exception as exc:
        res = {"ok": False, "reason": f"raised {exc}"}
    row = econ.load(conn)["counties"][C1]["industries"][0]
    check("F4_appointing_a_works_master_vacates_his_industry_row",
          m_cid in masters and res.get("ok") and int(row.get("vacant_since") or 0) > 0
          and foreman.of_lord(conn, pid) and foreman.of_lord(conn, pid)["cid"] == m_cid,
          f"masters={masters} res={ {k: res.get(k) for k in ('ok', 'reason')} } row={row}")
    fm_cid = m_cid     # the standing Master of Works for the checks below

    # =================== F5: works_lines ===================
    def hidden_name_in(lines):
        return any("Zzqx" in ln or "Secret Crag" in ln or "fp_site_hid" in ln for ln in lines)

    stranger = "ch_fp_stranger"
    mksoul(stranger, "Hob", "fp_town")
    check("F5a_works_lines_empty_for_anyone_but_the_master",
          foreman.works_lines(conn, stranger) == [] and foreman.works_lines(conn, pid) == [])
    built = {"market_charter": {"condition": 100, "day_done": 1, "place_id": "fp_town", "place_ids": ["fp_town"]},
             "walls": {"condition": 0, "day_done": 1, "place_id": "fp_town", "place_ids": ["fp_town"]}}
    set_works(works_with(active=dict(ACTIVE), built=built))
    ln = foreman.works_lines(conn, fm_cid, limit=20)
    act_line = next((x for x in ln if x.startswith("The mill")), "")
    check("F5b_names_the_active_work_with_where_and_weeks",
          "at Stonebridge" in act_line and "2 of 6 weeks" in act_line, str(ln))
    check("F5c_waits_on_the_goods_it_lacks", "waits on" in act_line and "timber" in act_line and "stone" in act_line,
          act_line)
    st_line = next((x for x in ln if x.startswith("Standing:")), "")
    check("F5d_a_standing_line_for_built_works", "market charter" in st_line and "walls" in st_line
          and "in ruin" in st_line, str(ln))
    state = fe._load_state(conn)
    state.setdefault("prospects", {})[C1] = {"lord_cid": pid, "due_day": day + 30}
    fe._save_state(conn, state)
    ln_p = foreman.works_lines(conn, fm_cid, limit=20)
    check("F5e_a_prospect_line_when_prospectors_are_out",
          any("Prospectors are out in Foremanshire" in x for x in ln_p), str(ln_p))
    check("F5f_never_names_a_hidden_site_the_player_has_not_found",
          sites.world_has_forged_sites(conn) and "fp_site_hid" in sites.hidden_ids(conn, viewer_cid="")
          and not hidden_name_in(ln_p) and not hidden_name_in(foreman.folk_works_lines(conn, stranger, limit=20)),
          str(ln_p))

    # =================== F6: folk_works_lines ===================
    home_soul, sister_soul, far_soul, visitor = "ch_fp_home", "ch_fp_sister", "ch_fp_far", "ch_fp_visitor"
    mksoul(home_soul, "Edda", "fp_town", at="fp_town")
    mksoul(sister_soul, "Ivo", "fp_town2", at="fp_town2")
    mksoul(far_soul, "Gunnar", "fp_far_town", at="fp_far_town")
    mksoul(visitor, "Piers", "fp_far_town", at="fp_town")
    set_works(works_with(active=dict(ACTIVE), built=built))
    f_home = foreman.folk_works_lines(conn, home_soul, limit=10)
    check("F6a_home_soul_gets_the_active_work_and_the_standing_works",
          any("mill" in x and "4 weeks" in x for x in f_home) and any("market charter" in x and "stands" in x for x in f_home),
          str(f_home))
    check("F6b_soul_of_another_town_of_the_county_gets_none", foreman.folk_works_lines(conn, sister_soul, limit=10) == [],
          str(foreman.folk_works_lines(conn, sister_soul, limit=10)))
    check("F6c_soul_of_another_county_gets_none", foreman.folk_works_lines(conn, far_soul, limit=10) == [])
    check("F6d_a_visitor_standing_in_the_town_gets_none", foreman.folk_works_lines(conn, visitor, limit=10) == [],
          str(foreman.folk_works_lines(conn, visitor, limit=10)))
    check("F6e_a_ruined_work_reads_as_in_ruin", any("walls" in x and "ruin" in x for x in f_home), str(f_home))

    # =================== F7: the prompt templates ===================
    ids = {str(e.get("id")) for e in ddp.REGISTRY}
    check("F7_both_templates_are_in_the_prompt_editor_registry",
          {"local_works", "shop_works_header"} <= ids and bool(getattr(ddp, "DYN_LOCAL_WORKS", "")) and
          bool(getattr(ddp, "DYN_SHOP_WORKS_HEADER", "")))


if __name__ == "__main__":
    sys.exit(main())
