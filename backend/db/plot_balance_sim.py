"""plot_balance_sim.py - Epic C phase C4 Part 5: the decade balance sim for the off-screen court plots.

Runs the REAL non-LLM world sim day by day on a COPY of a booted world and measures the pace of the
plots db/court_plots.py starts, so the knobs (MOTIVE_THRESHOLD, KILL_SCORE_GATE, P_START_*, the leak
bases, COOLDOWN_DAYS) are tuned from numbers, never capped.

    python backend/db/plot_balance_sim.py --src <booted world.kuzu> --out <dir> [--years 10] [--mode full|light]

  full  = tick_engine.run_day_passes (every engine: lifecycle, war, finance + risings, justice, word ...)
          This is the honest decade: grievances accumulate from real deaths, claims, wrongs and
          risings pressure.
  light = lifecycle + court_plots + dungeon + justice only (~1.6 s/day, no macro economy, so the
          risings pressure term stays quiet).
  plots = court_plots.daily_pass ALONE (~0.4 s/day): nobody ages or dies, so it measures the engine's
          own cost and its first months; the weekly probe uses it.

Use the main checkout's venv python with the repo's backend/ importable. The source world is COPIED
(opening Kuzu read-write mutates it); the live world is never opened. The Kuzu database is closed and
reopened every FOLD_DAYS simulated days (Kuzu Law 6/12: the uncheckpointed WAL slows a long run).

What is measured (summary.json, printed as a decade table):
  plots started per year, by (kind, aim) and by top motive; outcome shares (succeeded / failed /
  exposed / abandoned / still open); assassinations = succeeded kill plots whose target is dead,
  split by poison vs blade and by who the target was (ruler / heir / councillor / other); cured
  poisonings; depositions (the risings log's 'rising' entries) and how many hit a ruler an undermine
  plot had been aimed at; ms/day and queries/day for the whole day and for court_plots alone.
Tuning only reads the world; nothing here writes a plot, a death or a coin.
"""
import argparse
import datetime
import gc
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

FOLD_DAYS = 365


def _hold_awake():
    """ES_CONTINUOUS | ES_SYSTEM_REQUIRED: the PC sleeps after ~3 h idle and a sleep freezes a
    long run (10-24 lost 3h12m). No power setting is changed; released when the process exits."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except Exception:
        pass


class CountingConn:
    """A Kuzu connection that counts executes and can be closed and reopened under every holder
    (folds the WAL). The counter is how the sim measures queries/day."""

    def __init__(self, path):
        import kuzu
        self.kuzu = kuzu
        self.path = path
        self.n = 0
        self.db = kuzu.Database(path)
        self.real = kuzu.Connection(self.db)

    def execute(self, *a, **k):
        self.n += 1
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
        try:
            self.real.close()
        finally:
            self.db.close()


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _date_of(v):
    return v.date() if hasattr(v, "date") else v


def _configure(conn):
    """The slice of main.py's boot the day passes lean on (balance_sim's own list), each guarded."""
    import types
    from db import balance_sim
    stub = types.SimpleNamespace(configure_errors=[], locs={})
    try:
        balance_sim.Sim.configure_engines(stub, conn)
    except Exception as exc:
        print(f"[plot_sim] configure raised: {exc!r}")
    for e in stub.configure_errors:
        print(f"[plot_sim] configure skipped: {e}")
    return stub.configure_errors


def world_coin(conn):
    """Pence held by souls and by titles: what court_plots may MOVE (skim, dues) but never mint."""
    a = _rows(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")
    b = _rows(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")
    return int(a[0][0] or 0) + int(b[0][0] or 0)


def _plot_rows(conn):
    return _rows(conn, "MATCH (p:PlotNode) RETURN p.id, p.kind, p.aim, p.leader_id, p.target_id, "
                       "p.court_id, p.state, p.started_min, p.detail ORDER BY p.id ASC")


def _target_role(conn, target_id, court_id):
    """ruler / heir / councillor / other, as of the moment the plot was first seen."""
    try:
        return _target_role_inner(conn, target_id)
    except Exception as exc:
        print(f"[plot_sim] role lookup failed: {exc!r}")
        return "other"


def _target_role_inner(conn, target_id):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, ''), "
                    "coalesce(c.is_dead, false), coalesce(c.roles, [])", {"c": target_id})
    if not r:
        return "other"
    if _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id "
                   "ORDER BY t.id ASC LIMIT 1", {"c": target_id}):
        return "ruler"
    if str(r[0][0] or ""):
        return "councillor"
    if _rows(conn, "MATCH (c:Character {id: $c})-[h:HEIR_TO]->(:TitleNode) RETURN h.line_of_succession "
                   "ORDER BY h.line_of_succession ASC LIMIT 1", {"c": target_id}):
        return "heir"
    return "other"


def _fingerprint(conn):
    """Courts and the living souls: how big a world this is."""
    courts = _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                         "WHERE NOT coalesce(h.is_dead, false) "
                         "RETURN count(DISTINCT h.id)")
    return {"rulers": int(courts[0][0]) if courts else 0}


def count_courts(conn):
    """The courts this engine can run: the distinct fortifications that house a living title-holder.
    Counted as court_plots does (the world map), so the pace scales by the real court count."""
    try:
        from db import court_plots
        world = court_plots._world_rulers(conn)
        n = len(world.get("court_ruler") or {}) if isinstance(world, dict) else 0
        if n:
            return n
    except Exception as exc:
        print(f"[plot_sim] court count fell back: {exc!r}")
    return max(1, _fingerprint(conn)["rulers"])


def run_sim(src_db, work_dir, *, years=10.0, days=0, mode="full", quiet=False, fold_days=FOLD_DAYS,
            knobs=None):
    """Copy src_db into work_dir, run `years` (or `days`) of simulated days, and return the summary
    dict (also written to work_dir/summary.json). `mode` is 'full' or 'light' (see the module doc)."""
    _hold_awake()
    os.makedirs(work_dir, exist_ok=True)
    dst = os.path.join(work_dir, "plot_sim.kuzu")
    for sfx in ("", ".wal"):
        if os.path.exists(dst + sfx):
            os.remove(dst + sfx)
        if os.path.exists(src_db + sfx):
            shutil.copyfile(src_db + sfx, dst + sfx)
    os.environ["SOVEREIGN_WORLD_DIR"] = os.path.dirname(dst)
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
    conn = CountingConn(dst)
    import tick_engine
    from db import court_plots, schema
    applied = {}
    for name, val in (knobs or {}).items():       # tuning runs: override a court_plots module knob
        cur = getattr(court_plots, name)
        if isinstance(cur, dict):
            val = {**cur, **val}
        setattr(court_plots, name, val)
        applied[name] = val
    schema.ensure_migrations(conn)
    cfg_errors = _configure(conn)
    court_plots.ensure_schema(conn)

    start = _date_of(_rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0])
    n_days = int(days) if days else int(round(years * 365))
    # stamp the cursor so the first pass runs ONE day, not a replay of history
    court_plots.seed_state(conn, start.toordinal())
    courts = count_courts(conn)
    if not quiet:
        print(f"[plot_sim] {mode} mode, {n_days} days from {start}, {courts} courts", flush=True)

    # --- instrumentation: court_plots time and queries, per day ---
    cp_ms, cp_q = [], []
    cp_tot = {"days": 0, "courts": 0, "started": 0, "exposed": 0, "struck": 0,
              "succeeded": 0, "abandoned": 0, "treated": 0}
    orig_cp = court_plots.daily_pass

    def timed_cp(c, today_ord, events=None):
        q0, t0 = conn.n, time.perf_counter()
        try:
            r = orig_cp(c, today_ord, events)
        finally:
            cp_ms.append((time.perf_counter() - t0) * 1000.0)
            cp_q.append(conn.n - q0)
        if isinstance(r, dict):
            for k in cp_tot:
                cp_tot[k] += int(r.get(k, 0) or 0)
        return r
    court_plots.daily_pass = timed_cp

    seen = {}                # plot id -> {"role": target role at first sight, "year": n}
    day_ms, day_q = [], []
    risings_seen = {}
    cure_seen = 0

    def read_risings():
        try:
            from db import finance_engine, risings
            st = finance_engine._load_state(conn)
            for e in (st.get(risings.LOG_KEY) or []):
                if e.get("kind") == "rising":
                    risings_seen[(int(e.get("day", 0)), str(e.get("ruler", "")))] = dict(e)
        except Exception as exc:
            print(f"[plot_sim] risings log unreadable: {exc!r}")

    def register_new():
        for pid, kind, aim, lead, tgt, court, state, smin, det in _plot_rows(conn):
            if pid not in seen:
                try:
                    d = json.loads(det or "{}")
                except Exception:
                    d = {}
                if not d.get("c4_plot"):
                    seen[pid] = {"skip": True}
                    continue
                seen[pid] = {"role": _target_role(conn, tgt, court), "kind": kind, "aim": aim,
                             "target": tgt, "leader": lead, "court": court,
                             "year": int(max(0, (int(smin) // 1440 - start.toordinal()) // 365)),
                             "motive": str(d.get("motive") or "")}

    t_start = time.time()
    day = start
    if mode == "light":
        from db import lifecycle_engine, dungeon, justice_engine
    coin0 = world_coin(conn)
    for i in range(1, n_days + 1):
        day = start + datetime.timedelta(days=i)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480", {"d": day})
        q0, t0 = conn.n, time.perf_counter()
        try:
            if mode == "full":
                tick_engine.run_day_passes(day.toordinal(), [])
            elif mode == "plots":
                court_plots.daily_pass(conn, day.toordinal(), [])
            else:
                ev = []
                lifecycle_engine.daily_pass(conn, day.toordinal(), ev)
                court_plots.daily_pass(conn, day.toordinal(), ev)
                dungeon.daily_step(conn, day.toordinal(), ev)
                justice_engine.daily_pass(conn, day.toordinal(), ev)
        except Exception as exc:
            print(f"[plot_sim] day {day} raised: {exc!r}")
        day_ms.append((time.perf_counter() - t0) * 1000.0)
        day_q.append(conn.n - q0)
        if i % 7 == 0:
            register_new()
        if i % 30 == 0:
            read_risings()
        if i % fold_days == 0:
            conn.reopen()
            register_new()
            read_risings()
            part = summarise(conn, seen, risings_seen, start, i, courts, day_ms, day_q, cp_ms, cp_q,
                             cp_tot, time.time() - t_start, mode, cfg_errors)
            part["knobs"] = applied
            with open(os.path.join(work_dir, f"summary_year{i // 365}.json"), "w", encoding="utf-8") as f:
                json.dump(part, f, indent=1, default=str)
            if not quiet:
                print(f"[plot_sim] YEAR {i // 365}: plots {part['plots_started']} kinds "
                      f"{part['plots_by_kind_aim']} assassinations {part['assassinations']} "
                      f"depositions {part['depositions_total']}", flush=True)
        if not quiet and i % 90 == 0:
            el = time.time() - t_start
            print(f"[plot_sim] day {i}/{n_days} {day}  plots seen "
                  f"{sum(1 for v in seen.values() if not v.get('skip'))}  "
                  f"{el:.0f}s elapsed  {el / i:.2f} s/day", flush=True)
    register_new()
    read_risings()
    wall = time.time() - t_start
    court_plots.daily_pass = orig_cp

    summary = summarise(conn, seen, risings_seen, start, n_days, courts, day_ms, day_q, cp_ms, cp_q,
                        cp_tot, wall, mode, cfg_errors)
    summary["knobs"] = applied
    summary["world_coin_before"], summary["world_coin_after"] = coin0, world_coin(conn)
    summary["unmotivated_plots"] = unmotivated(conn)
    with open(os.path.join(work_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, default=str)
    conn.close()
    return summary


def unmotivated(conn):
    """c4 plots whose detail carries no motive (must be 0: every plot is willed by a motive)."""
    n = 0
    for r in _plot_rows(conn):
        try:
            d = json.loads(r[8] or "{}")
        except Exception:
            d = {}
        if d.get("c4_plot") and not str(d.get("motive") or ""):
            n += 1
    return n


def _pct(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    return float(s[min(len(s) - 1, int(len(s) * p))])


def summarise(conn, seen, risings_seen, start, n_days, courts, day_ms, day_q, cp_ms, cp_q, cp_tot,
              wall, mode, cfg_errors):
    years = n_days / 365.0
    mine = {pid: v for pid, v in seen.items() if not v.get("skip")}
    rows = {r[0]: r for r in _plot_rows(conn)}
    by_kind, by_motive, by_year, outcome, roles = {}, {}, {}, {}, {}
    deaths = {"poison": 0, "blade": 0}
    deaths_by_role = {"ruler": 0, "heir": 0, "councillor": 0, "other": 0}
    cured = 0
    exposed = 0
    undermine_targets = set()
    for pid, v in mine.items():
        r = rows.get(pid)
        if not r:
            continue
        state = str(r[6])
        try:
            det = json.loads(r[8] or "{}")
        except Exception:
            det = {}
        k = f"{v['kind']}/{v['aim']}"
        by_kind[k] = by_kind.get(k, 0) + 1
        by_motive[v["motive"] or "?"] = by_motive.get(v["motive"] or "?", 0) + 1
        by_year[v["year"]] = by_year.get(v["year"], 0) + 1
        roles[v["role"]] = roles.get(v["role"], 0) + 1
        if v["kind"] == "undermine":
            undermine_targets.add(v["target"])
        was_exposed = bool(det.get("exposed_day")) or state == "exposed"
        exposed += 1 if was_exposed else 0
        outcome[state] = outcome.get(state, 0) + 1
        if v["kind"] == "kill" and state in ("succeeded", "struck"):
            t = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
                      {"c": v["target"]})
            dead = bool(t and t[0][0])
            if dead:
                deaths[v["aim"]] = deaths.get(v["aim"], 0) + 1
                deaths_by_role[v["role"]] = deaths_by_role.get(v["role"], 0) + 1
            elif v["aim"] == "poison":
                cured += 1
    pl = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id ASC LIMIT 1")
    pid_player = str(pl[0][0]) if pl else ""
    lethal_on_player = sum(1 for v in mine.values() if v["kind"] == "kill" and v["target"] == pid_player)
    plots_on_player = sum(1 for v in mine.values() if v["target"] == pid_player)
    depos = list(risings_seen.values())
    depos_on_plotted = sum(1 for e in depos if str(e.get("ruler", "")) in undermine_targets)
    started = len(mine)
    assassinations = deaths["poison"] + deaths["blade"]
    per_court_decade = 40.0 / max(1, courts) * 10.0 / max(0.1, years)   # scale to 40 courts, 10 years
    s = {
        "mode": mode, "world_courts": courts, "years": round(years, 2), "days": n_days,
        "wall_s": round(wall, 1), "configure_errors": cfg_errors,
        "plots_started": started,
        "plots_per_year_by_year": {str(y + 1): by_year.get(y, 0) for y in range(int(years + 0.999))},
        "plots_by_kind_aim": dict(sorted(by_kind.items(), key=lambda kv: -kv[1])),
        "plots_by_motive": dict(sorted(by_motive.items(), key=lambda kv: -kv[1])),
        "target_roles": roles,
        "outcome_states": dict(sorted(outcome.items(), key=lambda kv: -kv[1])),
        "plots_exposed": exposed,
        "discovery_rate": round(exposed / max(1, started), 3),
        "assassinations": assassinations, "assassinations_poison": deaths["poison"],
        "assassinations_blade": deaths["blade"], "assassinations_by_target": deaths_by_role,
        "poison_cured_or_survived": cured,
        "depositions_total": len(depos), "depositions_on_plotted_rulers": depos_on_plotted,
        "lethal_on_player": lethal_on_player, "plots_on_player": plots_on_player,
        "undermine_plots": sum(v for k, v in by_kind.items() if k.startswith("undermine")),
        "court_plots_totals": cp_tot,
        "scaled_to_40_courts_decade": {
            "plots": round(started * per_court_decade, 1),
            "assassinations": round(assassinations * per_court_decade, 1),
            "depositions": round(len(depos) * per_court_decade, 1)},
        "cost": {
            "avg_daily_ms": round(sum(day_ms) / max(1, len(day_ms)), 2),
            "p95_daily_ms": round(_pct(day_ms, 0.95), 2),
            "avg_daily_queries": round(sum(day_q) / max(1, len(day_q)), 1),
            "court_plots_avg_ms": round(sum(cp_ms) / max(1, len(cp_ms)), 2),
            "court_plots_p95_ms": round(_pct(cp_ms, 0.95), 2),
            "court_plots_max_ms": round(max(cp_ms), 2) if cp_ms else 0.0,
            "court_plots_avg_queries": round(sum(cp_q) / max(1, len(cp_q)), 1),
            "court_plots_p95_queries": round(_pct(cp_q, 0.95), 1),
        },
    }
    return s


def print_table(s, file=None):
    out = file or sys.stdout
    print("\n=== PLOT BALANCE (" + s["mode"] + f"): {s['world_courts']} courts, {s['years']} years, "
          f"{s['days']} days, wall {s['wall_s']}s ===", file=out)
    print(f"plots started: {s['plots_started']}   by year: {s['plots_per_year_by_year']}", file=out)
    print("by (kind/aim):", s["plots_by_kind_aim"], file=out)
    print("by motive:", s["plots_by_motive"], file=out)
    print("target roles:", s["target_roles"], file=out)
    print("outcome states:", s["outcome_states"], f"exposed={s['plots_exposed']} "
          f"(discovery {s['discovery_rate']})", file=out)
    print(f"ASSASSINATIONS: {s['assassinations']} (poison {s['assassinations_poison']}, blade "
          f"{s['assassinations_blade']}) by target {s['assassinations_by_target']}; poisoned but "
          f"alive {s['poison_cured_or_survived']}", file=out)
    print(f"depositions: {s['depositions_total']} (on rulers an undermine plot had targeted: "
          f"{s['depositions_on_plotted_rulers']}); undermine plots {s['undermine_plots']}", file=out)
    print("scaled to 40 courts x 10 years:", s["scaled_to_40_courts_decade"], file=out)
    print("cost:", s["cost"], file=out)
    print("court_plots totals:", s["court_plots_totals"], file=out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--years", type=float, default=10)
    ap.add_argument("--days", type=int, default=0)
    ap.add_argument("--mode", choices=("full", "light", "plots"), default="full")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="override a court_plots knob for this run (JSON value), e.g. --set KILL_SCORE_GATE=40")
    a = ap.parse_args()
    knobs = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        knobs[k.strip()] = json.loads(v)
    out = a.out or os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir(),
                                f"sovereign_plot_sim_{int(time.time())}")
    s = run_sim(os.path.abspath(a.src), out, years=a.years, days=a.days, mode=a.mode,
                knobs=knobs)
    print_table(s)
    print(f"[plot_sim] summary at {os.path.join(out, 'summary.json')}")


if __name__ == "__main__":
    main()
