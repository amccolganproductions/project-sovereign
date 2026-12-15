"""Self-check for Epic C Phase C8 Part 5: the council-turning docket card (matters), its yield / defy
answers (plot_depose.answer_council_turning), the bloc vote, and the vassal's withheld tribute.

Guards: the card appears ONLY for a ripe council-aim depose plot against the player whose ultimatum stands;
yield passes the seat, defy leaves it; a bloc councillor votes against the lord; tribute is withheld only while
the vassal's plot is ripe (a brewing one keeps paying - a withheld render would give it away)."""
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
    from db import deeds, finance_engine as fe, matters, plot_depose as pd, plots, probe_harness as ph, titles

    work = tempfile.mkdtemp(prefix="council_turning_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        db, conn = ph.open_world(ph.fresh_world(work, src, "council_turning_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        d_ord = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal()
        pid = matters.player_id(conn)
        ptitle = matters.lord_title(conn, pid)
        check("the player holds a seat", bool(pid) and bool(ptitle))
        if not (pid and ptitle):
            return
        tid = ptitle["id"]
        others = [c for c, in ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND "
                                            "c.id <> $p RETURN c.id ORDER BY c.id LIMIT 8", {"p": pid})]
        if len(others) < 3:
            check("souls to plot with", False)
            return
        ctx = {"today": d_ord, "title_id": tid}
        # the bloc must SIT at the lord's board with a majority (ripe_council_turning_at re-checks it): take a
        # majority of the souls actually seated there
        from db import council_session, plot_schemes
        court = plot_schemes.court_of_soul(conn, pid)
        seated_now, _exc = council_session.attendees(conn, court, pid)
        sc = [str(m["cid"]) for m in seated_now if m.get("cid")]
        need = len(sc) // 2 + 1
        check("a seated board to turn (a majority of at least 2)", need >= 2 and len(sc) >= need, str(sc))
        if need < 2 or len(sc) < need:
            return
        bloc = sc[:need]
        leader, member = bloc[0], bloc[1]
        for b in bloc:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": b, "p": pid})
        claimant = next((c for c in others if c not in sc), "")
        if not claimant:
            check("a claimant outside the bloc", False)
            return

        # --- nothing standing: no card
        check("no plot: no council-turning card", matters._adapt_council_turning(conn, pid, ctx) == [])

        # --- a brewing council plot is secret: no card
        plot_id = pd.begin_depose(conn, leader, pid, aim="council", title_id=tid, claimant_cid=claimant,
                                  now_min=d_ord * 1440)
        check("a council-aim depose plot against the player begins", bool(plot_id))
        if not plot_id:
            return
        for b in bloc[1:]:
            plots.add_member(conn, plot_id, b, "supporter", job="", since_min=d_ord * 1440, record_deed=False)
        check("brewing: no card", matters._adapt_council_turning(conn, pid, ctx) == [])
        check("a supporter stored with no job reads as a councillor against his own lord (_member_depose_job)",
              pd._member_depose_job(conn, plots.get_plot(conn, plot_id), {"cid": member, "job": ""}) == "council"
              and pd._member_depose_job(conn, plots.get_plot(conn, plot_id), {"cid": member, "job": "hand"}) == "council")
        # --- ripe but no ultimatum laid: still no card
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": plot_id})
        check("ripe, no ultimatum yet: no card", matters._adapt_council_turning(conn, pid, ctx) == [])
        # --- the ultimatum stands
        pd._merge(conn, plot_id, ultimatum_day=d_ord)
        cards = matters._adapt_council_turning(conn, pid, ctx)
        check("ripe with the ultimatum: ONE card", len(cards) == 1, str(cards))
        if not cards:
            return
        card = cards[0]
        verbs = {v["id"] for v in card.get("verbs", [])} if card.get("verbs") else {e[0] for e in card.get("_extra", [])}
        check("card id/kind/source", card["id"] == f"council_turning:{plot_id}" and card["kind"] == "council_turning"
              and card["source"] == "council_turning", card["id"])
        check("the chips are yield_crown and defy_council", {"yield_crown", "defy_council"} <= verbs, str(verbs))
        check("card ref names the plot, claimant and bloc", card["ref"]["plot_id"] == plot_id
              and card["ref"]["claimant_cid"] == claimant and member in card["ref"]["bloc_cids"], str(card["ref"]))
        check("the owner adapter resolves", matters._owner_adapter(card["id"]) == "council_turning")
        # a plot against someone else makes no card for the player
        check("no card for another lord", matters._adapt_council_turning(conn, others[0], ctx) == [])

        # --- the bloc votes against the lord's motions
        side = matters.council_stake_side(conn, pid, tid, {"kind": "set_tax", "args": {}}, member, ())
        check("a bloc councillor votes AGAINST the lord", side == "against", str(side))
        check("a soul outside the plot has no bloc vote", matters.council_stake_side(
            conn, pid, tid, {"kind": "set_tax", "args": {}}, claimant, ()) != "against"
              or pd.council_bloc_for_target(conn, pid, (claimant,))[1] != [])
        # the full docket: the built card carries the two chips and no table
        built, _notes, _bctx = matters.build(conn, pid)
        full = next((m for m in built if m["id"] == card["id"]), None)
        check("the built docket carries the card", full is not None)
        if full:
            vids = {v["id"]: v for v in full["verbs"]}
            check("built verbs: yield_crown and defy_council enabled and armed",
                  all(vids.get(k, {}).get("enabled") and vids.get(k, {}).get("armed")
                      for k in ("yield_crown", "defy_council")), str(sorted(vids)))
            check("built card cannot be tabled", not vids.get("table", {}).get("enabled", False))

        # --- defy: the seat stays
        r = pd.answer_council_turning(conn, pid, plot_id, "defy_council")
        check("defy_council answers ok", r.get("ok"), str(r))
        check("defy: the player keeps the seat", titles._holder(conn, tid) == pid)
        check("defy: the card is gone", matters._adapt_council_turning(conn, pid, ctx) == [])
        r2 = pd.answer_council_turning(conn, pid, plot_id, "defy_council")
        check("a settled ultimatum cannot be answered twice", not r2.get("ok"), str(r2))
        r3 = pd.answer_council_turning(conn, pid, plot_id, "bow")
        check("an unknown choice is refused", not r3.get("ok"))

        # --- yield: the seat passes (a fresh plot, led by another)
        plot2 = pd.begin_depose(conn, claimant, pid, aim="council", title_id=tid, claimant_cid=claimant,
                                now_min=d_ord * 1440 + 50)
        if plot2:
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": plot2})
            for b in bloc:
                plots.add_member(conn, plot2, b, "supporter", job="", since_min=d_ord * 1440, record_deed=False)
            pd._merge(conn, plot2, ultimatum_day=d_ord)
            check("a second ultimatum makes its card", len(matters._adapt_council_turning(conn, pid, ctx)) == 1)
            # all but one of the plotters are gaoled before he answers: the ultimatum LAPSES (card gone, cleared)
            for c in bloc[1:]:
                conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $g", {"c": c, "g": d_ord + 200})
            check("bloc lost its majority: the card is gone", matters._adapt_council_turning(conn, pid, ctx) == [])
            check("... and the ultimatum is cleared", int(pd._detail(plots.get_plot(conn, plot2)).get("ultimatum_day") or 0) == 0)
            rl = pd.answer_council_turning(conn, pid, plot2, "yield_crown")
            check("... and cannot be yielded to", not rl.get("ok") and titles._holder(conn, tid) == pid, str(rl))
            for c in bloc[1:]:
                conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": c})
            pd._merge(conn, plot2, ultimatum_day=d_ord)
            check("a restored majority: the card returns", len(matters._adapt_council_turning(conn, pid, ctx)) == 1)
            ry = pd.answer_council_turning(conn, pid, plot2, "yield_crown")
            check("yield_crown answers ok", ry.get("ok"), str(ry))
            check("yield: the seat passed away from the player", titles._holder(conn, tid) != pid)
        else:
            check("a second plot could begin (defied plot is over)", False)

        # --- tribute withheld only while the vassal's plot is ripe
        titles_d, lieges, _dem = fe._bulk_world(conn)
        pair = None
        for vt, lt in sorted(lieges.items()):
            vh, lh = titles._holder(conn, vt), titles._holder(conn, lt)
            if vh and lh and vh != lh and not titles_d.get(vt, {}).get("is_player"):
                pair = (vt, lt, vh, lh)
                break
        check("a vassal under a liege to test tribute", pair is not None)
        if pair:
            vt, lt, vh, lh = pair
            check("no plot: tribute is paid", not pd.withholds_tribute(conn, vt, lt))
            vplot = pd.begin_depose(conn, vh, lh, aim="vassal", title_id=lt, now_min=d_ord * 1440 + 90)
            check("a vassal depose plot begins", bool(vplot))
            if vplot:
                title_list = [{"id": vt}]
                check("brewing: the vassal still pays", not pd.withholds_tribute(conn, vt, lt)
                      and fe._withheld_tids(conn, title_list, lieges) == set())
                conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": vplot})
                check("ripe: the vassal withholds", pd.withholds_tribute(conn, vt, lt))
                check("the monthly pass reads the withheld set once", fe._withheld_tids(conn, title_list, lieges) == {vt})
                plots.set_state(conn, vplot, "abandoned", now_min=d_ord * 1440 + 100)
                check("plot over: tribute resumes", fe._withheld_tids(conn, title_list, lieges) == set())
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("council_turning_probe ran without crashing", False, str(exc))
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
