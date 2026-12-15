"""NPC ruler levers probe (macro-economy M4; ruler_ai.month / after_commit,
finance_audit.audit_npc, council_engine's `exclude` / mint_replacement).

  A  the pure rules: table_choice (lean in debt, graded restraint, lordly when
     rich), largesse_of, intake_fell
  B  the table in month(): lean after three months of a customary-table loss,
     the three-month hold, the stubborn keep their table, lordly for the rich
  C  works: an indebted ruler starts nothing; the same ruler solvent does
  D  the steward focus: stores for a thin barn / dearth, accounts otherwise,
     held six months
  E  largesse: a rich liege pays his direct vassals 1% of the excess split by
     intake (gold conserved), dust is not paid, the opinion cap is +40 a pair,
     the OPINION_OF bump is an after-commit write
  F  the acute steward review and the yearly audit are TRIGGERED by the right
     things, gated by temper (the rational act, the irrational mostly do not),
     on a cooldown / once a year
  G  after the commit, on the world: an audit that catches a dishonest steward
     dismisses him, records him disgraced, stamps audit_last and seats another
     man (never him); an honest one is cleared; the acute review replaces a
     poor steward, fills a vacant seat, and a vacancy is minted keyed by day
  H  replay: a replayed month changes nothing; a real month on the world runs
     the levers without a skipped step and without a treasury below nothing

Run:  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_levers_probe
"""
import copy
import datetime
import io
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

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

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


EVEN = {"boldness": 0, "compassion": 0, "greed": 0, "honour": 0, "rationality": 0,
        "sociability": 0, "vengefulness": 0, "zeal": 0, "ambition": 0}


def tempers(**kw):
    out = dict(EVEN)
    out.update(kw)
    return out


class _Vals:
    """temperament.values_for patched: chosen tempers for chosen souls."""

    def __init__(self, temperament, table):
        self.t, self.real, self.table = temperament, temperament.values_for, table

    def __enter__(self):
        real, table = self.real, self.table

        def fake(conn, cids):
            out = real(conn, [c for c in cids if c not in table]) if cids else {}
            for c in cids:
                if c in table:
                    out[c] = dict(table[c])
            return out
        self.t.values_for = fake
        return self

    def __exit__(self, *a):
        self.t.values_for = self.real


# ---------------------------------------------------------------------------
# the synthetic month
# ---------------------------------------------------------------------------

TOP, COUNTY = "t_lv_top", "loc_lv_c"
HOLDER = "c_lv_h"


def _title(tid, holder, tier="Count", gold=0, cust=500, wages=400, lights=100):
    return {"id": tid, "name": tid, "tier": tier, "gold": gold, "holder": holder,
            "is_player": False, "military_strength": 0, "_wages": wages,
            "_lights": lights, "_cust": cust, "_heads": 8}


class Sim:
    """A synthetic realm run month by month through ruler_ai.month with the
    state carried across, the way finance_engine carries it."""

    def __init__(self, conn, titles, vals, demesne=None, lieges=None, blobs=None,
                 econ=None, delta=None):
        self.conn, self.titles = conn, titles
        self.vals = vals                        # {holder: tempers}
        self.demesne = demesne if demesne is not None else {
            TOP: {"county": COUNTY, "blob": "{}", "Settlement": 0, "Village": 0}}
        self.lieges = lieges or {}
        self.blobs = blobs if blobs is not None else {COUNTY: {}}
        self.econ = econ if econ is not None else {"counties": {}, "barns": {}}
        self.delta = delta or {}
        self.state = {}
        self.d = datetime.date(1070, 1, 1)
        self.res = None
        self.ctx = None

    def month(self, **over):
        from db import ruler_ai as ra
        from db import temperament
        ctx = {"titles": copy.deepcopy(self.titles), "lieges": self.lieges,
               "demesne": self.demesne,
               "gold_delta": {t: int(self.delta.get(t, 0)) for t in self.titles},
               "county_blobs": copy.deepcopy(self.blobs), "module_stmts": [],
               "state": self.state, "day": self.d, "today_ord": self.d.toordinal()}
        if self.econ is not None:
            ctx["econ"] = copy.deepcopy(self.econ)
        ctx.update(over)
        with _Vals(temperament, self.vals):
            self.res = ra.month(self.conn, ctx)
        self.ctx = ctx
        self.d = (self.d + datetime.timedelta(days=32)).replace(day=1)
        return self.res

    def table(self, tid=TOP):
        return ((self.state.get("policy") or {}).get(tid) or {}).get("table", "customary")

    def focus(self, tid=TOP):
        return ((self.state.get("policy") or {}).get(tid) or {}).get("focus", "accounts")

    def descs(self, kind):
        return [x for x in self.res["descriptors"] if x.get("kind") == kind]


def _debt(state, tid, status, d=1000):
    state.setdefault("npc_debt", {})[tid] = {
        "d": d, "since": 1, "months_short": 2, "status": status, "deserted": 0,
        "bk_months": 0, "bk_since": 0, "paid": 0, "interest": 0, "income": 1000}


# ---------------------------------------------------------------------------
# A. pure
# ---------------------------------------------------------------------------

def section_a():
    print("A. the pure rules")
    from db import ruler_ai as ra
    tc = ra.table_choice
    check("indebted and rational: lean",
          tc(tempers(rationality=20), "indebted", False, 0, 500) == "lean")
    check("bankrupt and even-tempered: lean",
          tc(EVEN, "bankrupt", False, 0, 500) == "lean")
    check("three months of loss, solvent, rational: lean",
          tc(tempers(rationality=10), "solvent", True, 9999, 500) == "lean")
    # graded restraint (10-24): the lag is the months he lets a debt run
    check("restraint lag: 0 sensible, 2 at rationality -40, +2 greedy-and-vain, capped",
          ra.restraint_lag(tempers(rationality=20)) == 0
          and ra.restraint_lag(tempers(rationality=-10)) == 0
          and ra.restraint_lag(tempers(rationality=-40)) == 2
          and ra.restraint_lag(tempers(rationality=40, greed=30, ambition=30)) == 2
          and ra.restraint_lag(tempers(rationality=-100, greed=90, ambition=90))
          == ra.RESTRAINT_LAG_MAX)
    check("irrational and newly in debt keeps his table a while (he sinks)",
          tc(tempers(rationality=-40), "indebted", False, 0, 500) == "customary"
          and tc(tempers(rationality=-40), "indebted", False, 0, 500, "lordly") == "lordly")
    check("...and goes lean once the debt is his lag in months old",
          tc(tempers(rationality=-40), "indebted", False, 0, 500, "lordly",
             debt_months=2) == "lean"
          and tc(tempers(rationality=-40), "indebted", False, 0, 500, "lordly",
                 debt_months=1) == "lordly")
    check("greedy AND ambitious in debt is slow too; greedy alone goes lean at once",
          tc(tempers(rationality=40, greed=30, ambition=30), "indebted", False, 0, 500)
          == "customary"
          and tc(tempers(rationality=40, greed=30), "indebted", False, 0, 500) == "lean")
    check("in receivership the creditors cut the board, whoever he is",
          tc(tempers(rationality=-90, greed=90, ambition=90), "bankrupt", False, 0, 500,
             "lordly") == "lean")
    check("rich (13 months) and greedy: lordly",
          tc(tempers(greed=30), "solvent", False, 13 * 500 + 1, 500) == "lordly")
    check("rich (13 months) but placid: customary",
          tc(EVEN, "solvent", False, 13 * 500 + 1, 500) == "customary")
    check("very rich (37 months): lordly for anyone",
          tc(EVEN, "solvent", False, 37 * 500, 500) == "lordly")
    # the lag thins the chest a lordly ruler keeps
    check("a lag of 2 keeps a lordly table to the last penny; lag 1 down to half the "
          "vain floor; a merely vain one steps back at LORDLY_KEEP_MONTHS",
          tc(tempers(rationality=-40), "solvent", False, 1, 500, "lordly") == "lordly"
          and tc(tempers(greed=30, rationality=-20), "solvent", False, 501, 500,
                 "lordly") == "lordly"
          and tc(tempers(greed=30, rationality=-20), "solvent", False, 499, 500,
                 "lordly") == "customary"
          and tc(tempers(greed=30), "solvent", False, 1, 500, "lordly") == "customary")
    # hysteresis (10-24 sim): vanity keeps the lordly table down to a thin chest
    check("a vain lordly ruler keeps his table down to LORDLY_KEEP_MONTHS",
          tc(tempers(greed=30), "solvent", False, (ra.LORDLY_KEEP_MONTHS + 1) * 500, 500,
             "lordly") == "lordly"
          and tc(tempers(greed=30), "solvent", False, ra.LORDLY_KEEP_MONTHS * 500, 500,
                 "lordly") == "customary")
    check("a prudent lordly ruler steps back under LORDLY_RICH_MONTHS",
          tc(EVEN, "solvent", False, (ra.LORDLY_RICH_MONTHS - 1) * 500, 500,
             "lordly") == "customary"
          and tc(EVEN, "solvent", False, (ra.LORDLY_RICH_MONTHS + 1) * 500, 500,
                 "lordly") == "lordly")
    check("12 months exactly is not over 12",
          tc(tempers(greed=90), "solvent", False, 12 * 500, 500) == "customary")
    check("no customary bill known: never lordly",
          tc(tempers(greed=90), "solvent", False, 10 ** 9, 0) == "customary")
    # tuning 2: the folk's wants pull the ruler's building
    e_w = {"counties": {"cw": {"gm_hist": {"timber_load": 0, "salt_sack": 0xF, "cloth_bolt": 0xF,
                                           "tools_crate": 0}, "wm_hist": {}}}}
    check("a work making a staple the county goes without counts (timber, tools via the mine); "
          "one making a staple it has does not",
          ra._makes_unmet_want(e_w, "cw", "ind:woodcutter")
          and ra._makes_unmet_want(e_w, "cw", "mine_works")
          and not ra._makes_unmet_want(e_w, "cw", "ind:weaver")
          and not ra._makes_unmet_want(e_w, "nowhere", "ind:woodcutter"))
    lg = ra.largesse_of
    check("largesse: nothing at 24 months, 1% of the excess above",
          lg(24 * 500, 500) == 0 and lg(24 * 500 + 100_000, 500) == 1000)
    check("largesse dust is not paid", lg(24 * 500 + 1000, 500) == 0)
    hist_fall = [100] * 12 + [70] * 12
    check("intake fell 30% year on year: audit cause",
          ra.intake_fell(hist_fall) and not ra.intake_fell([100] * 24)
          and not ra.intake_fell([100] * 12 + [85] * 12) and not ra.intake_fell([100] * 5))


# ---------------------------------------------------------------------------
# B. the table
# ---------------------------------------------------------------------------

def section_b(conn):
    print("B. the table in month()")
    titles = {TOP: _title(TOP, HOLDER, gold=1000)}
    # B1 three months of a customary-table loss -> lean, on the third
    sim = Sim(conn, titles, {HOLDER: tempers(rationality=30)}, delta={TOP: -300})
    seen = []
    for _ in range(4):
        sim.month()
        seen.append(sim.table())
    check("a customary-table loss for three months running turns the table lean "
          "(on the third month, not before)", seen[:2] == ["customary"] * 2 and seen[2] == "lean",
          str(seen))
    ch = [e for e in sim.state.get("npc_ai_log", []) if e["kind"] == "table"]
    check("the change is logged for the sim", len(ch) == 1 and ch[0]["to"] == "lean"
          and ch[0]["top"] == TOP and ch[0]["ruler"] == HOLDER, str(ch))

    # B2 the hold: three months between changes
    sim2 = Sim(conn, titles, {HOLDER: tempers(rationality=30)})
    _debt(sim2.state, TOP, "indebted")
    sim2.month()
    check("indebted and rational: lean at once", sim2.table() == "lean", sim2.table())
    sim2.state["npc_debt"].clear()
    sim2.titles = {TOP: _title(TOP, HOLDER, gold=40 * 500)}
    got = []
    for _ in range(4):
        sim2.month()
        got.append(sim2.table())
    check("debt cleared and rich, but the table holds three months from the change",
          got[0] == "lean" and got[1] == "lean" and got[2] == "lordly", str(got))

    # B3 the stubborn sink
    sim3 = Sim(conn, titles, {HOLDER: tempers(rationality=-40)})
    _debt(sim3.state, TOP, "bankrupt")
    for _ in range(3):
        sim3.month()
    check("an irrational ruler in receivership: the creditors cut his board",
          sim3.table() == "lean", sim3.table())
    sim4 = Sim(conn, titles, {HOLDER: tempers(rationality=30, greed=40, ambition=40)})
    _debt(sim4.state, TOP, "indebted")
    sim4.state["npc_debt"][TOP]["since"] = sim4.d.toordinal()   # a debt of this month
    sim4.month()
    check("nor does the greedy and vain while the debt is new", sim4.table() == "customary",
          sim4.table())

    # B4 lordly
    sim5 = Sim(conn, {TOP: _title(TOP, HOLDER, gold=13 * 500 + 1)},
               {HOLDER: tempers(ambition=30)})
    sim5.month()
    sim6 = Sim(conn, {TOP: _title(TOP, HOLDER, gold=13 * 500 + 1)}, {HOLDER: tempers()})
    sim6.month()
    sim7 = Sim(conn, {TOP: _title(TOP, HOLDER, gold=40 * 500)}, {HOLDER: tempers()})
    sim7.month()
    check("12+ months in the chest and an ambitious temper: lordly; a placid one: "
          "customary; 36+ months: lordly for anyone",
          sim5.table() == "lordly" and sim6.table() == "customary"
          and sim7.table() == "lordly",
          f"{sim5.table()} {sim6.table()} {sim7.table()}")

    # B5 the key B1's bill reads
    from db import finance_engine as fe
    wages, lit, cust, table = fe._npc_household(
        sim7.state, titles[TOP], None, 1000, 0, 200)
    check("the bill reads the very key month() wrote (lordly bills 1.5x)",
          table == "lordly" and wages == 1500 and lit == 300 and cust == 1200,
          str((wages, lit, cust, table)))


# ---------------------------------------------------------------------------
# C. no works while indebted
# ---------------------------------------------------------------------------

def _real_ctx(conn, d):
    from db import finance_engine as fe
    from db import finance_sweep as fsw
    titles, lieges, demesne = fe._bulk_world(conn)
    blobs = {}
    for tid, drow in demesne.items():
        if drow.get("county"):
            blobs[drow["county"]] = fsw._blob(drow)
    by_holder = {}
    for t in sorted(titles.values(), key=lambda t: t["id"]):
        if t["holder"]:
            by_holder.setdefault(t["holder"], []).append(t)
    for holder, held in by_holder.items():
        top = max(held, key=lambda t: (fe._TIER_ORDER.get(t["tier"], 0), t["id"]))
        tier_n = fe.fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        wages, _h = fe._wage_quota(tier_n)
        top["_wages"] = wages
        top["_lights"] = fe.fm.lighting_cost(tier_n, d.month)
        top["_cust"] = wages + top["_lights"]
    return {"titles": titles, "lieges": lieges, "demesne": demesne,
            "gold_delta": {tid: 0 for tid in titles}, "county_blobs": blobs,
            "module_stmts": [], "day": d, "today_ord": d.toordinal()}, by_holder


def section_c(conn):
    print("C. no new works while indebted")
    from db import finance_works as fw
    from db import ruler_ai as ra
    from db import temperament
    d = datetime.date(1070, 3, 1)
    ctx0, by_holder = _real_ctx(conn, d)
    pick = None
    for holder in sorted(by_holder):
        held = by_holder[holder]
        if any(t.get("is_player") for t in held):
            continue
        for t in held:
            drow = ctx0["demesne"].get(t["id"])
            if t["tier"] == "Count" and drow and drow.get("county") \
                    and fw._seat_fort_of(conn, drow["county"]):
                pick = (holder, t["id"], max(
                    held, key=lambda x: (ra._TIER_ORDER.get(x["tier"], 0), x["id"]))["id"])
                break
        if pick:
            break
    if not pick:
        check("an NPC ruler with a fort county (SKIP: none)", True)
        return
    holder, ctid, top = pick
    real_wtb = ra.wants_to_build
    ra.wants_to_build = lambda tid, mkey, vals: True       # the roll is not under test
    try:
        out = {}
        for name, status in (("solvent", None), ("indebted", "indebted"),
                             ("bankrupt", "bankrupt")):
            state = {}
            if status:
                _debt(state, top, status)
            ctx, _bh = _real_ctx(conn, d)
            ctx["state"] = state
            for tt in ctx["titles"].values():
                tt["military_strength"] = 0
            ctx["titles"][top]["gold"] = 10_000_000
            with _Vals(temperament, {holder: tempers(greed=40, rationality=40)}):
                res = ra.month(conn, ctx)
            out[name] = [s for s in res["starts"] if s["top"] == top]
        print(f"    starts: { {k: len(v) for k, v in out.items()} }")
        check("the control ruler (solvent, rich) starts a work",
              len(out["solvent"]) == 1, str(out["solvent"]))
        check("the same ruler indebted starts nothing", not out["indebted"],
              str(out["indebted"]))
        check("bankrupt: nothing either", not out["bankrupt"], str(out["bankrupt"]))
    finally:
        ra.wants_to_build = real_wtb


# ---------------------------------------------------------------------------
# D. the steward focus
# ---------------------------------------------------------------------------

def section_d(conn):
    print("D. the steward focus")
    from db import econ_catalog as ec
    titles = {TOP: _title(TOP, HOLDER, gold=5000)}
    vals = {HOLDER: tempers(greed=40, compassion=-30, rationality=-10)}   # no dearth edict
    seat = "fort_lv_seat"
    conn.__dict__["_sov_title_seats"] = {TOP: seat}
    try:
        fed = {"counties": {COUNTY: {}}, "barns": {seat: {"grain_sack": 500.0}}}
        sim = Sim(conn, titles, vals, econ=fed)
        sim.month()
        check("a well-stocked barn and no dearth: accounts (no change written)",
              sim.focus() == "accounts" and not [e for e in sim.state.get("npc_ai_log", [])
                                                 if e["kind"] == "focus"])
        thin = Sim(conn, titles, vals, econ={"counties": {COUNTY: {}}, "barns": {seat: {}}})
        thin.month()
        check("a bare seat barn: stores", thin.focus() == "stores", thin.focus())
        e = [x for x in thin.state["npc_ai_log"] if x["kind"] == "focus"]
        check("and it is logged", len(e) == 1 and e[0]["to"] == "stores", str(e))
        # hold: stock the barn; six months before he may change back
        thin.econ = fed
        seq = []
        for _ in range(7):
            thin.month()
            seq.append(thin.focus())
        check("held six months, then back to accounts",
              seq[:5] == ["stores"] * 5 and seq[5] == "accounts", str(seq))
        # dearth in two of six months
        dm = Sim(conn, titles, vals, econ=fed)
        flip = []
        for i in range(4):
            dm.econ = copy.deepcopy(fed)
            if i in (1, 2):
                dm.econ["counties"][COUNTY]["band"] = ec.BAND_DEARTH
            dm.month()
            flip.append(dm.focus())
        check("a held county in dearth in two of the last six months: stores",
              flip[0] == "accounts" and flip[1] == "accounts" and flip[2] == "stores",
              str(flip))
    finally:
        conn.__dict__.pop("_sov_title_seats", None)


# ---------------------------------------------------------------------------
# E. largesse
# ---------------------------------------------------------------------------

def _chain(conn, king_gold, vals_k=None):
    """A duke (K) with two counts (V1, V2) sworn to his duchy."""
    titles = {"t_lv_duchy": _title("t_lv_duchy", "c_lv_k", tier="Duke",
                                   gold=king_gold, cust=1000, wages=800, lights=200),
              "t_lv_v1": _title("t_lv_v1", "c_lv_v1", gold=100, cust=0, wages=0, lights=0),
              "t_lv_v2": _title("t_lv_v2", "c_lv_v2", gold=100, cust=0, wages=0, lights=0)}
    dem = {"t_lv_v1": {"county": "loc_lv_1", "blob": "{}", "Settlement": 0, "Village": 0},
           "t_lv_v2": {"county": "loc_lv_2", "blob": "{}", "Settlement": 0, "Village": 0}}
    vals = {"c_lv_k": vals_k or tempers(), "c_lv_v1": tempers(), "c_lv_v2": tempers()}
    sim = Sim(conn, titles, vals, demesne=dem,
              lieges={"t_lv_v1": "t_lv_duchy", "t_lv_v2": "t_lv_duchy"},
              blobs={"loc_lv_1": {}, "loc_lv_2": {}},
              delta={"t_lv_v1": 0, "t_lv_v2": 0, "t_lv_duchy": 0})
    return sim


def section_e(conn):
    print("E. largesse")
    from db import ruler_ai as ra
    rich = 24 * 1000 + 1_000_000                    # excess 1,000,000 -> 10,000 given
    sim = _chain(conn, rich)
    sim.delta = {"t_lv_v1": 3000, "t_lv_v2": 1000, "t_lv_duchy": 0}   # intake 3:1 (+ the bills)
    before = sum(sim.delta.values())
    sim.month()
    gd = sim.ctx["gold_delta"]
    paid = -gd["t_lv_duchy"]
    check("the rich liege paid 1% of the excess", paid == 10_000, str(gd))
    check("gold is conserved (a transfer, nothing minted or burned)",
          sum(gd.values()) == before, str((sum(gd.values()), before)))
    got1, got2 = gd["t_lv_v1"] - 3000, gd["t_lv_v2"] - 1000
    check("split by the vassals' intake (equal households: the 3:1 intake)",
          got1 + got2 == paid and got1 == 7_500 and got2 == 2_500, f"{got1} {got2}")
    ops = sim.descs("largesse_op")
    check("each recipient's ruler gets an opinion descriptor for the giver",
          sorted((x["frm"], x["to"]) for x in ops)
          == [("c_lv_v1", "c_lv_k"), ("c_lv_v2", "c_lv_k")], str(ops))
    check("the pair counters are kept in state",
          sim.state["largesse_op"] == {"c_lv_v1>c_lv_k": 1, "c_lv_v2>c_lv_k": 1})
    log = [e for e in sim.state["npc_ai_log"] if e["kind"] == "largesse"]
    check("largesse is logged once", len(log) == 1 and log[0]["paid"] == 10_000
          and log[0]["vassals"] == 2, str(log))

    sim2 = _chain(conn, 24 * 1000 + 500)
    sim2.month()
    check("a liege barely over the line pays nothing (dust)",
          sim2.ctx["gold_delta"]["t_lv_duchy"] == 0 and not sim2.descs("largesse_op"))

    sim3 = _chain(conn, rich)
    sim3.state["largesse_op"] = {"c_lv_v1>c_lv_k": 40, "c_lv_v2>c_lv_k": 39}
    sim3.month()
    ops = sim3.descs("largesse_op")
    check("the opinion cap: +40 a pair over all time (v1 is full, v2 gets its last)",
          [(x["frm"]) for x in ops] == ["c_lv_v2"]
          and sim3.state["largesse_op"] == {"c_lv_v1>c_lv_k": 40, "c_lv_v2>c_lv_k": 40}
          and -sim3.ctx["gold_delta"]["t_lv_duchy"] == 10_000,
          str((ops, sim3.state["largesse_op"])))

    sim4 = _chain(conn, rich)
    sim4.titles["t_lv_v2"]["holder"] = "c_lv_k"            # his own count: one purse
    sim4.month()
    check("a count he holds himself is no vassal (one purse): only v1 is paid",
          [x["frm"] for x in sim4.descs("largesse_op")] == ["c_lv_v1"],
          str(sim4.descs("largesse_op")))

    # the opinion write itself, after the commit
    a, b = [r[0] for r in ph.rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 2")]
    ra.largesse_opinions(conn, [{"kind": "largesse_op", "frm": a, "to": b}])
    ra.largesse_opinions(conn, [{"kind": "largesse_op", "frm": a, "to": b}])
    op = _one(conn, "MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
                    "RETURN o.score", {"a": a, "b": b})
    check("the opinion bump is a graph write: the edge exists after two calls",
          op is not None, str(op))
    ra.largesse_opinions(conn, [{"kind": "largesse_op", "frm": a, "to": b}])
    op2 = _one(conn, "MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
                     "RETURN o.score", {"a": a, "b": b})
    check("three calls, three points", op2 is not None and op is not None
          and int(op2[0]) == int(op[0]) + 1, f"{op} {op2}")


# ---------------------------------------------------------------------------
# F. triggers and gates
# ---------------------------------------------------------------------------

def _blob(c):
    return {COUNTY: {"corruption": c}}


def section_f(conn):
    print("F. acute review and audit triggers")
    titles = {TOP: _title(TOP, HOLDER, gold=5000)}
    ra_vals = {HOLDER: tempers(rationality=80)}

    # F1 what triggers an acute review
    why = {}
    for name, kw in (("quiet", dict(blobs=_blob(10))),
                     ("graft", dict(blobs=_blob(60)))):
        s = Sim(conn, titles, ra_vals, **kw)
        for _ in range(12):
            s.month()
            if s.descs("acute_review"):
                why[name] = s.descs("acute_review")[0]["why"]
                break
    check("a quiet county sets no acute review; graft >= 50 does",
          "quiet" not in why and why.get("graft") == "corruption", str(why))
    s = Sim(conn, titles, ra_vals, blobs=_blob(10))
    _debt(s.state, TOP, "bankrupt")
    for _ in range(12):
        s.month()
        if s.descs("acute_review"):
            break
    check("a bankrupt realm does", s.descs("acute_review")
          and s.descs("acute_review")[0]["why"] == "bankrupt")
    s = Sim(conn, titles, ra_vals, blobs=_blob(10))
    for _ in range(12):
        s.state.setdefault("unrest", {})[TOP] = 75
        s.month()
        if s.descs("acute_review"):
            break
    check("three months of unrest >= 60 does",
          s.descs("acute_review") and s.descs("acute_review")[0]["why"] == "unrest",
          str(s.res))

    # F2 the gate and the cooldown
    s = Sim(conn, titles, ra_vals, blobs=_blob(70))
    fired = []
    for i in range(18):
        s.month()
        if s.descs("acute_review"):
            fired.append(i)
    gaps = [b - a for a, b in zip(fired, fired[1:])]
    check("a rational ruler acts, and never twice within three months",
          len(fired) >= 2 and all(g >= 3 for g in gaps), f"{fired}")
    check("the cooldown is kept per ruler in state['council_review_last']",
          HOLDER in (s.state.get("council_review_last") or {}))

    def count_fires(rationality, n=60):
        hits = 0
        for k in range(n):
            h = f"c_lv_gate{k}"
            ttl = {TOP: _title(TOP, h, gold=5000)}
            ss = Sim(conn, ttl, {h: tempers(rationality=rationality)}, blobs=_blob(70))
            ss.month()
            hits += 1 if ss.descs("acute_review") else 0
        return hits
    hi, lo = count_fires(100), count_fires(-100)
    print(f"    acute gate over 60 rulers: rationality +100 -> {hi}, -100 -> {lo}")
    check("temper decides who reacts: the rational (gate 0.8) act far more than "
          "the irrational (0.05) - and some of both kinds do not",
          hi > lo + 20 and hi < 60 and lo < 15, f"{hi} vs {lo}")

    # F3 the yearly audit
    def audit_fires(vals, c, n_months=12):
        s = Sim(conn, titles, {HOLDER: vals}, blobs=_blob(c))
        n, descs = 0, []
        for _ in range(n_months):
            s.month()
            n += len(s.descs("npc_audit"))
            descs += s.descs("npc_audit")
        return n, descs
    n, descs = audit_fires(tempers(rationality=30), 45)
    check("a rational ruler whose county is 45 corrupt audits - once in the year",
          n == 1, str(n))
    check("the audit names the county title and the cause",
          descs and descs[0]["county"] == TOP and descs[0]["why"] == "corruption",
          str(descs))
    n24, _ = audit_fires(tempers(rationality=30), 45, n_months=24)
    check("and once more the next year", n24 == 2, str(n24))
    n_low, _ = audit_fires(tempers(rationality=30), 20)
    check("a clean county is not audited", n_low == 0, str(n_low))
    n_irr, _ = audit_fires(tempers(rationality=-30, honour=0), 45)
    check("an irrational unjust ruler does not audit", n_irr == 0, str(n_irr))
    n_just, _ = audit_fires(tempers(rationality=-30, honour=40), 45)
    check("a just one does, whatever his reason", n_just == 1, str(n_just))


# ---------------------------------------------------------------------------
# G. after the commit, on the world
# ---------------------------------------------------------------------------

def _rulers_with_stewards(conn, n):
    """[(ruler, steward, count_tid)] - NPC rulers with a seated steward and a
    Count title, distinct stewards."""
    from db import finance_engine as fe
    out, used = [], set()
    for ruler, stew in sorted(fe._council_stewards(conn).items()):
        if stew in used or stew == ruler:
            continue
        if _one(conn, "MATCH (c:Character {id: $c}) WHERE 'Player' IN c.roles RETURN c.id",
                {"c": ruler}):
            continue
        t = _one(conn, "MATCH (h:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode "
                       "{tier: 'Count'}) RETURN t.id ORDER BY t.id", {"h": ruler})
        if not t:
            continue
        used.add(stew)
        out.append((ruler, stew, t[0]))
        if len(out) >= n:
            break
    return out


def section_g(conn):
    print("G. after the commit (the world)")
    from db import council_engine as ce
    from db import finance_audit as fa
    from db import officer_missions as om
    from db import ruler_ai as ra
    picks = _rulers_with_stewards(conn, 4)
    if len(picks) < 4:
        check("four NPC rulers with a steward (SKIP: fewer)", True)
        return
    day = datetime.date(1070, 6, 1).toordinal()
    real_h01 = fa._h01
    fa._h01 = lambda key: 0.0          # the audit's keyed die always lands: the odds are pinned in finance_audit_probe

    # G1 an honest steward is cleared
    ruler, stew, ctid = picks[0]
    state = {"steward": {ctid: {"cid": stew, "stw": 10, "honest": True, "honest_cid": stew}}}
    n = ra.npc_audits(conn, state, [{"kind": "npc_audit", "ruler": ruler, "top": ctid,
                                     "county": ctid, "why": "corruption"}], day)
    last = (state.get("audit_last") or {}).get(ctid) or {}
    check("an honest steward is cleared: audit_last stamped clean, nobody dismissed",
          last.get("clean") is True and last.get("day") == day and n == 0
          and om.seat_holder(conn, ruler, "steward") == stew
          and not (state.get("disgraced_stewards") or {}), str((last, n)))
    e = [x for x in state["npc_ai_log"] if x["kind"] == "audit"]
    check("and logged cleared", e and e[-1]["outcome"] == "cleared", str(e))

    # G2 a dishonest one is caught, dismissed, disgraced, replaced by another man
    ruler, stew, ctid = picks[1]
    state = {"steward": {ctid: {"cid": stew, "stw": 10, "honest": False, "honest_cid": stew}}}
    n = ra.npc_audits(conn, state, [{"kind": "npc_audit", "ruler": ruler, "top": ctid,
                                     "county": ctid, "why": "corruption"}], day)
    new = om.seat_holder(conn, ruler, "steward")
    last = (state.get("audit_last") or {}).get(ctid) or {}
    check("a dishonest steward is caught: audit_last stamped (not clean, found 1)",
          last.get("clean") is False and last.get("found") == 1 and last.get("day") == day,
          str(last))
    check("he is dismissed from the seat", new != stew, f"{new} vs {stew}")
    check("and recorded as disgraced", stew in (state.get("disgraced_stewards") or {}).get(ruler, []))
    check("the seat is refilled by another man at once (never the thief)",
          bool(new) and new != stew and n == 1, f"{new} n={n}")
    e = [x for x in state["npc_ai_log"] if x["kind"] == "audit"]
    check("logged as dismissed", e and e[-1]["outcome"] == "dismissed"
          and e[-1]["steward"] == stew, str(e))
    cands = ce.appoint_candidates(conn, ruler, "steward", day=day, state=state, cap=10 ** 6,
                                  exclude=set(state["disgraced_stewards"][ruler]))["candidates"]
    check("the disgraced man is not a candidate", stew not in [c["cid"] for c in cands])
    fa._h01 = real_h01

    # G3 the audit with nothing to audit: the lord keeps his own books
    ruler3 = picks[2][0]
    state = {"steward": {"t_none": {"cid": ruler3, "stw": 8}}}
    ra.npc_audits(conn, state, [{"kind": "npc_audit", "ruler": ruler3, "top": "t_none",
                                 "county": "t_none", "why": "render"}], day)
    check("a lord who is his own steward has no one to audit (no stamp)",
          not state.get("audit_last"), str(state.get("audit_last")))

    # G4 an acute review replaces a poor steward for a clearly better man
    ruler, stew, ctid = picks[2]
    cands = [c for c in ce.appoint_candidates(conn, ruler, "steward", day=day, state={},
                                              cap=10 ** 6)["candidates"]
             if not c.get("why_not") and not c.get("swap")]
    if not cands:
        check("a candidate at court for the acute review (SKIP: none)", True)
    else:
        better = cands[0]["cid"]
        conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 3", {"c": stew})
        conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 18", {"c": better})
        state = {"council_review_last": {ruler: 5}}
        made = ra.acute_reviews(conn, state, [{"kind": "acute_review", "ruler": ruler,
                                               "top": ctid, "why": "corruption"}],
                                day, budget=6)
        check("the acute review replaces the steward with the better man",
              made == 1 and om.seat_holder(conn, ruler, "steward") == better,
              f"{made} {om.seat_holder(conn, ruler, 'steward')} vs {better}")
        e = [x for x in state["npc_ai_log"] if x["kind"] == "acute_review"]
        check("logged replaced", e and e[-1]["outcome"] == "replaced", str(e))
        # a candidate only one point better is not worth a dismissal
        cands2 = [c for c in ce.appoint_candidates(conn, ruler, "steward", day=day, state={},
                                                   cap=10 ** 6)["candidates"]
                  if not c.get("why_not") and not c.get("swap")]
        if cands2:
            conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 10", {"c": better})
            for c2 in cands2:
                conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 11",
                             {"c": c2["cid"]})
            state = {}
            made = ra.acute_reviews(conn, state, [{"kind": "acute_review", "ruler": ruler,
                                                   "top": ctid, "why": "unrest"}],
                                    day, budget=6)
            e = [x for x in state["npc_ai_log"] if x["kind"] == "acute_review"]
            check("a steward only one point worse is kept (the gap is 2)",
                  made == 0 and e and e[-1]["outcome"] == "kept", str(e))
        # no budget: nothing happens and the cooldown is handed back
        state = {"council_review_last": {ruler: 99}}
        made = ra.acute_reviews(conn, state, [{"kind": "acute_review", "ruler": ruler,
                                               "top": ctid, "why": "unrest"}],
                                day, budget=0)
        check("with no swaps left in the month he waits (and keeps no cooldown)",
              made == 0 and ruler not in state["council_review_last"], str(state))

    # G5 a vacant seat is filled - never by the disgraced, and a mint is keyed by day
    ruler, stew, ctid = picks[3]
    ce._strip_seat(conn, ruler, "steward", stew)
    check("(the seat is vacant)", om.seat_holder(conn, ruler, "steward") == "")
    state = {"disgraced_stewards": {ruler: [stew]}}
    made = ra.acute_reviews(conn, state, [{"kind": "acute_review", "ruler": ruler,
                                           "top": ctid, "why": "bankrupt"}], day, budget=6)
    got = om.seat_holder(conn, ruler, "steward")
    check("a vacant steward seat is filled", made == 1 and got and got != stew,
          f"{made} {got}")
    e = [x for x in state["npc_ai_log"] if x["kind"] == "acute_review"]
    check("logged as a vacancy filled", e and e[-1]["outcome"].startswith("vacant_")
          and e[-1]["outcome"] != "vacant_none", str(e))
    # the keyed mint: same day -> same man (replay); another day -> another man
    m1 = ce.mint_replacement(conn, ruler, "steward", salt="d1", day=day)
    m2 = ce.mint_replacement(conn, ruler, "steward", salt="d1", day=day)
    m3 = ce.mint_replacement(conn, ruler, "steward", salt="d2", day=day)
    check("mint_replacement is replayable by its salt and new for a new one",
          m1 and m1 == m2 and m3 and m3 != m1, f"{m1} {m2} {m3}")
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.council_of, c.roles, c.dob",
               {"c": m1})
    check("the minted officer is sworn to the ruler, a Steward, dated by the day passed",
          row and row[0] == ruler and "Steward" in (row[1] or [])
          and row[2].year <= datetime.date.fromordinal(day).year, str(row))
    check("mint_replacement refuses a seat that is not a lay seat",
          ce.mint_replacement(conn, ruler, "chaplain", salt="x", day=day) is None)


# ---------------------------------------------------------------------------
# H. replay + a real month
# ---------------------------------------------------------------------------

def section_h(conn):
    print("H. replay and a real month")
    from db import finance_engine as fe
    titles = {TOP: _title(TOP, HOLDER, gold=40 * 500)}
    sim = Sim(conn, titles, {HOLDER: tempers(rationality=30, greed=30)}, blobs=_blob(70))
    sim.month()
    snap = copy.deepcopy(sim.state)
    sim.d = datetime.date(1070, 1, 1)          # the same month again
    r2 = sim.month()
    check("a replayed month changes nothing (state, log, descriptors)",
          sim.state == snap and not r2["descriptors"], "")

    cur = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    cur_d = cur[0].date() if hasattr(cur[0], "date") else cur[0]
    start = cur_d.toordinal()
    buf = io.StringIO()
    with redirect_stdout(buf):
        fe.daily_pass(conn, start, [])
        fe.daily_pass(conn, start + 100, [])      # three-plus months
    out = buf.getvalue()
    bad = [ln for ln in out.splitlines()
           if ("[ruler_ai]" in ln and "skipped" in ln)
           or "ruler AI month skipped" in ln or "ruler AI after-commit skipped" in ln
           or "ruler AI clamp skipped" in ln]
    check("a real quarter on the world runs every lever without a skipped step",
          not bad, "; ".join(bad[:3]))
    st = fe._load_state(conn)
    check("the ruler AI judged the months", bool((st.get("ruler_ai") or {}).get("last_month")))
    log = st.get("npc_ai_log") or []
    kinds = {}
    for e in log:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    print(f"    npc_ai_log after a quarter: {kinds}; policy entries "
          f"{len(st.get('policy') or {})}")
    for kind, keys in (("table", ("to", "status", "net_neg")),
                       ("acute_review", ("why", "outcome")), ("audit", ("why", "outcome")),
                       ("focus", ("to", "thin"))):
        tally = {}
        for e in log:
            if e["kind"] == kind:
                k = tuple(str(e.get(x)) for x in keys)
                tally[k] = tally.get(k, 0) + 1
        print(f"      {kind} {keys}: {tally}")
    check("the decision log is a capped list of dated, kinded entries",
          isinstance(log, list) and len(log) <= 300
          and all("day" in e and "kind" in e for e in log))
    neg = ph.rows(conn, "MATCH (t:TitleNode) OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
                        "WITH t, h WHERE t.gold < 0 AND (h IS NULL OR NOT 'Player' IN h.roles) "
                        "RETURN t.id, t.gold")
    check("no NPC treasury is below nothing", not neg, str(neg[:3]))


def main():
    work = tempfile.mkdtemp(prefix="npc_levers_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        section_a()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "npc_levers_probe"))
            ph.assert_single_identity()
            from db import finance_engine as fe
            fe.ensure_schema(conn)
            section_b(conn)
            section_c(conn)
            section_d(conn)
            section_e(conn)
            section_f(conn)
            section_g(conn)
            section_h(conn)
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


if __name__ == "__main__":
    sys.exit(main())
