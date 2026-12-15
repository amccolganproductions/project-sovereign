"""
graft_probe.py - headless probe for macro economy M3: chain graft (db/graft.py).

Run via run_probes.py --probe graft_probe (a pristine world copy; the live world is
never touched). The county blob under test is written by the probe and put back.

Sections:
  A. pure arithmetic - multiplier, throughput, laxity, oversight, the floor
  B. the weekly step - seed kept, drift up with laxity/throughput, down with
     oversight, the stamp makes a replayed week a no-op, bankrupt +1, banditry
     baseline moves with it
  C. the seams - drain floor, tolls, the barn take, customs odds
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import graft  # noqa: E402
from db import finance_roads as fr  # noqa: E402
from db import finance_policy as fp  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402

PASS = 0
FAIL = 0
TID = "title_graft_probe"


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def approx(a, b, tol):
    return abs(a - b) <= tol


def section_a():
    print("\nA. pure arithmetic")
    check("graft_mult: 0 -> 1.0, 50 -> 0.8, 100 -> 0.6",
          graft.graft_mult(0) == 1.0 and approx(graft.graft_mult(50), 0.8, 1e-9)
          and approx(graft.graft_mult(100), 0.6, 1e-9))
    check("graft_mult reads a blob", approx(graft.graft_mult({"corruption": 25}), 0.9, 1e-9))
    check("throughput: 0 at <=1/4 median, max at >=8x, monotone",
          graft.throughput_term(25, 100) == 0
          and graft.throughput_term(800, 100) == graft.THROUGHPUT_MAX
          and graft.throughput_term(100, 100) < graft.throughput_term(300, 100))
    check("throughput: nothing known -> 0", graft.throughput_term(0, 100) == 0
          and graft.throughput_term(100, 0) == 0)
    check("hoard (tuning round 2): <=2x the median chest is nothing, >=16x is the max, "
          "and more is more between",
          graft.hoard_term(200, 100) == 0
          and graft.hoard_term(1600, 100) == graft.HOARD_MAX
          and graft.hoard_term(400, 100) < graft.hoard_term(800, 100) < graft.HOARD_MAX
          and graft.hoard_term(0, 100) == 0 and graft.hoard_term(500, 0) == 0)
    good = {"cid": "x", "stw": 14, "honest": True}
    check("laxity: a good honest steward adds 0", graft.laxity_term(good, 0, False) == 0)
    # Knights II K10: the ordinary steward sits at the new skill mean, 8
    check("laxity: +1 per stewardship point below STEWARD_OK (8)",
          graft.laxity_term({"cid": "x", "stw": 6, "honest": True}, 0, False)
          == graft.STEWARD_OK - 6 == 2)
    check("laxity: dishonest +10", graft.laxity_term({**good, "honest": False}, 0, False) == 10)
    check("laxity: no steward +15", graft.laxity_term(None, 0, False) == 15
          and graft.laxity_term({"cid": ""}, 0, False) == 15)
    check("laxity: unrest >= 50 +5, bankrupt +10",
          graft.laxity_term(good, 50, False) == 5 and graft.laxity_term(good, 49, False) == 0
          and graft.laxity_term(good, 0, True) == 10)
    check("oversight: audit within 180 days -15, outside nothing, ruler -5",
          graft.oversight_term({"day": 900}, False, 1000) == 15
          and graft.oversight_term({"day": 800}, False, 1000) == 0
          and graft.oversight_term(None, True, 1000) == 5)
    check("baseline clamps 0..100", graft.baseline(5, 0, 0, 40) == 0
          and graft.baseline(90, 20, 30, 0) == 100)
    # the floor: graft sits UNDER the 0.5 floor with unrest and banditry
    check("combined_drain keeps the 0.5 floor with all three",
          fp.combined_drain(0.5, 0.5, 0.6) == 0.5 and fp.combined_drain(0.75, 0.75, 0.6) == 0.5)
    check("combined_drain: graft alone multiplies", approx(fp.combined_drain(1.0, 1.0, 0.8), 0.8, 1e-9))
    check("combined_drain: old two-arg call unchanged", fp.combined_drain(0.75, 0.9) == 0.675)
    coin, info = fsw.drain({}, "t", "c", {"banditry": 0, "corruption": 50}, 1000, 100)
    check("sweep.drain folds graft in (1000 -> 800)", coin == 800 and approx(info["graft_mult"], 0.8, 1e-9),
          f"{coin} {info}")
    coin, info = fsw.drain({"unrest": {"t": 90}}, "t", "c", {"banditry": 100, "corruption": 100}, 1000, 100)
    check("sweep.drain: all three bottom out at the floor (500)", coin == 500, f"{coin} {info}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _db_blob(conn, cid):
    return json.loads(_rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
                            {"id": cid})[0][0] or "{}")


def _set_blob(conn, cid, blob):
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": cid, "b": json.dumps(blob)})


# Economy round 2 (S4/R6): the ORDINARY honest steward is STEWARD_OK (8) - no laxity, no relief - so the
# baselines below stay as they were; a better steward's relief is tested explicitly in section B.
GOOD = {"cid": "stew", "stw": 8, "honest": True}
SKILLED = {"cid": "stew", "stw": 14, "honest": True}


def _case(conn, cid, blob, state=None, day_ord=700, extra=None, title=None):
    _set_blob(conn, cid, dict(blob))
    state = state if state is not None else {}
    shared = dict(blob)
    ctx = {"day_ord": day_ord, "county_ids": [cid], "county_blobs": {cid: shared}}
    ctx.update(extra or {})
    out = graft.week_step(conn, state, title or {"id": TID, "tier": "Count"}, ctx)
    return out, state, _db_blob(conn, cid), shared, ctx


def section_b(conn, cid):
    print("\nB. the weekly step")
    base = {"wealth_mult": 1.0, "corruption": 30}
    st = {"steward": {TID: GOOD}}
    out, st, db, shared, _ = _case(conn, cid, base, state=st)
    check("seed kept on first touch", db.get("corruption_seed") == 30, f"{db}")
    check("clean book, no throughput: baseline 30 -> stays 30 (int)", db["corruption"] == 30, f"{db}")
    check("the shared ctx dict was mutated in place (finance_roads persists it)",
          shared.get("corruption_wk") == 100 and shared.get("corruption_seed") == 30)

    # laxity pulls it up: no steward (+15) -> baseline 45, 30 + 0.75
    out, st, db, _, _ = _case(conn, cid, base, state={})
    check("no steward: drifts up 5% of the way to 45 (30.75)",
          approx(db["corruption_x"], 30.75, 1e-9), f"{db}")
    # throughput pulls it up
    out, st, db, _, _ = _case(conn, cid, base, state={"steward": {TID: GOOD}},
                              extra={"graft_coin": 800, "graft_median": 100})
    check("a rich county drifts up (baseline 50)", approx(db["corruption_x"], 31.0, 1e-9), f"{db}")
    # a skilled honest steward (14) takes 6 off the baseline; a dishonest one earns none
    out, st, db, _, _ = _case(conn, cid, base, state={"steward": {TID: SKILLED}})
    check("a skilled steward lowers the baseline by his points above STEWARD_OK (30 -> 24: 29.7)",
          approx(db["corruption_x"], 29.7, 1e-9), f"{db}")
    out, st, db, _, _ = _case(conn, cid, base,
                              state={"steward": {TID: dict(SKILLED, honest=False)}})
    check("a dishonest skilled steward earns no relief (laxity +10: baseline 40 -> 30.5)",
          approx(db["corruption_x"], 30.5, 1e-9), f"{db}")
    # oversight pulls it down
    out, st, db, _, _ = _case(conn, cid, base,
                              state={"steward": {TID: GOOD}, "audit_last": {TID: {"day": 650}}})
    check("a fresh audit drifts it down (baseline 15 -> 29.25)",
          approx(db["corruption_x"], 29.25, 1e-9), f"{db}")
    # bankrupt: baseline +10 and +1/week
    out, st, db, _, _ = _case(conn, cid, base,
                              state={"steward": {TID: GOOD}, "npc_debt": {TID: {"status": "bankrupt"}}})
    check("bankrupt: +0.5 toward 40 and +1 (31.5)", approx(db["corruption_x"], 31.5, 1e-9), f"{db}")

    # replay: the stamp makes the same week a no-op
    st = {}
    _, st, db1, _, _ = _case(conn, cid, base, state=st, day_ord=700)
    ctx = {"day_ord": 700, "county_ids": [cid], "county_blobs": {cid: dict(db1)}}
    graft.week_step(conn, st, {"id": TID, "tier": "Count"}, ctx)
    check("a replayed week changes nothing", _db_blob(conn, cid) == db1)
    ctx = {"day_ord": 707, "county_ids": [cid], "county_blobs": {cid: dict(db1)}}
    graft.week_step(conn, st, {"id": TID, "tier": "Count"}, ctx)
    check("the next week applies", _db_blob(conn, cid).get("corruption_wk") == 101)

    # a long walk converges on the baseline (no steward 45)
    blob, st = dict(base), {}
    for w in range(100, 260):
        _, st, db, _, _ = _case(conn, cid, db if w > 100 else blob, state=st, day_ord=w * 7)
    check("160 weeks settle on the baseline (45)", 44 <= db["corruption"] <= 46, f"{db}")

    # banditry's baseline moves with corruption
    b0 = fr.baseline({"wealth_mult": 1.0, "corruption": 20}, 0, 0, 0)
    b1 = fr.baseline({"wealth_mult": 1.0, "corruption": 60}, 0, 0, 0)
    check("banditry baseline reads the live corruption (+24)", b1 - b0 == 24)


def section_c(conn, cid):
    print("\nC. the seams")
    from db import tolls, purse, cogs
    tid = tolls.county_title(conn, cid)
    if tid:
        deltas = {}
        for corr in (0, 100):
            _set_blob(conn, cid, {"wealth_mult": 1.0, "banditry": 0, "corruption": corr})
            b0 = purse.balance(conn, (purse.TITLE, tid))
            # the toll is PAID now (coin-conservation): from a payer who holds the sum
            tolls.credit_treasury(conn, cid, 1000, payer=None)
            check("tolls: payer=None moves no coin", purse.balance(conn, (purse.TITLE, tid)) == b0)
            r = conn.execute("MATCH (c:Character) RETURN c.id ORDER BY c.id LIMIT 1")
            toller = r.get_next()[0]
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 1000", {"c": toller})
            tolls.credit_treasury(conn, cid, 1000, payer=(purse.CHAR, toller))
            check("tolls: the payer is charged the whole quoted sum, graft or no",
                  purse.balance(conn, (purse.CHAR, toller)) == 0)
            deltas[corr] = purse.balance(conn, (purse.TITLE, tid)) - b0
        check("tolls: 1000 at corruption 0 -> 1000, at 100 -> 600", deltas == {0: 1000, 100: 600}, f"{deltas}")
    else:
        check("tolls: county has a title", False)

    econ = {"barns": {"fort1": {"grain_sack": 100.0, "ale_cask": 50.0}}}
    taken = graft.barn_take(econ, "fort1", 50, 700, TID)
    check("barn: corruption 50 takes 1% of each food (1.5 units)", approx(taken, 1.5, 1e-9), f"{taken}")
    check("barn: stock reduced and logged",
          approx(econ["barns"]["fort1"]["grain_sack"], 99.0, 1e-9)
          and econ["graft_log"][-1]["units"] == taken)
    for i in range(300):
        graft.barn_take(econ, "fort1", 50, 700 + i, TID)
    check("graft_log is capped", len(econ["graft_log"]) <= graft.GRAFT_LOG_CAP)
    check("barn: missing barn / zero corruption take nothing",
          graft.barn_take(econ, "nowhere", 50, 1, TID) == 0
          and graft.barn_take(econ, "fort1", 0, 1, TID) == 0)

    # customs: a non-greedy master (no such character -> greed 0)
    def rate(corr):
        _set_blob(conn, cid, {"wealth_mult": 1.0, "banditry": 0, "corruption": corr})
        n = 0
        for d in range(400):
            if cogs._evades_customs(conn, {"cog_id": "probe"}, "no_such_master", 1000 + d, cid):
                n += 1
        return n / 400.0
    check("customs: honest county (39) -> a non-greedy master never evades", rate(39) == 0.0)
    r60 = rate(60)
    check("customs: corruption 60 -> a bought officer, odds ~0.35+0.30", 0.5 <= r60 <= 0.8, f"{r60}")
    check("customs: forced flags still win",
          cogs._evades_customs(conn, {"force_evade_customs": False}, "m", 1, cid) is False
          and cogs._evades_customs(conn, {"force_evade_customs": True}, "m", 1, cid) is True)


def main():
    print("=== graft probe (macro economy M3: chain graft) ===")
    section_a()
    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        r = _rows(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                        "(c:LocationNode) RETURN c.id, c.blob ORDER BY c.id")
        if not r:
            check("a county exists to test against", False)
        else:
            cid, original = r[0]
            try:
                section_b(conn, cid)
                section_c(conn, cid)
            finally:
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                             {"id": cid, "b": original or ""})
    finally:
        del conn
        db.close()

    from db.probe_harness import assert_single_identity
    assert_single_identity()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
