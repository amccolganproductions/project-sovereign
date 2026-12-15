"""Scarcity v2.4 / P2 (B-COST) - what the works cost, how they are paid, and the start of the game.

C1  the fixed cost table (F07): camps 1,300-1,950d / 4-6 weeks, workshops and the granary
    2,600-3,900d / 6-8 weeks, the great works 5,200-7,800d / 8-16 weeks; every work carries
    months = ceil(weeks / 4.33) and inst_d = cost // months; a work of under a month is paid in
    full at the start
C2  ind:mine and mine_works are ONE work: mark_built folds either into `mine_works`; the side
    effect raises the county's next mine row (the richest ore of the lowest level first) and writes
    the render's coin term (silver, gold, gems: level x richness) on the built entry; iron and
    copper add ore, not coin; render_adders reads it (and the old Mine-node richness only for a
    work finished before)
C3  the harbour work: gated on sea_lanes.potential_ports and not already active; finishing it
    marks `harbour` built and drops sea_lanes' port cache ONCE, AFTER the blob carries it
C4  instalment plumbing: a replayed week (same ctx) pays the month's instalment once; the view
    says what the next payment is; a work walked away from loses what was paid
C5  the money-scale guard: a FRESH poor world (average title treasury 1,500-3,000) is NOT
    redenominated, a legacy shilling-scale world still IS; no fresh world can fall under the line
C6  the starting chests (F12): bands, keyed variance (~5% old money, ~5% indebted), the fixed
    ducal charter gift
C7  world_reseed: refuses the live/active world and any path outside logs/ or temp; on a copy it
    re-rolls NPC title gold from the new bands (keyed, so twice is the same), clears built works,
    wipes the econ state, writes the indebted few's npc_debt, leaves a player's title alone

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe works_cost_probe
"""
import datetime
import json
import math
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

from db import probe_fixtures  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="works_cost_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "works_cost_probe"))
            ph.assert_single_identity()
            run(conn, work)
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


def run(conn, work):
    from db import econ
    from db import finance_engine as fe
    from db import finance_model as fm
    from db import finance_works as fw
    from db import sea_lanes
    from db import titles
    fe.ensure_schema(conn)
    # Economy round 2 (S3/S5): a steward's skill now shortens works and trims their materials. This probe
    # tests the works' plain mechanics, so the copied world's steward snapshots are cleared (no steward =
    # skill 0 = no bonus); steward_focus_probe covers the levers themselves.
    _st0 = fe._load_state(conn)
    _st0["steward"] = {}
    _st0["steward_top"] = {}
    fe._save_state(conn, _st0)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def tgold(tid):
        return int(one("MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.gold, 0)",
                       {"i": tid})[0])

    def set_tgold(tid, g):
        conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g",
                     {"i": tid, "g": int(g)})

    def blob_of(lid):
        r = one("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": lid})
        return json.loads(r[0]) if r and r[0] else {}

    def set_blob(lid, blob):
        conn.execute("MATCH (n:LocationNode {id: $i}) SET n.blob = $b",
                     {"i": lid, "b": json.dumps(blob)})

    # ----- C1: the cost table ---------------------------------------------------------------
    print("C1")
    # scarcity v2.5 (P3): the hunting lodge is a camp (1,500d / 5 weeks), the vineyard a workshop
    # (3,000d / 8 weeks)
    camps = ["ind:woodcutter", "ind:fishery", "ind:shepherds", "ind:kiln", "ind:salter",
             "ind:quarry", "ind:hunting_lodge"]
    shops = ["ind:mill", "mill", "ind:bakery", "ind:brewery", "ind:weaver", "ind:smith",
             "ind:saltern", "stables", "muster_yard", "granary", "ind:vineyard",
             "toll_house"]      # PLAN_CT2 X2: a modest stone house at a bridge or ferry
    great = ["mine_works", "ind:mine", "harbour", "market_charter", "walls", "barracks",
             "armoury", "cog", "town_walls"]
    check("C1 every work is in exactly one of the three bands",
          sorted(camps + shops + great) == sorted(fw.WORKS), str(set(fw.WORKS) ^ set(camps + shops + great)))
    check("C1 camps: 1,300-1,950d, 4-6 weeks",
          all(1300 <= fw.WORKS[k]["cost_d"] <= 1950 and 4 <= fw.WORKS[k]["weeks"] <= 6
              for k in camps), str({k: (fw.WORKS[k]["cost_d"], fw.WORKS[k]["weeks"]) for k in camps}))
    check("C1 workshops and the granary: 2,600-3,900d, 6-8 weeks",
          all(2600 <= fw.WORKS[k]["cost_d"] <= 3900 and 6 <= fw.WORKS[k]["weeks"] <= 8
              for k in shops), str({k: (fw.WORKS[k]["cost_d"], fw.WORKS[k]["weeks"]) for k in shops}))
    check("C1 the great works: 5,200-7,800d, 8-16 weeks",
          all(5200 <= fw.WORKS[k]["cost_d"] <= 7800 and 8 <= fw.WORKS[k]["weeks"] <= 16
              for k in great), str({k: (fw.WORKS[k]["cost_d"], fw.WORKS[k]["weeks"]) for k in great}))
    check("C1 mine_works and ind:mine are one work (same cost, weeks, materials)",
          fw.WORKS["mine_works"]["cost_d"] == fw.WORKS["ind:mine"]["cost_d"]
          and fw.WORKS["mine_works"]["weeks"] == fw.WORKS["ind:mine"]["weeks"]
          and fw.WORK_MATERIALS["mine_works"] == fw.WORK_MATERIALS["ind:mine"])
    check("C1 months = ceil(weeks / 4.33); instalments cover the cost (the last takes the remainder)",
          all(s["months"] == max(1, math.ceil(s["weeks"] / 4.33 - 1e-9))
              and s["inst_d"] == s["cost_d"] // s["months"]
              and 0 <= s["cost_d"] - s["inst_d"] * s["months"] < s["months"]
              for s in fw.WORKS.values()))
    check("C1 a work of under a month is paid in full at the start (the camp of 4 weeks)",
          fw.WORKS["ind:woodcutter"]["months"] == 1
          and fw.WORKS["ind:woodcutter"]["inst_d"] == fw.WORKS["ind:woodcutter"]["cost_d"])
    check("C1 and no work asks more than 4 instalments (walls, 16 weeks)",
          max(s["months"] for s in fw.WORKS.values()) == 4)
    ci = {k: (fw.WORKS[k]["cost_d"], fw.WORKS[k]["weeks"]) for k in sorted(fw.WORKS)}
    print("    costs (cost_d, weeks):", json.dumps(ci))

    # ----- C2: the unified mine --------------------------------------------------------------
    print("C2")
    w = {"built": {}}
    fw.mark_built(w, "ind:mine", 7)
    check("C2 finishing ind:mine records mine_works built (the key the render and upkeep read)",
          set(w["built"]) == {"mine_works"} and w["built"]["mine_works"]["day_done"] == 7)
    st = {"counties": {}}
    c = econ.county(st, "cx")
    c["industries"] = [
        {"id": "i1", "kind": "mine", "level": 0, "ore": "iron", "richness": 0.1},
        {"id": "i2", "kind": "mine", "level": 0, "ore": "silver", "richness": 0.2},
        {"id": "i3", "kind": "mine", "level": 0, "ore": "gold", "richness": 0.4}]
    works = {"built": {}}
    fw.mark_built(works, "mine_works", 1)
    fx = fw.built_side_effects({}, "t", "Count", "mine_works", npc=False, conn=None,
                               county_id="cx", econ_st=st, day_ord=1, works=works)
    lv = {r["ore"]: r["level"] for r in c["industries"]}
    check("C2 the first mine work opens the richest ore (gold) and writes its coin term",
          fx == ["mine_works"] and lv == {"iron": 0, "silver": 0, "gold": 1}
          and works["built"]["mine_works"]["coin_rich"] == 0.4, f"{fx} {lv} {works}")
    ra_ = fw.render_adders({"works": works}, 0, 0.0)
    check("C2 render_adders: level x round(600 x richness) a month - 240 for the gold mine, "
          "whatever the Mine node says",
          ra_["base_add"] == 240 and "produces_ore" in ra_["flags"], str(ra_))
    fw.built_side_effects({}, "t", "Count", "ind:mine", npc=False, conn=None,
                          county_id="cx", econ_st=st, day_ord=2, works=works)
    fw.built_side_effects({}, "t", "Count", "ind:mine", npc=False, conn=None,
                          county_id="cx", econ_st=st, day_ord=3, works=works)
    lv = {r["ore"]: r["level"] for r in c["industries"]}
    check("C2 the next works open the other ores before deepening one (silver, then iron); "
          "iron and copper add ore, not coin",
          lv == {"iron": 1, "silver": 1, "gold": 1}
          and works["built"]["mine_works"]["coin_rich"] == 0.6
          and fw.render_adders({"works": works}, 0)["base_add"] == 360, f"{lv} {works}")
    st2 = {"counties": {}}
    c2 = econ.county(st2, "cy")
    c2["industries"] = [{"id": "j1", "kind": "mine", "level": 0, "ore": "iron", "richness": 0.1}]
    w2 = {"built": {}}
    fw.mark_built(w2, "ind:mine", 1)
    fw.built_side_effects({}, "t", "Count", "ind:mine", npc=False, conn=None,
                          county_id="cy", econ_st=st2, day_ord=1, works=w2)
    check("C2 an iron mine adds no coin to the render (coin_rich 0) - it makes ore",
          w2["built"]["mine_works"]["coin_rich"] == 0.0
          and fw.render_adders({"works": w2}, 0, 0.4)["base_add"] == 0
          and c2["industries"][0]["level"] == 1)
    legacy = {"works": {"built": {"mine_works": {"condition": 100}}}}
    check("C2 a mine finished before v2.4 (no coin_rich) still reads the Mine node's richness",
          fw.render_adders(legacy, 0, 0.4)["base_add"] == 240)
    check("C2 mine_coin_richness: only silver, gold and gems count, by level",
          fw.mine_coin_richness(st, "cx") == 0.6 and fw.mine_coin_richness(st2, "cy") == 0.0)

    # ----- fixtures for C3/C4: a player, a county of their own ---------------------------------
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
    # the title the works code tops up from (finance_works._payers): the highest tier. A fresh
    # world's player may hold a Duke realm title beside his county, so the lowest id is not the top.
    _tier_rank = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
    top_title = max(rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                         "RETURN t.id, t.tier ORDER BY t.id", {"p": pid}),
                    key=lambda r: _tier_rank.get(r[1], 0))[0]
    county, ctitle = "wc_main", "wc_title"
    probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: $i, name: 'Cost County', type: 'County', "
                 "blob: $b})", {"i": county, "b": json.dumps({"wealth_mult": 1.0})})
    probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: $t, name: 'County of Cost', tier: 'Count', "
                 "gold: 30000, military_strength: 1})", {"t": ctitle})
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": ctitle})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                 "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": ctitle, "l": county})
    probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: 'wc_fort', name: 'Cost Keep', "
                 "type: 'Fortification', blob: '{}'})")
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: 'wc_fort'}) "
                 "CREATE (a)-[:CONTAINS]->(b)", {"a": county})
    set_tgold(top_title, 0)
    state = fe._load_state(conn)
    title = {"id": ctitle, "tier": "Count", "gold": tgold(ctitle), "holder_cid": pid}

    def ctx_at(day_ord):
        d = datetime.date.fromordinal(day_ord)
        return {"day_ord": day_ord, "date": d, "year": d.year, "month": d.month,
                "week": 0, "is_player": True, "fort_id": None, "county_ids": [county],
                "county_blobs": {county: blob_of(county)}, "coin_render": {county: 0},
                "treasury_start": tgold(ctitle), "expenses_est": 0, "steward": None,
                "marshal": None, "h01": fe.h01}

    # ----- C3: the harbour ---------------------------------------------------------------------
    print("C3")
    real = (sea_lanes.potential_ports, sea_lanes.ports, sea_lanes.invalidate)
    pot = {"sid_a": {"county": county, "rank": "Town", "active": False}}
    act = {}
    seen = []

    def _inv(conn_=None):
        seen.append(json.dumps(((blob_of(county).get("works") or {}).get("built") or {}),
                               sort_keys=True))

    sea_lanes.potential_ports = lambda c_: dict(pot)
    sea_lanes.ports = lambda c_: dict(act)
    sea_lanes.invalidate = _inv
    try:
        check("C3 a coastal town that is no port yet may raise a harbour",
              fw.can_start(conn, state, title, county, "harbour") == (True, None))
        act["sid_a"] = pot["sid_a"]
        check("C3 ... but not once it is an active port (a City, or one already built)",
              fw.can_start(conn, state, title, county, "harbour") == (False, "already_built"))
        act.clear()
        pot.clear()
        check("C3 ... and a county that is no potential port may not",
              fw.can_start(conn, state, title, county, "harbour") == (False, "no_port"))
        check("C3 the cog wants an ACTIVE port, not a potential one",
              fw.can_start(conn, state, title, county, "cog") == (False, "no_port"))
        pot["sid_a"] = {"county": county, "rank": "Town", "active": False}
        act["sid_a"] = pot["sid_a"]
        check("C3 the cog opens once the town is an active port",
              fw.can_start(conn, state, title, county, "cog") == (True, None))
        act.clear()

        d0 = datetime.date(1066, 3, 4).toordinal()
        conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                     {"d": datetime.date.fromordinal(d0)})
        set_tgold(ctitle, 30000)
        res = fw.start_work(conn, pid, ctitle, county, "harbour")
        a0 = (blob_of(county).get("works") or {}).get("active") or {}
        check("C3 the harbour opens: 7,000d over 4 months, 1,750d now, materials 60 timber + 40 stone",
              res.get("ok") is True and a0.get("paid_half") == 1750 and a0.get("months") == 4
              and a0.get("materials") == {"stone_load": 40, "timber_load": 60}, str(res)[:200])
        b = blob_of(county)
        b["works"]["active"]["got"] = dict(b["works"]["active"]["materials"])
        set_blob(county, b)
        day, built_out, paid_log = d0, None, []
        for _ in range(30):
            day += 7
            g0 = tgold(ctitle)
            out = fw.week_step(conn, state, dict(title, gold=g0), ctx_at(day))
            if tgold(ctitle) != g0:
                paid_log.append(g0 - tgold(ctitle))
            if (out.get("flags") or {}).get("works_built"):
                built_out = out
                break
        built = (blob_of(county).get("works") or {}).get("built") or {}
        check("C3 the harbour is paid 1,750 x 3 along the way and 1,750 on finishing "
              "(4 instalments, every one the lord is told of)",
              built_out is not None and "harbour" in built and paid_log == [1750, 1750, 1750],
              f"{paid_log} {built}")
        check("C3 finishing a harbour drops the port cache ONCE, after the blob carries it",
              len(seen) == 1 and "harbour" in seen[0], str(seen))
    finally:
        sea_lanes.potential_ports, sea_lanes.ports, sea_lanes.invalidate = real

    # ----- C4: instalment plumbing -------------------------------------------------------------
    print("C4")
    b = blob_of(county)
    b["works"] = fw.works_of({})
    set_blob(county, b)
    set_tgold(ctitle, 30000)
    day = datetime.date(1066, 6, 24).toordinal()
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(day)})
    from db import econ as _econ_p
    _est0 = (_econ_p.load(conn).get("counties") or {}).get(county)
    _folk0 = int((_est0 or {}).get("folk_d") or 0)
    res = fw.start_work(conn, pid, ctitle, county, "walls")
    _est1 = (_econ_p.load(conn).get("counties") or {}).get(county)
    check("C4 the first instalment is the county's labour: it lands in the county's folk_d, "
          "not nowhere (scarcity v2.15 B)",
          _est0 is not None and int((_est1 or {}).get("folk_d") or 0) - _folk0 == 1950,
          f"{_folk0} -> {(_est1 or {}).get('folk_d')}")
    b = blob_of(county)
    b["works"]["active"]["got"] = {}
    set_blob(county, b)
    v = fw.view(conn, state, dict(title, gold=tgold(ctitle)))["counties"][0]
    a = v["active"]
    check("C4 the view names the NEXT payment before it falls due (1,950d, on the month)",
          res.get("ok") is True and a["next_d"] == 1950 and a["next_on"] == "month"
          and a["months"] == 4 and a["inst_n"] == 1 and a["paid_d"] == 1950
          and a["remaining_d"] == 5850, str(a))
    _wc = v["startable"].get("ind:woodcutter") or {"first_d": fw.WORKS["ind:woodcutter"]["inst_d"],
                                                   "months": fw.WORKS["ind:woodcutter"]["months"]}
    check("C4 and what each work asks to begin with (first_d, months) for the Works list",
          v["startable"]["walls"]["first_d"] == 1950 and v["startable"]["walls"]["months"] == 4
          # a camp the land refuses here is left out of the view (P5 fix H2, R3 evenly): then the catalogue's
          and _wc["first_d"] == 1300 and _wc["months"] == 1, str(_wc))
    day += 7                                          # 1 July: a new month spanned
    ctx = ctx_at(day)
    g0 = tgold(ctitle)
    out1 = fw.week_step(conn, state, dict(title, gold=g0), ctx)
    g1 = tgold(ctitle)
    out2 = fw.week_step(conn, state, dict(title, gold=g1), ctx)
    a = (blob_of(county).get("works") or {}).get("active") or {}
    check("C4 a replayed week (same context) pays the month's instalment ONCE",
          g0 - g1 == 1950 and tgold(ctitle) == g1 and a.get("inst_n") == 2
          and a.get("paid_half") == 3900 and len(out1["tidings"]) == 1
          and out2["tidings"] == [], f"{g0} {g1} {a}")
    res = fw.abandon_work(conn, pid, ctitle, county)
    check("C4 walking away from a half-built work loses everything paid (and says how much)",
          res.get("ok") is True and res["forfeited_d"] == 3900 and tgold(ctitle) == g1
          and (blob_of(county).get("works") or {}).get("active") is None, str(res)[:160])
    set_tgold(ctitle, 1000)
    set_tgold(top_title, 0)
    check("C4 a chest under the first instalment cannot start a work (1,300d camp, 1,000d chest)",
          fw.can_start(conn, state, title, county, "ind:woodcutter") in (
              (False, "short_coin"), (False, "not_seeded"), (False, "not_saturated"))
          and fw.can_start(conn, state, title, county, "walls") == (False, "short_coin"))

    # ----- C5: the money-scale guard -----------------------------------------------------------
    print("C5")
    check("C5 the guard moved to 1,000 (a legacy average sits in the low hundreds)",
          fe.PENCE_NATIVE_MIN_AVG_TITLE_GOLD == 1000)
    lo_world = (sum(fm.SEED_TITLE_COUNTY[0] * 0.75 for _ in range(98))
                + 10 * fm.SEED_TITLE_DUCHY[0] + 2 * fm.SEED_REALM["King"][0]) / 110.0
    check("C5 the POOREST fresh world (every county at the lowest chest x 0.75 wealth, the "
          "lowest duchies and crowns) still averages above the line",
          lo_world > fe.PENCE_NATIVE_MIN_AVG_TITLE_GOLD, f"{lo_world:.0f}")
    titles_all = rows("MATCH (t:TitleNode) RETURN t.id, t.tier ORDER BY t.id")
    snap_g = {r[0]: int(one("MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.gold,0)",
                            {"i": r[0]})[0]) for r in titles_all}
    snap_c = rows("MATCH (c:Character) RETURN c.id, coalesce(c.gold, 0) ORDER BY c.id")

    def tgolds():
        return {r[0]: int(r[1]) for r in rows(
            "MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id")}

    # a fresh POOR world: gold from the real seed bands (the poorest counties), no stamp
    poor = {}
    for tid_, tier_ in titles_all:
        poor[tid_] = fm.seed_gold_roll(tid_, tier_, 0.75)[0]
        set_tgold(tid_, poor[tid_])
    avg_poor = sum(poor.values()) / float(max(1, len(poor)))
    stt = fe._load_state(conn)
    stt["redenom"] = {}
    fe._save_state(conn, stt)
    ran = fe.ensure_money_scale(conn)
    check("C5 a fresh poor world (average title treasury ~1,500-3,000) is NOT redenominated",
          ran is False and tgolds() == poor and (fe._load_state(conn).get("redenom") or {}).get("done")
          and 1000 < avg_poor < 6000, f"ran={ran} avg={avg_poor:.0f}")
    # the thinnest world the epic names: titles averaging ~1,500 (the F12 worry) - still native
    thin = {t_: 1100 + (i * 53) % 800 for i, (t_, _tr) in enumerate(titles_all)}
    for t_, g_ in thin.items():
        set_tgold(t_, g_)
    stt = fe._load_state(conn)
    stt["redenom"] = {}
    fe._save_state(conn, stt)
    ran = fe.ensure_money_scale(conn)
    check("C5 even a world averaging ~1,500 per title (the thinnest the epic names) is not touched",
          ran is False and tgolds() == thin
          and 1300 < sum(thin.values()) / float(len(thin)) < 1700,
          f"ran={ran} avg={sum(thin.values()) / float(len(thin)):.0f}")
    # a legacy shilling-scale world: titles in the low hundreds
    legacy = {}
    for i, (tid_, tier_) in enumerate(titles_all):
        legacy[tid_] = 120 + (i * 37) % 380
        set_tgold(tid_, legacy[tid_])
    stt = fe._load_state(conn)
    stt["redenom"] = {}
    fe._save_state(conn, stt)
    ran = fe.ensure_money_scale(conn)
    after = tgolds()
    check("C5 a legacy shilling-scale world (titles in the low hundreds) STILL is: every title x160",
          ran is True and all(after[t] == legacy[t] * fm.REDENOM_TITLE_FACTOR for t in legacy),
          f"ran={ran} sample={list(after.items())[:2]}")
    for tid_, g_ in snap_g.items():
        set_tgold(tid_, g_)
    for cid_, g_ in snap_c:
        conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g", {"i": cid_, "g": int(g_)})
    stt = fe._load_state(conn)
    stt["redenom"] = {"done": True, "note": "probe restore"}
    fe._save_state(conn, stt)

    # ----- C6: the starting chests --------------------------------------------------------------
    print("C6")
    check("C6 the bands: county 2,400-4,800, duchy 7,200-14,400, realm Count/Duke/King/Emperor",
          fm.SEED_TITLE_COUNTY == (2400, 4800) and fm.SEED_TITLE_DUCHY == (7200, 14400)
          and fm.SEED_REALM == {"Count": (2400, 4800), "Duke": (7200, 14400),
                                "King": (18000, 36000), "Emperor": (36000, 72000)})
    check("C6 the charter gift is the fixed 1,440d (it no longer rides the Duke band)",
          fm.DUCAL_CHARTER_GIFT_D == 1440 and titles.charter_gift() == 1440)
    n = 4000
    rolls = [fm.seed_gold_roll(f"t{i}", "Count", 1.0) for i in range(n)]
    olds = sum(1 for g, _d in rolls if g > fm.SEED_TITLE_COUNTY[1])
    debts = [d for _g, d in rolls if d]
    plain = [g for g, d in rolls if not d and g <= fm.SEED_TITLE_COUNTY[1]]
    check("C6 ~5% of counts start old money (x3) and ~5% start in debt, keyed by title id",
          0.035 * n < olds < 0.065 * n and 0.035 * n < len(debts) < 0.065 * n
          and all(fm.SEED_INDEBTED_DEBT[0] <= d <= fm.SEED_INDEBTED_DEBT[1] for d in debts)
          and min(plain) >= 2400 and max(plain) <= 4800,
          f"old={olds} debt={len(debts)} plain=({min(plain)},{max(plain)})")
    check("C6 the same title always rolls the same chest; a wealthier county a bigger one",
          fm.seed_gold_roll("t7", "Count", 1.0) == fm.seed_gold_roll("t7", "Count", 1.0)
          and fm.seed_gold_roll("t7", "Count", 2.0)[0] > fm.seed_gold_roll("t7", "Count", 1.0)[0]
          and 7200 <= fm.seed_gold_roll("d1", "Duke")[0] <= 14400
          and 18000 <= fm.seed_gold_roll("k1", "King")[0] <= 36000
          and 36000 <= fm.seed_gold_roll("e1", "Emperor")[0] <= 72000)
    mean_c = sum(g for g, _d in rolls) / float(n)
    print(f"    a county's mean chest: {mean_c:.0f}d")

    # ----- C7: world_reseed ---------------------------------------------------------------------
    print("C7")
    from db import world_reseed as wr
    check("C7 it refuses the live saves (worlds/), a path outside logs/ or temp, a non-world file",
          "worlds/" in wr.refusal(os.path.join(wr._REPO, "worlds", "x", "world.kuzu"), False)
          or "not a file" in wr.refusal(os.path.join(wr._REPO, "worlds", "x", "world.kuzu"), False)
          , wr.refusal(os.path.join(wr._REPO, "worlds", "x", "world.kuzu"), False))
    fake_outside = os.path.join(wr._REPO, "backend", "db", "works_cost_probe.py")
    check("C7 ... a file that is not a .kuzu copy, and a path outside logs/ or temp",
          "world.kuzu" in wr.refusal(fake_outside, False))
    tmp_ok = os.path.join(work, "w.kuzu")
    open(tmp_ok, "wb").write(b"x")
    check("C7 ... but takes a copy in the temp dir (port check off)", wr.refusal(tmp_ok, False) == "")
    outside = os.path.join(os.path.expanduser("~"), "w_probe_outside.kuzu")
    open(outside, "wb").write(b"x")
    try:
        check("C7 a copy anywhere else is refused",
              "COPY under logs/" in wr.refusal(outside, False), wr.refusal(outside, False))
    finally:
        os.remove(outside)

    # reseed THIS copy (the probe's world is already a copy): a built work and a player title first
    cb = blob_of(county)
    cb["works"] = {"active": None, "built": {"mill": {"condition": 100, "day_done": 1}}}
    set_blob(county, cb)
    set_tgold(ctitle, 999)
    s1 = wr.reseed(conn, log=lambda *_a, **_k: None)
    g_after = tgolds()
    s2 = wr.reseed(conn, log=lambda *_a, **_k: None)
    check("C7 reseed twice gives the same world (keyed rolls)", tgolds() == g_after
          and s1["gold_after"] == s2["gold_after"] and s1["indebted"] == s2["indebted"])
    bands_ok = True
    _t_, _l_, _demesne = fe._bulk_world(conn)
    for tid_, tier_ in titles_all:
        h = one("MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $i}) RETURN h.roles",
                {"i": tid_})
        if h and "Player" in [str(x) for x in (h[0] or [])]:
            continue
        # a county's chest scales with its own wealth_mult (x3 more for old money); the world's
        # richest county is not bounded by 2.5, so the Count band's top follows the title's county.
        _wm = max(2.5, float(fe._county_wealth_mult(_demesne[tid_])) if tid_ in _demesne else 2.5)
        lo, hi = {"Count": (2400, 4800 * 3 * _wm), "Duke": (7200, 14400),
                  "King": (18000, 36000), "Emperor": (36000, 72000)}[tier_]
        bands_ok = bands_ok and lo <= g_after[tid_] <= hi
    check("C7 every NPC title now holds a chest from its tier's new band", bands_ok)
    player_t = rows("MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE 'Player' IN h.roles "
                    "RETURN t.id ORDER BY t.id")
    check("C7 a player's titles keep their gold (the fixture title held 999)",
          bool(player_t) and g_after[ctitle] == 999 and s1["titles_kept_player"] >= 2,
          str(g_after.get(ctitle)))
    check("C7 the built works are cleared off the county blobs",
          "works" not in blob_of(county) and s1["works_cleared"] >= 1)
    check("C7 the econ state is wiped so the next load re-seeds it",
          one("MATCH (g:GameState) RETURN g.econ_state")[0] in ("", None)
          and s1["econ_state_wiped"] is True)
    debt = fe._load_state(conn).get("npc_debt") or {}
    check("C7 the indebted few owe a modest debt on the holder's top title (INDEBTED, since today)",
          len(debt) == s1["indebted"] and all(
              fm.SEED_INDEBTED_DEBT[0] <= r["d"] <= 2 * fm.SEED_INDEBTED_DEBT[1]
              and r["status"] == "indebted" for r in debt.values()), str(list(debt.items())[:2]))
    check("C7 the rulers' memory (works in hand, goals) starts clean",
          (fe._load_state(conn).get("ruler_ai") or {}) == {})


if __name__ == "__main__":
    sys.exit(main())
