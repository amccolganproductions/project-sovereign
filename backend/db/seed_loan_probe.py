"""Seed-corn loans from the lord's barn (economy plan v2, F2 + R1-R3, commit 6c09e13f) - probe.

Verifies (castellans.county_seed_info / sow_loan / repay_seed_loan / barn_seed_reserve_pd /
seed_loan_terms and the econ_step.week_step hooks):
1. Terms by temperament: compassion >= greed -> free (rate 0, -2 unrest on the Count title);
   greed >= 45 with compassion < 0 -> refuse (nothing lent); else customary 25%. The player's
   counties follow his top title's finance policy "seed_loans" (free / customary / refuse, default
   customary; set in the Stores tab, binding from the next account like barn_sales).
2. A county short of seed at the 1 April sowing borrows exactly the shortfall (bounded by the barn),
   into `sown` (never the eating stock); the barn falls by the same amount; c['seed_loan'] recorded.
3. Idempotent: a second week_step in the same week, and a re-run of the sowing, lend once.
4. Repayment at the next September harvest: principal x (1 + rate) into THE SAME barn, capped at 25% of
   the lump, taken BEFORE seed is set aside; a ruined harvest carries the remainder ONCE; the next
   harvest forgives what is left (-3 unrest); the record is then gone.
5. barn_seed_reserve_pd keeps back max(0, seed_want/2 - seed) per served county whose policy is not
   refuse; 0 for county_info None; castellans.weekly's relief hauls leave it in the barn.
6. Whole chain: a county eats its unsown seed in a winter famine, borrows at 1 April, reaps at
   seed_mult 1.0 - and a refusing lord's county does not.
7. Grain is conserved: a loan creates nothing.

Headless (NO_LLM), deterministic (temperaments, barns, dates, harvest_mult all pinned), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe seed_loan_probe
"""
import copy
import datetime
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

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def near(a, b, tol=0.011):
    return abs(float(a) - float(b)) <= tol


def main():
    work = tempfile.mkdtemp(prefix="seed_loan_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "seed_loan_probe"))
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


FORT = "fort_seedprobe"
CTID = "title_seedprobe"
HOLDER = "lord_seedprobe"


def run(conn):
    from db import castellans as cs, econ, econ_catalog as ec, econ_step
    from db import finance_engine as fe, manpower as mp

    w_ord, w_date = econ.world_date(conn)
    st0 = econ.load(conn)
    econ.ensure_seeded(conn, st0, today_ord=w_ord, d=w_date)
    mp_st0 = mp.load_state(conn)
    mp.ensure_all(conn, mp_st0)

    t_cid = sorted(st0["counties"])[0]
    apr_d = datetime.date(1067, 4, 5)        # the first weekly pass of the spring sowing
    sep_d = datetime.date(1067, 9, 15)       # a September week: the harvest turns
    sep2_d = datetime.date(1068, 9, 15)
    nov_d = datetime.date(1066, 11, 8)
    jan_d = datetime.date(1067, 1, 5)
    GS = "grain_sack"

    def info_for(policy="customary", rate=None, barn=FORT, is_player=False, barn_heads=0):
        if rate is None:
            rate = {"free": 0.0, "customary": cs.SEED_LOAN_RATE, "refuse": None}[policy]
        return {t_cid: {"barn": barn, "barn_heads": barn_heads, "ctid": CTID, "holder": HOLDER,
                        "is_player": is_player, "top_tid": CTID, "policy": policy, "rate": rate}}

    def county_x(seed_want=180.0, seed=0.0, sown=0.0, barn_sacks=500.0, hy=None, when=apr_d,
                 sow_w=None, sow_s=None, band=ec.BAND_ENOUGH, total=200, fields=120, arable=60,
                 older_kids=0):
        """A controlled copy of one county (no industries, empty store) with a barn of its own."""
        st = copy.deepcopy(st0)
        pm = copy.deepcopy(mp_st0)
        c = st["counties"][t_cid]
        p = pm["counties"][t_cid]
        p["total"] = total
        p["jobs"] = {"fields": fields, "crafts": total - fields, "trade": 0, "arms": 0}
        p["arable_fields"] = arable
        # F5: the cohorts the world carries would add mouths (0.6 each) and, from age 7, half a field
        # hand each (econ_step.week_step), so the exact harvest lumps below (1500, 150, 1200 sacks)
        # and the 25 % cap arithmetic they test assume ADULTS ONLY: the fixture county has no
        # children. `older_kids` puts that many children of 7-13 back (the 7b check).
        p["cohorts"] = [0] * mp.COHORT_YEARS
        if older_kids:
            p["cohorts"][mp.CHILD_HAND_FROM] = int(older_kids)
        p["total"] = total + int(older_kids)
        c["industries"] = []
        c["stock"] = {g: 0.0 for g in ec.GOODS}
        c["extra_want"] = {}
        c["granary"] = 0
        c["band"] = band
        c["works_n"] = 0
        c["seed_want"], c["seed"], c["sown"] = seed_want, seed, sown
        c["harvest_year"] = (when.year if hy is None else hy)
        c["sow_winter_year"] = (when.year - 1) if sow_w is None else sow_w
        c["sow_spring_year"] = (when.year - 1) if sow_s is None else sow_s
        c.pop("seed_loan", None)
        st["barns"] = {FORT: ({GS: barn_sacks} if barn_sacks else {})}
        st["last_week"] = -1
        return st, pm, c

    def grain_total(st, c):
        return (float((st["barns"].get(FORT) or {}).get(GS, 0.0))
                + float(c["stock"].get(GS, 0.0)) + float(c.get("seed") or 0.0)
                + float(c.get("sown") or 0.0))

    def barn_of(st):
        return float((st["barns"].get(FORT) or {}).get(GS, 0.0))

    def step(st, pm, when, fin=None, info=None):
        st["last_week"] = -1
        return econ_step.week_step(conn, st, pm["counties"], when.toordinal(), when,
                                   fin_state=fin, county_info=info)

    orig_h = fe.harvest_mult
    fe.harvest_mult = lambda cid, d, xy=None: 1.0
    try:
        # ------------------------------------------------------------------
        # 1. Terms
        # ------------------------------------------------------------------
        def terms(comp, greed, **kw):
            return cs.seed_loan_terms({"compassion": comp, "greed": greed}, **kw)

        check("1a compassion >= greed lends FREE (rate 0): 10/5, 5/5, -10/-20",
              terms(10, 5) == ("free", 0.0) and terms(5, 5) == ("free", 0.0)
              and terms(-10, -20) == ("free", 0.0),
              f"{terms(10, 5)} {terms(5, 5)} {terms(-10, -20)}")
        check("1b greed >= 45 with compassion < 0 REFUSES: -5/45, -1/90",
              terms(-5, 45) == ("refuse", None) and terms(-1, 90) == ("refuse", None),
              f"{terms(-5, 45)} {terms(-1, 90)}")
        check("1c otherwise the customary quarter: 0/50 (compassion not < 0), -5/44 (greed < 45), 10/40",
              terms(0, 50) == ("customary", 0.25) and terms(-5, 44) == ("customary", 0.25)
              and terms(10, 40) == ("customary", 0.25),
              f"{terms(0, 50)} {terms(-5, 44)} {terms(10, 40)}")
        check("1c the customary rate is SEED_LOAN_RATE 0.25 and repay cap SEED_REPAY_CAP 0.25",
              cs.SEED_LOAN_RATE == 0.25 and cs.SEED_REPAY_CAP == 0.25)
        pv = {"compassion": -50, "greed": 90}      # a miser: an NPC would refuse; the player follows his order
        # the player's order is ONE store: the finance policy envelope of his top title (finance_policy
        # "seed_loans", set in the Stores tab like barn_sales)
        pol = lambda order, tid=CTID: {"policy": {tid: {"seed_loans": order}}}
        check("1d player: seed_loans free / customary / refuse follow the standing order",
              cs.seed_loan_terms(pv, True, pol("free"), top_tid=CTID) == ("free", 0.0)
              and cs.seed_loan_terms(pv, True, pol("customary"), top_tid=CTID) == ("customary", 0.25)
              and cs.seed_loan_terms({"compassion": 90, "greed": 0}, True, pol("refuse"), top_tid=CTID)
              == ("refuse", None))
        check("1d player: unset (or junk) defaults to customary regardless of temperament",
              cs.seed_loan_terms(pv, True, {}, top_tid=CTID) == ("customary", 0.25)
              and cs.seed_loan_terms(pv, True, None, top_tid=CTID) == ("customary", 0.25)
              and cs.seed_loan_terms(pv, True, pol("bogus"), top_tid=CTID) == ("customary", 0.25))
        check("1d player: the order binds his own top title only; another title falls to customary",
              cs.seed_loan_terms(pv, True, pol("free"), top_tid=CTID) == ("free", 0.0)
              and cs.seed_loan_terms(pv, True, pol("free"), top_tid="other") == ("customary", 0.25))

        # county_seed_info on a synthetic map: NPC lord by temperament, player lord by fin_state
        titles = {
            "t_a": {"id": "t_a", "tier": "Count", "holder": "npc_gen", "is_player": False},
            "t_b": {"id": "t_b", "tier": "Count", "holder": "npc_mean", "is_player": False},
            "t_c": {"id": "t_c", "tier": "Count", "holder": "npc_mid", "is_player": False},
            "t_p": {"id": "t_p", "tier": "Count", "holder": "plr", "is_player": True},
            "t_q": {"id": "t_q", "tier": "Count", "holder": "plr2", "is_player": True},
        }
        demesne = {k: {"county": "c_" + k[2:]} for k in titles}
        forts = {"c_a": "f_a", "c_b": "f_b", "c_c": "f_c", "c_p": "f_p", "c_q": "f_q"}
        vals = {"npc_gen": {"compassion": 20, "greed": 10}, "npc_mean": {"compassion": -10, "greed": 70},
                "npc_mid": {"compassion": 0, "greed": 30}}
        seats = {"npc_gen": "f_a", "npc_mean": "f_b", "npc_mid": "f_c", "plr": "f_p", "plr2": "f_q"}
        ci_u = cs.county_seed_info(None, fin_state={}, econ={}, titles=titles, demesne=demesne,
                                   county_forts=forts, vals_by_holder=vals, seats_by_holder=seats)
        ci_f = cs.county_seed_info(None, fin_state={"policy": {"t_p": {"seed_loans": "free"}}}, econ={},
                                   titles=titles, demesne=demesne, county_forts=forts, vals_by_holder=vals,
                                   seats_by_holder=seats)
        ci_r = cs.county_seed_info(None, fin_state={"policy": {"t_p": {"seed_loans": "refuse"},
                                                               "t_q": {"seed_loans": "free"}}},
                                   econ={}, titles=titles, demesne=demesne, county_forts=forts,
                                   vals_by_holder=vals, seats_by_holder=seats)
        check("1e county_seed_info: NPC lords by temperament (free / refuse / customary), barn = their castle",
              ci_u["c_a"]["policy"] == "free" and ci_u["c_a"]["rate"] == 0.0 and ci_u["c_a"]["barn"] == "f_a"
              and ci_u["c_b"]["policy"] == "refuse" and ci_u["c_b"]["rate"] is None
              and ci_u["c_c"]["policy"] == "customary" and ci_u["c_c"]["rate"] == 0.25
              and ci_u["c_a"]["ctid"] == "t_a",
              str({k: (v["policy"], v["rate"], v["barn"]) for k, v in sorted(ci_u.items())}))
        check("1e county_seed_info: the player's counties follow his title's policy envelope (default "
              "customary; free; per-title refuse/free)",
              ci_u["c_p"]["policy"] == "customary" and ci_f["c_p"]["policy"] == "free"
              and ci_r["c_p"]["policy"] == "refuse" and ci_r["c_q"]["policy"] == "free"
              and ci_f["c_a"]["policy"] == "free" and ci_u["c_p"]["is_player"] is True,
              f"{ci_u['c_p']['policy']} {ci_f['c_p']['policy']} {ci_r['c_p']['policy']} {ci_r['c_q']['policy']}")

        # ------------------------------------------------------------------
        # 2. A short county borrows exactly the shortfall at the April sowing
        # ------------------------------------------------------------------
        fin = {"unrest": {CTID: 10}}
        st, pm, c = county_x(seed_want=180.0, seed=30.0, barn_sacks=500.0)
        t0 = grain_total(st, c)
        step(st, pm, apr_d, fin, info_for("customary"))
        # spring half = 90; 30 unsown seed sown, shortfall 60
        loan = c.get("seed_loan") or {}
        check("2a April: sown = the whole spring half (90 = 30 own seed + 60 lent), unsown seed 0",
              near(c["sown"], 90.0) and near(c["seed"], 0.0), f"sown={c['sown']} seed={c['seed']}")
        check("2b the loan is exactly the 60-sack shortfall and the barn fell by the same 60 "
              "(500 -> 440, less the week's 0.4% rot)",
              near(loan.get("principal", -1), 60.0) and 437.5 <= barn_of(st) <= 440.0001,
              f"loan={loan} barn={barn_of(st)}")
        check("2c c['seed_loan'] recorded: rate 0.25, the same barn, the Count title, carried 0, a key",
              loan.get("rate") == 0.25 and loan.get("barn") == FORT and loan.get("ctid") == CTID
              and loan.get("carried") == 0 and bool(loan.get("key")) and loan.get("half") == "spring",
              f"loan={loan}")
        check("2d the lent grain went into the ground, never the eating stock (grain stock still 0)",
              near(c["stock"].get(GS, 0.0), 0.0), f"stock={c['stock'].get(GS)}")
        check("2e a customary loan costs no unrest", fin["unrest"][CTID] == 10, f"{fin}")
        t1 = grain_total(st, c)
        check("7a week_step: total grain (barn + store + seed + sown) never rises through the loan "
              "and falls only by the week's rot/eating (<= 3 sacks here)",
              t1 <= t0 + 1e-6 and t0 - t1 <= 3.0, f"before={t0} after={t1}")

        # bounded by the barn
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=25.0)
        step(st, pm, apr_d, {"unrest": {}}, info_for("customary"))
        check("2f the loan is bounded by what the barn holds: 25 sacks in the barn, 90 wanted -> lends ~25",
              near(c["sown"], 25.0, 0.1) and barn_of(st) <= 0.01
              and near((c.get("seed_loan") or {}).get("principal", -1), 25.0, 0.1),
              f"sown={c['sown']} barn={barn_of(st)} loan={c.get('seed_loan')}")
        # the lord's own larder is not lent: only grain above the barn's household reserve goes out
        heads = 10
        res_sacks = cs.reserve_pd(heads) / float(ec.good_food_pd("grain_sack"))
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=res_sacks + 30.0)
        step(st, pm, apr_d, {"unrest": {}}, info_for("customary", barn_heads=heads))
        check("2f2 a barn feeding 10 heads lends only what lies above their twelve weeks: 30 sacks spare -> lends ~30",
              near(c["sown"], 30.0, 0.5) and barn_of(st) >= res_sacks - 0.5,
              f"sown={c['sown']} barn={barn_of(st)} reserve_sacks={res_sacks:.2f}")

        # no shortfall -> no loan
        st, pm, c = county_x(seed_want=180.0, seed=95.0, barn_sacks=500.0)
        step(st, pm, apr_d, {"unrest": {}}, info_for("customary"))
        check("2g a county with its seed in hand borrows nothing and the barn is untouched",
              not c.get("seed_loan") and near(c["sown"], 90.0) and near(c["seed"], 5.0)
              and barn_of(st) > 499.0 - 3.0, f"loan={c.get('seed_loan')} barn={barn_of(st)}")

        # winter half (Nov) then spring half accumulate
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0, when=nov_d,
                             sow_w=1065, sow_s=1065, hy=1066)
        step(st, pm, nov_d, {"unrest": {}}, info_for("customary"))
        p_w = (c.get("seed_loan") or {}).get("principal", -1)
        check("2h the 1 November winter half is lent too: 90 sacks into the ground, half='winter'",
              near(p_w, 90.0) and near(c["sown"], 90.0)
              and (c.get("seed_loan") or {}).get("half") == "winter",
              f"loan={c.get('seed_loan')} sown={c['sown']}")
        c["sow_spring_year"] = 1066
        step(st, pm, datetime.date(1067, 4, 5), {"unrest": {}}, info_for("customary"))
        ln = c.get("seed_loan") or {}
        check("2i the spring half adds to the same record: principal 180, two sowing keys, sown 180",
              near(ln.get("principal", -1), 180.0) and len(ln.get("keys") or []) == 2
              and near(c["sown"], 180.0), f"loan={ln} sown={c['sown']}")

        # ------------------------------------------------------------------
        # 1 (in play). free / refuse through week_step
        # ------------------------------------------------------------------
        fin = {"unrest": {CTID: 10}}
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
        step(st, pm, apr_d, fin, info_for("free"))
        ln = c.get("seed_loan") or {}
        check("1f a free loan: rate 0, principal 90, and the Count title's unrest eases by 2 (10 -> 8)",
              ln.get("rate") == 0.0 and near(ln.get("principal", -1), 90.0) and fin["unrest"][CTID] == 8,
              f"loan={ln} unrest={fin['unrest']}")

        fin = {"unrest": {CTID: 0}}
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
        step(st, pm, apr_d, fin, info_for("free"))
        check("1f unrest never goes below 0 (clamped)", fin["unrest"].get(CTID, 0) == 0, f"{fin}")

        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
        b0 = barn_of(st)
        step(st, pm, apr_d, {"unrest": {CTID: 10}}, info_for("refuse"))
        check("1g a refusing lord lends NOTHING: no record, nothing sown from the barn, barn only rots",
              not c.get("seed_loan") and near(c["sown"], 0.0) and b0 - 3.0 <= barn_of(st) <= b0,
              f"loan={c.get('seed_loan')} sown={c['sown']} barn={barn_of(st)}")
        # the same via the temperament route through county_seed_info
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
        info_mean = cs.county_seed_info(
            None, fin_state={}, econ=st, titles={"t_m": {"id": "t_m", "tier": "Count", "holder": "m",
                                                          "is_player": False}},
            demesne={"t_m": {"county": t_cid}}, county_forts={t_cid: FORT},
            vals_by_holder={"m": {"compassion": -20, "greed": 60}}, seats_by_holder={"m": FORT})
        step(st, pm, apr_d, {}, info_mean)
        check("1g a greedy callous NPC lord (via county_seed_info) refuses end to end",
              info_mean[t_cid]["policy"] == "refuse" and not c.get("seed_loan") and near(c["sown"], 0.0),
              f"{info_mean[t_cid]} loan={c.get('seed_loan')}")

        # ------------------------------------------------------------------
        # 3. Idempotent
        # ------------------------------------------------------------------
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
        info = info_for("customary")
        step(st, pm, apr_d, {}, info)
        b1, p1, s1 = barn_of(st), (c["seed_loan"] or {}).get("principal"), c["sown"]
        st["last_week"] = d_wk = apr_d.toordinal() // 7          # the same week again, guard in place
        econ_step.week_step(conn, st, pm["counties"], apr_d.toordinal(), apr_d, fin_state={},
                            county_info=info)
        check("3a week_step twice in the same week lends once (principal, sown and barn unchanged "
              "bar the guard returning early)",
              near(c["seed_loan"]["principal"], p1) and near(c["sown"], s1) and barn_of(st) == b1,
              f"p={c['seed_loan']['principal']} vs {p1}; barn {barn_of(st)} vs {b1}")
        # defeat the week guard AND the per-half year stamp: only the loan key can stop a second lend
        st["last_week"] = -1
        c["sow_spring_year"] = apr_d.year - 1
        econ_step.week_step(conn, st, pm["counties"], apr_d.toordinal(), apr_d, fin_state={},
                            county_info=info)
        check("3b the sowing replayed with the week guard and year stamp cleared still lends once "
              "(the per-county-per-sowing key): principal 90, sown 90, barn not drawn again",
              near(c["seed_loan"]["principal"], p1) and near(c["sown"], s1)
              and barn_of(st) >= b1 - 3.0 and barn_of(st) <= b1,
              f"p={c['seed_loan']['principal']} sown={c['sown']} barn={barn_of(st)} was {b1}")
        # direct door
        st, pm, c = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
        got1 = cs.sow_loan(conn, st, t_cid, c, "spring", 40.0, apr_d, {}, info)
        got2 = cs.sow_loan(conn, st, t_cid, c, "spring", 40.0, apr_d, {}, info)
        check("3c sow_loan called twice for one sowing: 40 then 0; barn 460",
              near(got1, 40.0) and got2 == 0.0 and near(barn_of(st), 460.0), f"{got1} {got2} {barn_of(st)}")

        # ------------------------------------------------------------------
        # 7. Exact conservation of the loan itself
        # ------------------------------------------------------------------
        st, pm, c = county_x(seed_want=180.0, seed=0.0, sown=7.0, barn_sacks=321.0)
        c["stock"][GS] = 12.0
        before = grain_total(st, c)
        got = cs.sow_loan(conn, st, t_cid, c, "spring", 60.0, apr_d, {}, info)
        c["sown"] = round(c["sown"] + got, 2)               # exactly what _sow does with the return
        check("7b sow_loan moves grain barn -> sown and creates none: barn + store + seed + sown unchanged",
              near(grain_total(st, c), before, 0.005) and near(got, 60.0), f"{before} -> {grain_total(st, c)}")

        # ------------------------------------------------------------------
        # 4. Repayment at the September harvest
        # ------------------------------------------------------------------
        # normal harvest: lump 75 x 20 = 1500 (60 worked + 0.25 x 60 surplus hands), seed_mult 1.0
        LUMP = 75.0 * ec.HARVEST_SACKS_PER_WORKER
        SW_NEW = 60.0 * ec.HARVEST_SACKS_PER_WORKER * ec.SEED_SHARE        # 180

        def loan_rec(principal, rate, carried=0, year=1067):
            return {"key": f"{t_cid}|1067|spring", "keys": [f"{t_cid}|1067|spring"], "principal": principal,
                    "rate": rate, "barn": FORT, "ctid": CTID, "year": year, "half": "spring",
                    "carried": carried}

        st, pm, c = county_x(seed_want=180.0, sown=180.0, barn_sacks=50.0, hy=1066, when=sep_d)
        c["seed_loan"] = loan_rec(100.0, 0.25)
        fin = {"unrest": {CTID: 10}}
        step(st, pm, sep_d, fin, info_for("customary"))
        check("4a repayment: principal x 1.25 = 125 sacks into THE SAME barn (50 -> ~175), loan record gone",
              170.0 <= barn_of(st) <= 175.0001 and not c.get("seed_loan"),
              f"barn={barn_of(st)} loan={c.get('seed_loan')}")
        check("4a the harvest lump was 1500 (full sowing) and nothing is forgiven (unrest 10)",
              near(c["flow"][GS][0], LUMP) and fin["unrest"][CTID] == 10,
              f"made={c['flow'][GS]} unrest={fin}")
        check("4a the folk keep the rest: seed set aside 180 (15% of the 1375 left is 206, capped at "
              "seed_want), store ~ 1375 - 180 less a week's eating",
              near(c["seed"], 180.0) and 1100.0 < c["stock"][GS] < 1195.0,
              f"seed={c['seed']} stock={c['stock'][GS]}")

        # a free loan repays the principal only
        st, pm, c = county_x(seed_want=180.0, sown=180.0, barn_sacks=50.0, hy=1066, when=sep_d)
        c["seed_loan"] = loan_rec(100.0, 0.0)
        step(st, pm, sep_d, {}, info_for("free"))
        check("4b a free loan repays the principal alone (100): barn 50 -> ~150",
              145.0 <= barn_of(st) <= 150.0001 and not c.get("seed_loan"), f"barn={barn_of(st)}")

        # the cap, and BEFORE the seed is set aside (R2)
        st, pm, c = county_x(seed_want=180.0, sown=180.0, barn_sacks=0.0, hy=1066, when=sep_d)
        c["seed_loan"] = loan_rec(2000.0, 0.0)
        step(st, pm, sep_d, {}, info_for("free"))
        cap = LUMP * cs.SEED_REPAY_CAP
        check("4c repayment is capped at 25% of the lump (375 of 1500) into the barn",
              near(barn_of(st), cap, 3.0), f"barn={barn_of(st)} cap={cap}")
        check("4c ... and taken BEFORE the seed is set aside: seed = 15% of (1500 - 375) = 168.75, "
              "not the 180 it would be had the seed been struck off the whole lump",
              near(c["seed"], round((LUMP - cap) * ec.SEED_SHARE, 2)) and c["seed"] < 179.0,
              f"seed={c['seed']}")
        rem = (c.get("seed_loan") or {})
        check("4c the unpaid remainder (2000 - 375 = 1625) carries once: carried 1, rate 0, principal 1625",
              near(rem.get("principal", -1), 1625.0) and rem.get("carried") == 1 and rem.get("rate") == 0.0,
              f"loan={rem}")

        # ruined harvest -> carries ONCE
        fe.harvest_mult = lambda cid, d, xy=None: 0.1
        st, pm, c = county_x(seed_want=180.0, sown=180.0, barn_sacks=10.0, hy=1066, when=sep_d)
        c["seed_loan"] = loan_rec(100.0, 0.25)
        fin = {"unrest": {CTID: 10}}
        step(st, pm, sep_d, fin, info_for("customary"))
        ruined = LUMP * 0.1
        rem = c.get("seed_loan") or {}
        check("4d a ruined harvest (lump 150): 37.5 repaid (the cap), remainder 125 - 37.5 = 87.5 carries "
              "once at rate 0, carried=1, no forgiveness yet",
              near(c["flow"][GS][0], ruined) and 46.0 <= barn_of(st) <= 47.5001
              and near(rem.get("principal", -1), 87.5) and rem.get("carried") == 1
              and rem.get("rate") == 0.0 and fin["unrest"][CTID] == 10,
              f"lump={c['flow'][GS]} barn={barn_of(st)} loan={rem} unrest={fin}")
        # the second harvest, a good one: the carried remainder is paid in full and the record clears
        fe.harvest_mult = lambda cid, d, xy=None: 1.0
        c["sown"], c["seed_want"] = 180.0, 180.0
        c["sow_winter_year"], c["sow_spring_year"] = 1067, 1068
        b_mid = barn_of(st)
        step(st, pm, sep2_d, fin, info_for("customary"))
        check("4e the next harvest repays the carried 87.5 (no new interest) into the same barn and "
              "the record is gone, no forgiveness unrest",
              b_mid + 80.0 <= barn_of(st) <= b_mid + 87.5001 and not c.get("seed_loan")
              and fin["unrest"][CTID] == 10,
              f"barn {b_mid} -> {barn_of(st)} loan={c.get('seed_loan')} unrest={fin}")

        # two ruined harvests in a row: the second forgives what is left, -3 unrest, record gone
        fe.harvest_mult = lambda cid, d, xy=None: 0.1
        st, pm, c = county_x(seed_want=180.0, sown=180.0, barn_sacks=10.0, hy=1066, when=sep_d)
        c["seed_loan"] = loan_rec(100.0, 0.25)
        fin = {"unrest": {CTID: 10}}
        step(st, pm, sep_d, fin, info_for("customary"))
        c["sown"], c["seed_want"] = 180.0, 180.0
        b_mid = barn_of(st)
        step(st, pm, sep2_d, fin, info_for("customary"))
        check("4f a second ruined harvest takes its 25% cap (37.5) of the carried 87.5, FORGIVES the "
              "remaining 50 with -3 unrest (10 -> 7); the loan record is gone",
              not c.get("seed_loan") and fin["unrest"][CTID] == 7
              and b_mid + 36.0 <= barn_of(st) <= b_mid + 37.5001,
              f"barn {b_mid} -> {barn_of(st)} loan={c.get('seed_loan')} unrest={fin}")
        # and it is not chased: a third harvest finds nothing to repay
        c["sown"], c["seed_want"] = 180.0, 180.0
        b_mid = barn_of(st)
        step(st, pm, datetime.date(1069, 9, 15), fin, info_for("customary"))
        check("4g a forgiven loan is not chased: the next harvest adds nothing to the barn "
              "(only rot) and unrest stays 7",
              barn_of(st) <= b_mid and fin["unrest"][CTID] == 7, f"barn {b_mid} -> {barn_of(st)}")
        fe.harvest_mult = lambda cid, d, xy=None: 1.0

        # a harvest with no loan is untouched by the hook (F1's own numbers: seed 15% of the lump)
        st, pm, c = county_x(seed_want=180.0, sown=180.0, barn_sacks=50.0, hy=1066, when=sep_d)
        step(st, pm, sep_d, {}, info_for("customary"))
        check("4h no loan: the barn is untouched by the harvest and the seed is the usual 180",
              barn_of(st) <= 50.0 and near(c["seed"], 180.0), f"barn={barn_of(st)} seed={c['seed']}")

        # ------------------------------------------------------------------
        # 5. The seed reserve
        # ------------------------------------------------------------------
        fpd = float(max(1, ec.good_food_pd(GS)))
        e5 = {"counties": {
            "ca": {"seed_want": 100.0, "seed": 10.0},      # half 50 - 10 = 40
            "cb": {"seed_want": 60.0, "seed": 0.0},        # 30 (refuse: not counted)
            "cc": {"seed_want": 80.0, "seed": 60.0},       # half 40 - 60 < 0 -> 0
            "cd": {"seed_want": 50.0, "seed": 5.0},        # 20 but another barn
            "ce": {"seed_want": 20.0, "seed": 0.0},        # 10
        }, "barns": {}}
        ci5 = {k: {"barn": "B1", "policy": "customary"} for k in ("ca", "cc", "ce")}
        ci5["cb"] = {"barn": "B1", "policy": "refuse"}
        ci5["cd"] = {"barn": "B2", "policy": "free"}
        want5 = int(round((40.0 + 10.0) * fpd))
        check("5a barn_seed_reserve_pd = max(0, seed_want/2 - seed) per served county, refuse and other "
              f"barns excluded: (40 + 0 + 10) sacks x {fpd:g} pd",
              cs.barn_seed_reserve_pd(e5, "B1", ci5) == want5,
              f"got {cs.barn_seed_reserve_pd(e5, 'B1', ci5)} want {want5}")
        check("5b the other barn keeps back only its own county (20 sacks); an unserved barn keeps 0",
              cs.barn_seed_reserve_pd(e5, "B2", ci5) == int(round(20.0 * fpd))
              and cs.barn_seed_reserve_pd(e5, "B3", ci5) == 0)
        check("5c county_info None (or not a dict) -> 0; no barn / empty econ -> 0",
              cs.barn_seed_reserve_pd(e5, "B1", None) == 0 and cs.barn_seed_reserve_pd(e5, "B1") == 0
              and cs.barn_seed_reserve_pd(e5, "", ci5) == 0
              and cs.barn_seed_reserve_pd({"counties": {}}, "B1", ci5) == 0)
        check("5d a free-policy and a customary county both count; flipping 'ca' to refuse drops its 40",
              cs.barn_seed_reserve_pd(e5, "B1", dict(ci5, ca={"barn": "B1", "policy": "refuse"}))
              == int(round(10.0 * fpd)))

        # 5e finance_engine._sell_barns hands the month's county_info to sell_surplus (R3): the barn keeps
        # the counties' spring seed back from the market sale
        def _barn_after_sale(with_info):
            st_s, _pm_s, c_s = county_x(seed_want=180.0, seed=0.0, barn_sacks=500.0)
            c_s["folk_d"] = 10 ** 7
            c_s["stock"] = {g: 0.0 for g in ec.GOODS}
            gd = {CTID: 0}
            fe._sell_barns(conn, {}, st_s, {CTID: {"id": CTID, "holder": HOLDER, "is_player": False}},
                           {t_cid: CTID}, {"id": CTID, "is_player": False}, HOLDER, {FORT: t_cid},
                           {FORT: 0}, 0, False, "1067-04", {}, gd,
                           {}, seed_info_fn=((lambda: info_for("customary")) if with_info else None))
            return barn_of(st_s), gd[CTID]
        b_keep, g_keep = _barn_after_sale(True)
        b_free, g_free = _barn_after_sale(False)
        check("5e _sell_barns passes county_info: with the seed map the barn keeps >= 90 sacks (half of seed_want) "
              "and sells no more than without it",
              b_keep >= 90.0 - 1e-6 and b_keep >= b_free and g_keep <= g_free,
              f"kept {b_keep} sold {g_keep} vs no map {b_free} sold {g_free}")

        _check_weekly_relief(conn, cs, fe, econ, ec, st0, fpd, check)

        # ------------------------------------------------------------------
        # 6. The whole chain
        # ------------------------------------------------------------------
        def chain(policy):
            st_c, pm_c, c_c = county_x(seed_want=180.0, seed=90.0, sown=90.0, barn_sacks=500.0,
                                       hy=1066, when=jan_d, sow_w=1066, sow_s=1066,
                                       band=ec.BAND_FAMINE)
            inf = info_for(policy)
            fin_c = {"unrest": {CTID: 10}}
            when = jan_d
            totals = [grain_total(st_c, c_c)]
            while when < datetime.date(1067, 4, 1):
                step(st_c, pm_c, when, fin_c, inf)
                totals.append(grain_total(st_c, c_c))
                when += datetime.timedelta(days=7)
            seed_after_winter = c_c["seed"]
            sown_after_winter = c_c["sown"]
            barn_after_winter = barn_of(st_c)
            step(st_c, pm_c, datetime.date(1067, 4, 5), fin_c, inf)
            totals.append(grain_total(st_c, c_c))
            out = {"seed_w": seed_after_winter, "sown_w": sown_after_winter, "barn_w": barn_after_winter,
                   "sown_a": c_c["sown"], "barn_a": barn_of(st_c), "loan": copy.deepcopy(c_c.get("seed_loan")),
                   "totals": totals, "stock_a": c_c["stock"].get(GS, 0.0)}
            barn_pre = barn_of(st_c)
            c_c["stock"][GS] = 0.0
            step(st_c, pm_c, sep_d, fin_c, inf)
            out.update(lump=c_c["flow"][GS][0], barn_h=barn_of(st_c), barn_pre=barn_pre,
                       loan_h=c_c.get("seed_loan"), seed_h=c_c["seed"])
            return out

        ch = chain("customary")
        check("6a a winter famine (Jan-Mar) eats the unsown spring seed down to nothing; the sown winter "
              "half (90) stands",
              ch["seed_w"] <= 0.01 and near(ch["sown_w"], 90.0), f"seed={ch['seed_w']} sown={ch['sown_w']}")
        check("6b at 1 April the willing lord lends the missing spring half: sown back to 180, loan 90 "
              "at 25%, barn down ~90",
              near(ch["sown_a"], 180.0) and near((ch["loan"] or {}).get("principal", -1), 90.0)
              and ch["barn_a"] <= ch["barn_w"] - 90.0 + 0.01 and ch["barn_a"] >= ch["barn_w"] - 93.0,
              f"sown={ch['sown_a']} loan={ch['loan']} barn {ch['barn_w']} -> {ch['barn_a']}")
        check("6c the famine county's eating stock is NOT fed by the loan (stock stays ~0 after sowing)",
              ch["stock_a"] <= 0.01, f"stock={ch['stock_a']}")
        check("6d September at seed_mult 1.0: the full 1500-sack lump, the 112.5-sack repayment lands in "
              "the barn, the record is cleared",
              near(ch["lump"], LUMP) and ch["barn_h"] >= ch["barn_pre"] + 108.0 and ch["loan_h"] is None,
              f"lump={ch['lump']} barn {ch['barn_pre']} -> {ch['barn_h']} loan={ch['loan_h']}")
        ref = chain("refuse")
        check("6e the trap broken: the SAME county under a refusing lord sows only 90, reaps seed_mult "
              "0.8 (1200 sacks), and the willing lord's reaps 1500",
              near(ref["sown_a"], 90.0) and near(ref["lump"], LUMP * 0.8) and ref["loan"] is None
              and ch["lump"] > ref["lump"] + 250.0,
              f"refuse sown={ref['sown_a']} lump={ref['lump']} vs {ch['lump']}")
        ok_cons = all(b <= a + 1e-6 for a, b in zip(ch["totals"], ch["totals"][1:]) if True) \
            or all(b <= a + 1e-6 or (idx == len(ch["totals"]) - 1)
                   for idx, (a, b) in enumerate(zip(ch["totals"], ch["totals"][1:]), 1))
        # the sowing week must not raise the total
        check("7c across the famine winter the grain total only falls (eating, rot); the sowing week "
              "adds nothing from nowhere",
              ch["totals"][-1] <= ch["totals"][-2] + 1e-6 and ok_cons,
              f"totals={[round(t, 1) for t in ch['totals']]}")
        # ------------------------------------------------------------------
        # 7b. F5: the older children (7-13) of the field families are half a hand each at harvest
        # ------------------------------------------------------------------
        def reap(older_kids):
            # arable == fields, so one extra hand beyond the holdings yields the 0.25 over-arable share
            st_k, pm_k, c_k = county_x(seed_want=0.0, seed=0.0, sown=0.0, barn_sacks=0.0, hy=1066,
                                       when=sep_d, sow_w=1067, sow_s=1067, total=200, fields=120,
                                       arable=120, older_kids=older_kids)
            c_k["stock"][GS] = 0.0
            step(st_k, pm_k, sep_d, {"unrest": {CTID: 10}}, info_for("customary"))
            return c_k["flow"][GS][0]

        kids = 100
        extra_hands = int(round(mp.CHILD_FIELD_HAND * kids * (120 / 200.0)))      # 30
        lump0, lump_k = reap(0), reap(kids)
        want_extra = 0.25 * extra_hands * ec.HARVEST_SACKS_PER_WORKER
        check("7b a county with 100 children of 7-13 reaps more than the same county without them, by "
              "0.5 x kids x (fields/adults) hands (30) at the over-arable quarter share",
              lump_k > lump0 and near(lump_k - lump0, want_extra, 0.5),
              f"no kids {lump0}, kids {lump_k}, extra {lump_k - lump0} vs {want_extra}")
    finally:
        fe.harvest_mult = orig_h


def _check_weekly_relief(conn, cs, fe, econ, ec, st0, fpd, check):
    """5e. castellans.weekly's relief hauls leave the seed reserve in the barn (R3).

    A synthetic NPC lord of two real fortified counties (titles/demesne built here, his seat pinned to
    the first fort, the carters' hire stubbed so the chest is not the variable)."""
    GS = "grain_sack"
    try:
        county_forts = fe._county_forts(conn)
    except Exception as exc:
        check("5e weekly relief: could read the county forts", False, str(exc))
        return
    cands = [c for c in sorted(st0["counties"]) if county_forts.get(c)]
    pair = None
    for a in cands:
        for b in cands:
            if a != b and county_forts[a] != county_forts[b]:
                pair = (a, b)
                break
        if pair:
            break
    if pair is None:
        check("5e weekly relief: the world has two counties with different forts", False, "none")
        return
    cid_a, cid_b = pair                       # a: the barn's county (and seat); b: the county in famine
    fort_a = county_forts[cid_a]
    holder = "lord_seedprobe_relief"
    titles = {
        "t_rel_a": {"id": "t_rel_a", "tier": "Count", "holder": holder, "is_player": False},
        "t_rel_b": {"id": "t_rel_b", "tier": "Count", "holder": holder, "is_player": False},
    }
    demesne = {"t_rel_a": {"county": cid_a}, "t_rel_b": {"county": cid_b}}
    d = datetime.date(1067, 2, 14)
    d_ord = d.toordinal()
    heads = fe._wage_quota(cs.fm.HOUSEHOLD_TIER.get("Count", 2))[1]
    base_res = cs.reserve_pd(heads)

    def staged(short_sacks, extra_pd, stocked=True):
        e = copy.deepcopy(st0)
        for cid in (cid_a, cid_b):
            e["counties"][cid]["seed_want"] = 0.0
            e["counties"][cid]["seed"] = 0.0
            e["counties"][cid]["band"] = ec.BAND_ENOUGH
        e["counties"][cid_a]["seed_want"] = 2.0 * short_sacks      # county A's half-sowing is short
        n = e["counties"][cid_b]
        n["band"] = ec.BAND_FAMINE
        n["band_since"] = d_ord - 7 * 20
        n["stock"] = {g: 0.0 for g in ec.GOODS}
        n["folk_people"] = 400
        e["barns"] = {fort_a: {GS: round((base_res + (short_sacks * fpd if stocked else 0.0)
                                            + extra_pd) / fpd, 2)}}
        e["castle_hauls"] = []
        e.setdefault("deed_marks", {})
        return e

    orig = (cs.seat_for, cs._chest, cs._pay)
    cs.seat_for = lambda fe_, conn_, top, held, dem, forts: fort_a
    cs._chest = lambda conn_, ts: 10 ** 9
    cs._pay = lambda conn_, econ_, ts, dst, pence, why, key, d_o: int(pence)
    try:
        def relief(e):
            try:
                return cs.weekly(conn, fe, {"unrest": {}}, d, d_ord, e, titles, demesne), ""
            except Exception as exc:                # noqa: BLE001
                import traceback
                traceback.print_exc()
                return None, str(exc)
        short = 40.0
        e_a = staged(0.0, 2000)
        res_a, err_a = relief(e_a)
        e_b = staged(short, 2000)                      # the barn holds the shortfall on top
        res_b, err_b = relief(e_b)
        e_c = staged(short, 2000, stocked=False)       # the same barn as the control, shortfall owed
        res_c, err_c = relief(e_c)
    finally:
        cs.seat_for, cs._chest, cs._pay = orig
    if res_a is None or res_b is None:
        check("5e weekly relief ran", False, f"{err_a} | {err_b}")
        return
    sent_a = sum(s["pd"] for s in res_a["sent"])
    sent_b = sum(s["pd"] for s in res_b["sent"])
    if sent_a <= 0:
        check("5e control: weekly relief sends from the staged barn", False,
              f"nothing sent (barn {e_a['barns'][fort_a]}, famine county {cid_b}); staging did not provoke a haul")
        return
    left_a = e_a["barns"][fort_a].get(GS, 0.0)
    left_b = e_b["barns"][fort_a].get(GS, 0.0)
    res_sacks = base_res / fpd
    check("5e weekly relief leaves the household reserve in the barn (control)",
          left_a * fpd >= base_res - fpd, f"left={left_a} sacks, reserve={res_sacks:.1f} sacks")
    sent_c = sum(s["pd"] for s in (res_c or {"sent": []})["sent"])
    left_c = e_c["barns"][fort_a].get(GS, 0.0)
    check("5e weekly relief also leaves the counties' 40-sack seed shortfall: the barn that holds the "
          "shortfall on top of the reserve is left with reserve + 40 sacks",
          left_b >= res_sacks + short - 1.0,
          f"left seeded={left_b:.1f}, reserve={res_sacks:.1f} sacks")
    check("5e ... and the barn that holds only the reserve + 2000 pd sends 40 sacks' worth LESS than the "
          "control (it keeps the shortfall back) and is left with reserve + 40 sacks",
          res_c is not None and sent_c <= sent_a - (short - 1.0) * fpd
          and left_c >= res_sacks + short - 1.0,
          f"sent control={sent_a} pd, owed={sent_c} pd; left control={left_a:.1f}, owed={left_c:.1f}; "
          f"reserve={res_sacks:.1f} sacks; {err_c}")


if __name__ == "__main__":
    sys.exit(main())
