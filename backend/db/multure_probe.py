"""Richer counties make richer lords (scarcity v2.19 G): the multure, the chartered market's dues, the bolder survey.

Verifies:
1. THE MULTURE (banalite). A mill grinds grain in the week step and the month's tally rides the county
   record (econ.mill_ground); the strike of the NEXT month (castellans.strike_multure) moves exactly
   MULTURE_SHARE (1/16) of it out of the county's store into the barn - real goods, the barn gaining what
   the store lost - once (a replay moves nothing), nothing for the month still running, less when the
   store is short, and nothing for a mill that stood idle or a county with no barn.
2. A CHARTERED MARKET takes bigger dues. The week step stamps the county record from works.built.market_charter
   (one blob read a week, not a query per sale); merchant_travel.charter_mult / dues_mult read it; a sale
   into the county's stock pays 15% to its Count title instead of 10%, and the coin only moves between
   real purses (folk, title, seller: the sum is unchanged).
3. THE BOLDER SURVEY. A county ten times richer than its assessment steps x SURVEY_STEP_MAX (1.5), a poor
   one steps down to x 1/1.5, a county near the median barely moves; the intervals are 12 / 24 / 36 months
   and the player's order cooldown follows the shortest.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe multure_probe
"""
import copy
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="multure_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "multure_probe"))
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
    from db import econ, econ_step, merchant_travel as mt, tolls

    _live_locs = {}
    tick_engine.configure(conn, None, lambda: _live_locs)
    w_ord, w_date = econ.world_date(conn)
    est0 = econ.load(conn)
    econ.ensure_seeded(conn, est0, today_ord=w_ord, d=w_date)
    econ.save(conn, est0)

    _multure(econ, econ_step, est0)
    _month_wiring(conn, econ)
    _charter(conn, econ, econ_step, mt, tolls, est0)
    _survey()


def _grind_setup(econ, st, cid, june, worked):
    c = st["counties"][cid]
    c["industries"] = [{"id": "mu_mill_1", "kind": "mill", "level": 2, "worked": worked}]
    c["stock"]["grain_sack"] = 400.0
    c["stock"]["flour_sack"] = 0.0
    c["harvest_year"] = june.year
    c["render_mod"] = 0.0
    c.pop("mill_acc", None)
    c.pop("folk_acc", None)
    return c


def _multure(econ, econ_step, est0):
    from db import castellans
    st = copy.deepcopy(est0)
    cids = sorted(st["counties"])
    a, b = cids[0], cids[1]
    june = datetime.date(1066, 6, 14)             # before the September harvest turn
    for cid in cids:
        st["counties"][cid]["industries"] = []
        st["counties"][cid]["harvest_year"] = june.year
    ca = _grind_setup(econ, st, a, june, 6)       # a mill that works the week
    cb = _grind_setup(econ, st, b, june, 0)       # a mill that stands idle (nobody works it)
    st["last_week"] = -1
    econ_step.week_step(None, st, {}, june.toordinal(), june)
    ground = float((ca.get("mill_acc") or {}).get("ground") or 0.0)
    check("1a a working mill's grinding is tallied for the month (the base of the multure)",
          ground > 0.0 and (ca.get("mill_acc") or {}).get("mk") == "1066-06", str(ca.get("mill_acc")))
    check("1b an idle mill grinds nothing and so owes nothing",
          float((cb.get("mill_acc") or {}).get("ground") or 0.0) == 0.0, str(cb.get("mill_acc")))

    fort = "mu_fort_a"
    store0 = float(ca["stock"]["grain_sack"])
    barn0 = float((econ.barn(st, fort)).get("grain_sack") or 0.0)
    got_now = castellans.strike_multure(st, a, fort, "1066-06")
    check("1c the month still running is not yet struck: nothing moves",
          got_now == 0.0 and float(ca["stock"]["grain_sack"]) == store0
          and float((econ.barn(st, fort)).get("grain_sack") or 0.0) == barn0)
    want = round(ground * econ.MULTURE_SHARE, 2)
    check("1d MULTURE_SHARE is a sixteenth", abs(econ.MULTURE_SHARE - 1.0 / 16.0) < 1e-12)
    got = castellans.strike_multure(st, a, fort, "1066-07")
    store1 = float(ca["stock"]["grain_sack"])
    barn1 = float((econ.barn(st, fort)).get("grain_sack") or 0.0)
    check("1e the next month's strike moves exactly 1/16 of the ground grain: the store loses it, the barn gains "
          "it (real goods, nothing conjured)",
          want > 0 and abs(got - want) < 1e-6 and abs((store0 - store1) - want) < 1e-6
          and abs((barn1 - barn0) - want) < 1e-6, f"want {want} got {got} store {store0 - store1} barn {barn1 - barn0}")
    again = castellans.strike_multure(st, a, fort, "1066-07")
    check("1f a replayed month strikes nothing twice",
          again == 0.0 and abs(float(ca["stock"]["grain_sack"]) - store1) < 1e-9)
    idle = castellans.strike_multure(st, b, fort, "1066-07")
    check("1g the idle mill's county pays no multure", idle == 0.0)
    # a short store yields what it holds
    cs = _grind_setup(econ, st, a, june, 6)
    st["last_week"] = -1
    econ_step.week_step(None, st, {}, june.toordinal(), june)
    g2 = float((cs.get("mill_acc") or {}).get("ground") or 0.0)
    cs["stock"]["grain_sack"] = 0.5
    barn2 = float((econ.barn(st, fort)).get("grain_sack") or 0.0)
    got2 = castellans.strike_multure(st, a, fort, "1066-07")
    check("1h a store that has run short yields what it holds, never more (and is left empty)",
          g2 / 16.0 > 0.5 and abs(got2 - 0.5) < 1e-6 and float(cs["stock"]["grain_sack"]) == 0.0
          and abs((float((econ.barn(st, fort)).get("grain_sack") or 0.0)) - barn2 - 0.5) < 1e-6,
          f"ground {g2} got {got2}")
    # a county with no barn keeps its tally and its grain
    cn = _grind_setup(econ, st, a, june, 6)
    st["last_week"] = -1
    econ_step.week_step(None, st, {}, june.toordinal(), june)
    store_n = float(cn["stock"]["grain_sack"])
    none_dest = castellans.strike_multure(st, a, "", "1066-07")
    check("1i a county with no castle barn moves nothing (the grain stays in the store)",
          none_dest == 0.0 and float(cn["stock"]["grain_sack"]) == store_n
          and not (cn.get("mill_acc") or {}).get("struck"))
    # the next month's first grinding rolls the tally over: the new month starts from nothing
    july = datetime.date(1066, 7, 12)
    cn["industries"][0]["worked"] = 6
    cn["stock"]["flour_sack"] = 0.0
    st["last_week"] = -1
    econ_step.week_step(None, st, {}, july.toordinal(), july)
    acc = cn.get("mill_acc") or {}
    check("1j a new month's grinding starts a new tally",
          acc.get("mk") == "1066-07" and 0.0 < float(acc.get("ground") or 0.0) < 2 * ground, str(acc))


def _month_wiring(conn, econ):
    """The month's account strikes the multure with the render in kind: an NPC lord of one county, a closed
    month's grinding on his county's tally, the strike called for his county with his barn and the month's key."""
    from db import castellans, finance_engine as fe
    titles, lieges, demesne = fe._bulk_world(conn)
    pid = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0][0]
    by_h = {}
    for t_ in titles.values():
        if t_["holder"]:
            by_h.setdefault(t_["holder"], []).append(t_)
    single = [(h, v[0]) for h, v in sorted(by_h.items())
              if h != pid and len(v) == 1 and v[0]["tier"] == "Count" and v[0]["id"] in demesne]
    check("4.0 setup: an NPC lord of one county", bool(single))
    if not single:
        return
    lord, lt = single[len(single) // 2]
    lc = demesne[lt["id"]]["county"]
    w_ord, w_date = econ.world_date(conn)
    day = datetime.date(w_date.year + 2, 3, 1)
    prev = (day.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
    est = econ.load(conn)
    econ.ensure_seeded(conn, est, today_ord=w_ord, d=w_date)
    st = fe._load_state(conn)
    c = est["counties"][lc]
    c["stock"]["grain_sack"] = 100000.0
    c["mill_acc"] = {"mk": prev, "ground": 160.0, "struck": ""}
    calls = []
    orig = castellans.strike_multure

    def spy(econ_, cid, dest, month_key):
        got = orig(econ_, cid, dest, month_key)
        calls.append((cid, dest, month_key, got))
        return got
    castellans.strike_multure = spy
    try:
        fe._run_month(conn, day, day.toordinal(), [], st, econ=est)
    finally:
        castellans.strike_multure = orig
    mine = [x for x in calls if x[0] == lc]
    check("4a the month's account strikes the multure for the lord's county, into a barn, under the month's key: "
          "a sixteenth of the 160 sacks ground (10)",
          len(mine) == 1 and mine[0][1] and mine[0][2] == day.strftime("%Y-%m") and abs(mine[0][3] - 10.0) < 1e-6,
          str(calls[:4]))
    check("4b the tally is spent and stamped (a replay of the month strikes nothing)",
          float(c["mill_acc"]["ground"]) == 0.0 and c["mill_acc"]["struck"] == day.strftime("%Y-%m"),
          str(c["mill_acc"]))


def _charter(conn, econ, econ_step, mt, tolls, est0):
    st = copy.deepcopy(est0)
    # find a titled county with a market in the hop table
    w = mt.hop_table(conn)
    cid = next((c for c in sorted(w["market"]) if tolls.county_title(conn, c)), None)
    check("2.0 found a titled county with a market", cid is not None)
    if cid is None:
        return
    title = tolls.county_title(conn, cid)
    other = next((t for t in [r[0] for r in ph.rows(conn, "MATCH (t:TitleNode {tier: 'Count'}) RETURN t.id ORDER BY t.id")]
                  if t != title), None)
    check("2.1 a second Count title to be the seller", other is not None)
    if other is None:
        return
    check("2a an unchartered county takes the plain tenth",
          mt.charter_mult(st, cid) == 1.0 and mt.market_dues(1000, mt.charter_mult(st, cid)) == 100)
    # the week step stamps the flag from the blob: build the charter, run a week
    blob = json.loads(ph.rows(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": cid})[0][0] or "{}")
    blob.setdefault("works", {}).setdefault("built", {})["market_charter"] = {"condition": 100}
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": cid, "b": json.dumps(blob)})
    seen = set()
    econ_step._built_work_counts(conn, seen)
    check("2b the week step's one blob read finds the charter", cid in seen, str(sorted(seen)[:5]))
    june = datetime.date(1066, 6, 14)
    for c in st["counties"].values():
        c["harvest_year"] = june.year
    st["last_week"] = -1
    econ_step.week_step(conn, st, {}, june.toordinal(), june)
    check("2c the county's econ record carries the charter flag, charter_mult is 1.5 and the others' stay 1.0",
          st["counties"][cid].get("charter") == 1 and mt.charter_mult(st, cid) == mt.CHARTER_DUES_MULT == 1.5
          and all(mt.charter_mult(st, c) == 1.0 for c in st["counties"] if c != cid),
          str({c: v.get("charter") for c, v in st["counties"].items() if v.get("charter")}))
    check("2d the dues on a sale of 1000 pence are 150 at the chartered market (a tenth x 1.5)",
          mt.market_dues(1000, mt.charter_mult(st, cid)) == 150)
    dm = mt.dues_mult(conn, {}, title, cid, econ_st=st)
    check("2e dues_mult reads the charter (no trade focus: exactly the charter's 1.5)", abs(dm - 1.5) < 1e-9, str(dm))

    # a real sale into the county's stock: the folk pay, the title takes 15%, the seller the rest
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": other})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": title})
    st["counties"][cid]["folk_d"] = econ.folk_reserve(st, cid) + 200000
    from db import purse

    def snap():
        return (int(st["counties"][cid].get("folk_d") or 0), purse.balance(conn, (purse.TITLE, title), st),
                purse.balance(conn, (purse.TITLE, other), st))
    f0, t0, o0 = snap()
    out = mt.settle_goods(conn, {}, title, [("wool_sack", 10.0, 100)], (purse.TITLE, other),
                          key="multure_probe|charter|1", day_ord=w_ord_of(conn), why="probe sale",
                          mult=dm, d_cid=cid, econ_st=st)
    f1, t1, o1 = snap()
    check("2f the chartered county's sale pays 15% dues to its title, the seller the rest, the folk the whole "
          "price, and the coin only moves between real purses (the sum is unchanged)",
          out["value_d"] == 1000 and out["dues_d"] == 150 and t1 - t0 == 150 and o1 - o0 == 850
          and f0 - f1 == 1000 and (f1 + t1 + o1) == (f0 + t0 + o0),
          f"{out} folk {f0 - f1} title {t1 - t0} seller {o1 - o0}")
    # the same sale at an unchartered market is the tenth
    st["counties"][cid].pop("charter", None)
    dm2 = mt.dues_mult(conn, {}, title, cid, econ_st=st)
    f0, t0, o0 = snap()
    out2 = mt.settle_goods(conn, {}, title, [("wool_sack", 10.0, 100)], (purse.TITLE, other),
                           key="multure_probe|charter|2", day_ord=w_ord_of(conn), why="probe sale",
                           mult=dm2, d_cid=cid, econ_st=st)
    f1, t1, o1 = snap()
    check("2g ... and at the same market without the charter, the plain tenth",
          out2["dues_d"] == 100 and t1 - t0 == 100 and o1 - o0 == 900 and (f1 + t1 + o1) == (f0 + t0 + o0),
          f"{out2}")


def w_ord_of(conn):
    from db import econ
    return econ.world_date(conn)[0]


def _survey():
    from db import finance_policy as fp
    ec_ = {}
    for i, (fd, ring) in enumerate([(1000, 300), (1000, 300), (1000, 300), (1000, 300), (1000, 300)]):
        ec_[f"m{i}"] = {"folk_d": fd, "folk_people": 100, "folk_in_12m": [ring] * 12}
    ec_["rich"] = {"folk_d": 100000, "folk_people": 100, "folk_in_12m": [30000] * 12}
    ec_["poor"] = {"folk_d": 10, "folk_people": 100, "folk_in_12m": [3] * 12}
    bases = {c: 1000.0 for c in ec_}
    refs = fp.survey_refs(ec_, bases)
    rich = fp.survey_step(1.0, "rich", ec_, 1000.0, refs)
    poor = fp.survey_step(1.0, "poor", ec_, 1000.0, refs)
    mid = fp.survey_step(1.0, "m0", ec_, 1000.0, refs)
    check("3a SURVEY_STEP_MAX is 1.5", fp.SURVEY_STEP_MAX == 1.5)
    check("3b a county ten times richer than its assessment steps x1.5",
          rich is not None and abs(rich[0] - 1.5) < 1e-6, str(rich))
    check("3c a county far poorer steps down, to x 1/1.5 at the most",
          poor is not None and abs(poor[0] - round(1.0 / 1.5, 4)) < 1e-4, str(poor))
    check("3d a county at the median barely moves", mid is not None and abs(mid[0] - 1.0) < 0.05, str(mid))
    # the step follows how far off the assessment is: a moderately rich county steps less than the cap
    ec_["some"] = {"folk_d": 1300, "folk_people": 100, "folk_in_12m": [390] * 12}
    bases["some"] = 1000.0
    refs = fp.survey_refs(ec_, bases)
    some = fp.survey_step(1.0, "some", ec_, 1000.0, refs)
    check("3e a county a little richer steps a little (the step follows how far off it is)",
          some is not None and 1.0 < some[0] < 1.5, str(some))
    check("3f the survey intervals are 12 / 24 / 36 months: greedy or harsh, ordinary, just",
          fp.SURVEY_INTERVALS == (12, 24, 36)
          and fp.survey_months({"greed": 80}) == 12 and fp.survey_months({"honour": -60}) == 12
          and fp.survey_months({}) == 24 and fp.survey_months(None) == 24
          and fp.survey_months({"honour": 70, "greed": 0}) == 36, str(fp.SURVEY_INTERVALS))
    # the player's order cooldown follows the shortest interval
    last_ok = fp._survey_status({}, {"survey_last": "1066-01"}, "c", datetime.date(1067, 1, 15).toordinal())
    last_no = fp._survey_status({}, {"survey_last": "1066-01"}, "c", datetime.date(1066, 12, 15).toordinal())
    check("3g the player's order cooldown is the shortest interval (12 months)",
          last_ok["available"] and not last_no["available"] and last_no["reason"] == "cooldown",
          f"{last_ok} {last_no}")
    # the first survey of a county falls inside its first interval (about a year for the ordinary lord)
    firsts = []
    for k in range(40):
        for m in range(1, 25):
            if fp.survey_due(f"cty{k}", 1066 * 12 + m, 24, {}, "x"):
                firsts.append(m)
                break
    check("3h an ordinary lord's counties are first surveyed within two years, about a year on average",
          len(firsts) == 40 and 8 <= sum(firsts) / 40.0 <= 16, str(sum(firsts) / 40.0))


if __name__ == "__main__":
    sys.exit(main())
