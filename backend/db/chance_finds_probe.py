"""CHANCE FINDS + NPC PROSPECTING probe (Package P7b, 2026-11-16).

Opens ONLY a private copy of the world (run_probes.py): its own forged-site fixtures.
  A  chance finds: about the set rate, deterministic, never a known / visible / worked site, an NPC
     lord's find never reaches the player's view, the player's reaches him as a steward's line, and the
     monthly catalogue is two reads however many sites there are
  B  NPC prospecting: the settle roll (by the steward's skill), a record before its day stays, conquest
     drops it, a player's record is left alone
  C  ruler_ai.month on a synthetic realm: a rich NPC lord sends prospectors, pays the county's folk
     (coin conserved)
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe chance_finds_probe
"""
import copy, datetime, json, os, shutil, sys, tempfile, traceback  # noqa: E401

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
    work = tempfile.mkdtemp(prefix="chance_finds_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("F0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "chance_finds_probe")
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
    from db import finance_engine as fe, ruler_ai as ra, sites

    fe.ensure_schema(conn)

    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_full(conn, "LocationNode", {
            "id": lid, "name": name, "type": ltype, "x": 120.0, "y": 120.0, "elevation": 15.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0, "z_level": 0,
            "blob": json.dumps(blob) if blob else ""})
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    def mksite(cid, n, kind, hidden=True, name="Old Quarry"):
        pt, sid = f"cf_pt_{cid}_{n}", f"cf_site_{cid}_{n}"
        mkloc(pt, f"Crag Hills {cid}{n}", "Hills", {}, parent=cid)
        mkloc(sid, name, "Structure", {"kind": kind, "hidden_at_forge": hidden, "worked_at_birth": False},
              parent=pt)
        return sid

    def count_queries(fn):
        calls = []
        real = conn.execute
        conn.execute = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
        try:
            fn()
        finally:
            del conn.execute
        return len(calls)

    PL, LORD = "cf_player", "cf_npc_lord"
    probe_fixtures.create_full(conn, "Character", {"id": LORD, "name": "Lord Cf", "is_dead": False,
                                                   "roles": ["Noble"]})
    # --- A. chance finds ---
    c_h, c_vis, c_known, c_many = "cf_c_hidden", "cf_c_visible", "cf_c_known", "cf_c_many"
    for c in (c_h, c_vis, c_known, c_many):
        mkloc(c, f"Shire {c}", "County", {"wealth_mult": 1.0})
    s_h = mksite(c_h, 1, "Quarry")
    mksite(c_vis, 1, "Quarry", hidden=False)
    s_kn = mksite(c_known, 1, "Quarry")
    for n in range(1, 13):
        mksite(c_many, n, "Quarry")
    # kin: a hidden site and an openly worked one on the SAME point, their ids sharing no prefix (a forged
    # world's ids are independent uuids); and a twin county whose hidden site stands alone on its point
    c_kin, c_alone = "cf_c_kin", "cf_c_alone"
    for c in (c_kin, c_alone):
        mkloc(c, f"Shire {c}", "County", {"wealth_mult": 1.0})
    mkloc("cf_pt_kin", "Crag Hills kin", "Hills", {}, parent=c_kin)
    mkloc("zz_hid_kin", "Old Quarry", "Structure", {"kind": "Quarry", "hidden_at_forge": True,
                                                    "worked_at_birth": False}, parent="cf_pt_kin")
    mkloc("aa_open_kin", "Old Quarry", "Structure", {"kind": "Quarry", "hidden_at_forge": False,
                                                     "worked_at_birth": True}, parent="cf_pt_kin")
    mkloc("cf_pt_alone", "Crag Hills alone", "Hills", {}, parent=c_alone)
    mkloc("zz_hid_alone", "Old Quarry", "Structure", {"kind": "Quarry", "hidden_at_forge": True,
                                                      "worked_at_birth": False}, parent="cf_pt_alone")
    conn.__dict__.pop("_sov_forged_sites_world", None)
    sites.begin_pass(conn, {})
    try:
        owner = {c_h: ("t_h", LORD, False), c_vis: ("t_v", LORD + "v", False), c_known: ("t_k", LORD + "k", False)}
        state0 = {}
        sites.learn(state0, LORD + "k", s_kn, how="prospect", day=1)

        def months(n, own, st=None, people=None):
            hits, stt = {}, []
            for i in range(n):
                s = copy.deepcopy(st if st is not None else state0)
                ra._chance_finds(conn, s, own, people or {}, {}, 400000 + i, f"{1000 + i // 12:04d}-{i % 12 + 1:02d}-{i}")
                for c in own:
                    if sites.known_ids(s, own[c][1]) - sites.known_ids(state0, own[c][1]):
                        hits[c] = hits.get(c, 0) + 1
                stt.append(copy.deepcopy(s))
            return hits, stt

        n = 3000
        h1, _ = months(n, owner)
        h2, _ = months(n, owner)
        check("A1_rate_is_about_the_set_one", 36 <= h1.get(c_h, 0) <= 96 and h1 == h2,
              f"{h1} vs {h2} of {n}")
        check("A2_deterministic_run_twice_same", h1 == h2)
        check("A3_visible_county_and_known_site_never_found", not h1.get(c_vis) and not h1.get(c_known), str(h1))
        # a worked site is never found: mark it worked through the pass cache
        sites._pass(conn)["worked"] = frozenset({s_h})
        hw, _ = months(400, owner)
        check("A4_worked_site_never_found", not hw.get(c_h), str(hw))
        sites._pass(conn).pop("worked", None)
        # NPC find: provenance, and the player's view still hides it; no tiding line
        hit_state = None
        for i in range(2000):
            s = copy.deepcopy(state0)
            ra._chance_finds(conn, s, {c_h: ("t_h", LORD, False)}, {}, {}, 400000 + i, f"npc-{i}")
            if s_h in sites.known_ids(s, LORD):
                hit_state = s
                break
        check("A5_npc_lord_learns_how_chance", hit_state is not None
              and sites.known_meta(hit_state, LORD).get(s_h, {}).get("how") == "chance")
        check("A6_npc_find_never_visible_to_player_and_no_line",
              hit_state is not None and s_h in sites.hidden_ids(conn, viewer_cid=PL, state=hit_state)
              and not hit_state.get("tidings"))
        # the player's: a line in the steward's account, no toast
        pl_state = None
        for i in range(2000):
            s = copy.deepcopy(state0)
            ra._chance_finds(conn, s, {c_h: ("t_h", PL, True)}, {}, {}, 400000 + i, f"pl-{i}")
            if s_h in sites.known_ids(s, PL):
                pl_state = s
                break
        check("A7_player_find_is_a_steward_line", pl_state is not None and len(pl_state.get("tidings") or []) == 1
              and "Shire" in pl_state["tidings"][0] and sites.known_meta(pl_state, PL)[s_h]["how"] == "chance",
              str(pl_state and pl_state.get("tidings")))
        # more folk, more eyes
        hp, _ = months(n, {c_h: ("t_h", LORD, False)}, people={c_h: {"total": 1200}})
        check("A8_more_folk_find_more", hp.get(c_h, 0) > h1.get(c_h, 0), f"{hp} vs {h1}")
        # kin: folk already work the point, so the find is likelier there (worked from the county's sites)
        kin_o = {c_kin: ("t_kin", LORD + "1", False), c_alone: ("t_alone", LORD + "2", False)}
        hk, _ = months(6000, kin_o)
        check("A10_kin_boost_from_county_sites_not_a_prefix", hk.get(c_kin, 0) > 1.3 * max(1, hk.get(c_alone, 0)),
              str(hk))
        # AI off: the player's own finds still run, an NPC's do not
        pl_only = None
        for i in range(3000):
            s = copy.deepcopy(state0)
            import datetime
            dday = datetime.date(2001, 1, 1) + datetime.timedelta(days=31 * i)
            ra.player_chance_finds(conn, {
                "state": s, "day": dday, "county_blobs": {},
                "titles": {"t_h": {"holder": PL, "is_player": True}, "t_n": {"holder": LORD, "is_player": False}},
                "demesne": {"t_h": {"county": c_h}, "t_n": {"county": c_known + "x"}}})
            if s_h in sites.known_ids(s, PL):
                pl_only = s
                break
        check("A11_player_finds_run_with_ai_off", pl_only is not None, "no find in 3000 months")
        sites.begin_pass(conn, {})
        # D10: the catalogue is two reads however many sites there are
        sites.end_pass(conn)
        sites.begin_pass(conn, {})
        q_few = count_queries(lambda: ra._chance_finds(conn, {}, {c_h: ("t", LORD, False)}, {}, {}, 1, "2000-01"))
        sites.end_pass(conn)
        sites.begin_pass(conn, {})
        big = {c: ("t", LORD, False) for c in (c_h, c_many, c_known, c_vis)}
        q_many = count_queries(lambda: ra._chance_finds(conn, {}, big, {}, {}, 1, "2000-01"))
        q_again = count_queries(lambda: ra._chance_finds(conn, {}, big, {}, {}, 2, "2000-02"))
        check("A9_query_count_does_not_grow_per_site_or_county", q_many <= q_few + 1 and q_many <= 5 and q_again == 0,
              f"few={q_few} many={q_many} again={q_again}")

        # --- B. NPC prospecting settles ---
        from db import prospect
        owner_b = {c_many: ("t_m", LORD, False)}
        hits_b = 0
        for due in range(500):
            s = {"prospects": {c_many: {"title_id": "t_m", "lord_cid": LORD, "started_day": due, "due_day": 5000 + due}}}
            ra._settle_prospects(conn, s, owner_b, set(), 5000 + due)
            if sites.known_ids(s, LORD):
                hits_b += 1
                assert sites.known_meta(s, LORD)[next(iter(sites.known_ids(s, LORD)))]["how"] == "prospect"
            assert not s["prospects"]
        check("B1_settled_by_the_prospect_roll_about_035", 130 <= hits_b <= 220, str(hits_b))
        s = {"prospects": {c_many: {"title_id": "t_m", "lord_cid": LORD, "started_day": 1, "due_day": 9000}}}
        ra._settle_prospects(conn, s, owner_b, set(), 8000)
        check("B2_not_yet_due_stays", c_many in s["prospects"] and not sites.known_ids(s, LORD))
        s = {"prospects": {c_many: {"title_id": "t_m", "lord_cid": LORD, "started_day": 1, "due_day": 1}}}
        ra._settle_prospects(conn, s, {c_many: ("t_m", "cf_conqueror", False)}, set(), 8000)
        check("B3_conquest_drops_it_and_teaches_nothing", not s["prospects"] and not sites.known_ids(s, LORD)
              and not sites.known_ids(s, "cf_conqueror"))
        s = {"prospects": {c_many: {"title_id": "t_m", "lord_cid": PL, "started_day": 1, "due_day": 1}}}
        ra._settle_prospects(conn, s, {c_many: ("t_m", PL, True)}, {PL}, 8000)
        check("B4_players_record_left_to_prospect_step", c_many in s["prospects"])
    finally:
        sites.end_pass(conn)

    # --- C. ruler_ai.month: a rich NPC lord sends prospectors, paying the county's folk ---
    from db import temperament
    TOP, COUNTY, HOLDER = "t_cf_top", c_many, "c_cf_h"
    even = {k: 0 for k in ("boldness", "compassion", "greed", "honour", "rationality", "sociability",
                           "vengefulness", "zeal", "ambition")}
    real_vals = temperament.values_for
    temperament.values_for = lambda c, cids: {x: dict(even) for x in cids}

    def run_months():
        titles = {TOP: {"id": TOP, "name": TOP, "tier": "Count", "gold": 3_000_000, "holder": HOLDER,
                        "is_player": False, "military_strength": 0, "_wages": 400, "_lights": 100,
                        "_cust": 500, "_heads": 8}}
        demesne = {TOP: {"county": COUNTY, "blob": "{}", "Settlement": 0, "Village": 0}}
        state, d, started, bad = {}, datetime.date(1070, 1, 1), 0, []
        learned_how = set()
        for _ in range(60):
            ctx = {"titles": copy.deepcopy(titles), "lieges": {}, "demesne": demesne,
                   "gold_delta": {TOP: 0}, "county_blobs": {COUNTY: {}}, "module_stmts": [],
                   "state": state, "day": d, "today_ord": d.toordinal(),
                   "econ": {"counties": {}, "barns": {}}}
            before = len(state.get("prospects") or {})
            res = ra.month(conn, ctx)
            pros = state.get("prospects") or {}
            if len(pros) > before:
                started += 1
                fc = sum((res.get("folk_credit") or {}).values())
                gd = -sum(ctx["gold_delta"].values())
                if not res.get("starts") and (fc != gd or gd < 600):
                    bad.append((fc, gd))
            learned_how |= {m.get("how") for m in sites.known_meta(state, HOLDER).values()}
            d = (d + datetime.timedelta(days=32)).replace(day=1)
        return started, bad, learned_how, state

    try:
        started, bad, how, st = run_months()
        check("C1_rich_npc_lord_sends_prospectors", started >= 1, str(started))
        check("C2_pays_the_folk_and_conserves_coin", not bad, str(bad))
        check("C3_what_he_learns_is_noted_by_how", how <= {"prospect", "chance"} and bool(how), str(how))
        check("C4_a_found_site_stays_hidden_from_the_player",
              all(s in sites.hidden_ids(conn, viewer_cid="cf_player", state=st)
                  for s in sites.known_ids(st, HOLDER)))
    finally:
        temperament.values_for = real_vals


if __name__ == "__main__":
    sys.exit(main())
