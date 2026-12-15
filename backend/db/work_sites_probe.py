"""WORK SITES probe (Package P5p: prove that works stand on sites, 2026-11-15).

Modelled on hidden_leak_probe.py and works_probe.py: opens ONLY a private copy
from SOVEREIGN_PROBE_SRC_DB / SOVEREIGN_WORLD_DIR inside SOVEREIGN_PROBE_WORK_DIR
(never the live world), stamping its own forged-site fixtures for checks A-G:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe work_sites_probe
"""
import json, os, shutil, sys, tempfile, traceback  # noqa: E401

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
    work = tempfile.mkdtemp(prefix="work_sites_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("F0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "work_sites_probe")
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
    from db import econ, finance_engine as fe, finance_works as fw
    from db import generate_on_demand as god, sea_lanes, sites, work_sites

    fe.ensure_schema(conn)
    econ_st, state = econ.load(conn), fe._load_state(conn)
    state["steward"], state["steward_top"], state[sites.KNOWN_KEY] = {}, {}, {}
    fe._save_state(conn, state)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def blob_of(lid):
        r = rows("MATCH (n:LocationNode {id: $id}) RETURN n.blob ORDER BY n.id LIMIT 1", {"id": lid})
        return sites._parse_blob(r[0][0]) if r else {}

    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_full(conn, "LocationNode", {
            "id": lid, "name": name, "type": ltype, "x": 120.0, "y": 120.0, "elevation": 15.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0, "z_level": 0,
            "blob": json.dumps(blob) if blob else "",
        })
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    def mksite(cid, pt_id, pt_name, pt_type, sid, sname, kind, hidden=True):
        mkloc(pt_id, pt_name, pt_type, {}, parent=cid)
        mkloc(sid, sname, "Structure", {"kind": kind, "hidden_at_forge": hidden, "worked_at_birth": False}, parent=pt_id)

    def mkcounty(cid, name, tid=None, holder=None, gold=40000, blob=None):
        mkloc(cid, name, "County", {"wealth_mult": 1.0} if blob is None else blob)
        if not tid:
            return None
        probe_fixtures.create_full(conn, "TitleNode", {"id": tid, "name": f"County of {name}", "tier": "Count",
                                                       "gold": int(gold), "military_strength": 1})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"c": holder, "t": tid})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                     {"t": tid, "l": cid})
        return {"id": tid, "tier": "Count", "gold": int(gold), "holder_cid": holder}

    def seed_econ(cid, inds=()):
        rec = econ.county(econ_st, cid)
        rec["harvest_year"], rec["industries"], rec["stock"]["grain_sack"] = 1066, list(inds), 20.0
        econ.save(conn, econ_st)

    def ind_row(cid, kind, idx, level=0, site_id="", settlement_id="", ore="", richness=0.0):
        d = {"id": f"ind|{cid}|{kind}|{idx}", "kind": kind, "level": int(level),
             "settlement_id": settlement_id, "worked": 0, "master_cid": "", "vacant_since": 0}
        if site_id:
            d["site_id"] = site_id
        if ore:
            d["ore"], d["richness"] = ore, float(richness)
        return d

    def finish_site_work(title_d, cid, key, day_ord, where):
        w = fw.works_of(blob_of(cid))
        w["active"] = None
        fw.mark_built(w, key, day_ord, where=where)
        fw.built_side_effects(state, title_d["id"], "Count", key, conn=conn, county_id=cid, econ_st=econ_st,
                              day_ord=day_ord, works=w, site_id=where.get("site_id"), place_id=where.get("place_id"))
        fw._save_works(conn, cid, w)
        econ.save(conn, econ_st)
        return w

    p_rows = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    assert p_rows, "world copy has no Player character"
    pid = str(p_rows[0][0])
    oth_r = rows("MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
                 "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})
    other_lord = str(oth_r[0][0]) if oth_r else "ch_wsp_other_lord"
    if not oth_r:
        probe_fixtures.create_full(conn, "Character", {"id": other_lord, "name": "Lord Osric", "is_dead": False, "roles": ["Noble"]})

    # --- A. Resolve: unseen skipped, learn opens, 2 quarries, 2 mines, deepen, no_site ---
    c_ext = "wsp_ext_c"
    t_ext = mkcounty(c_ext, "Quarryshire", "wsp_title_ext", pid)
    mkloc("wsp_ext_vil", "Stoneham", "Village", {}, parent=c_ext)
    seed_econ(c_ext, [])

    mksite(c_ext, "wsp_pt_q1", "North Crag Hills", "Hills", "wsp_q1", "North Quarry", "Quarry", hidden=True)
    mksite(c_ext, "wsp_pt_q2", "South Crag Hills", "Hills", "wsp_q2", "South Quarry", "Quarry", hidden=True)
    conn.__dict__.pop("_sov_forged_sites_world", None)
    check("F0_forged_world_copy_ready", sites.world_has_forged_sites(conn) is True)
    # A1 runs once the copy counts as a forged world (before it, work_sites' old-world fallback answers
    # as today's game does): the lord knows neither hidden quarry and the county has no row of the kind
    r_none = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid)
    check("A1_resolve_neither_site_nor_row_returns_no_site",
          not r_none["ok"] and r_none["reason"] == "no_site" and r_none["kind"] == "site", str(r_none))

    seed_econ(c_ext, [ind_row(c_ext, "quarry", 0, site_id="wsp_q1"), ind_row(c_ext, "quarry", 1, site_id="wsp_q2")])
    sites.learn(state, other_lord, "wsp_q1")
    fe._save_state(conn, state)
    r_unseen = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid)
    cs_unseen = fw.can_start(conn, state, t_ext, c_ext, "ind:quarry", lord_cid=pid)
    check("A2_resolve_never_picks_unseen_site",
          not r_unseen["ok"] and r_unseen["reason"] == "no_site" and r_unseen["site_id"] is None and cs_unseen == (False, "no_site"))

    added_q2, dup_q2 = sites.learn(state, pid, "wsp_q2"), sites.learn(state, pid, "wsp_q2")
    fe._save_state(conn, state)
    r_q2 = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid)
    cs_q2 = fw.can_start(conn, state, t_ext, c_ext, "ind:quarry", lord_cid=pid)
    check("A3_resolve_picks_learned_site_and_learn_idempotent",
          added_q2 and not dup_q2 and r_q2["ok"] and r_q2["kind"] == "site" and r_q2["site_id"] == "wsp_q2"
          and r_q2["place_id"] == "wsp_pt_q2" and not r_q2["deepen"] and "South Crag Hills" in r_q2["where_text"]
          and cs_q2 == (True, None), str(r_q2))

    sites.learn(state, pid, "wsp_q1")
    fe._save_state(conn, state)
    r_first_q = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid)
    finish_site_work(t_ext, c_ext, "ind:quarry", 730001, r_first_q)
    cs_second_q = fw.can_start(conn, state, t_ext, c_ext, "ind:quarry", lord_cid=pid)
    r_second_q = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid)
    check("A4_two_known_quarries_first_and_second_builds",
          r_first_q["ok"] and r_first_q["site_id"] == "wsp_q1" and not r_first_q["deepen"] and cs_second_q == (True, None)
          and r_second_q["ok"] and r_second_q["site_id"] == "wsp_q2" and not r_second_q["deepen"])

    finish_site_work(t_ext, c_ext, "ind:quarry", 730002, r_second_q)
    r_deep, cs_deep = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid), fw.can_start(conn, state, t_ext, c_ext, "ind:quarry", lord_cid=pid)
    for row in econ_st["counties"][c_ext]["industries"]:
        row["level"] = 3
    econ.save(conn, econ_st)
    r_maxed, cs_maxed = work_sites.resolve(conn, state, c_ext, "ind:quarry", lord_cid=pid), fw.can_start(conn, state, t_ext, c_ext, "ind:quarry", lord_cid=pid)
    check("A5_none_unworked_below_max_deepens_and_maxed_stops",
          r_deep["ok"] and r_deep["deepen"] is True and r_deep["site_id"] in ("wsp_q1", "wsp_q2") and cs_deep == (True, None)
          and not r_maxed["ok"] and r_maxed["reason"] == "already_built" and cs_maxed == (False, "already_built"))

    mkloc("wsp_m_a", "Upper Copper Mine", "Mine", {"ore": "Copper", "richness": 0.3, "hidden_at_forge": False, "worked_at_birth": False}, parent=c_ext)
    mkloc("wsp_m_b", "Lower Iron Mine", "Mine", {"ore": "Iron", "richness": 0.2, "hidden_at_forge": False, "worked_at_birth": False}, parent=c_ext)
    econ_st["counties"][c_ext]["industries"].extend([
        ind_row(c_ext, "mine", 0, site_id="wsp_m_a", ore="copper", richness=0.3),
        ind_row(c_ext, "mine", 1, site_id="wsp_m_b", ore="iron", richness=0.2),
    ])
    econ.save(conn, econ_st)
    r_ma = work_sites.resolve(conn, state, c_ext, "mine_works", lord_cid=pid)
    finish_site_work(t_ext, c_ext, "mine_works", 730003, r_ma)
    cs_mb, r_mb = fw.can_start(conn, state, t_ext, c_ext, "mine_works", lord_cid=pid), work_sites.resolve(conn, state, c_ext, "mine_works", lord_cid=pid)
    check("A6_two_known_mines_second_mine_works_allowed",
          r_ma["site_id"] == "wsp_m_a" and cs_mb == (True, None) and r_mb["ok"] and r_mb["site_id"] == "wsp_m_b" and not r_mb["deepen"])

    # --- B. Town works, place_id honour/refusal/redirect, castle works, cog -> none ---
    c_town = "wsp_town_c"
    t_town = mkcounty(c_town, "Rivershire", "wsp_title_town", pid)
    mkloc("wsp_fort", "High Keep", "Fortification", {}, parent=c_town)
    mkloc("wsp_dry_town", "Dryburgh", "Settlement", {"kind": "Town", "seat": True, "has_river": False}, parent=c_town)
    mkloc("wsp_riv_town", "Riverford", "Settlement", {"kind": "Town", "seat": False, "has_river": True}, parent=c_town)
    mkloc("wsp_riv_vil", "Brookham", "Village", {"has_river": True}, parent=c_town)
    seed_econ(c_town, [ind_row(c_town, "vineyard", 0, settlement_id="wsp_riv_town")])

    r_mill = work_sites.resolve(conn, state, c_town, "mill", lord_cid=pid)
    r_muster = work_sites.resolve(conn, state, c_town, "muster_yard", lord_cid=pid)
    check("B1_mill_resolves_to_river_settlement_never_dry_seat",
          r_mill["ok"] and r_mill["kind"] == "town" and r_mill["place_id"] == "wsp_riv_town"
          and r_mill["where_text"] == "in Riverford" and r_muster["place_id"] == "wsp_dry_town", str(r_mill))

    r_vil = work_sites.resolve(conn, state, c_town, "mill", lord_cid=pid, place_id="wsp_riv_vil")
    cs_vil = fw.can_start(conn, state, t_town, c_town, "mill", place_id="wsp_riv_vil", lord_cid=pid)
    sw_vil = fw.start_work(conn, pid, t_town["id"], c_town, "mill", econ_st=econ_st, place_id="wsp_riv_vil")
    act_vil = fw.works_of(blob_of(c_town))["active"] or {}
    fw.abandon_work(conn, pid, t_town["id"], c_town, econ_st=econ_st)
    econ.save(conn, econ_st)
    check("B2_place_id_honoured_when_fitting",
          r_vil["ok"] and r_vil["place_id"] == "wsp_riv_vil" and cs_vil == (True, None)
          and sw_vil.get("ok") is True and act_vil.get("place_id") == "wsp_riv_vil" and act_vil.get("where_text") == "in Brookham")

    r_bad_mill = work_sites.resolve(conn, state, c_town, "mill", lord_cid=pid, place_id="wsp_dry_town")
    r_bad_muster = work_sites.resolve(conn, state, c_town, "muster_yard", lord_cid=pid, place_id="wsp_riv_vil")
    r_foreign = work_sites.resolve(conn, state, c_town, "granary", lord_cid=pid, place_id="wsp_ext_vil")
    r_vine_redir = work_sites.resolve(conn, state, c_town, "ind:vineyard", lord_cid=pid, place_id="wsp_dry_town")
    r_mine_redir = work_sites.resolve(conn, state, c_ext, "mine_works", lord_cid=pid, place_id="wsp_ext_vil")
    check("B3_place_id_refused_or_redirected_when_unfit",
          not r_bad_mill["ok"] and r_bad_mill["reason"] == "no_river" and not r_bad_muster["ok"] and r_bad_muster["reason"] == "no_town"
          and not r_foreign["ok"] and r_foreign["reason"] == "no_site" and r_vine_redir["ok"] and r_vine_redir["place_id"] == "wsp_riv_town"
          and r_mine_redir["ok"] and r_mine_redir["site_id"] == "wsp_m_b")

    castle_res = {k: work_sites.resolve(conn, state, c_town, k, lord_cid=pid) for k in sorted(work_sites.CASTLE_KEYS)}
    bad_castle = work_sites.resolve(conn, state, c_town, "walls", lord_cid=pid, place_id="wsp_dry_town")
    check("B4_castle_works_resolve_to_seat_fort",
          all(v["ok"] and v["kind"] == "castle" and v["place_id"] == "wsp_fort" and v["where_text"] == "at High Keep" for v in castle_res.values())
          and not bad_castle["ok"] and bad_castle["reason"] == "no_fort")

    r_cog_no = work_sites.resolve(conn, state, c_town, "cog", lord_cid=pid)
    live_ports = sea_lanes.ports(conn) or {}
    if live_ports:
        ps = live_ports[sorted(live_ports)[0]]
        r_cog_ok = work_sites.resolve(conn, state, ps.get("county") or ps.get("county_id") or sorted(live_ports)[0], "cog", lord_cid=pid)
    orig_ports_fn = sea_lanes.ports
    if not live_ports:
        try:
            sea_lanes.ports = lambda _c: {"wsp_riv_town": {"county": c_town}}
            r_cog_ok = work_sites.resolve(conn, state, c_town, "cog", lord_cid=pid)
        finally:
            sea_lanes.ports = orig_ports_fn
    try:
        sea_lanes.ports = lambda _c: {"wsp_riv_town": {"county": c_town}}
        r_cog_port = work_sites.resolve(conn, state, c_town, "cog", lord_cid=pid)
        r_cog_inland = work_sites.resolve(conn, state, c_town, "cog", lord_cid=pid, place_id="wsp_dry_town")
    finally:
        sea_lanes.ports = orig_ports_fn
    check("B5_cog_fitted_at_a_port_town_never_inland",          # H5
          not r_cog_no["ok"] and r_cog_no["reason"] == "no_port" and r_cog_ok["ok"] and r_cog_ok["site_id"] is None
          and r_cog_port["ok"] and r_cog_port["kind"] == "town" and r_cog_port["place_id"] == "wsp_riv_town"
          and not r_cog_inland["ok"] and r_cog_inland["reason"] == "no_port", f"{r_cog_port} / {r_cog_inland}")

    # --- C. Legacy refusal tokens (works_probe contract) ---
    c_bare = "wsp_bare_c"
    t_bare = mkcounty(c_bare, "Bare", "wsp_title_bare", pid, gold=20000)
    bare_reasons = {k: fw.can_start(conn, state, t_bare, c_bare, k, lord_cid=pid)[1] for k in fw.WORKS if not k.startswith("ind:")}
    check("C1_bare_county_legacy_refusal_tokens",
          bare_reasons == {"mill": "no_river", "market_charter": "no_town", "mine_works": "no_mine", "walls": "no_fort",
                           "barracks": "no_fort", "muster_yard": "no_town", "town_walls": "no_town", "armoury": "no_fort", "stables": "no_site",
                           "granary": None, "harbour": "no_port", "cog": "no_port", "toll_house": "no_crossing"}
          and fw.can_start(conn, state, t_bare, c_bare, "gallows", lord_cid=pid) == (False, "unknown_work"), str(bare_reasons))

    mkcounty("wsp_rb_c", "Bank")
    mkloc("wsp_rb_n", "Main Bank", "Riverbank", {}, parent="wsp_rb_c")
    mkcounty("wsp_flg_c", "Flag", blob={"has_river": True})
    mkcounty("wsp_wm_c", "Wind")
    mkloc("wsp_wm_p", "Wind Plains", "Plains", {}, parent="wsp_wm_c")
    mkloc("wsp_wm_s", "Windmill", "Structure", {}, parent="wsp_wm_p")
    mkcounty("wsp_city_c", "City", blob={"wealth_mult": 2.5})
    mkloc("wsp_city_s", "Great City", "Settlement", {"kind": "City"}, parent="wsp_city_c")
    check("C2_legacy_river_and_city_fallbacks",
          fw.can_start(conn, state, t_bare, "wsp_rb_c", "mill", lord_cid=pid) == (True, None)
          and fw.can_start(conn, state, t_bare, "wsp_flg_c", "mill", lord_cid=pid) == (True, None)
          and fw.can_start(conn, state, t_bare, "wsp_wm_c", "mill", lord_cid=pid) == (True, None)
          and fw.can_start(conn, state, t_bare, "wsp_city_c", "market_charter", lord_cid=pid) == (False, "no_town"))

    cs_lic = fw.can_start(conn, state, t_town, c_town, "market_charter", lord_cid=pid)
    cs_unseeded = fw.can_start(conn, state, t_bare, c_bare, "ind:quarry", lord_cid=pid)
    econ_st["counties"][c_ext]["industries"][0]["level"], econ_st["counties"][c_ext]["industries"][1]["level"] = 1, 0
    econ_st["counties"][c_ext]["stock"]["stone_load"] = 9999.0
    econ.save(conn, econ_st)
    cs_unsat = fw.can_start(conn, state, t_ext, c_ext, "ind:quarry", lord_cid=pid)
    econ_st["counties"][c_ext]["stock"]["stone_load"] = 0.0
    econ.save(conn, econ_st)
    payer_ids = sorted({x for x in fw._payers(conn, pid, t_town["id"], c_town) if x} | {t_town["id"]})
    saved_gold = {tid: int((rows("MATCH (t:TitleNode {id: $id}) RETURN coalesce(t.gold, 0) ORDER BY t.id LIMIT 1", {"id": tid}) or [[0]])[0][0]) for tid in payer_ids}
    try:
        for tid in payer_ids:
            conn.execute("MATCH (t:TitleNode {id: $id}) SET t.gold = 0", {"id": tid})
        cs_short = fw.can_start(conn, state, {**t_town, "gold": 0}, c_town, "mill", lord_cid=pid)
    finally:
        for tid, g in saved_gold.items():
            conn.execute("MATCH (t:TitleNode {id: $id}) SET t.gold = $g", {"id": tid, "g": int(g)})
    check("C3_state_and_economy_refusal_tokens",
          cs_lic == (False, "needs_licence") and cs_unseeded == (False, "not_seeded")
          and cs_unsat == (False, "not_saturated") and cs_short == (False, "short_coin"))

    # --- D. Completion: mark_built stamps site/place & built_sites; deepen & abandon ---
    c_comp = "wsp_comp_c"
    t_comp = mkcounty(c_comp, "Delveshire", "wsp_title_comp", pid)
    mksite(c_comp, "wsp_comp_pt1", "East Scarp", "Hills", "wsp_comp_q1", "East Quarry", "Quarry", hidden=False)
    mksite(c_comp, "wsp_comp_pt2", "West Scarp", "Hills", "wsp_comp_q2", "West Quarry", "Quarry", hidden=False)
    seed_econ(c_comp, [ind_row(c_comp, "quarry", 0, site_id="wsp_comp_q1"), ind_row(c_comp, "quarry", 1, site_id="wsp_comp_q2")])

    sw1 = fw.start_work(conn, pid, t_comp["id"], c_comp, "ind:quarry", econ_st=econ_st)
    econ.save(conn, econ_st)
    w_mid = fw.works_of(blob_of(c_comp))
    act1, pre_bs = w_mid["active"], list(w_mid.get("built_sites") or [])
    w_mid = finish_site_work(t_comp, c_comp, "ind:quarry", 730010, act1)
    w_town_pure = fw.mark_built(fw.works_of(None), "mill", 730011, where={"site_id": None, "place_id": "wsp_riv_town", "deepen": False})
    w_mine_fold = fw.mark_built(fw.works_of(None), "ind:mine", 730011, where={"site_id": "wsp_m_a", "place_id": "wsp_m_a", "deepen": False})
    check("D1_mark_built_stamps_site_place_and_built_sites",
          sw1.get("ok") is True and pre_bs == []
          and w_mid["built"]["ind:quarry"] == {"condition": 100, "day_done": 730010, "site_id": "wsp_comp_q1", "place_id": "wsp_comp_pt1",
                                               "site_ids": ["wsp_comp_q1"], "place_ids": ["wsp_comp_pt1"]}
          and w_mid.get("built_sites") == ["wsp_comp_q1"] and w_town_pure["built"]["mill"].get("place_id") == "wsp_riv_town"
          and "site_id" not in w_town_pure["built"]["mill"] and not w_town_pure.get("built_sites")
          and w_mine_fold["built"]["mine_works"]["site_id"] == "wsp_m_a" and w_mine_fold.get("built_sites") == ["wsp_m_a"])

    fw.mark_built(w_mid, "ind:quarry", 730012, where={"site_id": "wsp_comp_q_extra", "place_id": "wsp_comp_pt1", "deepen": True})
    check("D2_deepen_adds_nothing_to_built_sites_and_never_clobbers",       # H6
          w_mid.get("built_sites") == ["wsp_comp_q1"] and w_mid["built"]["ind:quarry"]["site_id"] == "wsp_comp_q1"
          and w_mid["built"]["ind:quarry"]["site_ids"] == ["wsp_comp_q1", "wsp_comp_q_extra"]
          and w_mid["built"]["ind:quarry"]["place_ids"] == ["wsp_comp_pt1"])

    fw._save_works(conn, c_comp, w_mid)
    sw2 = fw.start_work(conn, pid, t_comp["id"], c_comp, "ind:quarry", econ_st=econ_st)
    econ.save(conn, econ_st)
    act2 = fw.works_of(blob_of(c_comp))["active"] or {}
    ab2 = fw.abandon_work(conn, pid, t_comp["id"], c_comp, econ_st=econ_st)
    econ.save(conn, econ_st)
    w_after_ab = fw.works_of(blob_of(c_comp))
    check("D3_abandon_work_leaves_built_sites_unchanged",
          sw2.get("ok") is True and act2.get("site_id") == "wsp_comp_q2"
          and ab2.get("ok") is True and w_after_ab["active"] is None and w_after_ab.get("built_sites") == ["wsp_comp_q1"])

    r_reopen = work_sites.resolve(conn, state, c_comp, "ind:quarry", lord_cid=pid)
    cs_reopen = fw.can_start(conn, state, t_comp, c_comp, "ind:quarry", lord_cid=pid)
    check("D4_abandoned_site_remains_unworked_and_restartable",
          r_reopen["ok"] and r_reopen["site_id"] == "wsp_comp_q2" and not r_reopen["deepen"] and cs_reopen == (True, None))

    # --- E. Visibility: hidden_ids excludes built_sites/active & per-lord known_sites ---
    c_vis = "wsp_vis_c"
    t_vis = mkcounty(c_vis, "Mistshire", "wsp_title_vis", other_lord, gold=30000)
    mksite(c_vis, "wsp_vis_pt1", "Mist Fen", "Marsh", "wsp_hid_work", "Hidden Salt Pans", "Salt Pans", hidden=True)
    mksite(c_vis, "wsp_vis_pt2", "Mist Woods", "Forest", "wsp_hid_pid", "Player Logging Camp", "Logging Camp", hidden=True)
    mksite(c_vis, "wsp_vis_pt3", "Mist Downs", "Hills", "wsp_hid_oth", "Rival Quarry", "Quarry", hidden=True)
    seed_econ(c_vis, [ind_row(c_vis, "quarry", 0, site_id="wsp_hid_oth")])

    def set_vis_works(active=None, built_sites=()):
        w = fw.works_of(blob_of(c_vis))
        w["active"], w["built_sites"] = active, list(built_sites)
        fw._save_works(conn, c_vis, w)
        return sites.hidden_ids(conn)

    hid0 = sites.hidden_ids(conn)
    hid_active = set_vis_works(active={"key": "ind:saltern", "site_id": "wsp_hid_work", "weeks_done": 0, "paid_half": 500})
    hid_cleared = set_vis_works()
    hid_built = set_vis_works(built_sites=["wsp_hid_work"])
    check("E1_hidden_ids_excludes_active_and_built_sites",
          "wsp_hid_work" in hid0 and "wsp_hid_work" not in hid_active and "wsp_hid_work" in hid_cleared and "wsp_hid_work" not in hid_built)

    sites.learn(state, pid, "wsp_hid_pid")
    sites.learn(state, other_lord, "wsp_hid_oth")
    fe._save_state(conn, state)
    hid_anon, hid_for_pid, hid_for_oth = sites.hidden_ids(conn, viewer_cid=""), sites.hidden_ids(conn, viewer_cid=pid), sites.hidden_ids(conn, viewer_cid=other_lord, state=state)
    hid_default = sites.hidden_ids(conn)        # H1: no viewer named = the player
    check("E2_hidden_ids_viewer_excludes_own_known_not_other_lords",
          "wsp_hid_pid" in hid_anon and "wsp_hid_oth" in hid_anon and "wsp_hid_pid" not in hid_for_pid
          and hid_default == hid_for_pid
          and "wsp_hid_oth" in hid_for_pid and "wsp_hid_oth" not in hid_for_oth and "wsp_hid_pid" in hid_for_oth)

    cs_oth_before = fw.can_start(conn, state, {"id": t_vis["id"], "tier": "Count", "gold": 30000}, c_vis, "ind:quarry")
    conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"c": other_lord, "t": t_vis["id"]})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": pid, "t": t_vis["id"]})
    cs_pid_after = fw.can_start(conn, state, {"id": t_vis["id"], "tier": "Count", "gold": 30000}, c_vis, "ind:quarry")
    res_pid_after = work_sites.resolve(conn, state, c_vis, "ind:quarry", lord_cid=pid)
    check("E3_different_holder_does_not_inherit_known_sites",
          cs_oth_before == (True, None) and "wsp_hid_oth" not in sites.known_ids(state, pid)
          and "wsp_hid_oth" in sites.hidden_ids(conn, viewer_cid=pid, state=state)
          and cs_pid_after == (False, "no_site") and not res_pid_after["ok"])

    # --- F. The Mine: ensure_poi_structures bare until built, idempotent, keeps standing ---
    c_mine = "wsp_mine_c"
    mkcounty(c_mine, "Oreshire")
    mkloc("wsp_forged_mine", "Deep Silver Mine", "Mine", {"ore": "Silver", "richness": 0.5, "hidden_at_forge": False, "worked_at_birth": False}, parent=c_mine)
    seed_econ(c_mine, [ind_row(c_mine, "mine", 0, site_id="wsp_forged_mine", ore="silver", richness=0.5)])

    bare_structs = god.ensure_poi_structures(conn, "wsp_forged_mine")
    db_kids_0 = rows("MATCH (:LocationNode {id: 'wsp_forged_mine'})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id ORDER BY s.id")
    check("F1_unworked_forged_mine_stays_bare", bare_structs == [] and db_kids_0 == [], f"{bare_structs} / {db_kids_0}")

    w_mine = fw.mark_built(fw.works_of(blob_of(c_mine)), "mine_works", 730020,
                           where={"site_id": "wsp_forged_mine", "place_id": "wsp_forged_mine", "deepen": False})
    fw._save_works(conn, c_mine, w_mine)
    built_structs = god.ensure_poi_structures(conn, "wsp_forged_mine")
    built_again = god.ensure_poi_structures(conn, "wsp_forged_mine")
    check("F2_mine_in_built_sites_creates_mine_works_idempotently",
          len(built_structs) == 1 and "Mine Works" in built_structs[0]["name"] and built_again == built_structs)

    mkloc("wsp_stand_mine", "Ancient Iron Mine", "Mine", {"ore": "Iron", "hidden_at_forge": False, "worked_at_birth": False}, parent=c_mine)
    mkloc("wsp_stand_mw", "Ancient Iron Mine — Mine Works", "Structure", {"charter_category": "Function", "charter_subcategory": "Mine"}, parent="wsp_stand_mine")
    standing_structs = god.ensure_poi_structures(conn, "wsp_stand_mine")
    check("F3_preexisting_mine_works_returned_even_if_unworked",
          standing_structs == [{"id": "wsp_stand_mw", "name": "Ancient Iron Mine — Mine Works"}], str(standing_structs))

    # --- G. View: omits "no_site" rows and carries where_text on startable & active ---
    c_view = "wsp_view_c"
    t_view = mkcounty(c_view, "Viewshire", "wsp_title_view", pid)
    mkloc("wsp_v_fort", "Crag Keep", "Fortification", {}, parent=c_view)
    mkloc("wsp_v_town", "Millhaven", "Settlement", {"kind": "Town", "seat": True, "has_river": True}, parent=c_view)
    mksite(c_view, "wsp_v_pt", "Grey Crags", "Hills", "wsp_v_q", "Grey Quarry", "Quarry", hidden=True)
    seed_econ(c_view, [ind_row(c_view, "quarry", 0, site_id="wsp_v_q")])

    st0 = fw.view(conn, state, t_view, {"econ": econ_st})["counties"][0]["startable"]
    check("G1_view_omits_no_site_rows_including_hidden",
          all(r.get("reason") != "no_site" for r in st0.values()) and "ind:saltern" not in st0
          and "ind:vineyard" not in st0 and "ind:quarry" not in st0 and "market_charter" in st0, f"keys={sorted(st0)}")

    sites.learn(state, pid, "wsp_v_q")
    fe._save_state(conn, state)
    st1 = fw.view(conn, state, t_view, {"econ": econ_st})["counties"][0]["startable"]
    check("G2_view_carries_where_text_on_startable_and_learned",
          st1["mill"]["ok"] is True and st1["mill"]["where_text"] == "in Millhaven" and st1["mill"]["place_id"] == "wsp_v_town"
          and st1["walls"]["where_text"] == "at Crag Keep" and st1["walls"]["place_id"] == "wsp_v_fort"
          and st1["market_charter"]["reason"] == "needs_licence" and st1["market_charter"]["where_text"] == "in Millhaven"
          and st1["ind:quarry"]["ok"] is True and st1["ind:quarry"]["site_id"] == "wsp_v_q" and "Grey Crags" in st1["ind:quarry"]["where_text"])

    sw_view = fw.start_work(conn, pid, t_view["id"], c_view, "mill", econ_st=econ_st)
    econ.save(conn, econ_st)
    v_act = sw_view["works"]["counties"][0]
    check("G3_view_while_work_active_keeps_no_site_hidden_and_active_where",
          v_act["active"]["where_text"] == "in Millhaven" and v_act["active"]["place_id"] == "wsp_v_town"
          and "ind:saltern" not in v_act["startable"] and "ind:vineyard" not in v_act["startable"]
          and v_act["startable"]["ind:quarry"]["reason"] == "already_active", str(v_act.get("active")))
    fw.abandon_work(conn, pid, t_view["id"], c_view, econ_st=econ_st)
    real_paths(conn, pid, other_lord, mkcounty, mkloc, mksite, ind_row, blob_of, rows)


def real_paths(conn, pid, other_lord, mkcounty, mkloc, mksite, ind_row, blob_of, rows):
    """H. THE REAL PATHS (P5 fix H12): prospecting with its coin, the player's find on his map but never
    in a soul's talk; mine works finished by week_step raise Mine Works and bind their master; the
    Towns book page of each place; seeding a forged county; an NPC's second site."""
    import datetime
    from db import econ, econ_catalog as ec, econ_step, finance_engine as fe, finance_works as fw
    from db import prospect, purse, ruler_ai, sites, town_character, towns_book, work_sites
    econ_st = econ.load(conn)

    def seed(cid, inds):
        rec = econ.county(econ_st, cid)
        rec["harvest_year"], rec["industries"], rec["stock"]["grain_sack"] = 1066, list(inds), 20.0
        econ.save(conn, econ_st)

    # H1 / H9 / H12a: a prospect paid and resolved; the find is the player's alone
    c_pr = "wsp_pr_c"
    t_pr = mkcounty(c_pr, "Delvemoor", "wsp_title_pr", pid, gold=5000)
    mkloc("wsp_pr_vil", "Moorham", "Village", {}, parent=c_pr)
    mksite(c_pr, "wsp_pr_pt", "Moor Crags", "Hills", "wsp_pr_q", "Moor Quarry", "Quarry", hidden=True)
    seed(c_pr, [ind_row(c_pr, "quarry", 0, site_id="wsp_pr_q")])
    coin = lambda: fw._gold_of(conn, t_pr["id"]) + int(purse.balance(conn, (purse.FOLK, c_pr)) or 0)  # noqa: E731
    c0 = coin()
    r_pr = prospect.start(conn, pid, t_pr["id"], c_pr)
    c1, state = coin(), fe._load_state(conn)
    real_h01 = prospect.h01
    try:
        prospect.h01 = lambda _k: 0.0              # the steward's roll always finds
        prospect.step(conn, state, t_pr, {"county_ids": [c_pr], "day_ord": int(r_pr.get("due_day") or 0)})
    finally:
        prospect.h01 = real_h01
    fe._save_state(conn, state)
    check("H12a_prospect_pays_the_folk_and_the_find_is_on_his_map",
          r_pr.get("ok") is True and fw._gold_of(conn, t_pr["id"]) == 5000 - prospect.PROSPECT_COST_D and c1 == c0
          and "wsp_pr_q" in sites.known_ids(state, pid) and "wsp_pr_q" not in sites.hidden_ids(conn)
          and "wsp_pr_q" in sites.hidden_ids(conn, viewer_cid=""), f"{r_pr} {c0}->{c1}")
    vis_pairs, _hp = town_character._county_site_pairs(conn, c_pr, town_character._hidden_of(conn, None))
    check("H1_a_souls_talk_never_learns_the_players_find",
          "wsp_pr_q" in town_character._hidden_of(conn, None) and ("quarry", "") not in vis_pairs
          and "moor quarry" not in " ".join(town_character.facts(conn, "wsp_pr_vil")).lower(), str(vis_pairs))
    mkcounty("wsp_ns_c", "Nowhere", "wsp_title_ns", pid, gold=5000)
    r_ns = prospect.start(conn, pid, "wsp_title_ns", "wsp_ns_c")       # a county the economy does not keep
    check("H9_no_folk_purse_no_prospect_no_coin_moves",
          r_ns == {"ok": False, "reason": "not_seeded"} and fw._gold_of(conn, "wsp_title_ns") == 5000, str(r_ns))

    # H6 / H8 / H12b: mine works finished by the real week_step -> Mine Works -> its master bound
    c_wm = "wsp_wm2_c"
    t_wm = mkcounty(c_wm, "Silverdale", "wsp_title_wm2", pid, gold=40000)
    mkloc("wsp_wm2_mine", "Dale Silver Mine", "Mine", {"ore": "Silver", "richness": 0.4, "hidden_at_forge": False,
                                                       "worked_at_birth": False}, parent=c_wm)
    seed(c_wm, [ind_row(c_wm, "mine", 0, site_id="wsp_wm2_mine", ore="silver", richness=0.4)])
    sw = fw.start_work(conn, pid, t_wm["id"], c_wm, "mine_works", econ_st=econ_st)
    w = fw.works_of(blob_of(c_wm))
    if w.get("active"):
        w["active"].update(weeks_done=999, paid_half=fw.WORKS["mine_works"]["cost_d"],
                           materials={}, inst_n=int(w["active"]["months"]))
        fw._save_works(conn, c_wm, w)
    day = fw._today_ord(conn) + 7
    d = datetime.date.fromordinal(day)
    ctx = {"day_ord": day, "date": d, "year": d.year, "month": d.month, "week": 0, "is_player": True,
           "county_ids": [c_wm], "county_blobs": {c_wm: blob_of(c_wm)}, "econ": econ_st, "h01": fe.h01}
    state = fe._load_state(conn)
    fw.week_step(conn, state, dict(t_wm, gold=fw._gold_of(conn, t_wm["id"])), ctx)
    mw = rows("MATCH (:LocationNode {id: 'wsp_wm2_mine'})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
              "RETURN s.id ORDER BY s.id")
    econ_step.bind_masters(conn, econ_st)
    mrow = next((r for r in econ_st["counties"][c_wm]["industries"] if r.get("site_id") == "wsp_wm2_mine"), {})
    check("H12b_week_step_finishes_mine_works_raises_them_and_binds_the_master",
          sw.get("ok") is True and "mine_works" in fw.works_of(blob_of(c_wm))["built"] and len(mw) == 1
          and int(mrow.get("level") or 0) == 1 and bool(mrow.get("master_cid")), f"{sw.get('reason')} {mw} {mrow}")

    # H5 / H12c: each place's page offers what stands THERE, and the order names the place
    c_town = "wsp_town_c"
    t_town = {"id": "wsp_title_town"}
    pages = {s: towns_book._works(conn, pid, c_town, k, sid=s)
             for s, k in (("wsp_riv_town", "Town"), ("wsp_dry_town", "Town"), ("wsp_riv_vil", "Village"))}
    offer = {s: {o["key"]: o for o in p["offers"]} for s, p in pages.items()}
    vil_mill = offer["wsp_riv_vil"].get("mill") or {}
    sw_m = fw.start_work(conn, pid, t_town["id"], c_town, "mill", econ_st=econ_st, place_id=vil_mill.get("place_id"))
    after = {s: towns_book._works(conn, pid, c_town, k, sid=s)
             for s, k in (("wsp_riv_town", "Town"), ("wsp_riv_vil", "Village"))}
    fw.abandon_work(conn, pid, t_town["id"], c_town, econ_st=econ_st)
    check("H12c_each_page_offers_its_own_and_the_order_stands_there",
          offer["wsp_riv_town"].get("mill", {}).get("place_id") == "wsp_riv_town" and "mill" not in offer["wsp_dry_town"]
          and vil_mill.get("place_id") == "wsp_riv_vil" and sw_m.get("ok") is True
          and (after["wsp_riv_vil"]["active"] or {}).get("key") == "mill"
          and (after["wsp_riv_town"]["elsewhere"] or {}).get("place_id") == "wsp_riv_vil",
          f"{ {s: sorted(o) for s, o in offer.items()} } {sw_m.get('reason')}")

    # H4 / H12d: seeding a forged county: every bog its own row beside a hidden copper mine, a lodge
    # row per Hunter's Cabin; an old world keeps one lodge and no site ids
    vil = [{"id": "wsp_sd_vil", "type": "Village", "blob": {"has_forest": True, "has_river": True}}]
    lms = [{"id": "wsp_cab1", "name": "Hunter's Cabin", "blob": {"kind": "Hunter's Cabin", "hidden_at_forge": True}},
           {"id": "wsp_cab2", "name": "Hunter's Cabin", "blob": {"kind": "Hunter's Cabin", "hidden_at_forge": False}},
           {"id": "wsp_bog1", "name": "Iron Bog", "blob": {"kind": "Iron Bog", "hidden_at_forge": False}}]
    mines = [{"id": "wsp_cu1", "name": "Hidden Copper Mine", "blob": {"ore": "Copper", "hidden_at_forge": True}}]
    new = ec.seed_industries("wsp_sd_c", vil, {}, mines, lms, conn=conn)
    old = ec.seed_industries("wsp_sd_c", vil, {}, [{"id": "wsp_cu1", "name": "Copper Mine", "blob": {"ore": "Copper"}}],
                             [{"id": "wsp_cab1", "name": "Hunter's Cabin", "blob": {"kind": "Hunter's Cabin"}}], conn=conn)
    lodges = sorted(r.get("site_id", "") for r in new if r["kind"] == "hunting_lodge")
    m_sites = sorted(r.get("site_id", "") for r in new if r["kind"] == "mine")
    check("H12d_seed_industries_forged_bogs_and_cabins_own_rows_old_world_unstamped",
          lodges == ["wsp_cab1", "wsp_cab2"] and m_sites == ["wsp_bog1", "wsp_cu1"]
          and not any("site_id" in r for r in old) and sum(r["kind"] == "hunting_lodge" for r in old) == 1,
          f"{lodges} {m_sites} {[r for r in old if 'site_id' in r]}")

    # H7 / H12e: an NPC lord opens his second known quarry; his work in hand counts as worked
    c_npc = "wsp_npc_c"
    mkcounty(c_npc, "Rivalmoor", "wsp_title_npc", other_lord, gold=40000)
    mksite(c_npc, "wsp_npc_pt1", "Rival Scarp", "Hills", "wsp_npc_q1", "Rival Quarry", "Quarry", hidden=False)
    mksite(c_npc, "wsp_npc_pt2", "Far Scarp", "Hills", "wsp_npc_q2", "Far Quarry", "Quarry", hidden=True)
    seed(c_npc, [ind_row(c_npc, "quarry", 0, level=1, site_id="wsp_npc_q1"), ind_row(c_npc, "quarry", 1, site_id="wsp_npc_q2")])
    w = fw.works_of(blob_of(c_npc))
    fw.mark_built(w, "ind:quarry", 730100, where={"site_id": "wsp_npc_q1", "place_id": "wsp_npc_pt1"})
    fw._save_works(conn, c_npc, w)
    state = fe._load_state(conn)
    sites.learn(state, other_lord, "wsp_npc_q2")
    why2 = ruler_ai._needs(conn, {}, state, c_npc, "ind:quarry", 0, lord_cid=other_lord)
    r2 = work_sites.resolve(conn, state, c_npc, "ind:quarry", lord_cid=other_lord)
    state.setdefault("ruler_ai", {}).setdefault("building", {})[c_npc] = {"key": "ind:quarry", "site_id": "wsp_npc_q2"}
    check("H12e_npc_opens_a_second_known_site_and_his_work_counts_as_worked",
          why2 == "" and r2["ok"] and r2["site_id"] == "wsp_npc_q2" and not r2["deepen"]
          and "wsp_npc_q2" in sites.worked_ids(conn, state)
          and "wsp_npc_q2" not in sites.hidden_ids(conn, viewer_cid="", state=state), f"{why2!r} {r2}")


if __name__ == "__main__":
    sys.exit(main())
