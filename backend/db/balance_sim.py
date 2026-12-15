"""
balance_sim.py - the economy balance harness (one variant per process).

Runs the REAL, non-LLM world sim (tick_engine.run_day_passes) day by day on a
COPY of a booted world and samples every Count/Duke/King/Emperor title monthly,
so a variant run can be compared per title against a base run of the same world
(balance_summary.py). Nothing in the engine is edited: every bit of
instrumentation and every variant is a runtime wrapper on a module attribute,
and meta.json reports how often each wrapper fired.

    python backend/db/balance_sim.py --src <booted world.kuzu> --out <run dir> \
        --variant base|stew|tax|focus|notrade [--years 10 | --days N] \
        [--split-seed balance1]

Use the main checkout's venv python with cwd = the checkout's backend/.
The source world is COPIED (opening Kuzu read-write mutates it); the sampler
only reads. Output (appended and flushed every month):
    monthly.csv, world_monthly.csv, money_flows.csv, prices.csv, events.jsonl,
    meta.json (rewritten every month, final at the end).

THINGS THAT WOULD MAKE THE NUMBERS LIE, and the guard for each:
  * a wrapper bound to a copy of the function (`from x import y`): every target
    here is called through its module (`mod.name(...)` or a bare name inside its
    own module), and the fire counts in meta.json prove it.
  * coin attributed to the wrong title: render/tribute/drain come from
    finance_sweep.month_modules' own `render_of` (the engine's per-title record
    for that very month), never re-derived; _render_month is counted only while
    _run_month is on the stack (the geld, tallage and loan views call it too).
  * a variant silently reset by ruler_ai next month: tax, focus and stew are
    RE-ASSERTED by a hook ahead of every _run_month, and the number of times the
    engine had changed the value is counted (`variant_drift`).
  * the clock not moving: GameState.current_date is written for every day before
    its passes, and meta.json carries start/end dates and the month rows count.
  * player titles in NPC comparisons: is_player rows are sampled but get group ''
    and are never assigned to a variant arm; the summary excludes them.
"""
import argparse
import csv
import datetime
import gc
import json
import os
import re
import shutil
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.environ["SOVEREIGN_NO_LLM"] = "1"

TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
BASKET = ("grain_sack", "flour_sack", "bread_batch", "ale_cask", "cloth_bolt",
          "iron_bar", "tools_crate", "salt_sack", "wool_sack")
MERCHANT_ROLES = {"merchant", "shipmaster", "carter"}

MONTHLY_COLS = [
    "month", "title_id", "title_name", "tier", "is_player", "holder_cid",
    "holder_name", "top_title_id", "liege_title_id", "county_id", "gold",
    "holder_gold", "gold_delta_month", "render_coin", "dues", "tribute_paid",
    "skim", "solvency_forgiven", "unrest", "riot_active", "tax_rate", "focus",
    "trade_good", "steward_cid", "steward_stw", "steward_honest", "works_built",
    "pop_total", "pop_cap", "food_band", "food_pd", "barn_pd", "at_war", "group",
    # extras beyond the spec
    "render_total", "render_coin_net", "drain", "tribute_in", "dues_raw",
    # review-fix B1 (10-25): the commons pay the render - what they could not, and the mine's share
    "render_short", "render_mine",
    # macro economy (2026-10-24): debt on the TOP title, graft on the county
    "debt_status", "debt_d", "deserted", "corruption", "table", "renown", "pressure",
    # R6: net worth, in pence, of what a steward moves. nw_coin = the title's chest + (on the holder's TOP
    # title row only, so a holder is counted once) his purse + the county's folk purse; nw_works = built
    # works at their cost; nw_food = the county store (and, on the top title's row, the seat barn) at
    # price; nw_people = heads; net_worth = coin + works + food + people * NW_PERSON_D.
    "nw_coin", "nw_works", "nw_food", "nw_people", "net_worth",
]
NW_PERSON_D = 100      # a head's worth in the net-worth sum (an assumption; nw_people is also written alone)
WORLD_COLS = [
    "month", "n_titles", "total_title_gold", "total_holder_gold",
    "total_merchant_gold", "wars_active", "riots", "titles_at_zero",
    "titles_forgiven", "gini_count_gold", "total_coin_all", "merchant_count",
    "total_folk_gold", "total_church_gold",
    "merchant_gold_top10_share", "merchant_gold_max",
]


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def rss_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1048576.0
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC),
                                               wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        ok = psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return (pmc.PeakWorkingSetSize if ok else 0) / 1048576.0
    except Exception:
        return 0.0


class Tee:
    """stdout tee: counts '[x] ... skipped' engine prints per pass, passes
    everything through unchanged."""
    PAT = re.compile(r"^\[(\w+)\] ([\w .\-/]+?) skipped")

    def __init__(self, real):
        self.real = real
        self.skipped = {}
        self.samples = {}
        self._buf = ""

    def write(self, s):
        self.real.write(s)
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            m = self.PAT.match(line)
            if m:
                k = f"[{m.group(1)}] {m.group(2)}"
                self.skipped[k] = self.skipped.get(k, 0) + 1
                self.samples.setdefault(k, line[:300])
        return len(s)

    def flush(self):
        self.real.flush()

    def __getattr__(self, n):
        return getattr(self.real, n)


class ReopenableConn:
    """A Connection whose Database can be closed and reopened under every
    holder (probe_finances._ReopenableConn): folds the WAL on reopen."""

    def __init__(self, path):
        import kuzu
        self.kuzu = kuzu
        self.path = path
        self.db = kuzu.Database(path)
        self.real = kuzu.Connection(self.db)

    def execute(self, *a, **k):
        return self.real.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def reopen(self):
        self.real.__dict__.pop("_sov_stmt_cache", None)
        gc.collect()
        self.real.close()
        self.db.close()
        self.db = self.kuzu.Database(self.path)
        self.real = self.kuzu.Connection(self.db)

    def close(self):
        self.real.close()
        self.db.close()


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def date_of(v):
    if hasattr(v, "date"):
        v = v.date()
    return v


def norm_why(why):
    """Keep the leading words of a purse reason; drop ids, numbers, names."""
    s = str(why or "")
    s = re.sub(r"[|:].*$", "", s)
    s = re.sub(r"\b[0-9a-f]{6,}\b", "", s)
    s = re.sub(r"\d+", "#", s)
    words = s.replace("_", " ").split()
    return " ".join(words[:3]).lower() or "(none)"


def month_add(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return datetime.date(d.year + y, m + 1, 1)


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

class Sim:
    def __init__(self, args):
        self.a = args
        self.out = os.path.abspath(args.out)
        self.fires = {}              # wrapper name -> count
        self.acc = {}                # month -> field -> tid -> value
        self.flows = {}              # month -> why -> [minted, burned, n]
        self.events_f = None
        self.cur_date = None
        self.cur_month = ""
        self.in_month = False
        self.pending_dues = None
        self.pin = {"tax": {}, "focus": {}, "stew": {}}
        self.groups = {}             # title_id -> group label
        self.group_of_top = {}
        self.drift = {"tax": 0, "focus": 0, "stew": 0}
        self.held = {"tax": 0, "focus": 0, "stew": 0}
        self.prev = {}               # tid -> (gold, holder)
        self.prev_wars = {}
        self.riot_open = set()
        self.orig = {}               # (module name, attr) -> original
        self.vs = set(x.strip() for x in str(args.variant).split(",") if x.strip())
        self.vs.discard("base")
        self.skip = set(x.strip() for x in str(args.skip).split(",") if x.strip())
        self.pass_s = {}
        self.cp_totals = {"started": 0, "exposed": 0, "struck": 0, "succeeded": 0,
                          "abandoned": 0, "treated": 0}
        self.pass_n = {}
        self.variant_check = {}      # month -> how many pins read back as set

    # ---- bookkeeping ------------------------------------------------------
    def fire(self, name):
        self.fires[name] = self.fires.get(name, 0) + 1

    def add(self, field, tid, val):
        self.acc.setdefault(self.cur_month, {}).setdefault(field, {})
        d = self.acc[self.cur_month][field]
        d[tid] = d.get(tid, 0) + val

    def event(self, kind, **kw):
        rec = {"kind": kind, "date": str(self.cur_date), **kw}
        self.events_f.write(json.dumps(rec, default=str) + "\n")
        self.events_f.flush()

    def wrap(self, mod, attr, make):
        """Replace mod.attr with make(original). Records the original."""
        orig = getattr(mod, attr)
        short = mod.__name__.split(".")[-1]
        self.orig[(short, attr)] = orig
        setattr(mod, attr, make(orig))
        self.fires.setdefault(f"{short}.{attr}", 0)

    # ---- wrappers -----------------------------------------------------------
    def install_wrappers(self):
        from db import finance_engine as fe
        from db import finance_sweep as fsw
        from db import finance_policy as fpol
        from db import finance_audit as faud
        from db import finance_model as fm
        from db import ruler_ai
        from db import merchant_travel as mt
        from db import purse
        from db import econ_edicts
        from db import carts, cogs
        from db import econ_step, econ_war, market_crimes
        sim = self

        # month stack + variant holds (finance_engine._run_month: a bare-name
        # call inside daily_pass -> module global).
        def mk_run_month(orig):
            def w(conn, d, today_ord, events, state, econ=None):
                sim.fire("finance_engine._run_month")
                sim.in_month = True
                try:
                    sim.apply_holds(conn, state, d)
                    return orig(conn, d, today_ord, events, state, econ=econ)
                finally:
                    sim.in_month = False
            return w
        self.wrap(fe, "_run_month", mk_run_month)

        def mk_render(orig):
            # *a/**kw: the render grows arguments (v2.19's survey_mult, mine_add); a fixed signature here
            # silently skipped EVERY finance month in the s12 runs
            def w(tid, drow, year, month, tax_rate, steward_stat, *a, **kw):
                res = orig(tid, drow, year, month, tax_rate, steward_stat, *a, **kw)
                if sim.in_month:
                    sim.fire("finance_engine._render_month")
                    sim.add("render_total", tid, int(res[0]))
                return res
            return w
        self.wrap(fe, "_render_month", mk_render)

        # the engine's own per-title month record: coin after drain/people
        # multipliers, tribute, drain, gage.
        def mk_mm(orig):
            def w(conn, fe_mod, state, title_list, render_of, county_blobs, d,
                  d_ord, today_ord, mil_by_tid, econ=None):
                sim.fire("finance_sweep.month_modules")
                for tid, r in render_of.items():
                    # review-fix B1: the coin render is what the reeves GATHERED from the
                    # commons (plus the mine's share, struck from the seam); what the folk
                    # could not pay is render_short, the mine's share render_mine
                    sim.add("render_coin", tid, int(r.get("coin") or 0))
                    sim.add("render_short", tid, int(r.get("short_d") or 0))
                    sim.add("render_mine", tid, int(r.get("mine_d") or 0))
                    # B2: the seam's silver is struck from the earth (finance_engine commits
                    # mine_d through a raw gold_delta, not purse), so it is a NAMED MINT in
                    # money_flows - recorded here, the engine's own accounting untouched
                    if int(r.get("mine_d") or 0) > 0:
                        mrec = sim.flows.setdefault(sim.cur_month, {}).setdefault(
                            "mines", [0, 0, 0])
                        mrec[0] += int(r["mine_d"])
                        mrec[2] += 1
                    sim.add("render_coin_net", tid, int(r.get("coin") or 0))
                    sim.add("tribute_paid", tid, int(r.get("tribute") or 0))
                    dr = r.get("drain")
                    sim.add("drain", tid, int((dr or {}).get("lost") or 0)
                            if isinstance(dr, dict) else 0)
                return orig(conn, fe_mod, state, title_list, render_of,
                            county_blobs, d, d_ord, today_ord, mil_by_tid,
                            econ=econ)
            return w
        self.wrap(fsw, "month_modules", mk_mm)

        # R6/war dead: a raid can start and end between two monthly samples, so the declaration and the
        # peace are caught where they happen (war_engine's one WarNode writer and its one peace door).
        try:
            from db import war_engine as _we_h

            def mk_decl(orig):
                def w(conn, ctx, cb_id, atk_top, def_top, *a, **kw):
                    wid = orig(conn, ctx, cb_id, atk_top, def_top, *a, **kw)
                    sim.fire("war_engine._declare_war")
                    sim.event("war_declared_hook", war=wid, cb=cb_id, attacker=atk_top, defender=def_top,
                              raid=int(bool(kw.get("raid"))))
                    return wid
                return w
            self.wrap(_we_h, "_declare_war", mk_decl)

            def mk_peace(orig):
                def w(conn, war, outcome, *a, **kw):
                    res = orig(conn, war, outcome, *a, **kw)
                    sim.fire("war_engine._make_peace")
                    sim.event("war_ended_hook", war=(war or {}).get("id", ""), cb=(war or {}).get("cb", ""),
                              outcome=str(outcome))
                    return res
                return w
            self.wrap(_we_h, "_make_peace", mk_peace)
        except Exception as exc:
            print(f"[balance] war hooks skipped: {exc}")

        # B2: the dukes' and kings' tribute up the chain (_tribute_cascade fills tribute_up_of
        # {title: (pence sent up, liege title)}); render_of's own "tribute" only covers the
        # Counts' hop. tribute_in for the liege is derived in sample() from tribute_paid.
        def mk_trib(orig):
            def w(title_list, titles, lieges, top_of, income_of, paid_out_of,
                  gold_delta, tribute_up_of, *a, **kw):
                res = orig(title_list, titles, lieges, top_of, income_of, paid_out_of,
                           gold_delta, tribute_up_of, *a, **kw)
                if sim.in_month:
                    sim.fire("finance_engine._tribute_cascade")
                    for ttid, (amt, _lt) in tribute_up_of.items():
                        sim.add("tribute_paid", ttid, int(amt))
                return res
            return w
        self.wrap(fe, "_tribute_cascade", mk_trib)

        # dues: take_dues returns the raw sum, the engine then scales by the
        # focus mult. Pair the two calls so the scaled figure is attributed.
        def mk_dues(orig):
            def w(state, title_id):
                sim.fire("merchant_travel.take_dues")
                raw = orig(state, title_id)
                sim.pending_dues = (title_id, int(raw or 0))
                sim.add("dues_raw", title_id, int(raw or 0))
                return raw
            return w
        self.wrap(mt, "take_dues", mk_dues)

        def mk_dm(orig):
            def w(state, title_id):
                m = orig(state, title_id)
                p = sim.pending_dues
                if p is not None:
                    sim.fire("finance_policy.focus_dues_mult")
                    sim.add("dues", p[0], int(round(p[1] * m)))
                    sim.pending_dues = None
                return m
            return w
        self.wrap(fpol, "focus_dues_mult", mk_dm)

        def mk_skim(orig):
            def w(state, title_id, coin_render_total, month_key, h01_fn):
                sim.fire("finance_audit.skim_for")
                r = orig(state, title_id, coin_render_total, month_key, h01_fn)
                sim.add("skim", title_id, int(r or 0))
                return r
            return w
        self.wrap(faud, "skim_for", mk_skim)

        def mk_solv(orig):
            def w(titles, gold_delta, state, res):
                sim.fire("ruler_ai.solvency")
                before = {t: int(gold_delta.get(t, 0)) for t in titles}
                starts_before = list((res or {}).get("starts") or [])
                clamped = orig(titles, gold_delta, state, res)
                starts_after = (res or {}).get("starts") or []
                undo = {}
                for st in starts_before:
                    if st not in starts_after:
                        for p, amt in (st.get("paid") or {}).items():
                            undo[p] = undo.get(p, 0) + int(amt)
                for tid in clamped or []:
                    forgiven = (int(gold_delta.get(tid, 0)) - before.get(tid, 0)
                                - undo.get(tid, 0))
                    if forgiven > 0:
                        sim.add("solvency_forgiven", tid, forgiven)
                        sim.add("forgiven_n", "_", 1)
                if starts_before and len(starts_after) < len(starts_before):
                    sim.event("ai_works_start_undone",
                              n=len(starts_before) - len(starts_after))
                return clamped
            return w
        self.wrap(ruler_ai, "solvency", mk_solv)

        def mk_cs(orig):
            def w(conn, state, reviews, day, year, *args, **kw):
                # pass every extra through: the epic added `done=` (10-24) and a
                # fixed-arity wrapper silently skipped every NPC council review
                sim.fire("ruler_ai.council_swaps")
                swaps = orig(conn, state, reviews, day, year, *args, **kw)
                for s in swaps or []:
                    skl = {}
                    try:
                        from db import skills
                        skl = skills.skills_of(conn, [s.get("out"), s.get("in")])
                    except Exception:
                        pass
                    sim.event("council_swap", **s, skills=skl)
                return swaps
            return w
        self.wrap(ruler_ai, "council_swaps", mk_cs)

        def mk_edict(orig):
            def w(conn, holder, title_id, motion, econ_st, state, gold_delta,
                  titles, d_ord, res):
                sim.fire("ruler_ai._apply_econ_edict")
                out = orig(conn, holder, title_id, motion, econ_st, state,
                           gold_delta, titles, d_ord, res)
                sim.event("econ_edict", holder=holder, title=title_id,
                          motion=(motion or {}).get("kind"),
                          args=(motion or {}).get("args"),
                          ok=bool((out or {}).get("ok")) if isinstance(out, dict) else None)
                return out
            return w
        self.wrap(ruler_ai, "_apply_econ_edict", mk_edict)

        def mk_deed(orig):
            def w(conn, spec):
                sim.fire("econ_edicts._execute_deed_spec")
                k = (spec or {}).get("deed_kind") or (spec or {}).get("kind")
                sim.event("econ_deed", deed=k, actor=(spec or {}).get("actor_id"),
                          county=(spec or {}).get("county_id"))
                return orig(conn, spec)
            return w
        self.wrap(econ_edicts, "_execute_deed_spec", mk_deed)

        def mk_riot(orig):
            def w(state, title_id, ctx):
                r = orig(state, title_id, ctx)
                sim.fire("finance_policy.unrest_flags")
                for c in (r or {}).get("riot") or []:
                    if c not in sim.riot_open:
                        sim.riot_open.add(c)
                        sim.event("riot_start", title=title_id, county=c)
                for c in (ctx.get("county_ids") or []):
                    if c not in ((r or {}).get("riot") or []):
                        sim.riot_open.discard(c)
                return r
            return w
        self.wrap(fpol, "unrest_flags", mk_riot)

        # money supply + merchant margins
        def mk_transfer(orig):
            def w(conn, src, dst, pence, why, *, partial=False, key=None,
                  day_ord=None, **kw):
                moved = orig(conn, src, dst, pence, why, partial=partial,
                             key=key, day_ord=day_ord, **kw)
                sim.fire("purse.transfer")
                if moved and (src is None) != (dst is None):
                    rec = sim.flows.setdefault(sim.cur_month, {}).setdefault(
                        norm_why(why), [0, 0, 0])
                    if src is None:
                        rec[0] += int(moved)
                    else:
                        rec[1] += int(moved)
                    rec[2] += 1
                    ws = str(why)
                    if src is None and ws in ("merchant_margin", "cog_margin",
                                              "outland_cog_margin", "train_margin"):
                        sim.event("trade_margin", why=ws, to=dst[1], pence=int(moved))
                return moved
            return w
        self.wrap(purse, "transfer", mk_transfer)

        # passive counters / the notrade switches. Return shapes copied from the
        # real functions' docstrings and from finance_sweep's callers.
        notrade = ("notrade" in self.vs)

        def mk_spawn(orig):
            def w(conn, state, week, day_ord, econ=None, engine=None):
                sim.fire("merchant_travel.spawn_weekly")
                if notrade:
                    return None
                return orig(conn, state, week, day_ord, econ=econ, engine=engine)
            return w
        self.wrap(mt, "spawn_weekly", mk_spawn)

        def mk_cartw(orig):
            def w(conn, fe_mod, fin_state, d, d_ord, econ=None):
                sim.fire("carts.weekly")
                if notrade:
                    return {"lines": [], "gold_delta": 0, "tidings": []}
                return orig(conn, fe_mod, fin_state, d, d_ord, econ)
            return w
        self.wrap(carts, "weekly", mk_cartw)

        def mk_cogw(orig):
            def w(conn, fe_mod, fin_state, d, d_ord, econ):
                sim.fire("cogs.weekly")
                if notrade:
                    return {"lines": [], "gold_delta": 0, "tidings": [], "spawned": []}
                return orig(conn, fe_mod, fin_state, d, d_ord, econ)
            return w
        self.wrap(cogs, "weekly", mk_cogw)

        def mk_cogd(orig):
            def w(conn, fin_state, day_ord, econ=None):
                sim.fire("cogs.daily_step")
                if notrade:
                    return {"moved": 0, "wrecked": [], "pirated": [], "arrived": []}
                return orig(conn, fin_state, day_ord, econ=econ)
            return w
        self.wrap(cogs, "daily_step", mk_cogd)

        # pure counters: do these weekly engines run at all?
        def mk_count(name):
            def mk(orig):
                def w(*a, **k):
                    sim.fire(name)
                    return orig(*a, **k)
                return w
            return mk
        self.wrap(econ_step, "week_step", mk_count("econ_step.week_step"))
        self.wrap(econ_war, "hosts_eat", mk_count("econ_war.hosts_eat"))
        self.wrap(market_crimes, "weekly", mk_count("market_crimes.weekly"))
        self.wrap(mt, "daily_step", mk_count("merchant_travel.daily_step"))

    PASSES = (("lifecycle_engine", "daily_pass", None), ("affect", "daily_decay", None),
              ("needs", "daily_pass", None), ("memory_hygiene", "daily_prune", None),
              ("memory_hygiene", "prune_events", None), ("memory_hygiene", "prune_deeds", None),
              ("religion_engine", "daily_pass", None), ("noble_travel", "daily_pass", None),
              ("post_engine", "daily_pass", None), ("war_field", "arm_battle", None),
              ("war_leaguer", "arm_escalade", None), ("war_engine", "daily_pass", None),
              ("station_meetings", "run", None), ("diplomacy", "daily_step", None),
              ("herald", "daily_pass", None), ("dungeon", "daily_step", None),
              ("finance_engine", "daily_pass", None), ("off_screen_engine", "daily_pass", None),
              ("court_plots", "daily_pass", {"days": 0, "started": 0, "exposed": 0, "struck": 0,
                                             "succeeded": 0}),
              ("justice_engine", "daily_pass", None), ("crime_actions", "sanctuary_pass", None),
              ("weather", "daily_pass", None),
              ("heraldry_store", "ensure_world_arms", {"houses": 0, "titles": 0}),
              ("petitions", "daily", None), ("word_spread", "daily_pass", None))

    def install_pass_timers(self):
        """Time every engine pass tick_engine.run_day_passes calls (all are
        called through their module), and honour --skip."""
        import importlib
        sim = self
        for modname, attr, noop in self.PASSES:
            try:
                m = importlib.import_module(f"db.{modname}")
                orig = getattr(m, attr)
            except Exception as exc:
                print(f"[balance] pass timer {modname}.{attr} unavailable: {exc!r}")
                continue
            key = f"{modname}.{attr}"
            skipped = modname in self.skip

            def mk(orig=orig, key=key, skipped=skipped, noop=noop):
                def w(*a, **k):
                    if skipped:
                        return noop
                    t = time.perf_counter()
                    try:
                        r = orig(*a, **k)
                        if key == "court_plots.daily_pass" and isinstance(r, dict):
                            # C4 Part 5: tick_engine calls it once a day; the wrapper reads the counters
                            # off the return, never calls it a second time (the cursor would zero it)
                            for ck in sim.cp_totals:
                                sim.cp_totals[ck] += int(r.get(ck, 0) or 0)
                        return r
                    finally:
                        sim.pass_s[key] = sim.pass_s.get(key, 0.0) + time.perf_counter() - t
                        sim.pass_n[key] = sim.pass_n.get(key, 0) + 1
                return w
            setattr(m, attr, mk())

    # ---- variant holds ------------------------------------------------------
    def apply_holds(self, conn, state, d):
        """Re-assert the variant before each month account (the engine and
        ruler_ai may have changed it since). Counts every correction."""
        vs = self.vs
        if "tax" in vs:
            tax = state.setdefault("tax", {})
            nxt = state.setdefault("tax_next", {})
            for tid, rate in self.pin["tax"].items():
                if tax.get(tid) != rate or tid in nxt:
                    if tid in nxt and nxt[tid] != rate:
                        self.drift["tax"] += 1
                    elif tax.get(tid) != rate and self.held["tax"] > 0:
                        self.drift["tax"] += 1
                tax[tid] = rate
                nxt.pop(tid, None)
                self.held["tax"] += 1
        if "focus" in vs:
            pol = state.setdefault("policy", {})
            pnx = state.setdefault("policy_next", {})
            for top, (focus, good) in self.pin["focus"].items():
                cur = pol.get(top) or {}
                if cur.get("focus") != focus or cur.get("trade_good", "") != good \
                        or top in pnx:
                    if self.held["focus"] > 0:
                        self.drift["focus"] += 1
                pol[top] = {**cur, "focus": focus, "trade_good": good}
                pnx.pop(top, None)
                self.held["focus"] += 1
        if "stew" in vs:
            # Since macro-economy M0 an NPC title's finances follow its SEATED
            # council steward (the holder only when no steward sits), so the pin
            # follows whoever keeps the books: his Character.stewardship and the
            # snapshot. A steward the ruler AI replaces gets the group's skill too
            # (the treatment is the skill of the books, not of one man).
            from db import finance_engine as _fe_pin
            stewards = _fe_pin._council_stewards(conn)
            snaps = state.setdefault("steward", {})
            for tid, target in self.pin["stew"].items():
                holder = self.holder_of(conn, tid)
                if not holder:
                    continue
                cid = stewards.get(holder) or holder
                snap = snaps.get(tid)
                cur = rows(conn, "MATCH (c:Character {id: $c}) RETURN c.stewardship",
                           {"c": cid})
                if not cur or int(cur[0][0] if cur[0][0] is not None else -1) != int(target):
                    conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = $v",
                                 {"c": cid, "v": int(target)})
                    if self.held["stew"] > 0:
                        self.drift["stew"] += 1
                        self.event("stew_pin_reapplied", title=tid, steward=cid)
                snaps[tid] = {**(snap or {}), "cid": cid, "stw": int(target)}
                if snap and snap.get("cid") != cid:
                    snaps[tid].pop("honest", None)      # a new man rolls his honesty
                self.held["stew"] += 1

    def best_export(self, conn, cap):
        if not cap:
            return ""
        from db import econ as econ_mod
        from db import econ_catalog as ec
        if not hasattr(self, "_econ_for_goods"):
            self._econ_for_goods = econ_mod.load(conn)
        st = self._econ_for_goods
        stock = econ_mod.county(st, cap).get("stock") or {}
        best = ("", 0.0)
        for g in sorted(ec.GOODS):
            if ec.is_food(g):
                continue
            rt = float(econ_mod.raw_target_of(st, cap, g))
            if rt <= 0.0:
                continue
            ratio = float(stock.get(g, 0.0) or 0.0) / rt
            if ratio > best[1]:
                best = (g, ratio)
        return best[0]

    def set_group(self, tid, label):
        cur = self.groups.get(tid)
        self.groups[tid] = f"{cur}|{label}" if cur else label

    def holder_of(self, conn, tid):
        r = rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                       "RETURN h.id ORDER BY h.id", {"t": tid})
        return r[0][0] if r else ""

    # ---- variant setup ------------------------------------------------------
    def setup_variant(self, conn):
        from db import finance_engine as fe
        seed = self.a.split_seed
        vs = self.vs
        titles, lieges, demesne = fe._bulk_world(conn)
        player_holders = {t["holder"] for t in titles.values()
                          if t.get("is_player") and t.get("holder")}
        counties = sorted((t for t in titles.values()
                          if t["tier"] == "Count" and not t["is_player"]
                          and t.get("holder") and t["holder"] not in player_holders),
                          key=lambda t: t["id"])
        by_holder = {}
        for t in titles.values():
            if t.get("holder"):
                by_holder.setdefault(t["holder"], []).append(t)

        def top_of(holder):
            return max(by_holder[holder], key=lambda t: (TIER_ORDER.get(t["tier"], 0), t["id"]))

        state = fe._load_state(conn)
        if "stew" in vs:
            snaps = state.setdefault("steward", {})
            # R6 (economy round 2): MATCHED pairs. The old coin-flip per holder put 6 duke-seat counties in
            # stw18 and 4 in stw3 (25k pooled chests) and made the groups unequal before a day ran. Now the
            # HOLDERS are sorted by month-1 people, paired neighbour to neighbour, and the 18/3 alternates
            # within each pair (which side leads alternates by pair, so the larger of every pair is split
            # evenly over the run); a duke or king's seat counties form their OWN pool of pairs. A holder
            # is one unit: all his titles, and the one council steward who keeps all his books, share the
            # group. The odd holder left over in a pool is pinned too (alternating) but has no mate.
            try:
                from db import manpower as _mp_pair
                _pop = (_mp_pair.load_state(conn).get("counties") or {})
            except Exception:
                _pop = {}
            h_people, h_tops = {}, {}
            for t in counties:
                cty = (demesne.get(t["id"]) or {}).get("county") or ""
                h_people[t["holder"]] = h_people.get(t["holder"], 0) + int(
                    ((_pop.get(cty) or {}).get("total")) or 0)
                h_tops[t["holder"]] = top_of(t["holder"])
            pools = {"seat": [], "plain": []}
            for hid in sorted(h_people):
                pools["seat" if TIER_ORDER.get(h_tops[hid]["tier"], 0) >= TIER_ORDER["Duke"]
                      else "plain"].append(hid)
            self.stew_hi = {}
            for pool in ("seat", "plain"):
                order = sorted(pools[pool], key=lambda h: (-h_people[h], h))
                for i in range(0, len(order), 2):
                    lead_hi = (i // 2) % 2 == 0
                    self.stew_hi[order[i]] = lead_hi
                    if i + 1 < len(order):
                        self.stew_hi[order[i + 1]] = not lead_hi
            self.stew_pairs = {pool: [(a, b) for a, b in zip(sorted(pools[pool], key=lambda h: (-h_people[h], h))[0::2],
                                                           sorted(pools[pool], key=lambda h: (-h_people[h], h))[1::2])]
                               for pool in pools}
            # the Duke/King titles of a pinned holder carry his group label too (his steward is the same
            # man; the sampler's net worth rolls the duke's chest and barn into the group)
            for hid, tp in h_tops.items():
                for ht in by_holder.get(hid, []):
                    if ht["tier"] != "Count":
                        self.set_group(ht["id"], "stw18" if self.stew_hi[hid] else "stw3")
            for t in counties:
                key = t["holder"]
                hi = self.stew_hi[key]
                target = 18 if hi else 3
                self.pin["stew"][t["id"]] = target
                self.set_group(t["id"], "stw18" if hi else "stw3")
                snap = snaps.get(t["id"])
                if not snap or not snap.get("cid"):
                    # mirror _steward_snapshot for an NPC title: the holder
                    snap = {"cid": t["holder"], "stw": target}
                    snaps[t["id"]] = snap
                snap["stw"] = target
                conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = $v",
                             {"c": snap["cid"], "v": int(target)})
        if "tax" in vs:
            nxt = state.setdefault("tax_next", {})
            tax = state.setdefault("tax", {})
            for t in counties:
                harsh = h01(f"{seed}|tax|{t['id']}") < 0.5
                rate = "harsh" if harsh else "light"
                self.pin["tax"][t["id"]] = rate
                self.set_group(t["id"], rate)
                tax[t["id"]] = rate
                nxt.pop(t["id"], None)
        if "focus" in vs:
            pol = state.setdefault("policy", {})
            tops = {}
            for t in counties:
                tops[top_of(t["holder"])["id"]] = top_of(t["holder"])
            for top_id in sorted(tops):
                x = h01(f"{seed}|focus|{top_id}")
                focus = "accounts" if x < 1 / 3 else ("trade" if x < 2 / 3 else "stores")
                good = ""
                if focus == "trade":
                    # _week_focus_trade does nothing without a good, and no NPC
                    # steward picks one: name the non-food good the capital
                    # county holds most of against its target (a lord would
                    # sponsor what his county has in plenty); '' if none.
                    cap = (demesne.get(top_id) or {}).get("county")
                    good = self.best_export(conn, cap)
                self.pin["focus"][top_id] = (focus, good)
                self.group_of_top[top_id] = focus
                cur = pol.get(top_id) or {}
                pol[top_id] = {**cur, "focus": focus, "trade_good": good}
            for t in counties:
                self.set_group(t["id"], self.group_of_top.get(top_of(t["holder"])["id"], ""))
            for top_id, g in self.group_of_top.items():
                if top_id not in self.groups:
                    self.groups[top_id] = g
        if vs & {"stew", "tax", "focus"}:
            fe._save_state(conn, state)

    def net_worth_parts(self, econ_st, t, tid, county, top, holder_gold, p, blob, seats, ecat, econ_mod):
        """R6: one title row's share of net worth (see MONTHLY_COLS). Pure read."""
        from db import finance_works as fw
        coin = int(t["gold"])
        if top["id"] == tid:
            coin += int(holder_gold)                  # the holder's purse, once, on his top title's row
        works = food = people = 0
        if county:
            cst = econ_mod.county(econ_st, county)
            coin += int(cst.get("folk_d") or 0)
            for k in (fw.works_of(blob).get("built") or {}):
                works += int((fw.WORKS.get(k) or {}).get("cost_d") or 0)
            for g, u in (cst.get("stock") or {}).items():
                if ecat.is_food(g):
                    food += int(round(float(u or 0) * econ_mod.price_d(econ_st, county, g)))
            people = int(p.get("total") or 0)
        if top["id"] == tid:
            seat = seats.get(tid)
            if seat:
                for g, u in ((econ_st.get("barns") or {}).get(seat) or {}).items():
                    if ecat.is_food(g):
                        food += int(round(float(u or 0) * ecat.good_base_d(g)))
        return {"nw_coin": coin, "nw_works": works, "nw_food": food, "nw_people": people,
                "net_worth": coin + works + food + people * NW_PERSON_D}

    # ---- sampling -------------------------------------------------------------
    def sample(self, conn, d, day_ord, label=None):
        from db import finance_engine as fe
        from db import econ as econ_mod
        from db import econ_catalog as ecat
        from db import finance_works as fw
        from db import finance_policy as fpol
        from db import finance_model as fm
        from db import manpower
        from db import ruler_ai
        month = label or f"{d.year:04d}-{d.month:02d}"
        acc = self.acc.pop(month, {}) if not label else {}
        state = fe._load_state(conn)
        titles, lieges, demesne = fe._bulk_world(conn)
        econ_st = econ_mod.load(conn)
        mst = manpower.load_state(conn)
        people = mst.get("counties") or {}
        wars = {w["id"]: w for w in self.active_wars(conn)}
        war_tops = set()
        for w in wars.values():
            war_tops.add(w["attacker_title"])
            war_tops.add(w["defender_title"])
        hrows = {}
        for r in rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                            "RETURN t.id, h.id, h.name, coalesce(h.gold, 0) "
                            "ORDER BY t.id, h.id"):
            hrows.setdefault(r[0], (r[1], r[2] or "", int(r[3])))
        by_holder = {}
        for t in titles.values():
            if t.get("holder"):
                by_holder.setdefault(t["holder"], []).append(t)

        def top_of(holder):
            return max(by_holder[holder], key=lambda t: (TIER_ORDER.get(t["tier"], 0), t["id"]))

        tr_in = {}
        for tid, amt in (acc.get("tribute_paid") or {}).items():
            lg = lieges.get(tid)
            if lg:
                tr_in[lg] = tr_in.get(lg, 0) + amt
        seats = self.conn_seats(conn)
        flight = state.get("flight_until") or {}
        out_rows = []
        gold_counts = []
        n_zero = n_forg = n_riot = 0
        for tid in sorted(titles):
            t = titles[tid]
            if t["tier"] not in TIER_ORDER:
                continue
            holder_cid, holder_name, holder_gold = hrows.get(tid, ("", "", 0))
            top = top_of(holder_cid) if holder_cid in by_holder else t
            dem = demesne.get(tid) or {}
            county = dem.get("county") or ""
            snap = (state.get("steward") or {}).get(tid) or {}
            honest = snap.get("honest")
            honest_s = "" if honest is None else (1 if honest else 0)
            pol = fpol.policy_of(state, top["id"])
            blob = {}
            try:
                blob = json.loads(dem.get("blob") or "{}") if county else {}
            except Exception:
                blob = {}
            built = len((fw.works_of(blob).get("built") or {})) if county else ""
            p = people.get(county) or {}
            band = food = ""
            if county and t["tier"] == "Count":
                band = econ_mod.band_of(econ_st, county)
                food = ecat.food_pd((econ_mod.county(econ_st, county).get("stock") or {}))
            barn = ""
            if top["id"] == tid:
                seat = seats.get(tid)
                if seat:
                    barn = econ_mod.barn_food_pd(econ_st, seat)
            realm_top = ruler_ai._realm_top(lieges, tid)
            at_war = int(tid in war_tops or realm_top in war_tops or top["id"] in war_tops)
            riot = int(bool(county) and int(flight.get(county, 0)) > day_ord)
            forg = int(acc.get("solvency_forgiven", {}).get(tid, 0))
            if t["tier"] == "Count" and not t["is_player"]:
                gold_counts.append(t["gold"])
                n_riot += riot
            n_zero += int(t["gold"] <= 0)
            n_forg += int(forg > 0)
            prev = self.prev.get(tid)
            delta = "" if prev is None else t["gold"] - prev[0]
            if prev is not None and prev[1] != holder_cid:
                self.event("holder_change", title=tid, old=prev[1], new=holder_cid,
                           tier=t["tier"], is_player=int(t["is_player"]))
            self.prev[tid] = (t["gold"], holder_cid)

            def a(field):
                # '' = the wrapper never fired this month (cannot attribute);
                # a fired wrapper with nothing for this title is a true 0
                if not county or field not in acc:
                    return ""
                return acc[field].get(tid, 0)

            nw = self.net_worth_parts(econ_st, t, tid, county, top, holder_gold, p, blob, seats, ecat, econ_mod)
            out_rows.append({
                **nw,
                "month": month, "title_id": tid, "title_name": t["name"],
                "tier": t["tier"], "is_player": int(t["is_player"]),
                "holder_cid": holder_cid, "holder_name": holder_name,
                "top_title_id": top["id"], "liege_title_id": lieges.get(tid, ""),
                "county_id": county, "gold": t["gold"], "holder_gold": holder_gold,
                "gold_delta_month": delta, "render_coin": a("render_coin"),
                "dues": a("dues"),
                # a Duke/King holds no demesne county, so a() would blank the tribute he sends up
                "tribute_paid": ((acc.get("tribute_paid") or {}).get(tid)
                                 if tid in (acc.get("tribute_paid") or {}) else a("tribute_paid")),
                "skim": a("skim"),
                "solvency_forgiven": forg if self.fires.get("ruler_ai.solvency") else "",
                "unrest": (state.get("unrest") or {}).get(tid, ""),
                "riot_active": riot,
                "tax_rate": (state.get("tax") or {}).get(tid, "customary"),
                "focus": pol.get("focus", ""), "trade_good": pol.get("trade_good", ""),
                "steward_cid": snap.get("cid", ""), "steward_stw": snap.get("stw", ""),
                "steward_honest": honest_s, "works_built": built,
                "pop_total": p.get("total", ""), "pop_cap": p.get("cap", ""),
                "food_band": band, "food_pd": food, "barn_pd": barn,
                "at_war": at_war,
                "group": "" if t["is_player"] else self.groups.get(tid, ""),
                "render_total": a("render_total"),
                "render_coin_net": a("render_coin_net"), "drain": a("drain"),
                "tribute_in": tr_in.get(tid, ""), "dues_raw": a("dues_raw"),
                "render_short": a("render_short"), "render_mine": a("render_mine"),
                "debt_status": ((state.get("npc_debt") or {}).get(tid) or {}).get("status", ""),
                "debt_d": ((state.get("npc_debt") or {}).get(tid) or {}).get("d", ""),
                "deserted": ((state.get("npc_debt") or {}).get(tid) or {}).get("deserted", ""),
                "corruption": (blob.get("corruption", "") if county else ""),
                "table": ((state.get("policy") or {}).get(tid) or {}).get("table", ""),
                "renown": (state.get("renown") or {}).get(tid, ""),
                "pressure": round(float(((state.get("pressure") or {}).get(tid) or {}).get("v", 0) or 0), 1)
                            if (state.get("pressure") or {}).get(tid) else "",
            })
        for r in out_rows:
            self.monthly_w.writerow(r)
        self.monthly_f.flush()
        # the macro-economy decision logs are capped in state: diff them each
        # month into events.jsonl so five years keep every entry
        seen = getattr(self, "_log_seen", None)
        if seen is None:
            seen = self._log_seen = set()
        for lk in ("npc_debt_log", "npc_ai_log", "risings_log"):
            for e in (state.get(lk) or []):
                try:
                    key = lk + json.dumps(e, sort_keys=True, default=str)
                except Exception:
                    continue
                if key in seen:
                    continue
                seen.add(key)
                self.event("log:" + lk, **({"entry": e} if not isinstance(e, dict) else
                                           {k: v for k, v in e.items() if k != "kind"} | {"what": e.get("kind", "")}))
        # the war ambitions (plans/war-ambition.md P1): born, stage, heir, declared, abandoned - in the war state
        try:
            from db import war_engine as _we
            for e in (_we._load_state(conn).get("ambition_log") or []):
                key = "ambition_log" + json.dumps(e, sort_keys=True, default=str)
                if key in seen:
                    continue
                seen.add(key)
                self.event("log:ambition_log", **({"entry": e} if not isinstance(e, dict) else
                                                  {k: v for k, v in e.items() if k != "kind"} | {"what": e.get("kind", "")}))
        except Exception as exc:
            print(f"[balance] ambition log skipped: {exc}")

        # read the variant BACK from the stored state (not from our pin tables)
        chk = {}
        if self.pin["stew"]:
            snaps = state.get("steward") or {}
            chk["stew_held"] = sum(1 for t, v in self.pin["stew"].items()
                                   if int((snaps.get(t) or {}).get("stw", -1)) == int(v))
            chk["stew_of"] = len(self.pin["stew"])
        if self.pin["tax"]:
            chk["tax_held"] = sum(1 for t, v in self.pin["tax"].items()
                                  if (state.get("tax") or {}).get(t) == v)
            chk["tax_of"] = len(self.pin["tax"])
        if self.pin["focus"]:
            chk["focus_held"] = sum(
                1 for t, (f, g) in self.pin["focus"].items()
                if fpol.policy_of(state, t).get("focus") == f
                and fpol.policy_of(state, t).get("trade_good") == g)
            chk["focus_of"] = len(self.pin["focus"])
        if chk:
            self.variant_check[month] = chk

        # war dead: every NEW entry of the war builder's bounded log -> events.jsonl 'war_dead'
        # (war_state['war_dead_log'] = [{day, war, cb, title, tier, county, n}]; a copy in the manpower
        # state is read too if that is where it was written). Keyed by content, not index: the log is capped.
        try:
            from db import war_engine as _we_d
            from db import manpower as _mp_d
            logs = list(_we_d._load_state(conn).get("war_dead_log") or [])                 + list(_mp_d.load_state(conn).get("war_dead_log") or [])
            seen_d = getattr(self, "_dead_seen", None)
            if seen_d is None:
                seen_d = self._dead_seen = set()
            for e in logs:
                if not isinstance(e, dict):
                    continue
                key = json.dumps(e, sort_keys=True, default=str)
                if key in seen_d:
                    continue
                seen_d.add(key)
                self.event("war_dead", **{k: v for k, v in e.items() if k != "kind"})
        except Exception as exc:
            print(f"[balance] war_dead log skipped: {exc}")

        # wars: diff
        for wid, w in wars.items():
            if wid not in self.prev_wars and not label:
                self.event("war_declared", war=wid, attacker=w["attacker_title"],
                           defender=w["defender_title"], cb=w["cb"])
        for wid, w in self.prev_wars.items():
            if wid not in wars and not label:
                st = rows(conn, "MATCH (x:WarNode {id: $i}) RETURN x.status, x.score",
                          {"i": wid})
                self.event("war_ended", war=wid, attacker=w["attacker_title"],
                           defender=w["defender_title"],
                           status=st[0][0] if st else "", score=st[0][1] if st else "")
        self.prev_wars = wars

        # world row + merchants + coin
        chars = rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                           "RETURN c.id, coalesce(c.gold, 0), c.roles")
        total_char = sum(int(r[1]) for r in chars)
        merch = sorted((int(r[1]) for r in chars
                        if MERCHANT_ROLES & {str(x).strip().lower() for x in (r[2] or [])}),
                       reverse=True)
        tot_title = sum(int(t["gold"]) for t in titles.values())
        hold_gold = sum(int(h[2]) for h in hrows.values())
        msum = sum(merch)
        dead_chars = rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true "
                                "RETURN coalesce(sum(c.gold), 0)")
        # scarcity v2.15: the commoners' and the church's purses live in the econ state
        try:
            from db import econ as _ec_w
            _cs = (_ec_w.load(conn).get("counties") or {}).values()
            tot_folk = sum(int(c.get("folk_d") or 0) for c in _cs if isinstance(c, dict))
            tot_church = sum(int(c.get("church_d") or 0) for c in _cs if isinstance(c, dict))
        except Exception:
            tot_folk = tot_church = 0
        total_coin_all = (tot_title + total_char + int(dead_chars[0][0] if dead_chars else 0)
                          + tot_folk + tot_church)
        self.world_w.writerow({
            "month": month, "n_titles": len(out_rows), "total_title_gold": tot_title,
            "total_holder_gold": hold_gold, "total_merchant_gold": msum,
            "wars_active": len(wars), "riots": n_riot, "titles_at_zero": n_zero,
            "titles_forgiven": n_forg, "gini_count_gold": round(gini(gold_counts), 4),
            "total_coin_all": total_coin_all, "merchant_count": len(merch),
            "total_folk_gold": tot_folk, "total_church_gold": tot_church,
            "merchant_gold_top10_share": round(sum(merch[:10]) / msum, 4) if msum else "",
            "merchant_gold_max": merch[0] if merch else "",
        })
        self.world_f.flush()

        # money flows (this month's minted/burned)
        # B2: sample() runs on the 2nd of the NEXT month, so the month just played was filed under the
        # previous key - popping only `month` wrote the new month's first two days and lost the rest.
        # Every month before this label goes out under its own; the open one waits.
        for fmonth in sorted(k for k in self.flows if k < month):
            for why, (mint, burn, n) in sorted(self.flows.pop(fmonth).items()):
                self.flows_w.writerow({"month": fmonth, "why": why, "minted_d": mint,
                                       "burned_d": burn, "n": n})
        self.flows_f.flush()

        # prices (read-only) - every good since the scarcity epic (was a 9-good basket)
        from db import econ_catalog as _ec
        for cid in sorted((econ_st.get("counties") or {})):
            stock = econ_mod.county(econ_st, cid).get("stock") or {}
            for g in sorted(_ec.GOODS):
                try:
                    tgt = round(float(econ_mod.target_of(econ_st, cid, g)), 2)
                except Exception:
                    tgt = ""
                self.prices_w.writerow({"month": month, "county_id": cid, "good": g,
                                        "price_d": econ_mod.price_d(econ_st, cid, g),
                                        "stock": round(float(stock.get(g, 0.0) or 0.0), 2),
                                        "target": tgt})
        self.prices_f.flush()
        # the county's food and staples (fields read with .get: some arrive with the epic)
        try:
            from db import manpower as _mp
            mst = _mp.load_state(conn).get("counties") or {}
        except Exception:
            mst = {}
        for cid in sorted((econ_st.get("counties") or {})):
            c = econ_mod.county(econ_st, cid)
            stock = c.get("stock") or {}
            mp = mst.get(cid) or {}
            people = int(mp.get("total") or 0)
            food_pd = float(_ec.food_pd(stock))
            need_m = _mp.effective_mouths(mp) * float(_ec.WEEKLY_NEED_PER_PERSON) * 4.333   # F5: adults + 0.6 x children
            inds = c.get("industries") or []
            self.food_w.writerow({
                "month": month, "county_id": cid, "people": people, "band": c.get("band") or "",
                "grain": round(float(stock.get("grain_sack", 0.0) or 0.0), 1),
                "food_pd": round(food_pd, 1), "need_pd_month": round(need_m, 1),
                "store_months": round(food_pd / need_m, 2) if need_m > 0 else "",
                "seed": c.get("seed", ""), "goods_met": c.get("goods_met", ""),
                "arable": mp.get("arable_fields", mp.get("arable", "")), "cap": mp.get("cap", ""),
                "industries": sum(1 for i in inds if int(i.get("level") or 0) > 0),
                "ind_levels": sum(int(i.get("level") or 0) for i in inds)})
        self.food_f.flush()

    def conn_seats(self, conn):
        return getattr(conn, "__dict__", {}).get("_sov_title_seats") or {}

    def active_wars(self, conn):
        from db import war_engine
        try:
            return war_engine.active_wars(conn)
        except Exception:
            return []

    # ---- main -------------------------------------------------------------------
    def run(self):
        a = self.a
        if os.path.exists(os.path.join(self.out, "world")):
            sys.exit(f"refusing: {self.out}\\world already exists")
        os.makedirs(os.path.join(self.out, "world"))
        src = os.path.abspath(a.src)
        dst = os.path.join(self.out, "world", "world.kuzu")
        shutil.copy2(src, dst)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", dst + ".wal")
        os.environ["SOVEREIGN_WORLD_DIR"] = os.path.join(self.out, "world")

        import kuzu_stmt_cache
        kuzu_stmt_cache.install()
        tee = Tee(sys.stdout)
        sys.stdout = tee

        conn = ReopenableConn(dst)
        self.configure_engines(conn)
        self.setup_variant(conn)
        self.install_wrappers()
        self.install_pass_timers()

        gs = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        start = date_of(gs[0][0])
        days = int(a.days) if a.days else int(round(a.years * 365))
        t0 = time.time()
        self.events_f = open(os.path.join(self.out, "events.jsonl"), "a", encoding="utf-8")
        self.monthly_f = open(os.path.join(self.out, "monthly.csv"), "w", newline="", encoding="utf-8")
        self.monthly_w = csv.DictWriter(self.monthly_f, MONTHLY_COLS)
        self.monthly_w.writeheader()
        self.world_f = open(os.path.join(self.out, "world_monthly.csv"), "w", newline="", encoding="utf-8")
        self.world_w = csv.DictWriter(self.world_f, WORLD_COLS)
        self.world_w.writeheader()
        self.flows_f = open(os.path.join(self.out, "money_flows.csv"), "w", newline="", encoding="utf-8")
        self.flows_w = csv.DictWriter(self.flows_f, ["month", "why", "minted_d", "burned_d", "n"])
        self.flows_w.writeheader()
        self.prices_f = open(os.path.join(self.out, "prices.csv"), "w", newline="", encoding="utf-8")
        self.prices_w = csv.DictWriter(self.prices_f, ["month", "county_id", "good", "price_d",
                                                       "stock", "target"])
        self.prices_w.writeheader()
        # scarcity epic: the county's food and staples, one row a county a month
        self.food_f = open(os.path.join(self.out, "county_econ.csv"), "w", newline="", encoding="utf-8")
        self.food_w = csv.DictWriter(self.food_f, ["month", "county_id", "people", "band",
                                                   "grain", "food_pd", "need_pd_month",
                                                   "store_months", "seed", "goods_met",
                                                   "arable", "cap", "industries", "ind_levels"])
        self.food_w.writeheader()

        import tick_engine
        self.cur_date = start
        self.cur_month = f"{start.year:04d}-{start.month:02d}"
        peak = rss_mb()
        month_t = time.time()
        month_day0 = 0
        sampled = 0
        self.write_meta(start, start, 0, t0, peak, final=False)
        # a baseline sample of the starting state (no flows yet)
        self.sample(conn, start, start.toordinal(), label="start")
        sampled += 1
        day = start
        for i in range(1, days + 1):
            day = start + datetime.timedelta(days=i)
            self.cur_date = day
            self.cur_month = f"{day.year:04d}-{day.month:02d}"
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480",
                         {"d": day})
            try:
                tick_engine.run_day_passes(day.toordinal(), [])
            except Exception as exc:
                print(f"[balance] run_day_passes raised on {day}: {exc!r}")
                self.fire("run_day_passes_raised")
            if day.day == 2 and (day.year, day.month) != (start.year, start.month):
                self.sample(conn, day, day.toordinal())
                sampled += 1
                peak = max(peak, rss_mb())
                el = time.time() - t0
                n = i - month_day0
                print(f"[balance] {day} elapsed {el:.0f}s  {(time.time() - month_t) / max(1, n):.2f} s/day"
                      f"  rss {rss_mb():.0f} MB", flush=True)
                month_t, month_day0 = time.time(), i
                self.write_meta(start, day, i, t0, peak, final=False)
            if i % 30 == 0:
                conn.reopen()
        wall = time.time() - t0
        peak = max(peak, rss_mb())
        self.write_meta(start, day, days, t0, peak, final=True)
        print(f"[balance] done: {days} days, {wall:.0f}s, {wall / max(1, days):.2f} s/game-day, "
              f"peak rss {peak:.0f} MB", flush=True)
        conn.close()

    def configure_engines(self, conn):
        """The subset of main.py's boot the day passes lean on (each guarded;
        a failure is printed and recorded, never fatal)."""
        self.configure_errors = []

        def attempt(label, fn):
            try:
                fn()
            except Exception as exc:
                self.configure_errors.append(f"{label}: {exc!r}")
                print(f"[balance] configure {label} skipped: {exc!r}")

        import tick_engine
        attempt("tick_engine", lambda: tick_engine.configure(conn, None, lambda: {}))
        route = {}

        def _route():
            from db.travel_routing import RouteEngine
            route["e"] = RouteEngine(conn)
        attempt("route_engine", _route)

        def mod(name, *args):
            def f():
                import importlib
                m = importlib.import_module(f"db.{name}")
                m.configure(conn, *args)
            return f
        def _travel():
            import travel_api
            self.locs = {}
            travel_api.configure(conn, route["e"], set_room=self.locs.__setitem__,
                                 enrich=None)
        attempt("travel_api", _travel)
        attempt("noble_travel", lambda: mod("noble_travel", route["e"])())
        attempt("post_engine", lambda: mod("post_engine", route["e"])())
        for n in ("finance_engine", "justice_engine", "lifecycle_engine",
                  "war_engine", "errand_engine", "appointment_engine",
                  "valet_engine"):
            attempt(n, mod(n))

        def religion():
            from db import religion as _r
            from db import religion_mechanics as _rm
            _rm.ensure_schema(conn)
            _r.ensure_religions(conn)
            _r.ensure_state_religions(conn)
            _r.ensure_character_faiths(conn)
            from db import holy_sites as _hs      # plan v2.18 B: the faiths' holy sites, as the game's boot doctor does
            _hs.ensure(conn)
        attempt("religion doctor", religion)

    def write_meta(self, start, end, days_done, t0, peak, final):
        wall = time.time() - t0
        tee = sys.stdout if isinstance(sys.stdout, Tee) else None
        meta = {
            "variant": self.a.variant, "skipped_passes": sorted(self.skip),
            "court_plots": dict(self.cp_totals),
            "pass_seconds": {k: round(v, 2) for k, v in sorted(
                self.pass_s.items(), key=lambda kv: -kv[1])},
            "variant_check": self.variant_check,
            "split_seed": self.a.split_seed,
            "src": os.path.abspath(self.a.src), "final": final,
            "start": str(start), "end": str(end), "days_done": days_done,
            "wall_s": round(wall, 1),
            "s_per_game_day": round(wall / max(1, days_done), 3),
            "peak_rss_mb": round(peak, 1),
            "wrapper_fires": dict(sorted(self.fires.items())),
            "variant_holds": self.held, "variant_drift": self.drift,
            "groups": self.groups,
            "pins": {k: {str(a): b for a, b in v.items()} for k, v in self.pin.items()},
            "engine_passes_skipped": dict(tee.skipped) if tee else {},
            "engine_skip_samples": dict(tee.samples) if tee else {},
            "configure_errors": getattr(self, "configure_errors", []),
            "notes": [
                "tribute_paid is the engine's own render_of[tid]['tribute'] (a Count's hop) plus finance_engine._tribute_cascade's tribute_up_of (dukes/kings up their chain), not an estimate",
                "NPC titles run no finance_policy.month_step: riot flags/flight never arm for NPC counties; riot_active reads state['flight_until']",
                "an NPC title's finance steward is its HOLDER (snapshot cid == holder): finance_audit skims only when the snapshot cid differs",
                "purse minted/burned excludes the finance month's own gold deltas, which do not go through purse; the one named exception is the mines (flow 'mines', a mint recorded from render_of mine_d)",
                "stew groups key on the holder's id (a Character stat); tax on the title; focus on the holder's top title",
            ],
        }
        with open(os.path.join(self.out, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1, default=str)


def gini(vals):
    v = sorted(max(0, int(x)) for x in vals)
    n, s = len(v), sum(v)
    if n == 0 or s == 0:
        return 0.0
    cum = sum((i + 1) * x for i, x in enumerate(v))
    return (2.0 * cum) / (n * s) - (n + 1.0) / n


def _hold_awake():
    """Keep Windows from sleeping while this run lives (the user's PC sleeps
    after ~3 hours idle and a sleep freezes the run - 10-24 lost 3h12m).
    ES_CONTINUOUS | ES_SYSTEM_REQUIRED on this thread; released when the
    process exits. No power setting is changed."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except Exception:
        pass


def stew_report(out_dir, file=None):
    """R6: print stw18 vs stw3 from a finished (or running) run's monthly.csv: per-group titles and the
    NET WORTH parts in the first and last month sampled, the change, and the change per matched pair
    (the groups are matched pairs, so the total difference is the steward's, not the draw's)."""
    out = file or sys.stdout
    path = os.path.join(out_dir, "monthly.csv")
    with open(path, newline="", encoding="utf-8") as f:
        data = list(csv.DictReader(f))
    months = sorted({r["month"] for r in data if re.match(r"^\d{4}-\d{2}$", r["month"])})
    if not months:
        print("stew-report: no monthly rows in " + path, file=out)
        return {}
    cols = ("nw_coin", "nw_works", "nw_food", "nw_people", "net_worth")
    res = {}
    for g in ("stw18", "stw3"):
        for m in (months[0], months[-1]):
            sel = [r for r in data if r["month"] == m and not int(r.get("is_player") or 0)
                   and g in (r.get("group") or "").split("|")]
            res[(g, m)] = {c: sum(int(float(r.get(c) or 0)) for r in sel) for c in cols}
            res[(g, m)]["titles"] = len(sel)
    print(f"stew-report {out_dir}: {months[0]} -> {months[-1]}", file=out)
    print(f"{'group':6} {'month':8} {'titles':>6} " + " ".join(f"{c:>11}" for c in cols), file=out)
    for g in ("stw18", "stw3"):
        for m in (months[0], months[-1]):
            r = res[(g, m)]
            print(f"{g:6} {m:8} {r['titles']:>6} " + " ".join(f"{r[c]:>11}" for c in cols), file=out)
    print("change over the run (last - first):", file=out)
    for g in ("stw18", "stw3"):
        d = {c: res[(g, months[-1])][c] - res[(g, months[0])][c] for c in cols}
        print(f"{g:6} " + " ".join(f"{c}={d[c]:+d}" for c in cols), file=out)
    d18 = res[("stw18", months[-1])]["net_worth"] - res[("stw18", months[0])]["net_worth"]
    d3 = res[("stw3", months[-1])]["net_worth"] - res[("stw3", months[0])]["net_worth"]
    print(f"net worth change stw18 - stw3 = {d18 - d3:+d} pence "
          f"(start gap {res[('stw18', months[0])]['net_worth'] - res[('stw3', months[0])]['net_worth']:+d})", file=out)
    # war dead per year, from events.jsonl (the war_dead entries the sampler copied from the war log)
    dead = {}
    ev_path = os.path.join(out_dir, "events.jsonl")
    if os.path.exists(ev_path):
        with open(ev_path, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("kind") == "war_dead":
                    y = str(e.get("date", ""))[:4]
                    dead[y] = dead.get(y, 0) + int(e.get("n", e.get("gone", 0)) or 0)
    print("war dead per year: " + (", ".join(f"{y}={n}" for y, n in sorted(dead.items())) or "none logged"),
          file=out)
    return res


def main():
    _hold_awake()
    ap = argparse.ArgumentParser()
    ap.add_argument("--stew-report", metavar="RUN_DIR", default="",
                    help="print stw18 vs stw3 net worth from RUN_DIR/monthly.csv and exit")
    ap.add_argument("--src")
    ap.add_argument("--out")
    ap.add_argument("--variant", default="base",
                    help="base | stew | tax | focus | notrade (a comma list stacks "
                         "them: SMOKE use only, the group label joins with '|')")
    ap.add_argument("--skip", default="",
                    help="comma list of day-pass MODULES to switch off (e.g. "
                         "needs,affect,memory_hygiene); recorded in meta.json")
    ap.add_argument("--years", type=float, default=10)
    ap.add_argument("--days", type=int, default=0)
    ap.add_argument("--split-seed", default="balance1")
    args = ap.parse_args()
    if args.stew_report:
        stew_report(args.stew_report)
        return
    if not args.src or not args.out:
        ap.error("--src and --out are required (unless --stew-report)")
    Sim(args).run()
    if "stew" in {x.strip() for x in str(args.variant).split(",")}:
        stew_report(os.path.abspath(args.out))


if __name__ == "__main__":
    main()
