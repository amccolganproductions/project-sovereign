"""SPY SITES probe (Package P7c, 2026-11-16): a spy's watch may report a site (D11), known to the master only on
the report's DELIVERY; false reports teach nothing; g=None is safe; the player's view is unchanged by an NPC's
spy; an NPC's match-target order shifts only by the named rich-site weight (M6). Private world copy only:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe spy_sites_probe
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
    work = tempfile.mkdtemp(prefix="spy_sites_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("S0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "spy_sites_probe")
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
    from db import carriers, finance_engine as fe, matches, sites, spy_staff

    fe.ensure_schema(conn)
    state = fe._load_state(conn)
    state[sites.KNOWN_KEY], state[sites.META_KEY] = {}, {}
    fe._save_state(conn, state)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    pid = str(rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0])
    oth = rows("MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
               "RETURN c.id ORDER BY c.id LIMIT 2", {"p": pid})
    owner, host = str(oth[0][0]), str(oth[1][0])
    sites.forget_player(conn)

    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_full(conn, "LocationNode", {
            "id": lid, "name": name, "type": ltype, "x": 120.0, "y": 120.0, "elevation": 15.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0, "z_level": 0,
            "blob": json.dumps(blob) if blob else ""})
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    cty, tid = "ssp_c", "ssp_title"
    mkloc(cty, "Spymoor", "County", {})
    mkloc("ssp_pt", "Bare Hills", "Hills", {}, parent=cty)
    mkloc("ssp_site", "Rich Hidden Silver Mine", "Mine", {"hidden_at_forge": True, "worked_at_birth": False,
                                                           "richness": 0.9, "ore": "silver"}, parent=cty)
    probe_fixtures.create_full(conn, "TitleNode", {"id": tid, "name": "County of Spymoor", "tier": "Count",
                                                   "gold": 100, "military_strength": 1})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"c": host, "t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                 {"t": tid, "l": cty})
    day = 800000
    agent = {"id": "ssp_agent", "cid": host, "owner_pid": owner, "dest_fort": "", "home_fort": "",
             "target_tid": tid, "task": "watch", "state": "running"}
    real = spy_staff.h01
    spy_staff.h01 = lambda k: 0.0          # every roll passes
    try:
        facts, pl = spy_staff._do_watch(conn, {}, dict(agent), "success", day, None, host)
        _f2, pl_false = spy_staff._do_watch(conn, {}, dict(agent, turned="false_reports"), "success", day, None, host)
        _f3, pl_fail = spy_staff._do_watch(conn, {}, dict(agent), "failure", day, None, host)
    finally:
        spy_staff.h01 = real
    st = fe._load_state(conn)
    check("S1_the_watch_reports_a_site_but_teaches_nothing_yet",
          (pl.get("site") or {}).get("id") == "ssp_site" and "ssp_site" not in sites.known_ids(st, owner),
          f"{pl} {facts}")
    check("S2_false_reports_and_a_failed_watch_carry_no_site", "site" not in pl_false and "site" not in pl_fail,
          f"{pl_false} {pl_fail}")
    spy_staff.h01 = lambda k: 0.99
    try:
        _f, pl_no = spy_staff._do_watch(conn, {}, dict(agent), "success", day, None, host)
    finally:
        spy_staff.h01 = real
    check("S3_the_roll_can_miss", "site" not in pl_no, str(pl_no))

    item = {"id": "car_ssp", "kind": "spy_report", "source_kind": "agent", "source_cid": host, "viewer_cid": owner,
            "recipient_cid": owner, "subject_top": tid, "sent_day": day, "payload": pl, "false_report": False}
    carriers._commit_knowledge(conn, item, owner, "letter", day + 3)
    st = fe._load_state(conn)
    meta = sites.known_meta(st, owner).get("ssp_site") or {}
    check("S4_delivery_teaches_the_master_with_how_spy",
          "ssp_site" in sites.known_ids(st, owner) and meta.get("how") == "spy" and meta.get("day") == day + 3,
          str(meta))
    check("S5_the_players_view_is_unchanged_by_an_npcs_spy",
          "ssp_site" in sites.hidden_ids(conn) and "ssp_site" not in sites.hidden_ids(conn, viewer_cid=owner), "")
    other = dict(item, id="car_ssp2", viewer_cid=host, recipient_cid=host, false_report=True)
    carriers._commit_knowledge(conn, other, host, "letter", day + 4)
    check("S6_a_false_report_delivered_teaches_nothing",
          "ssp_site" not in sites.known_ids(fe._load_state(conn), host), "")

    # M6: the match-target weight is the named constant for a known rich site, zero for a lord who knows none
    w = matches._world(conn, day)
    w["fin"] = fe._load_state(conn)
    known = matches._rich_weight(conn, w, owner, host)
    none_ = matches._rich_weight(conn, w, pid, host)
    check("S7_marriage_weight_is_the_named_constant_for_a_known_rich_site_and_zero_otherwise",
          abs(known - matches.RICH_SITE_WEIGHT) < 1e-9 and none_ == 0.0, f"known={known} none={none_}")

    # S8: a county the spy's own master holds is never "foreign": no report from it (R5/D11)
    spy_staff.h01 = lambda k: 0.0
    try:
        own_land = spy_staff._pick_site(conn, host, host, tid, "ssp_agent", day, fe._load_state(conn))
        foreign = spy_staff._pick_site(conn, pid, host, tid, "ssp_agent", day, fe._load_state(conn))
    finally:
        spy_staff.h01 = real
    check("S8_never_a_site_from_a_county_the_masters_own", own_land is None and foreign is not None,
          f"{own_land} {foreign}")


if __name__ == "__main__":
    sys.exit(main())
