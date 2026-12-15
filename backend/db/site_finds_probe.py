"""SITE FINDS probe (Package P7a, 2026-11-16): how a site is found - provenance, the lord's own eyes (U5),
and his map showing it. Runs only on a private world copy (run_probes.py), stamping its own fixtures:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe site_finds_probe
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
    work = tempfile.mkdtemp(prefix="site_finds_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("F0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "site_finds_probe")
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
    from db import finance_engine as fe, finance_works as fw, prospect, sites

    fe.ensure_schema(conn)
    state = fe._load_state(conn)
    state["steward"], state["steward_top"], state[sites.KNOWN_KEY], state[sites.META_KEY] = {}, {}, {}, {}
    state.pop(prospect.PROSPECTS_KEY, None)
    fe._save_state(conn, state)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_full(conn, "LocationNode", {
            "id": lid, "name": name, "type": ltype, "x": 120.0, "y": 120.0, "elevation": 15.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0, "z_level": 0,
            "blob": json.dumps(blob) if blob else "",
        })
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    def mksite(cid, pt_id, sid, sname, kind, hidden=True):
        mkloc(pt_id, "Bare " + pt_id, "Hills", {}, parent=cid)
        mkloc(sid, sname, "Structure", {"kind": kind, "hidden_at_forge": hidden, "worked_at_birth": False}, parent=pt_id)

    pid = str(rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0])
    oth = rows("MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
               "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})
    other = str(oth[0][0]) if oth else ""
    sites.forget_player(conn)

    # A. provenance
    st = {}
    new1 = sites.learn(st, "lordA", "s1", how="noticed", day=730001)
    new2 = sites.learn(st, "lordA", "s1", how="prospect", day=730099)
    sites.learn(st, "lordA", "s2")
    check("A1_learn_keeps_a_plain_id_list_and_records_how_and_day_on_first_learn",
          new1 and not new2 and st["known_sites"]["lordA"] == ["s1", "s2"]
          and sites.known_meta(st, "lordA")["s1"] == {"how": "noticed", "day": 730001}
          and sites.known_meta(st, "lordA")["s2"] == {"how": "prospect", "day": 0}
          and sites.known_meta(st, "lordB") == {}, f"{st}")

    # B. conquest: a prospect started by the old holder teaches nobody
    c_cq = "sfp_cq_c"
    mkloc(c_cq, "Conquered", "County", {})
    mksite(c_cq, "sfp_cq_pt", "sfp_cq_q", "Hidden Quarry", "Quarry")
    tid = "sfp_cq_title"
    probe_fixtures.create_full(conn, "TitleNode", {"id": tid, "name": "County of Conquered", "tier": "Count",
                                                   "gold": 100, "military_strength": 1})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"c": pid, "t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                 {"t": tid, "l": c_cq})
    day = fw._today_ord(conn) + 30
    ctx = {"day_ord": day, "date": datetime.date.fromordinal(day), "county_ids": [c_cq], "h01": fe.h01}
    state = fe._load_state(conn)
    state[prospect.PROSPECTS_KEY] = {c_cq: {"title_id": tid, "lord_cid": other or "ch_sfp_gone",
                                            "started_day": day - 40, "due_day": day - 1}}
    real = prospect.h01
    prospect.h01 = lambda key: 0.0 if "prospect_pick" not in str(key) else 0.0
    try:
        out = prospect.step(conn, state, {"id": tid}, ctx)
    finally:
        prospect.h01 = real
    check("B1_a_prospect_of_a_county_that_changed_hands_is_dropped_and_teaches_nobody",
          c_cq not in state[prospect.PROSPECTS_KEY] and not state.get(sites.KNOWN_KEY, {}).get(pid)
          and not state.get(sites.KNOWN_KEY, {}).get(other or "x") and not out.get("tidings"), f"{state} {out}")

    # C. notice_on_walk
    c_w = "sfp_w_c"
    mkloc(c_w, "Walkmoor", "County", {})
    mksite(c_w, "sfp_w_pt", "sfp_w_bog", "Iron Bog", "Iron Bog")
    mksite(c_w, "sfp_vis_pt", "sfp_vis_q", "Open Quarry", "Quarry", hidden=False)
    mksite(c_w, "sfp_none_pt", "sfp_none_x", "Plain Hut", "Shepherd's Hut", hidden=False)
    state = fe._load_state(conn)
    state[sites.KNOWN_KEY], state[sites.META_KEY] = {}, {}
    fe._save_state(conn, state)
    base = fw._today_ord(conn)
    # an NPC never notices; a point with nothing hidden never yields
    npc_hits = sum(1 for d in range(200) if other and sites.notice_on_walk(conn, other, "sfp_w_pt", base + d, skill=10))
    none_hits = sum(1 for d in range(200) if sites.notice_on_walk(conn, pid, "sfp_vis_pt", base + d, skill=10))
    check("C1_never_for_an_npc_and_never_on_a_point_with_no_hidden_site", npc_hits == 0 and none_hits == 0,
          f"{npc_hits} {none_hits}")
    # determinism and rate (state NOT saved by the roll when it fails; reset between days)
    found_days, lines = [], []
    for d in range(400):
        stt = fe._load_state(conn)
        stt[sites.KNOWN_KEY], stt[sites.META_KEY] = {}, {}
        fe._save_state(conn, stt)
        line = sites.notice_on_walk(conn, pid, "sfp_w_pt", base + d, skill=10)
        if line:
            found_days.append(d)
            lines.append(line)
    again = []
    for d in range(400):
        stt = fe._load_state(conn)
        stt[sites.KNOWN_KEY], stt[sites.META_KEY] = {}, {}
        fe._save_state(conn, stt)
        if sites.notice_on_walk(conn, pid, "sfp_w_pt", base + d, skill=10):
            again.append(d)
    rate = len(found_days) / 400.0
    check("C2_deterministic_and_about_a_fifth_of_days_at_skill_10", found_days == again and 0.12 <= rate <= 0.28,
          f"rate {rate}")
    check("C3_the_line_names_the_signs_not_the_site",
          bool(lines) and all("Iron Bog" not in x and "sfp_w_bog" not in x and "bog" not in x.lower() for x in lines)
          and "rust-red" in lines[0], f"{lines[:1]}")
    # a find is recorded, known thereafter, and not rolled again
    stt = fe._load_state(conn)
    stt[sites.KNOWN_KEY], stt[sites.META_KEY] = {}, {}
    fe._save_state(conn, stt)
    d0 = found_days[0]
    line = sites.notice_on_walk(conn, pid, "sfp_w_pt", base + d0, skill=10)
    stt = fe._load_state(conn)
    meta = sites.known_meta(stt, pid).get("sfp_w_bog")
    sites.forget_player(conn)
    again_line = sites.notice_on_walk(conn, pid, "sfp_w_pt", base + d0, skill=10)
    check("C4_a_find_is_saved_with_how_noticed_and_known_sites_are_never_rerolled",
          bool(line) and meta == {"how": "noticed", "day": base + d0} and again_line is None
          and "sfp_w_bog" not in sites.hidden_ids(conn), f"{line} {meta} {again_line}")
    check("C5_never_fires_for_a_visible_site_on_a_point", sum(
        1 for d in range(200) if sites.notice_on_walk(conn, pid, "sfp_none_pt", base + d, skill=20)) == 0)
    # the line of a point never names a site the player cannot see: a second hidden site stays hidden
    check("C6_other_hidden_sites_stay_hidden_after_a_find", "sfp_cq_q" in sites.hidden_ids(conn), "")

    # C7. the REAL arrival: place_player stands the lord in the point's scene ROOM, and that room (never the
    # point) is what the arrival hooks hand notice_on_walk; a hidden Mine tied to the point by a road is seen too
    try:
        import move_engine as me
        locs = {}
        me.configure(conn, lambda: locs)
        mkloc("sfp_w_mine", "Old Silver Mine", "Mine", {"hidden_at_forge": True, "worked_at_birth": False,
                                                         "ore": "silver"}, parent=c_w)
        conn.execute("MATCH (a:LocationNode {id: 'sfp_w_pt'}), (b:LocationNode {id: 'sfp_w_mine'}) "
                     "CREATE (a)-[:HAS_ROAD {travel_cost: 2, path: '[]'}]->(b)")
        seen = {}
        for d in range(400):
            stt = fe._load_state(conn)
            stt[sites.KNOWN_KEY], stt[sites.META_KEY] = {}, {}
            fe._save_state(conn, stt)
            sites.forget_player(conn)
            final = me.place_player("sfp_w_pt", reason="site_finds_probe")
            line = sites.notice_on_walk(conn, pid, final, base + 1000 + d, skill=10)
            if line:
                known = sites.known_ids(fe._load_state(conn), pid)
                seen.setdefault("room", final)
                seen["bog" if "sfp_w_bog" in known else "mine"] = line
            if "bog" in seen and "mine" in seen:
                break
        check("C7_real_arrival_room_resolves_to_its_point_and_finds_the_bog_and_the_road_tied_mine",
              seen.get("room", "").startswith("sfp_w_pt") and "bog" in seen and "mine" in seen
              and "adits" in seen["mine"], str(seen))
    except Exception as exc:
        traceback.print_exc()
        check("C7_real_arrival_room_resolves_to_its_point_and_finds_the_bog_and_the_road_tied_mine", False, str(exc))

    # D. the map marks the find
    try:
        import world_api
        world_api._conn = conn
        sites.forget_player(conn)
        got = world_api.world_county(c_w)
        marks = [s for m in got.get("members", []) for s in (m.get("structures") or []) if s.get("discovered")]
        found_marks = [s for s in marks if s["id"] == "sfp_w_bog"]
        check("D1_county_map_marks_the_find_with_how_and_day",
              len(found_marks) == 1 and found_marks[0]["discovered"]["how"] == "noticed"
              and all(s["id"] == "sfp_w_bog" for s in marks), f"{marks}")
    except Exception as exc:
        traceback.print_exc()
        check("D1_county_map_marks_the_find_with_how_and_day", False, str(exc))

    # E. rich count and the wild_map sig
    from db import wild_map
    sig = wild_map._hidden_sig(conn, "sfp_w_bog")
    check("E1_wild_map_sig_carries_the_players_known_child", "known:sfp_w_bog" in sig, f"{sig}")
    check("E2_rich_count_zero_for_an_ordinary_bog_known",
          sites.known_rich_sites_in_counties(conn, fe._load_state(conn), pid, [c_w]) == 0)


if __name__ == "__main__":
    sys.exit(main())
