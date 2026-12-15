"""Epic C Phase C8 W2-DISPATCH probe: every strike path hands 'depose' / 'betray' plots to their own engine, C4's weekly
step leaves them to that engine (no abandon for want of a C4 motive), and the strength a depose plot shows is
plot_depose.recompute_strength's - one door."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" - {detail}"))


def run_probe() -> None:
    from db import court_plot_outcomes as cpo, court_plots, deeds, plot_depose as pd, plot_keep, plot_schemes, plot_strike
    from db import plots, probe_harness as ph, risings as r

    work = tempfile.mkdtemp(prefix="plot_dispatch_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_dispatch_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        d_ord = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal()
        now = d_ord * 1440

        holdings = r._holdings(conn)
        ruler = tid = None
        for cid, h in sorted(holdings.items()):
            if h["player"] or not h["titles"]:
                continue
            top = r.top_of(h["titles"])
            if top[1] == "Count" and len(h["titles"]) == 1:
                ruler, tid = cid, top[0]
                break
        check("an NPC Count to plot against", ruler is not None)
        if not ruler:
            return
        free = [c for c, in ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                                         "AND c.id <> $r RETURN c.id ORDER BY c.id", {"r": ruler}) if c not in holdings]
        adults = [c for c in free if pd._adult(conn, c, d_ord)]
        check("two free adults", len(adults) >= 2)
        if len(adults) < 2:
            return
        x, y = adults[0], adults[1]

        # ---- (1) off-screen: resolve_strike dispatches a c4 depose plot to strike_depose
        pid = pd.begin_depose(conn, y, ruler, aim="rising", title_id=tid, claimant_cid=x, now_min=now)
        check("a c4 depose plot begun", bool(pid) and plots.get_plot(conn, pid)["detail_obj"].get("c4_plot"))
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid})
        calls = []
        real = pd.strike_depose
        pd.strike_depose = lambda conn_, plot_id, now_min, **kw: calls.append(plot_id) or {"ok": True, "outcome": "coup", "state": "succeeded", "plot_id": plot_id}
        try:
            plot = plots.get_plot(conn, pid)
            res = cpo.resolve_strike(conn, plot, plots.members_of(conn, pid), {"court_id": plot["court_id"]}, d_ord)
        finally:
            pd.strike_depose = real
        check("resolve_strike hands a depose plot to plot_depose.strike_depose", calls == [pid] and res.get("outcome") == "coup", str(res))
        check("resolve_strike no longer says unsupported_plot", res.get("reason") != "unsupported_plot")

        # a real (unpatched) off-screen strike against the NPC reaches a verdict
        real_h = pd.h01
        pd.h01 = lambda key: 0.999
        try:
            res = cpo.resolve_strike(conn, plots.get_plot(conn, pid), plots.members_of(conn, pid), {"court_id": plot["court_id"]}, d_ord)
        finally:
            pd.h01 = real_h
        check("a real depose strike resolves (coup_failed / war / etc, not unsupported)",
              res.get("reason") != "unsupported_plot" and bool(res.get("outcome") or res.get("deferred") or res.get("state")), str(res))

        # ---- needs_scene / deferred rides back: the keep's strike_plot says so and leaves the plot waiting
        pid2 = pd.begin_depose(conn, adults[-1] if len(adults) > 2 else y, ruler, aim="rising", title_id=tid, claimant_cid=x,
                               now_min=now + 5, in_keep=True)
        if pid2:
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid2})
            plot2 = plots.get_plot(conn, pid2)
            mem = plots.members_of(conn, pid2)
            ok, why = plot_strike.can_strike_now(conn, str(plot2["court_id"]), plot2, mem, None, "nobody", now)
            check("can_strike_now offers a c2 depose strike", ok and why == "depose_ready", f"{ok} {why}")
            pd.strike_depose = lambda conn_, plot_id, now_min, **kw: {"ok": False, "reason": "needs_scene", "deferred": True, "plot_id": plot_id}
            try:
                res2 = plot_strike.strike_plot(conn, str(plot2["court_id"]), pid2, now, player_id="nobody")
            finally:
                pd.strike_depose = real
            check("strike_plot: needs_scene leaves the plot waiting and says so",
                  not res2.get("ok") and res2.get("reason") == "needs_scene" and plots.get_plot(conn, pid2)["state"] == "ripe", str(res2))
            # one door for strength
            st = pd.recompute_strength(conn, pid2)[0]
            sr = plot_keep.compute_strength_and_risk(conn, plots.get_plot(conn, pid2), plots.members_of(conn, pid2))
            check("plot_keep strength for a depose plot is recompute_strength's", sr["strength"] == min(100, st), f"{sr['strength']} {st}")
            check("plot_schemes.recalc_metrics agrees", plot_schemes.recalc_metrics(conn, pid2)[0] == st)
            plots.set_state(conn, pid2, "abandoned", now_min=now)

        # ---- betray: guarded - no engine yet means 'unsupported' + waits, never a crash
        fake = {"id": "betray_fake", "kind": "betray", "aim": "gate"}
        rb = plot_strike.strike_new_kind(conn, fake, now)
        try:
            from db import plot_betray  # noqa: F401
            have = True
        except ImportError:
            have = False
        check("betray dispatch returns a dict without crashing", isinstance(rb, dict))
        if not have:
            check("no plot_betray yet: unsupported and deferred", rb.get("reason") == "unsupported_plot" and rb.get("deferred"))
        check("an unknown kind stays unsupported", plot_strike.strike_new_kind(conn, {"id": "z", "kind": "zzz"}, now).get("reason") == "unsupported_plot")

        # ---- (2) C4's weekly step does not abandon or strike a depose plot for want of a C4 motive
        pid3 = pd.begin_depose(conn, y, ruler, aim="rising", title_id=tid, claimant_cid=x, now_min=now + 9)
        if pid3:
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe', p.strength = 0", {"id": pid3})
            court_plots.configure(conn)
            conn.execute("MATCH (g:GameState) SET g.court_plots_day = $d", {"d": d_ord - 7})
            court_plots.daily_pass(conn, d_ord + 0)
            after = plots.get_plot(conn, pid3)
            check("C4's week leaves a depose plot alone (still ripe, not abandoned)", after["state"] == "ripe", after["state"])
            check("C4 genesis starts no depose plot", not any(
                p["kind"] == "depose" and p["id"] not in (pid, pid2, pid3) for p in
                (plots._row_to_plot(rw) for rw in ph.rows(
                    conn, f"MATCH (p:PlotNode) RETURN {plots._PLOT_COLS} ORDER BY p.id ASC"))))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plot_dispatch_probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
