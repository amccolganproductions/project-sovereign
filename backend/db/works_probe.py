"""Finances II, P1 — works (db/finance_works.py): the nodes a lord can invest in.

W1   the catalogue is the D1 table (cost, weeks, corvee) and works_of fills
     defaults WITHOUT writing
W2   can_start reasons: a bare county refuses every work with its own token
     (no_river / no_town / no_mine / no_fort); a river, a Watermill structure,
     a Town (and the king's licence), a Mine and a Fortification each open
     theirs; a City is no Town; an empty treasury is short_coin
W3   start_work: the first instalment (cost // months) leaves the county title, a
     LedgerNode "work:mill" line records it, a second work is refused; short
     county coin is topped up from the ruler's highest title (a line on each); a
     stranger may not start
W4   week_step: six weeks finish the mill, the last instalment is charged and
     a ledger line written, built.mill.condition == 100, the tiding names it,
     corvee_month is recorded; a replayed week changes nothing
W5   render_adders: the mill adds 0.25 x villages x 160, the charter 240, the
     mine 600 x richness; the effect halves below condition 40 and is lost at 0
W6   month_step repairs: deferred for 3 months leaves condition 55 with the
     effect intact, 5 months halves it, 7 months loses it; customary charges
     0.25% and holds; full charges 0.5% and mends +5; the corvee dock flag
     rides only the month the labour was out
W7   military_adders: barracks +1 lance man (intact only) & 4 larder save, walls +1, halved when damaged
W8   (scarcity v2.4) a month's instalment falls due on a new month and is paid
     (and told); a short treasury at the last instalment PAUSES the finished
     work, a later payment finishes it; a miss counts once a month, three in a
     row abandon the work and everything paid is lost; abandon_work forfeits
     and clears
W9   view and officer_goal

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe works_probe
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

from db import probe_fixtures  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="works_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "works_probe"))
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
    from db import finance_engine as fe
    from db import finance_works as fw
    fe.ensure_schema(conn)
    # Economy round 2 (S3/S5): a steward's skill now shortens works and trims their materials. This probe
    # tests the works' plain mechanics, so the copied world's steward snapshots are cleared (no steward =
    # skill 0 = no bonus); steward_focus_probe covers the levers themselves.
    _st0 = fe._load_state(conn)
    _st0["steward"] = {}
    _st0["steward_top"] = {}     # the alias a Duke/King top title reads (finance_works._eff_skill); a fresh world's player holds a Duke realm title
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

    def purse_lines(tid):
        out = []
        for r in rows("MATCH (l:LedgerNode) WHERE l.title_id = $t AND "
                      "l.kind = 'purse' RETURN l.lines ORDER BY l.id", {"t": tid}):
            # (cases C2a: a line on the PLAYER's title also names who drew it, `by` / `countersigned_by`;
            #  this probe checks the label and the amount)
            out.extend({k: v for k, v in ln.items() if k not in ("by", "countersigned_by")}
                       for ln in json.loads(r[0]))
        return out

    ZERO_ADD = {"walls": 0, "lance_men_add": 0, "lance_larder_save": 0,
                "company_slots": 0, "levy_edge": 0.0, "muster_days": 0,
                "march_mult": 1.0}

    # ----- fixtures -------------------------------------------------------
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
               "ORDER BY c.id")[0][0]
    # The ruler's top title is the one the works code tops up from (finance_works._payers): the highest
    # tier, the lowest id on a tie. A fresh world's player may hold a Duke realm title beside his county,
    # so the lowest id is not always the top; pick it by tier like the code does.
    _tier_rank = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
    top_title = max(rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                         "RETURN t.id, t.tier ORDER BY t.id", {"p": pid}),
                    key=lambda r: _tier_rank.get(r[1], 0))[0]

    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: $i, name: $n, type: $t, "
                     "blob: $b})",
                     {"i": lid, "n": name, "t": ltype, "b": json.dumps(blob or {})})
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode "
                         "{id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    county = "wk_main"
    ctitle = "wk_title"
    mkloc(county, "Probe County", "County", {"wealth_mult": 1.0})
    probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: $t, name: 'County of Probe', "
                 "tier: 'Count', gold: 20000, military_strength: 1})",
                 {"t": ctitle})
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": ctitle})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                 "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": ctitle, "l": county})
    # A tie in tier: the ruler's top title is the lowest id, the world's own.
    check("fixture: the ruler's top title is the world's own, not the probe's",
          top_title < ctitle, f"{top_title} vs {ctitle}")

    state = fe._load_state(conn)
    title = {"id": ctitle, "tier": "Count", "gold": tgold(ctitle),
             "holder_cid": pid}

    # ----- W1: the catalogue ----------------------------------------------
    print("W1")
    want = {"mill": (2800, 6, True), "market_charter": (5200, 8, False),
            "mine_works": (6500, 12, True), "walls": (7800, 16, True),
            "barracks": (5200, 8, False),
            "muster_yard": (3200, 7, False), "town_walls": (6500, 14, True), "armoury": (5800, 10, True),
            "stables": (3000, 6, False),
            "granary": (3000, 6, False), "harbour": (7000, 14, True),
            "cog": (6500, 12, False), "toll_house": (2600, 6, False)}
    # Commodities W1 adds the ind:<kind> industry works beside the D1 table
    # (steward_focus_probe covers them); W2 adds granary and cog; scarcity v2.4
    # re-prices them all (F07: camps 1,300-1,950, workshops 2,600-3,900, great
    # works 5,200-7,800 pence) and adds the harbour.
    got = {k: (v["cost_d"], v["weeks"], v["corvee"]) for k, v in fw.WORKS.items()
           if not k.startswith("ind:")}
    check("W1 the catalogue is the D1 table", got == want, str(got))
    bare = {"wealth_mult": 1.0}
    before = json.dumps(bare)
    w = fw.works_of(bare)
    check("W1 works_of fills defaults and writes nothing",
          w == {"active": None, "built": {}, "corvee_month": None,
                "corvee_months": []}
          and json.dumps(bare) == before, str(w))
    w["built"]["x"] = 1
    check("W1 works_of hands back a copy",
          "x" not in fw.works_of({"works": {"built": {}}})["built"])

    # ----- W2: can_start reasons ------------------------------------------
    print("W2")
    reasons = {k: fw.can_start(conn, state, title, county, k)[1] for k in fw.WORKS
               if not k.startswith("ind:")}
    check("W2 a bare county refuses each work with its own token",
          reasons == {"mill": "no_river", "market_charter": "no_town",
                      "mine_works": "no_mine", "walls": "no_fort",
                      "barracks": "no_fort", "muster_yard": "no_town", "town_walls": "no_town",
                      "armoury": "no_fort", "stables": "no_site",
                      "granary": None, "harbour": "no_port",
                      "cog": "no_port", "toll_house": "no_crossing"}, str(reasons))
    check("W2 an unknown work is refused",
          fw.can_start(conn, state, title, county, "gallows") == (False, "unknown_work"))

    mkloc("wk_mill_county", "Mill County", "County", {"wealth_mult": 1.0})
    mkloc("wk_mill_wild", "Mill Plains", "Plains", parent="wk_mill_county")
    check("W2 no mill yet", fw.can_start(conn, state, title, "wk_mill_county",
                                         "mill") == (False, "no_river"))
    mkloc("wk_mill_struct", "Windmill", "Structure", {}, parent="wk_mill_wild")
    check("W2 a Windmill structure two hops down opens the mill",
          fw.can_start(conn, state, title, "wk_mill_county", "mill") == (True, None))

    mkloc("wk_river_county", "River County", "County", {"wealth_mult": 1.0})
    mkloc("wk_river_wild", "River Bank", "Riverbank", parent="wk_river_county")
    check("W2 a riverbank in the county opens the mill",
          fw.can_start(conn, state, title, "wk_river_county", "mill") == (True, None))
    mkloc("wk_flag_county", "Flag County", "County", {"has_river": True})
    check("W2 the county's own has_river flag opens the mill",
          fw.can_start(conn, state, title, "wk_flag_county", "mill") == (True, None))

    mkloc("wk_city_county", "City County", "County", {"wealth_mult": 2.5})
    mkloc("wk_city", "Probe City", "Settlement", {"kind": "City"},
          parent="wk_city_county")
    check("W2 a City is no Town",
          fw.can_start(conn, state, title, "wk_city_county",
                       "market_charter") == (False, "no_town"))

    # The main county gains its river, town, mine and fort.
    mkloc("wk_main_wild", "Main Riverbank", "Riverbank", parent=county)
    mkloc("wk_main_town", "Probe Town", "Settlement", {"kind": "Town"}, parent=county)
    mkloc("wk_main_mine", "Probe Gold Mine", "Mine", {"richness": 0.4}, parent=county)
    mkloc("wk_main_fort", "Probe Keep", "Fortification", {}, parent=county)
    r = {k: fw.can_start(conn, state, title, county, k) for k in fw.WORKS}
    check("W2 river, mine and fort open their works; the charter wants the licence",
          r["mill"] == (True, None) and r["mine_works"] == (True, None)
          and r["walls"] == (True, None) and r["barracks"] == (True, None)
          and r["market_charter"] == (False, "needs_licence"), str(r))
    state["licence"] = {county: True}
    fe._save_state(conn, state)
    check("W2 the licence opens the charter",
          fw.can_start(conn, state, title, county, "market_charter") == (True, None))
    check("W2 mine richness is read from the mine",
          fw.mine_richness_of(conn, county) == 0.4
          and fw.mine_richness_of(conn, "wk_river_county") == 0.0)

    set_tgold(ctitle, 0)
    set_tgold(top_title, 0)
    check("W2 an empty treasury is short_coin",
          fw.can_start(conn, state, title, county, "mill") == (False, "short_coin"))
    set_tgold(ctitle, 0)
    set_tgold(top_title, 20000)

    # ----- W3: start_work --------------------------------------------------
    print("W3")
    check("W3 a stranger may not start a work",
          fw.start_work(conn, "nobody_at_all", ctitle, county, "mill")
          == {"ok": False, "reason": "not_yours"})
    res = fw.start_work(conn, pid, ctitle, county, "mill")
    act = blob_of(county).get("works", {}).get("active") or {}
    check("W3 start_work opens the mill and returns the view",
          res.get("ok") is True and act.get("key") == "mill"
          and res["works"]["counties"][0]["active"]["key"] == "mill", str(res))
    check("W3 the first instalment (cost // 2 months) left the unified top-title treasury",
          tgold(top_title) == 20000 - 1400 and act.get("paid_half") == 1400
          and act.get("months") == 2 and act.get("inst_d") == 1400
          and act.get("inst_n") == 1
          and act.get("weeks_done") == 0 and act.get("stalled") == 0
          and act.get("started_day") == fe._one(
              conn, "MATCH (g:GameState) RETURN g.current_date")[0].toordinal(),
          f"gold={tgold(top_title)} act={act}")
    mill_half1 = f"The {fw.WORKS['mill']['name']}: the first instalment"
    mill_half2 = f"The {fw.WORKS['mill']['name']}: the last instalment, on finishing"
    check("W3 a ledger line records the first instalment",
          {"label": mill_half1, "amount": -1400} in purse_lines(top_title),
          str(purse_lines(top_title)))
    check("W3 the subordinate county title stays at 0", tgold(ctitle) == 0)
    check("W3 a second work in the county is refused",
          fw.start_work(conn, pid, ctitle, county, "barracks")["reason"]
          == "already_active"
          and fw.can_start(conn, state, title, county, "mill")[1] == "already_active")

    # ----- W4: four weeks --------------------------------------------------
    print("W4")
    day0 = datetime.date(1066, 10, 4).toordinal()
    cur = {"d": day0}

    def week(moves=1):
        """Run `moves` weekly sweeps, each on a new day a week on."""
        out = None
        for _ in range(moves):
            cur["d"] += 7
            out = step_at(cur["d"])
        return out

    def ctx_at(day_ord):
        d = datetime.date.fromordinal(day_ord)
        return {"day_ord": day_ord, "date": d, "year": d.year, "month": d.month,
                "week": 0, "is_player": True, "fort_id": None,
                "county_ids": [county],
                "county_blobs": {county: blob_of(county)},
                "coin_render": {county: 0}, "treasury_start": tgold(ctitle),
                "expenses_est": 0, "steward": None, "marshal": None,
                "h01": fe.h01}

    def step_at(day_ord):
        t = dict(title, gold=tgold(ctitle))
        return fw.week_step(conn, state, t, ctx_at(day_ord))

    def works_now():
        return fw.works_of(blob_of(county))

    # Pre-satisfy materials on the bare D1 fixture (works_materials_probe tests
    # the store purchase and stall).
    _b0 = blob_of(county)
    _b0["works"]["active"]["got"] = dict(_b0["works"]["active"].get("materials") or {})
    set_blob(county, _b0)

    out = week()
    check("W4 week one: progress, no coin, still active",
          works_now()["active"]["weeks_done"] == 1 and tgold(top_title) == 18600
          and out["tidings"] == [], str(works_now()))
    check("W4 the corvee month is recorded for a corvee work",
          works_now()["corvee_month"] == "1066-10", str(works_now()))
    same = ctx_at(cur["d"])
    out = fw.week_step(conn, state, dict(title, gold=tgold(top_title)), same)
    check("W4 replaying the same week does not double-apply",
          works_now()["active"]["weeks_done"] == 1 and out["tidings"] == [],
          str(works_now()["active"]))
    week(2)
    check("W4 week three: still short of the keystone",
          works_now()["active"]["weeks_done"] == 3 and tgold(top_title) == 18600)
    week(2)
    check("W4 week five: a two-month work has no middle instalment, nothing paid",
          works_now()["active"]["weeks_done"] == 5 and tgold(top_title) == 18600)
    out = week()
    w = works_now()
    check("W4 week six finishes the mill",
          w["active"] is None and w["built"].get("mill", {}).get("condition") == 100
          and w["built"]["mill"]["day_done"] == cur["d"], str(w))
    check("W4 the last instalment was charged (one ledger line each)",
          tgold(top_title) == 20000 - 2800
          and purse_lines(top_title).count({"label": mill_half1, "amount": -1400}) == 1
          and purse_lines(top_title).count({"label": mill_half2, "amount": -1400}) == 1,
          f"gold={tgold(top_title)} lines={purse_lines(top_title)}")
    check("W4 the tiding names the mill and the county",
          out["tidings"] == ["The mill at Probe County is finished."]
          and out["flags"].get("works_built") == [[county, "mill"]], str(out))
    check("W4 the weekly cursor stands at this week",
          state["works_week"][county] == cur["d"] // 7)
    out = week()
    check("W4 nothing is active: a further week does nothing",
          out["tidings"] == [] and tgold(top_title) == 20000 - 2800)

    # ----- W5: render adders -----------------------------------------------
    print("W5")
    b = blob_of(county)
    ra = fw.render_adders(b, 3)
    check("W5 the mill adds 0.25 x villages x 160",
          ra["base_add"] == 120 and "mill" in ra["flags"], str(ra))
    check("W5 render_adders reads, never writes",
          blob_of(county) == b and "works" in b)
    pure = lambda key, cond: {"works": {"built": {key: {"condition": cond}}}}  # noqa: E731
    check("W5 the charter adds 240 and makes a wanting market",
          fw.render_adders(pure("market_charter", 100), 0)
          == {"base_add": 240, "flags": {"market_charter", "wanting_market"}})
    check("W5 the mine adds 600 x richness and produces ore",
          fw.render_adders(pure("mine_works", 100), 0, 0.4)
          == {"base_add": 240, "flags": {"mine_works", "produces_ore"}})
    check("W5 the effect is intact at condition 40, halves below, lost at 0",
          fw.render_adders(pure("mill", 40), 4)["base_add"] == 160
          and fw.render_adders(pure("mill", 39), 4)["base_add"] == 80
          and fw.render_adders(pure("mill", 0), 4) == {"base_add": 0, "flags": set()})
    check("W5 no works, no adders",
          fw.render_adders({}, 5) == {"base_add": 0, "flags": set()})

    # ----- W6: the month's repairs ------------------------------------------
    print("W6")
    state["policy"] = {ctitle: {"repairs": "deferred"}}

    def month(m, y=1066):
        """Run month_step for month m and apply its stmts (as the batch would)."""
        d = datetime.date(y, m, 1)
        ctx = ctx_at(d.toordinal())
        res = fw.month_step(conn, state, dict(title, gold=tgold(ctitle)), ctx)
        for q, p in res["stmts"]:
            conn.execute(q, p)
        return res

    res = month(10)
    check("W6 deferred repairs cost nothing; the work decays 15 a month",
          res["lines"] == [] and res["gold_delta"] == 0
          and works_now()["built"]["mill"]["condition"] == 85
          and res["step"] == "repairs", str(res))
    check("W6 a month the labour was not out has no dock",
          "larder_mult" not in res["flags"], str(res["flags"]))
    res = month(11)
    # The corvee weeks (1 Nov, 8 Nov, 15 Nov) stamped November.
    check("W6 the corvee dock rides the month the labour was out",
          res["flags"].get("larder_mult") == 0.75
          and res["flags"].get("larder_mult_counties") == [county], str(res["flags"]))
    month(12)
    c3 = works_now()["built"]["mill"]["condition"]
    check("W6 three months deferred: condition 55, effect intact",
          c3 == 55 and fw.render_adders(blob_of(county), 3)["base_add"] == 120, str(c3))
    month(1, 1067)
    check("W6 at condition 40 the effect is still whole",
          works_now()["built"]["mill"]["condition"] == 40
          and fw.render_adders(blob_of(county), 3)["base_add"] == 120)
    res = month(2, 1067)
    check("W6 five months: condition 25, the effect halves, a tiding says so",
          works_now()["built"]["mill"]["condition"] == 25
          and fw.render_adders(blob_of(county), 3)["base_add"] == 60
          and res["tidings"] == ["The mill at Probe County is falling into disrepair."],
          f"{res['tidings']} {works_now()['built']}")
    month(3, 1067)
    res = month(4, 1067)
    check("W6 seven months: condition 0, the effect is lost, a tiding says so",
          works_now()["built"]["mill"]["condition"] == 0
          and fw.render_adders(blob_of(county), 3)["base_add"] == 0
          and res["tidings"] == ["The mill at Probe County has fallen to ruin."],
          f"{res['tidings']} {works_now()['built']}")
    res = month(5, 1067)
    check("W6 a ruin stays ruin and says nothing more",
          works_now()["built"]["mill"]["condition"] == 0 and res["tidings"] == [])

    b = blob_of(county)
    b["works"]["built"]["mill"]["condition"] = 100
    set_blob(county, b)
    state["policy"] = {ctitle: {"repairs": "customary"}}
    res = month(6, 1067)
    check("W6 customary repairs: 0.25% of cost, condition holds",
          res["gold_delta"] == -7 and works_now()["built"]["mill"]["condition"] == 100
          and res["lines"][0]["amount"] == -7 and res["lines"][0]["step"] == "repairs",
          str(res))
    state.pop("policy")
    res = month(7, 1067)
    check("W6 no policy set reads as customary", res["gold_delta"] == -7)
    b = blob_of(county)
    b["works"]["built"]["mill"]["condition"] = 55
    set_blob(county, b)
    state["policy"] = {ctitle: {"repairs": "full"}}
    res = month(8, 1067)
    check("W6 full repairs: 0.5% of cost, +5 a month",
          res["gold_delta"] == -14 and works_now()["built"]["mill"]["condition"] == 60,
          str(res))
    for _ in range(12):
        month(9, 1067)
    check("W6 full repairs mend to 100 and no further",
          works_now()["built"]["mill"]["condition"] == 100)
    state.pop("policy")

    # ----- W7: barracks, military adders, the replay ---------------------------
    print("W7")
    res = fw.start_work(conn, pid, ctitle, county, "barracks")
    check("W7 barracks opens (half of 5200 paid)", res.get("ok") is True
          and tgold(top_title) == 20000 - 2800 - 2600, str(res)[:200])
    _b7 = blob_of(county)
    _b7["works"]["active"]["got"] = dict(_b7["works"]["active"].get("materials") or {})
    set_blob(county, _b7)
    corvee_before = works_now()["corvee_month"]
    day = cur["d"] + 7
    cur["d"] = day
    ctx_a = ctx_at(day)
    fw.week_step(conn, state, dict(title, gold=tgold(top_title)), ctx_a)
    fw.week_step(conn, state, dict(title, gold=tgold(top_title)), ctx_a)
    check("W7 a week replayed with the same context counts once",
          works_now()["active"]["weeks_done"] == 1)
    check("W7 a work without corvee leaves the corvee month alone",
          works_now()["corvee_month"] == corvee_before)
    week(7)
    w = works_now()
    check("W7 eight weeks build the barracks (last instalment charged)",
          "barracks" in w["built"] and w["active"] is None
          and tgold(top_title) == 20000 - 2800 - 5200, str(w))
    check("W7 the barracks add 1 lance man and 4 larder save (plus 1 company slot)",
          fw.military_adders(blob_of(county)) == dict(ZERO_ADD, lance_men_add=1,
                                                      lance_larder_save=4,
                                                      company_slots=1))
    check("W7 damaged barracks (condition < 40) give lance_men_add 0 and half larder save; ruined, nothing",
          fw.military_adders(pure("barracks", 30))["lance_men_add"] == 0
          and fw.military_adders(pure("barracks", 30))["lance_larder_save"] == 2
          and fw.military_adders(pure("barracks", 0))["lance_men_add"] == 0
          and fw.military_adders(pure("barracks", 0))["lance_larder_save"] == 0)
    check("W7 built walls add one level",
          fw.military_adders(pure("walls", 100)) == dict(ZERO_ADD, walls=1)
          and fw.military_adders({}) == ZERO_ADD)

    # ----- W8: instalments, stall, recovery, abandon ------------------------
    print("W8")

    def ym(o):
        d = datetime.date.fromordinal(o)
        return (d.year, d.month)

    def set_world_day(o):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                     {"d": datetime.date.fromordinal(o)})

    set_tgold(top_title, 0)
    set_tgold(ctitle, 20000)
    set_world_day(cur["d"])
    res = fw.start_work(conn, pid, ctitle, county, "mine_works")
    a0 = works_now()["active"] or {}
    check("W8 mine works opens: 6500d over 3 months, 2166d now",
          res.get("ok") is True and a0.get("paid_half") == 2166 and a0.get("months") == 3
          and a0.get("inst_n") == 1 and tgold(ctitle) == 20000 - 2166, str(res)[:200])
    _b8 = blob_of(county)
    _b8["works"]["active"]["got"] = dict(_b8["works"]["active"].get("materials") or {})
    set_blob(county, _b8)
    # weeks run until the calendar month turns: that week (and only that one) pays instalment 2
    paid_week = None
    for _ in range(6):
        g0, m0 = tgold(ctitle), ym(cur["d"])
        out = week()
        if ym(cur["d"]) != m0:
            a1 = works_now()["active"]
            paid_week = (g0 - tgold(ctitle), a1["inst_n"], a1["paid_half"], out["tidings"])
            break
        if tgold(ctitle) != g0:
            paid_week = ("paid in a month that did not turn", g0 - tgold(ctitle))
            break
    check("W8 a new month spanned: the next instalment is paid, once, and the lord is told",
          paid_week is not None and paid_week[0] == 2166 and paid_week[1] == 2
          and paid_week[2] == 4332 and len(paid_week[3]) == 1 and "paid" in paid_week[3][0],
          str(paid_week))
    gold_mid = tgold(ctitle)
    while works_now()["active"]["weeks_done"] < 11:
        week()
    a2 = works_now()["active"]
    check("W8 three instalments in all: the middle one is the last before the final week",
          tgold(ctitle) == gold_mid and a2["inst_n"] == 2 and a2["paid_half"] == 4332
          and a2["stalled"] == 0, f"{tgold(ctitle)} {gold_mid} {a2}")
    set_tgold(ctitle, 100)
    set_tgold(top_title, 0)
    out = week()
    a = works_now()["active"]
    check("W8 a short treasury at the last instalment pauses the finished work",
          a is not None and a["weeks_done"] == 12 and a["stalled"] == 1
          and a["due_d"] == 6500 - 4332 and tgold(ctitle) == 100
          and out["flags"].get("works_stalled") == [[county, "mine_works"]], f"{a} {out}")
    miss_ym0 = ym(cur["d"])
    out = week()
    check("W8 a week later, still short: the miss counts once a month, not once a week",
          works_now()["active"]["stalled"] == (1 if ym(cur["d"]) == miss_ym0 else 2),
          str(works_now()["active"]))
    set_tgold(ctitle, 5000)
    out = week()
    w = works_now()
    check("W8 a later payment finishes the paused work (the remainder, 2168d)",
          w["active"] is None and "mine_works" in w["built"]
          and tgold(ctitle) == 5000 - 2168, str(w))
    ra = fw.render_adders(blob_of(county), 0, fw.mine_richness_of(conn, county))
    check("W8 the finished mine works add 600 x richness",
          ra["base_add"] == 240 and "produces_ore" in ra["flags"], str(ra))

    set_tgold(top_title, 0)
    set_tgold(ctitle, 20000)
    set_world_day(cur["d"])
    res = fw.start_work(conn, pid, ctitle, county, "market_charter")
    check("W8 the charter opens with the licence (2600d now)", res.get("ok") is True
          and tgold(ctitle) == 20000 - 2600, str(res)[:200])
    week(7)
    set_tgold(ctitle, 0)
    set_tgold(top_title, 0)
    out = week()
    a = works_now()["active"]
    check("W8 the charter stands finished but unpaid: stalled once, owing 2600",
          a is not None and a["weeks_done"] == 8 and a["stalled"] == 1 and a["due_d"] == 2600,
          str(a))
    miss_ym, bad, gone = ym(cur["d"]), [], None
    for _ in range(20):
        out = week()
        a = works_now()["active"]
        diff = (ym(cur["d"])[0] - miss_ym[0]) * 12 + ym(cur["d"])[1] - miss_ym[1]
        if a is None:
            gone = (out, diff)
            break
        if a["stalled"] != 1 + diff:
            bad.append((cur["d"], a["stalled"], diff))
    check("W8 a miss is counted once a month, not once a week", not bad, str(bad))
    w = works_now()
    check("W8 the third missed month abandons the work",
          gone is not None and gone[1] == 2 and w["active"] is None
          and "market_charter" not in w["built"]
          and gone[0]["flags"].get("works_abandoned") == [[county, "market_charter"]]
          and "abandoned" in gone[0]["tidings"][0], str(gone))
    check("W8 the instalments paid are forfeit (nothing came back)", tgold(ctitle) == 0)
    set_tgold(ctitle, 20000)
    check("W8 an abandoned work can be started afresh",
          fw.can_start(conn, state, title, county, "market_charter") == (True, None))

    res = fw.start_work(conn, pid, ctitle, county, "walls")
    check("W8 walls open (7800d over 4 months, 1950d now)", res.get("ok") is True
          and works_now()["active"]["inst_d"] == 1950, str(res)[:200])
    gold_after_start = tgold(ctitle)
    res = fw.abandon_work(conn, pid, ctitle, county)
    check("W8 abandon_work forfeits what was paid and clears the work",
          res.get("ok") is True and res["forfeited_d"] == 1950
          and works_now()["active"] is None and tgold(ctitle) == gold_after_start
          and "walls" not in works_now()["built"], str(res)[:200])
    check("W8 nothing left to abandon",
          fw.abandon_work(conn, pid, ctitle, county)["reason"] == "no_active")
    check("W8 a stranger may not abandon",
          fw.abandon_work(conn, "nobody_at_all", ctitle, county)["reason"]
          == "not_yours")

    # Unified Realm Treasury: top_title pays first; if short, county fallback tops up with a line on each.
    set_tgold(top_title, 500)
    set_tgold(ctitle, 5000)
    lines_before = len(purse_lines(ctitle))
    res = fw.start_work(conn, pid, ctitle, county, "walls")
    check("W8 short top title coin is topped up from fallback county title",
          res.get("ok") is True and tgold(top_title) == 0
          and tgold(ctitle) == 5000 - 1450
          and works_now()["active"]["paid_half"] == 1950, f"{res} {tgold(ctitle)}")
    check("W8 a ledger line on each title",
          {"label": f"The {fw.WORKS['walls']['name']}: the first instalment", "amount": -500}
          in purse_lines(top_title)
          and {"label": f"The {fw.WORKS['walls']['name']}: the first instalment", "amount": -1450}
          in purse_lines(ctitle)
          and len(purse_lines(ctitle)) == lines_before + 1)
    fw.abandon_work(conn, pid, ctitle, county)
    set_tgold(ctitle, 0)
    set_tgold(top_title, 100)
    check("W8 when both are short nothing is paid and nothing opens",
          fw.start_work(conn, pid, ctitle, county, "walls")["reason"] == "short_coin"
          and works_now()["active"] is None and tgold(ctitle) == 0
          and tgold(top_title) == 100)

    # ----- W9: view and the steward's pick -----------------------------------
    print("W9")
    set_tgold(ctitle, 10000)
    set_tgold(top_title, 10000)
    v = fw.view(conn, state, dict(title, gold=10000))
    c = v["counties"][0]
    check("W9 view lists the built works with their condition",
          [(x["key"], x["condition"]) for x in c["built"]]
          == [("barracks", 100), ("mill", 100), ("mine_works", 100)], str(c["built"]))
    # R3 evenly (P5 fix H2): a work the land refuses is left out of the view, every other is listed
    land_keys = {k for k in fw.WORKS
                 if fw.can_start(conn, state, dict(title, gold=10000), county, k)[1] in fw.LAND_REASONS}
    check("W9 view lists every work the land allows with whether it can start and why not",
          set(c["startable"]) == set(fw.WORKS) - land_keys
          and c["startable"]["mill"] == dict(c["startable"]["mill"], ok=False,
                                             reason="already_built")
          and c["startable"]["walls"]["ok"] is True
          and c["startable"]["walls"]["half_d"] == 1950
          and c["startable"]["walls"]["months"] == 4
          and c["startable"]["walls"]["inst_d"] == 1950 and c["active"] is None,
          str(c["startable"]))
    fw.start_work(conn, pid, ctitle, county, "walls")
    _b9 = blob_of(county)
    _b9["works"]["active"]["got"] = dict(_b9["works"]["active"].get("materials") or {})
    set_blob(county, _b9)
    week(2)
    c = fw.view(conn, state, dict(title, gold=10000))["counties"][0]
    act_v = c["active"] or {}
    check("W9 view shows the active work with weeks left, stalled, the instalments "
          "and the NEXT payment (no surprise)",
          act_v.get("key") == "walls" and act_v.get("weeks") == 16
          and act_v.get("weeks_done") == 2 and act_v.get("weeks_left") == 14
          and act_v.get("stalled") == 0 and act_v.get("cost_d") == 7800
          and act_v.get("months") == 4 and act_v.get("inst_d") == 1950
          and act_v.get("paid_d") == act_v.get("inst_n") * 1950
          and act_v.get("remaining_d") == 7800 - act_v.get("paid_d")
          and act_v.get("next_d") == (1950 if act_v.get("inst_n") < 3
                                      else act_v.get("remaining_d"))
          and act_v.get("next_on") in ("month", "finish") and act_v.get("corvee") is True,
          str(act_v))
    fw.abandon_work(conn, pid, ctitle, county)

    set_tgold(ctitle, 10000)
    ctx = ctx_at(cur["d"])
    ctx.update(treasury_start=10000, expenses_est=1000)
    t = dict(title, gold=10000)
    goal = fw.officer_goal(state, t, ctx, conn)
    check("W9 the steward picks the cheapest startable work he can afford",
          goal == {"kind": "start_work", "args": {
              "title_id": ctitle, "county_id": county, "key": "stables"}},
          str(goal))
    state["licence"] = {}
    goal = fw.officer_goal(state, t, ctx, conn)
    check("W9 the licence does not move the pick (the stables ask for none)",
          goal and goal["args"]["key"] == "stables", str(goal))
    ctx.update(expenses_est=3000)
    check("W9 he starts nothing that eats three months' cover",
          fw.officer_goal(state, t, ctx, conn) is None)

    # ----- W10: the war works -----------------------------------------------
    print("W10")
    for key, cost, weeks, corvee in (("muster_yard", 3200, 7, False),
                                     ("armoury", 5800, 10, True),
                                     ("stables", 3000, 6, False)):
        spec = fw.WORKS[key]
        check(f"W10 {key}: {cost}d, {weeks} weeks, corvee {corvee}",
              (spec["cost_d"], spec["weeks"], spec["corvee"])
              == (cost, weeks, corvee), str(spec))
    check("W10 the muster yard wants a town (a City will do); no licence asked",
          fw.can_start(conn, state, title, "wk_city_county", "muster_yard")
          == (True, None)
          and fw.can_start(conn, state, title, "wk_river_county", "muster_yard")
          == (False, "no_town"))
    check("W10 the armoury wants the fort",
          fw.can_start(conn, state, title, county, "armoury") == (True, None)
          and fw.can_start(conn, state, title, "wk_river_county", "armoury")
          == (False, "no_fort"))
    mkloc("wk_vil_county", "Village County", "County", {"wealth_mult": 1.0})
    check("W10 stables want a fort or a village",
          fw.can_start(conn, state, title, "wk_vil_county", "stables")
          == (False, "no_site")
          and fw.can_start(conn, state, title, county, "stables") == (True, None))
    mkloc("wk_vil", "Probe Village", "Village", {}, parent="wk_vil_county")
    check("W10 a village opens the stables",
          fw.can_start(conn, state, title, "wk_vil_county", "stables")
          == (True, None))
    check("W10 the military_adders keys",
          set(fw.military_adders({})) == {"walls", "lance_men_add",
                                          "lance_larder_save",
                                          "company_slots", "levy_edge",
                                          "muster_days", "march_mult"})
    my = fw.military_adders(pure("muster_yard", 100))
    check("W10 muster yard: +1 slot, levy edge +0.25",
          my == dict(ZERO_ADD, company_slots=1, levy_edge=0.25), str(my))
    ar = fw.military_adders(pure("armoury", 100))
    check("W10 armoury: levy edge +0.5, muster 7 days faster",
          ar == dict(ZERO_ADD, levy_edge=0.5, muster_days=-7), str(ar))
    st_ = fw.military_adders(pure("stables", 100))
    check("W10 stables: march x1.25", st_ == dict(ZERO_ADD, march_mult=1.25),
          str(st_))
    check("W10 damaged halves the additives; march falls back to 1.0",
          fw.military_adders(pure("armoury", 30))["levy_edge"] == 0.25
          and fw.military_adders(pure("muster_yard", 30))["levy_edge"] == 0.125
          and fw.military_adders(pure("stables", 30))["march_mult"] == 1.0
          and fw.military_adders(pure("stables", 0))["march_mult"] == 1.0
          and fw.military_adders(pure("armoury", 0)) == ZERO_ADD)
    both = fw.military_adders({"works": {"built": {
        "barracks": {"condition": 100}, "muster_yard": {"condition": 100}}}})
    check("W10 barracks and a yard make two slots and keep lance_men_add 1 / lance_larder_save 4",
          both["company_slots"] == 2 and both["lance_men_add"] == 1
          and both["lance_larder_save"] == 4, str(both))

    # ----- W11: works_auto "pick" — the steward starts his own pick ----------
    print("W11")
    from db import finance_policy as fpol
    from db import finance_sweep as fsw
    pt = {"id": ctitle, "is_player": True, "holder": pid, "tier": "Count",
          "gold": 10000}

    def run_after(auto, treasury, expenses, top=True):
        """Reset the county and the book, then run the month's after_commit
        (as the household's top title — the one finance_policy ran on — unless
        top=False)."""
        blob = blob_of(county)
        blob["works"] = fw.works_of({})
        set_blob(county, blob)
        set_tgold(ctitle, treasury)
        set_tgold(top_title, 0)
        st = fe._load_state(conn)
        st["policy"] = {ctitle: {"works_auto": auto}}
        st["policy_next"] = {}
        st["decisions"] = []
        st["tidings"] = []
        st["officer_goals"] = {}
        cx = ctx_at(cur["d"])
        cx.update(treasury_start=treasury, expenses_est=expenses,
                  county_ids=[county])
        outs = {"finance_policy": {}} if top else {}
        fsw.after_commit(conn, fe, st, {ctitle: {"ctx": cx, "outs": outs}}, [pt],
                         None, cur["d"], cur["d"])
        return st

    # run_after() clears the county's works, so the expected pick is read on the cleared county
    _bclr = blob_of(county)
    _bclr["works"] = fw.works_of({})
    set_blob(county, _bclr)
    pick = fw.officer_goal(fe._load_state(conn), dict(title, gold=10000),
                           dict(ctx_at(cur["d"]), treasury_start=10000,
                                expenses_est=1000, county_ids=[county]), conn)
    pkey = pick["args"]["key"] if pick else None
    half = fw.WORKS[pkey]["inst_d"] if pkey else 0
    st = run_after("pick", 10000, 1000)
    act = (blob_of(county).get("works") or {}).get("active") or {}
    check("W11 pick: the work is ACTIVE in the county, first instalment paid",
          pkey and act.get("key") == pkey and act.get("paid_half") == half
          and tgold(ctitle) == 10000 - half, f"{pkey} {act} {tgold(ctitle)}")
    check("W11 pick: one tiding names the work, the county and the sum",
          len(st["tidings"]) == 1 and fw.WORKS[pkey]["name"] in st["tidings"][0]
          and "Probe County" in st["tidings"][0], str(st["tidings"]))
    check("W11 pick: the Decided log shows a start_work by the steward",
          len(st["decisions"]) == 1 and st["decisions"][0]["by"] == "steward"
          and st["decisions"][0]["kind"] == "start_work"
          and st["decisions"][0]["ok"] is True
          and st["decisions"][0]["args"]["key"] == pkey, str(st["decisions"]))
    check("W11 pick: the steward has no start_work ask",
          (st["officer_goals"].get(ctitle) or {}).get("steward", {}).get("kind")
          != "start_work", str(st["officer_goals"]))

    st = run_after("off", 10000, 1000)
    act = (blob_of(county).get("works") or {}).get("active")
    ask = (st["officer_goals"].get(ctitle) or {}).get("steward") or {}
    check("W11 off: nothing starts, the pick is the ask, no tiding or decision",
          act is None and tgold(ctitle) == 10000 and ask.get("kind") == "start_work"
          and ask.get("args", {}).get("key") == pkey
          and not st["tidings"] and not st["decisions"], f"{act} {ask}")

    st = run_after("pick", 3500, 1000)
    act = (blob_of(county).get("works") or {}).get("active")
    check("W11 pick, thin treasury: nothing starts, no ask, no crash",
          act is None and tgold(ctitle) == 3500
          and (st["officer_goals"].get(ctitle) or {}).get("steward", {}).get("kind")
          != "start_work" and not st["decisions"], f"{act}")

    st = run_after("pick", 10000, 1000, top=False)
    act = (blob_of(county).get("works") or {}).get("active")
    ask = (st["officer_goals"].get(ctitle) or {}).get("steward") or {}
    check("W11 pick on a title that is not the household's top: nothing starts, the pick stays the ask",
          act is None and tgold(ctitle) == 10000 and ask.get("kind") == "start_work"
          and not st["decisions"], f"{act} {ask}")

    # The chest the account LEFT, not the one it began with: ctx says rich,
    # the treasury after the account is thin, so the steward starts nothing.
    blob = blob_of(county)
    blob["works"] = fw.works_of({})
    set_blob(county, blob)
    set_tgold(ctitle, 3500)
    set_tgold(top_title, 0)
    st = fe._load_state(conn)
    st["policy"] = {ctitle: {"works_auto": "pick"}}
    st["policy_next"] = {}
    st["decisions"] = []
    st["tidings"] = []
    st["officer_goals"] = {}
    cx = ctx_at(cur["d"])
    cx.update(treasury_start=10000, expenses_est=1000, county_ids=[county])
    fsw.after_commit(conn, fe, st, {ctitle: {"ctx": cx, "outs": {"finance_policy": {}}}}, [pt],
                     None, cur["d"], cur["d"])
    act = (blob_of(county).get("works") or {}).get("active")
    check("W11 pick reads the chest the account left (thin), not ctx's opening chest (rich)",
          act is None and tgold(ctitle) == 3500 and not st["decisions"], f"{act} {tgold(ctitle)}")

    st = fe._load_state(conn)
    st["policy"] = {ctitle: {"works_auto": "repairs"}}
    st["policy_next"] = {ctitle: {"works_auto": "repairs"}}
    check("W11 a stored 'repairs' reads as 'off'",
          fpol.policy_of(st, ctitle)["works_auto"] == "off")
    fpol.promote(st, ctitle)
    check("W11 a promoted stored 'repairs' still reads as 'off'",
          fpol.policy_of(st, ctitle)["works_auto"] == "off")
    check("W11 setting works_auto='repairs' is refused; 'pick' is allowed",
          not fpol.set_policy(conn, pid, ctitle, works_auto="repairs").get("ok")
          and fpol.set_policy(conn, pid, ctitle, works_auto="pick").get("ok"))


if __name__ == "__main__":
    sys.exit(main())
