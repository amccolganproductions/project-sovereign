"""Quick self-check for Epic C Phase C8 Part 3: backend/db/plot_depose.py + the risings pressed-claim filter.
(Part 7 writes the full depose_probe; this one guards the core: begin, strength, the pressed claim lifting the
dormant filters ONLY while a plot with an adult hand presses it, the coup / failure strike, the title transfer, and
the secret child who wins staying a bastard.)"""
from __future__ import annotations

import datetime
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
    from db import death_engine as de, deeds, plot_depose as pd, plots, probe_harness as ph, risings as r
    from db import lieges, titles

    work = tempfile.mkdtemp(prefix="depose_core_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        db, conn = ph.open_world(ph.fresh_world(work, src, "depose_core_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        row = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        d = row[0][0]
        d_ord = d.toordinal()

        # --- a ruler (a Count), an adult kingmaker of his court, a landless adult who will be the pretender
        holdings = r._holdings(conn)
        ruler = rt = None
        for cid, h in sorted(holdings.items()):
            if h["player"] or not h["titles"]:
                continue
            top = r.top_of(h["titles"])
            if top[1] == "Count" and len(h["titles"]) == 1:
                ruler, rt = cid, top
                break
        check("an NPC Count to depose", ruler is not None)
        if not ruler:
            return
        tid, tier = rt[0], rt[1]
        realm = lieges.realm_top_title(conn, tid)
        free = [c for c, in ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                                         "AND c.id <> $r RETURN c.id ORDER BY c.id", {"r": ruler}) if c not in holdings]

        def passes(x, rtitles=None):
            return x in r.eligible(conn, [x], tid, tier, d, d_ord, r._holdings(conn), realm_top=realm, ruler_titles=rtitles or {tid})

        pool = [c for c in free if passes(c)]
        check("two eligible landless adults (pretender, kingmaker)", len(pool) >= 2)
        if len(pool) < 2:
            return
        x, y = pool[0], pool[1]

        # --- no plot: the dormant filters stand (risings_probe's behaviour)
        real = de.is_secret_lover_child
        de.is_secret_lover_child = lambda conn_, cid_: cid_ == x
        try:
            check("no plot: a secret lover's child is no contender", not passes(x))
            check("no plot: claim_pressed_for is False", not pd.claim_pressed_for(conn, x, tid))
            # --- a plot presses his claim with an adult kingmaker (y)
            pid = pd.begin_depose(conn, y, ruler, aim="rising", title_id=tid, claimant_cid=x, now_min=d_ord * 1440)
            check("begin_depose makes a depose PlotNode", bool(pid))
            plot = plots.get_plot(conn, pid)
            check("the plot carries kind/aim/claim detail", plot["kind"] == "depose" and plot["aim"] == "rising"
                  and plot["detail_obj"]["claimant_cid"] == x and plot["detail_obj"]["secret_child_claim"] is True,
                  str(plot))
            check("the leader's plot_begun deed is recorded", deeds.get(conn, f"deed_plot_begun_{pid}") is not None)
            check("an active plot presses the claim", pd.claim_pressed_for(conn, x, tid))
            check("a pressed secret child is a contender", passes(x))
            # contenders_of: the pressed claimant sorts ahead of an unpressed, better-kind claim
            other = pool[2] if len(pool) > 2 else None
            if other:
                for who, kind in ((x, "de_jure"), (other, "succession")):
                    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: $k, "
                                 "since_day: $s, expires_day: $e}]->(t)", {"c": who, "t": tid, "k": kind, "s": d_ord, "e": d_ord + 900})
                order = [c for c, _t, _k in r.contenders_of(conn, {tid}, tid, tier, d, d_ord, r._holdings(conn), r._all_claims(conn), realm)]
                check("a pressed claimant sorts ahead of a better-kind unpressed one", order[:1] == [x] and other in order, str(order))
                conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": other, "t": tid})
            st, guard = pd.recompute_strength(conn, pid)
            check("strength and guard are computed", st >= 0 and guard >= pd.GUARD_BASE, f"{st} {guard}")
            # a backer raises strength
            joined = plots.add_member(conn, pid, pool[-1], "supporter", job="household", since_min=d_ord * 1440, record_deed=False)
            st2, _g = pd.recompute_strength(conn, pid)
            check("a supporter raises strength", joined and st2 >= st + pd.SUPPORTER_STRENGTH["household"], f"{st}->{st2}")
            # a minor pressed by an adult kingmaker is a contender; a minor alone is not
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": x, "d": datetime.date(d.year - 10, 1, 1)})
            check("a pressed MINOR (adult kingmaker behind) is a contender - regency", passes(x))
            plots.set_state(conn, pid, "abandoned", now_min=d_ord * 1440)
            check("plot over: the pressed claim lapses (minor, secret child)", not passes(x) and not pd.claim_pressed_for(conn, x, tid))
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": x, "d": datetime.date(d.year - 30, 1, 1)})

            # --- the strike: a failed coup (with >= 2 sworn insiders) is found out
            pid2 = pd.begin_depose(conn, y, ruler, aim="rising", title_id=tid, claimant_cid=x, now_min=d_ord * 1440 + 100)
            for _ins in [c for c in pool if c not in (x, y)][:2]:
                plots.add_member(conn, pid2, _ins, "supporter", job="council", since_min=d_ord * 1440 + 100, record_deed=False)
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid2})
            real_h = pd.h01
            pd.h01 = lambda key: 0.999
            try:
                res = pd.strike_depose(conn, pid2, d_ord * 1440)
            finally:
                pd.h01 = real_h
            check("a failed coup: state failed, outcome coup_failed", res.get("outcome") == "coup_failed"
                  and plots.get_plot(conn, pid2)["state"] == "failed", str(res))
            check("... and the seat did not move", titles._holder(conn, tid) == ruler)

            # --- a won coup (with >= 2 sworn insiders) seats the secret child; he STAYS a bastard; the parentage is exposed
            conn.execute("MATCH (c:Character {id: $c}) SET c.birth_status = 'bastard'", {"c": x})
            pid3 = pd.begin_depose(conn, y, ruler, aim="rising", title_id=tid, claimant_cid=x, now_min=d_ord * 1440 + 200)
            check("a fresh plot after the old one failed", bool(pid3))
            for _ins in [c for c in pool if c not in (x, y)][:2]:
                plots.add_member(conn, pid3, _ins, "supporter", job="council", since_min=d_ord * 1440 + 200, record_deed=False)
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid3})
            calls = []
            real_exp = pd._expose_parentage
            pd._expose_parentage = lambda conn_, cl, court, minute: calls.append(cl) or 0
            pd.h01 = lambda key: 0.0
            try:
                res = pd.strike_depose(conn, pid3, d_ord * 1440)
            finally:
                pd.h01 = real_h
                pd._expose_parentage = real_exp
            check("a won coup: enact_deposition ran", res.get("ok") and res.get("outcome") == "coup", str(res))
            check("the title passed to the claimant", titles._holder(conn, tid) == x)
            check("the deposed man holds nothing of it", all(t[0] != tid for t in titles._held(conn, ruler)))
            bs = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, 'legitimate')", {"c": x})[0][0]
            check("the secret lover's child who won STAYS a bastard", bs == "bastard", bs)
            check("... and his parentage was made known (exposure door called)", calls == [x], str(calls))
            check("the plot is succeeded", plots.get_plot(conn, pid3)["state"] == "succeeded")
            check("the winner's claim on the seat is struck", not ph.rows(
                conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) RETURN cl.kind", {"c": x, "t": tid}))
        finally:
            de.is_secret_lover_child = real

        # --- the weekly court pass: genesis over every aim and the off-screen step run, and a replayed week is a no-op
        wk0 = (d_ord // 7 + 1) * 7
        try:
            sts = [pd.weekly_pass(conn, wk0 + 7 * i) for i in range(8)]
            check("weekly_pass runs eight weeks (genesis by every eligible aim + the off-screen step)",
                  all(isinstance(s_, dict) for s_ in sts), str(sts))
            sts2 = pd.weekly_pass(conn, wk0 + 7 * 7)
            check("a replayed week starts nothing new", sts2.get("started", 0) == 0, str(sts2))
        except Exception as exc:
            check("weekly_pass runs eight weeks", False, repr(exc))
        opid = pd.begin_depose(conn, y, ruler, aim="rising", title_id=tid, claimant_cid=y, now_min=wk0 * 1440)
        if opid:
            oplot = plots.get_plot(conn, opid)
            check("an off-screen depose plot is c4_plot", bool(oplot["detail_obj"].get("c4_plot")))
            r1 = pd._offscreen_step(conn, oplot, wk0 + 7, (wk0 + 7) * 1440 + 720)
            check("the off-screen step runs (returns '' or 'gone')", r1 in ("", "gone"), repr(r1))
            if r1 == "":
                check("the same week stepped twice is a no-op", pd._offscreen_step(
                    conn, plots.get_plot(conn, opid), wk0 + 7, (wk0 + 7) * 1440 + 720) == "")
                far = wk0 + 7 * (pd.STALE_WEEKS + 2)
                far -= far % 7
                check("a stale plot (26 weeks) is abandoned", pd._offscreen_step(
                    conn, plots.get_plot(conn, opid), far, far * 1440 + 720) == "gone"
                    and plots.get_plot(conn, opid)["state"] == "abandoned")
            # a supporter whose stored job is blank (the keep / parley / letter write it so) still counts by where he stands
            pl2 = plots.get_plot(conn, opid)
            check("_member_depose_job reads a blank-job supporter", pd._member_depose_job(
                conn, pl2, {"cid": y, "job": ""}) in ("council", "vassal", "lord", "household"))

        # --- the readers with no plot
        check("withholds_tribute false with no plot", not pd.withholds_tribute(conn, tid, tid))
        check("council_bloc_for_target empty with no plot", pd.council_bloc_for_target(conn, ruler, [y]) == (None, []))
        check("eligible_depose_aims runs", isinstance(pd.eligible_depose_aims(conn, y, x), list))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("depose_core_probe ran without crashing", False, str(exc))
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
