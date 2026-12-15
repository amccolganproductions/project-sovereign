"""TOWN WALLS AS A WORK probe (town-layout package P10 phases 1+2, 2026-11-16; logs/townlay/p45/P10_12_brief.md).

A Town raises its own wall in two levels on its Settlement blob (`wall_level`: 0 none, 1 ditch and palisade,
2 stone wall and gates); when a level rises the layout's dormant line (`walls.built` False, P4b) becomes the
wall and nothing else of the layout moves. Opens ONLY a private world copy (run_probes.py):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_walls_work_probe

  T1  the catalogue entry (6500d, 14 weeks, corvee, stone 40 + timber 30), refusal no_town in a county without
      a Town, the work is a per-place work (the county-wide `built` key never refuses it)
  T2  resolves to ONE Town: the named one, else the first below level 2; a Village or an unknown place is no_town
  T3  levels: a Town born with a ditch stands at 1 (a deepen), born with a wall or a City at 2 (already_built);
      a county of nothing but a City: already_built
  T4  completion: dormant line built, kind ditch at 1 then wall at 2, nothing else of the layout moves (the file
      and a plan redrawn from the blob alike); raid_burn answers walled; the sister Town in the county stays
      open, with its own level, and may still be ordered after the first is built
  T5  the character line: one neutral fact when walled, none when open, the stored character never rewritten
"""
import copy, json, os, shutil, sys, tempfile, traceback  # noqa: E401

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures, probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []
# town_plan draws a place from its id: these ids were scanned (kind Town, layout_version 2) for the walls they get
DORMANT_A, DORMANT_B = "scan_0", "scan_1"          # unwalled at birth: walls.built False
BORN_DITCH, BORN_WALL = "scan_2", "scan_38"        # walled at birth, kind ditch / wall


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def main():
    work = tempfile.mkdtemp(prefix="town_walls_work_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("F0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "town_walls_work_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst)
            ph.assert_single_identity()
            run(conn, work)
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


def run(conn, work):
    from db import econ, finance_engine as fe, finance_works as fw
    from db import generate_on_demand as god, raid_burn, sites, town_character, town_layout, town_plots, work_sites

    fe.ensure_schema(conn)
    state = fe._load_state(conn)
    state["steward"], state["steward_top"], state[sites.KNOWN_KEY] = {}, {}, {}
    fe._save_state(conn, state)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    check("F0_layouts_land_in_the_private_world", os.path.abspath(god.ASSETS_TIER3_DIR).startswith(os.path.abspath(work)),
          god.ASSETS_TIER3_DIR)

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

    p_rows = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    assert p_rows, "world copy has no Player character"
    pid = str(p_rows[0][0])

    def mkcounty(cid, name, tid=None, gold=40000):
        mkloc(cid, name, "County", {"wealth_mult": 1.0})
        if not tid:
            return None
        probe_fixtures.create_full(conn, "TitleNode", {"id": tid, "name": f"County of {name}", "tier": "Count",
                                                       "gold": int(gold), "military_strength": 1})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"c": pid, "t": tid})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                     {"t": tid, "l": cid})
        return {"id": tid, "tier": "Count", "gold": int(gold), "holder_cid": pid}

    def town(cid, sid, name, kind="Town"):
        mkloc(sid, name, "Settlement", {"kind": kind, "layout_version": 2, "seat": False}, parent=cid)
        lay = town_layout.plan_v2(sid, kind, blob_of(sid))
        god.save_layout(sid, lay)
        return lay

    # ---- T1: the catalogue --------------------------------------------------------------------------------
    spec = fw.WORKS.get("town_walls") or {}
    check("T1_catalogue_entry", (spec.get("cost_d"), spec.get("weeks"), spec.get("corvee")) == (6500, 14, True)
          and fw.WORK_MATERIALS.get("town_walls") == {"stone_load": 40, "timber_load": 30}
          and "town_walls" in work_sites.TOWN_KEYS and work_sites.per_place("town_walls"), str(spec))
    c_bare = "twp_bare_c"
    t_bare = mkcounty(c_bare, "Bareshire", "twp_title_bare")
    mkloc("twp_bare_vil", "Bareham", "Village", {}, parent=c_bare)
    check("T1_no_town_refused", fw.can_start(conn, state, t_bare, c_bare, "town_walls", lord_cid=pid) == (False, "no_town"))

    # ---- T2: one Town, the named or the first below level 2 -----------------------------------------------
    c_a = "twp_ashford_c"
    t_a = mkcounty(c_a, "Ashfordshire", "twp_title_a")
    lay_a, lay_b = town(c_a, DORMANT_A, "Ashford"), town(c_a, DORMANT_B, "Hill Town")
    mkloc("twp_a_vil", "Ashford Green", "Village", {}, parent=c_a)
    check("F1_fixture_layouts_dormant", all((l.get("walls") or {}).get("built") is False for l in (lay_a, lay_b)))
    r_any = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid)
    r_a = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid, place_id=DORMANT_A)
    r_b = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid, place_id=DORMANT_B)
    r_v = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid, place_id="twp_a_vil")
    r_x = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid, place_id="nowhere")
    check("T2_resolves_one_town", r_any["ok"] and r_any["kind"] == "town" and r_any["place_id"] in (DORMANT_A, DORMANT_B)
          and r_a["ok"] and r_a["place_id"] == DORMANT_A and "Ashford" in r_a["where_text"] and not r_a["deepen"]
          and r_b["ok"] and r_b["place_id"] == DORMANT_B and not r_b["deepen"], f"{r_any} {r_a} {r_b}")
    check("T2_village_or_stranger_is_no_town", not r_v["ok"] and r_v["reason"] == "no_town"
          and not r_x["ok"] and r_x["reason"] in ("no_town", "no_site"), f"{r_v} {r_x}")
    check("T2_can_start_names_the_town",
          fw.can_start(conn, state, t_a, c_a, "town_walls", place_id=DORMANT_A, lord_cid=pid) == (True, None))

    # ---- T3: levels at birth ------------------------------------------------------------------------------
    c_l = "twp_levels_c"
    mkcounty(c_l, "Levelshire")
    lay_d, lay_w = town(c_l, BORN_DITCH, "Ditchton"), town(c_l, BORN_WALL, "Wallton")
    mkloc("twp_city", "Greatcity", "Settlement", {"kind": "City", "layout_version": 2}, parent=c_l)
    god.save_layout("twp_city", town_layout.plan_v2("twp_city", "City", blob_of("twp_city")))
    check("F1_fixture_layouts_born_walled", (lay_d.get("walls") or {}).get("kind") == "ditch"
          and (lay_w.get("walls") or {}).get("kind") == "wall")
    r_d = work_sites.resolve(conn, state, c_l, "town_walls", lord_cid=pid, place_id=BORN_DITCH)
    r_w = work_sites.resolve(conn, state, c_l, "town_walls", lord_cid=pid, place_id=BORN_WALL)
    r_c = work_sites.resolve(conn, state, c_l, "town_walls", lord_cid=pid, place_id="twp_city")
    r_first = work_sites.resolve(conn, state, c_l, "town_walls", lord_cid=pid)
    check("T3_born_ditch_is_a_deepen", r_d["ok"] and r_d["deepen"] is True and r_d["place_id"] == BORN_DITCH, str(r_d))
    check("T3_born_wall_and_city_are_already_built",
          not r_w["ok"] and r_w["reason"] == "already_built" and not r_c["ok"] and r_c["reason"] == "already_built",
          f"{r_w} {r_c}")
    check("T3_unnamed_order_skips_the_finished", r_first["ok"] and r_first["place_id"] == BORN_DITCH, str(r_first))
    c_city = "twp_cityonly_c"
    t_city = mkcounty(c_city, "Cityshire", "twp_title_city")
    mkloc("twp_city2", "Onlycity", "Settlement", {"kind": "City", "layout_version": 2}, parent=c_city)
    check("T3_a_county_of_only_a_city_is_already_built",
          fw.can_start(conn, state, t_city, c_city, "town_walls", lord_cid=pid) == (False, "already_built"))

    # ---- T4: completion turns the dormant line into the wall ----------------------------------------------
    def stripped(lay):
        d = copy.deepcopy(lay)
        d.get("walls", {}).pop("built", None)
        d.get("walls", {}).pop("kind", None)
        return json.dumps(d, sort_keys=True)

    def finish(county, place):
        """What the week step does at the final week: mark_built in the county blob, then after_built."""
        w = fw.works_of(blob_of(county))
        w["active"] = None
        fw.mark_built(w, "town_walls", 730100, where={"place_id": place})
        fw._save_works(conn, county, w)
        fw.after_built(conn, "town_walls", None, place, None)

    before_a, before_b = god.load_cached_layout(DORMANT_A), god.load_cached_layout(DORMANT_B)
    pre = raid_burn.is_walled(blob_of(DORMANT_A), conn, DORMANT_A, "Settlement", "Ashford")
    finish(c_a, DORMANT_A)
    after1 = god.load_cached_layout(DORMANT_A)
    bl1 = blob_of(DORMANT_A)
    check("T4_level_one_ditch_line_built", bl1.get("wall_level") == 1 and after1["walls"]["built"] is True
          and after1["walls"]["kind"] == "ditch" and before_a["walls"]["built"] is False, str(bl1.get("wall_level")))
    check("T4_nothing_else_moves", stripped(before_a) == stripped(after1)
          and after1["walls"]["line"] == before_a["walls"]["line"] and after1["walls"]["gates"] == before_a["walls"]["gates"]
          and after1["buildings"] == before_a["buildings"] and after1["plots"] == before_a["plots"])
    redrawn = town_layout.plan_v2(DORMANT_A, "Town", bl1)
    check("T4_a_redrawn_plan_agrees", redrawn["walls"]["built"] is True and redrawn["walls"]["kind"] == "ditch"
          and stripped(redrawn) == stripped(after1))
    check("T4_raid_burn_sees_it_walled", pre is False
          and raid_burn.is_walled(bl1, conn, DORMANT_A, "Settlement", "Ashford") is True)
    check("T4_the_sister_town_stays_open",
          blob_of(DORMANT_B).get("wall_level") is None and god.load_cached_layout(DORMANT_B) == before_b
          and raid_burn.is_walled(blob_of(DORMANT_B), conn, DORMANT_B, "Settlement", "Hill Town") is False)
    r_b2 = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid)
    r_a2 = work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid, place_id=DORMANT_A)
    check("T4_sister_town_still_orderable_after_the_first",
          fw.can_start(conn, state, t_a, c_a, "town_walls", place_id=DORMANT_B, lord_cid=pid) == (True, None)
          and r_b2["place_id"] == DORMANT_B and not r_b2["deepen"] and r_a2["ok"] and r_a2["deepen"] is True,
          f"{r_b2} {r_a2}")
    from db import towns_book            # N3: the Towns book offers what finance_works allows
    def book_offer(place):
        wk = towns_book._works(conn, pid, c_a, "Town", hidden=frozenset(), sid=place)
        return next((o for o in wk["offers"] if o["key"] == "town_walls"), None)
    o_b, o_a = book_offer(DORMANT_B), book_offer(DORMANT_A)
    check("N3_book_offers_the_sister_town_and_the_deepen",
          o_b is not None and o_b["place_id"] == DORMANT_B and o_a is not None and o_a["place_id"] == DORMANT_A,
          f"{o_b} {o_a}")
    finish(c_a, DORMANT_A)
    after2 = god.load_cached_layout(DORMANT_A)
    check("T4_level_two_is_stone", blob_of(DORMANT_A).get("wall_level") == 2 and after2["walls"]["kind"] == "wall"
          and after2["walls"]["built"] is True and stripped(after2) == stripped(before_a))
    check("T4_level_two_is_the_ceiling",
          work_sites.resolve(conn, state, c_a, "town_walls", lord_cid=pid, place_id=DORMANT_A)["reason"] == "already_built"
          and fw.can_start(conn, state, t_a, c_a, "town_walls", place_id=DORMANT_A, lord_cid=pid)[0] is False)
    finish(c_l, BORN_DITCH)
    ld = god.load_cached_layout(BORN_DITCH)
    check("T4_born_ditch_deepened_to_stone", blob_of(BORN_DITCH).get("wall_level") == 2 and ld["walls"]["kind"] == "wall"
          and ld["walls"]["built"] is True)

    # ---- T5: the character line ---------------------------------------------------------------------------
    ch_before = town_character.of(conn, DORMANT_B)
    f_open = town_character.facts(conn, DORMANT_B)
    f_stone = town_character.facts(conn, DORMANT_A)
    finish(c_a, DORMANT_B)
    f_ditch = town_character.facts(conn, DORMANT_B)
    check("T5_open_town_has_no_wall_line", not any("stands within" in s for s in f_open), str(f_open))
    check("T5_stone_line", any(s.endswith("stands within stone walls and gates.") for s in f_stone), str(f_stone))
    check("T5_ditch_line", any(s.endswith("stands within a ditch and palisade.") for s in f_ditch), str(f_ditch))
    check("T5_born_walls_read_too", any("stands within a ditch" in s or "within stone walls" in s
                                        for s in town_character.facts(conn, BORN_WALL)))
    check("T5_stored_character_untouched", town_character.of(conn, DORMANT_B) == ch_before
          and "stands within" not in json.dumps(blob_of(DORMANT_B).get("character")))

    # ---- N4: an UNVISITED place (no layout file) reads walled everywhere ------------------------------------
    os.remove(god.layout_path(BORN_WALL))
    mkloc("twp_lvl1", "Palisby", "Settlement", {"kind": "Town", "layout_version": 2, "wall_level": 1}, parent=c_l)
    city_b = blob_of("twp_city2")
    check("N4_unvisited_city_is_level_two", god.load_cached_layout("twp_city2") is None
          and town_plots.wall_level(city_b) == 2
          and any(s.endswith("stands within stone walls and gates.") for s in town_character.facts(conn, "twp_city2")))
    check("N4_unvisited_born_walled_town_reads_its_plan", god.load_cached_layout(BORN_WALL) is None
          and any("within stone walls" in s for s in town_character.facts(conn, BORN_WALL)))
    check("N4_unvisited_town_with_a_raised_wall_is_walled",
          raid_burn.is_walled(blob_of("twp_lvl1"), conn, "twp_lvl1", "Settlement", "Palisby") is True
          and any(s.endswith("stands within a ditch and palisade.") for s in town_character.facts(conn, "twp_lvl1")))
    check("N4_unvisited_born_walled_town_spared_by_a_raid",
          raid_burn.is_walled(blob_of(BORN_WALL), conn, BORN_WALL, "Settlement", "Wallton") is True)


if __name__ == "__main__":
    sys.exit(main())
