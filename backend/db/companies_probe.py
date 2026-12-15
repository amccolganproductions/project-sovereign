"""Military options — the trained companies (db/finance_military.py).

C1   COMPANY_KINDS is a table: every row complete, every needs_work a real work
C2   hire_company gates: the seal, the kind, the work built (and standing), the
     home place fits the work, a free slot, a month's wage in the coffers
C3   month_step bills a SEPARATE "Companies" line; the retinue line is unchanged
C4   company_men / company_banners / company_edge math (drill from the book)
C5   apply_company_losses: percentage, disband below half with a line
C6   disband_company frees the slot; facts and the Arms view carry the companies

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe companies_probe
"""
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
    work = tempfile.mkdtemp(prefix="companies_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "companies_probe"))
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
    import datetime
    from db import finance_engine as fe
    from db import finance_works as fw
    from db import finance_military as mil
    from db import placeholder_generator as pg
    from db import knights
    fe.ensure_schema(conn)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
               "ORDER BY c.id")[0][0]

    def mkloc(lid, name, ltype, blob=None, parent=None):
        probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: $i, name: $n, type: $t, "
                     "blob: $b})",
                     {"i": lid, "n": name, "t": ltype, "b": json.dumps(blob or {})})
        if parent:
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode "
                         "{id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                         {"a": parent, "b": lid})

    def set_gold(g):
        conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g",
                     {"i": ctitle, "g": int(g)})

    def build(*keys, cond=100):
        blob = {"wealth_mult": 1.0, "works": {
            "active": None, "built": {k: {"condition": cond} for k in keys}}}
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                     {"i": county, "b": json.dumps(blob)})

    def fresh_state():
        st = fe._load_state(conn)
        st.get("military", {}).pop(ctitle, None)
        fe._save_state(conn, st)
        return fe._load_state(conn)

    county, ctitle = "co_county", "co_title"
    mkloc(county, "Probe County", "County", {"wealth_mult": 1.0})
    mkloc("co_fort", "Probe Keep", "Fortification", {}, parent=county)
    mkloc("co_town", "Harrowgate", "Settlement", {"kind": "Town"}, parent=county)
    mkloc("co_vil", "Stoke", "Village", {}, parent=county)
    probe_fixtures.create_cypher(conn, "CREATE (t:TitleNode {id: $t, name: 'County of Probe', "
                 "tier: 'Count', gold: 20000, military_strength: 1})",
                 {"t": ctitle})
    conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": ctitle})
    conn.execute("MATCH (c:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode) "
                 "WHERE t.id <> $t DELETE r", {"p": pid, "t": ctitle})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                 "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": ctitle, "l": county})

    # ----- C1: the table ---------------------------------------------------
    print("C1")
    ok = True
    for k, row in mil.COMPANY_KINDS.items():
        ok &= (set(row) >= {"size", "wage", "edge", "needs_work", "label"}
               and row["size"] > 0 and row["wage"] > 0 and row["edge"] > 0
               and row["needs_work"] and row["label"]
               and all(w in fw.WORKS for w in row["needs_work"]))
    check("C1 every kind row is complete and names real works", ok)
    check("C1 the v1 rows are the design's",
          {k: (v["size"], v["wage"], v["edge"], tuple(v["needs_work"]))
           for k, v in mil.COMPANY_KINDS.items()} == {
              "spears": (20, 200, 0.25, ("barracks", "muster_yard")),
              "bows": (20, 220, 0.30, ("muster_yard",)),
              "horse": (10, 300, 0.40, ("stables",))})

    # ----- C2: hire gates --------------------------------------------------
    print("C2")
    build()
    fresh_state()
    r = mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 100)
    check("C2 no work built -> refused (no_work)",
          r["ok"] is False and r["reason"] == "no_work", str(r))
    check("C2 a stranger may not hire",
          mil.hire_company(conn, "nobody_at_all", ctitle, "spears", "co_fort",
                           100)["reason"] == "not_yours")
    check("C2 an unknown kind is refused",
          mil.hire_company(conn, pid, ctitle, "elephants", "co_fort",
                           100)["reason"] == "unknown_kind")
    build("barracks")
    r = mil.hire_company(conn, pid, ctitle, "horse", "co_vil", 100)
    check("C2 horse without stables -> no_work", r["reason"] == "no_work", str(r))
    r = mil.hire_company(conn, pid, ctitle, "spears", "co_town", 100)
    check("C2 a barracks raises at the fort, not in the town (bad_home)",
          r["ok"] is False and r["reason"] == "bad_home", str(r))
    set_gold(100)
    r = mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 100)
    check("C2 the coffers must hold a month's wage (short_coin)",
          r["ok"] is False and r["reason"] == "short_coin", str(r))
    set_gold(20000)
    r = mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 100)
    st = fe._load_state(conn)
    cs = st["military"][ctitle]["companies"]
    check("C2 a barracks and a fort raise 'the Probe Keep spears'",
          r["ok"] is True and len(cs) == 1 and cs[0]["name"] == "the Probe Keep spears"
          and cs[0]["size"] == 20 and cs[0]["size_full"] == 20
          and cs[0]["kind"] == "spears" and cs[0]["home_loc"] == "co_fort"
          and cs[0]["hired_day"] == 100, str(r))
    check("C2 hiring pays nothing in the batch",
          int(rows("MATCH (t:TitleNode {id: $i}) RETURN t.gold",
                   {"i": ctitle})[0][0]) == 20000)
    r = mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 101)
    check("C2 one barracks, one slot: the second company is refused (no_slot)",
          r["ok"] is False and r["reason"] == "no_slot", str(r))
    build("barracks", "muster_yard", "stables")
    r = mil.hire_company(conn, pid, ctitle, "bows", "co_town", 102)
    check("C2 a muster yard opens a second slot: bows at the town",
          r["ok"] is True and r["company"]["name"] == "the Harrowgate bows", str(r))
    r = mil.hire_company(conn, pid, ctitle, "horse", "co_vil", 103)
    check("C2 slots are all taken (two) even with stables",
          r["reason"] == "no_slot", str(r))
    build("barracks", "muster_yard", "stables", cond=0)
    check("C2 a ruined work is no work",
          mil.company_slots_free(conn, ctitle, fe._load_state(conn))[0] == 0)

    # ----- C2b: scarcity v2.2g - a raised company takes its arms from the county store -----
    print("C2b")
    import copy as _copy
    from db import econ as econ_m
    from db import econ_catalog as ec_m
    st_keep = _copy.deepcopy(fe._load_state(conn))
    est_keep = econ_m.load(conn)
    est_keep_copy = _copy.deepcopy(est_keep)
    try:
        build("barracks", "muster_yard", "stables")
        fresh_state()
        set_gold(20000)
        est = econ_m.load(conn)
        econ_m.county(est, county)["stock"]["arms_crate"] = 5.0
        econ_m.save(conn, est)
        r = mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 110)
        est = econ_m.load(conn)
        gold_now = int(rows("MATCH (t:TitleNode {id: $i}) RETURN t.gold", {"i": ctitle})[0][0])
        check("C2b a stocked county store gives the company 2 arms crates and costs no coin",
              r["ok"] is True and r["arms"] == {"taken": 2, "import_d": 0}
              and abs(est["counties"][county]["stock"]["arms_crate"] - 3.0) < 1e-9
              and gold_now == 20000, str(r))
        est["counties"][county]["stock"]["arms_crate"] = 1.0
        econ_m.save(conn, est)
        r2 = mil.hire_company(conn, pid, ctitle, "bows", "co_town", 111)
        est = econ_m.load(conn)
        gold_now = int(rows("MATCH (t:TitleNode {id: $i}) RETURN t.gold", {"i": ctitle})[0][0])
        surcharge = 2 * ec_m.good_base_d("arms_crate")
        cid2 = (r2.get("company") or {}).get("id")
        check("C2b a short store: the company is raised anyway for 2 x the arms base price, "
              "the county's want for arms rises by 2, the store is untouched",
              r2["ok"] is True and r2["arms"] == {"taken": 0, "import_d": surcharge}
              and gold_now == 20000 - surcharge
              and est["counties"][county]["extra_want"].get(f"arms:{cid2}") == {"arms_crate": 2.0}
              and abs(est["counties"][county]["stock"]["arms_crate"] - 1.0) < 1e-9, str(r2))
        mil.disband_company(conn, pid, ctitle, cid2)
        est = econ_m.load(conn)
        check("C2b disbanding the imported-arms company clears the county's want again",
              f"arms:{cid2}" not in est["counties"][county]["extra_want"])
        fresh_state()
        set_gold(300)
        r3 = mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 112)
        check("C2b the coffers must also cover the import surcharge when the store is short",
              r3["ok"] is False and r3["reason"] == "short_coin"
              and int(rows("MATCH (t:TitleNode {id: $i}) RETURN t.gold", {"i": ctitle})[0][0]) == 300,
              str(r3))
    finally:
        fe._save_state(conn, st_keep)
        econ_m.save(conn, est_keep_copy)
        set_gold(20000)

    # ----- C3: wages -------------------------------------------------------
    print("C3")
    build("barracks", "muster_yard", "stables")
    fort_id = knights.seat_fort_of(conn, ctitle, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id)
    home_loc = keep_id or fort_id
    knights._ensure_home_col(conn)
    ros_existing = knights.roster(conn, ctitle)
    have_cids = {k["cid"] for k in ros_existing}
    for i in range(len(have_cids), 3):
        cid = f"ch_probe_comp_k_{i}"
        if cid not in have_cids:
            pg.insert_placeholder_char(
                conn, cid, f"Sir Knight {i}", datetime.date(1040, 1, 1), "Male",
                is_noble=True,
                roles=["Resident", "Household", "Household Knight"],
                dynasty="of Testkeep",
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": cid, "l": home_loc},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = 12",
                {"c": cid, "h": home_loc},
            )
    st = fe._load_state(conn)
    knights.sync(conn, st, ctitle)
    fe._save_state(conn, st)
    title = {"id": ctitle, "tier": "Count", "gold": 20000}
    out = mil.month_step(conn, st, title, {})
    labels = [l["label"] for l in out["lines"]]
    comp = [l for l in out["lines"] if l["label"].startswith("Companies")]
    ret = [l for l in out["lines"] if l["label"].startswith("The knights' wages")]
    check("C3 a 'Companies' line of 200 + 220", len(comp) == 1
          and comp[0]["amount"] == -420 and comp[0].get("step") == "retinue",
          str(labels))
    saved = st["military"][ctitle]["companies"]
    st["military"][ctitle]["companies"] = []
    out0 = mil.month_step(conn, st, title, {})
    ret0 = [l for l in out0["lines"] if l["label"].startswith("The knights' wages")]
    exp_ret_wages = sum(
        knights.lance_wage(conn, k["cid"])
        for k in knights.roster(conn, ctitle, state=st)
        if k.get("duty") != "captive"
    )
    check("C3 the retinue line bills the sum of per-knight lance wages and is unchanged by the companies",
          ret == ret0 and bool(ret) and ret[0]["amount"] == -exp_ret_wages,
          f"{ret} vs {ret0} exp={-exp_ret_wages}")
    check("C3 no companies, no Companies line",
          not [l for l in out0["lines"] if l["label"].startswith("Companies")])
    check("C3 gold_delta is retinue + companies",
          out["gold_delta"] == out0["gold_delta"] - 420,
          f"{out['gold_delta']} vs {out0['gold_delta']}")
    st["military"][ctitle]["companies"] = saved

    # ----- C4: men, banners, edge ------------------------------------------
    print("C4")
    check("C4 company_men / company_banners are the sum of sizes",
          mil.company_men(st, ctitle) == 40
          and mil.company_banners(st, ctitle) == 40
          and mil.company_men(st, "no_such_title") == 0)
    m = st["military"][ctitle]
    m["drill"] = "none"
    check("C4 edge at no drill = sum(edge * 0.5)",
          abs(mil.company_edge(st, ctitle) - (0.25 + 0.30) * 0.5) < 1e-9,
          str(mil.company_edge(st, ctitle)))
    m["drill"] = "hard"
    check("C4 edge at hard drill = sum(edge * 1.5)",
          abs(mil.company_edge(st, ctitle) - (0.25 + 0.30) * 1.5) < 1e-9,
          str(mil.company_edge(st, ctitle)))
    check("C4 an untracked title has no edge", mil.company_edge(st, "none") == 0)

    # ----- C5: losses ------------------------------------------------------
    print("C5")
    m["companies"].append({"id": "co_x", "kind": "horse", "name": "the Stoke horse",
                           "home_loc": "co_vil", "size": 10, "size_full": 10,
                           "drill": "none", "hired_day": 1})
    lines = mil.apply_company_losses(st, ctitle, 0.2)
    sizes = {c["kind"]: c["size"] for c in m["companies"]}
    check("C5 each company loses round(size x frac)",
          sizes == {"spears": 16, "bows": 16, "horse": 8} and lines == [],
          f"{sizes} {lines}")
    lines = mil.apply_company_losses(st, ctitle, 0.5)
    sizes = {c["kind"]: c["size"] for c in m["companies"]}
    check("C5 below half its full size every company is disbanded, each with a line",
          sizes == {} and len(lines) == 3 and m["companies"] == [],
          f"{sizes} {lines}")
    m["companies"] = [{"id": "co_y", "kind": "horse", "name": "the Y horse",
                       "home_loc": "x", "size": 10, "size_full": 10,
                       "drill": "none", "hired_day": 1}]
    lines = mil.apply_company_losses(st, ctitle, 0.5)
    check("C5 exactly half stays (5 of 10)",
          m["companies"] and m["companies"][0]["size"] == 5 and lines == [],
          f"{m['companies']} {lines}")

    # ----- C6: disband, facts, view ---------------------------------------
    print("C6")
    fe._save_state(conn, fresh_state())
    build("barracks")
    mil.hire_company(conn, pid, ctitle, "spears", "co_fort", 200)
    st = fe._load_state(conn)
    cid = st["military"][ctitle]["companies"][0]["id"]
    check("C6 facts name the company",
          any("the Probe Keep spears" in f for f in mil.facts_lines(st, ctitle)),
          str(mil.facts_lines(st, ctitle)))
    v = mil.view(conn, st, {"id": ctitle, "tier": "Count", "gold": 20000,
                            "holder_cid": pid})
    check("C6 the Arms view carries the companies, slots and the table",
          len(v["companies"]) == 1 and v["company_men"] == 20
          and v["company_slots"] == 1 and v["company_slots_free"] == 0
          and v["company_bill"] == 200 and set(v["company_kinds"]) == set(
              mil.COMPANY_KINDS) and bool(json.dumps(v)), str(v))
    check("C6 disband of an unknown company is refused",
          mil.disband_company(conn, pid, ctitle, "nope")["reason"]
          == "no_such_company")
    r = mil.disband_company(conn, pid, ctitle, cid)
    st = fe._load_state(conn)
    check("C6 disband removes it and frees the slot",
          r["ok"] is True and st["military"][ctitle]["companies"] == []
          and mil.company_slots_free(conn, ctitle, st)[1] == 1, str(r))


if __name__ == "__main__":
    sys.exit(main())
