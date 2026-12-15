"""Headless HTTP scenario - Epic C phase C5 (the player's own plots, the Intrigue Book, plot letters).

Boots a REAL uvicorn on a world copy (ephemeral port, never 8000, SOVEREIGN_NO_LLM=1) and drives it over HTTP:

  1. POST /api/intrigue/start begins a plot; GET /api/intrigue/book lists it under `running`.
  2. A parley is opened with a soul of the lord's keep; GET /api/parley/chip_menu carries `plot_asks` for her.
     A plot_recruit chip over /api/chat is put to her (the model is absent: she cannot answer here, the
     probe plot_parley_probe settles the verdicts offline).
  3. A plot invitation from a far NPC leader lies SEALED in the lord's hands: /api/matters and the book's
     `invitations` do not list it; breaking the seal (GET /api/letter/{id}) shows the chip cards and the docket
     card; POST /api/intrigue/answer sends a reply that RIDES - the lord is IN_PLOT of that plot only after the
     rider is home and the leader has read it.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\schemes_http_scenario.py [backend_dir] [world_copy_dir] [port]
It does not touch the live world: it works on a copy (SOVEREIGN_PROBE_WORK_DIR or a temp dir).
"""
import os
import sys
import tempfile
import time
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def _intrigue_matters(server) -> list:
    got = server.get("/api/matters") or {}
    return [m for m in (got.get("matters") or []) if m.get("source") == "intrigue"]


def _book(server) -> dict:
    return (server.get("/api/intrigue/book") or {}).get("buckets") or {}


def main() -> None:
    backend_dir = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else _BACKEND
    src_db = ph.resolve_src_db(backend_dir)
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "schemes_http_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="schemes_http_scenario_")
    port: Optional[int] = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else None
    sh.copy_world(src_db, work_dir)

    # ---- phase 0: stage a far leader's plot, and its sealed invitation, straight into the copy ----
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        from db import drama_engine, plot_schemes as ps, plots, post_engine as pe
        ph.wire(conn)
        plots.ensure_schema(conn)
        ps.ensure_schema(conn)
        pid, fort = ph.world_ids(conn)
        t0 = int(drama_engine.now_abs(conn))
        forts = [str(r[0]) for r in ph.rows(
            conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
        far_forts = [f for f in forts if f != fort]
        assert far_forts, "no second keep in this world"
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        grown = {str(r[0]) for r in ph.rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "AND c.dob IS NOT NULL AND c.dob < $d RETURN c.id", {"d": today.replace(year=today.year - 20)})}

        def residents(f):
            rows = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $f}) RETURN c.id ORDER BY c.id",
                           {"f": f})
            rows += ph.rows(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                                  "RETURN c.id ORDER BY c.id", {"f": f})
            return [str(r[0]) for r in rows if str(r[0]) in grown]

        S = residents(fort)[0]
        far_fort, LDR, LTGT = "", "", ""
        for f in far_forts:
            rs = residents(f)
            if len(rs) >= 2:
                far_fort, LDR, LTGT = f, rs[0], rs[1]
                break
        assert far_fort, "no far keep with two grown residents"
        TGT = next(c for c in sorted(grown) if c not in (S, LDR, LTGT))
        for c in (S, TGT, LDR, LTGT):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)", {"a": pid, "b": c})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)", {"a": c, "b": pid})
        for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing','ripe'] RETURN p.id"):
            plots.set_state(conn, str(r[0]), "abandoned", now_min=t0)
        npl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=LDR, target_id=LTGT, court_id=far_fort,
                                started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0},
                                record_deed=True)
        inv = ps.issue_npc_invitation(conn, npl, pid, "supporter", now_min=t0 + 5)
        lid = inv.get("letter_id", "")
        assert inv.get("ok") and lid, f"no invitation letter: {inv}"
        lt = pe.load_letter(conn, lid)
        lt["body"] = "A matter of some delicacy, for your eyes alone."       # staged: the model is absent in this run
        lt["greeting"], lt["closing"] = "To you", "In confidence"
        pe.save_letter(conn, lt)
        pe.set_state(conn, pe.load_letter(conn, lid), "collected", courier_cid=None)
        pe._give_item(conn, lid, pid)                                           # in his hands, seal unbroken
        ph.set_clock(conn, 600)
    finally:
        ph.close_world(db, conn)

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        check("the realm answers on a world copy", True)
        server.room()

        # ============================================================ 1. begin a plot
        check("the lord is not yet plotting: the book is empty", not _book(server).get("running"))
        st = server.post("/api/intrigue/start", {"target_id": TGT, "kind": "kill", "aim": "poison"})
        check("POST /api/intrigue/start begins a plot", bool((st or {}).get("ok")), str(st))
        run = _book(server).get("running") or []
        check("the book lists it under running, odds in words", len(run) == 1 and run[0].get("kind") == "kill"
              and run[0].get("odds_band") and run[0].get("target", {}).get("id") == TGT, str(run)[:300])
        PLOT = run[0]["id"] if run else ""
        view = server.get(f"/api/intrigue/target/{S}") or {}
        check("the target view for a soul he could recruit names the recruiting plot",
              (view.get("recruiting_for") or {}).get("plot_id") == PLOT, str(view)[:300])

        # ============================================================ 2. parley and the chip menu
        server.get(f"/api/dev/bring/{S}")
        pr = server.post("/api/parley/initiate", {"npc_id": S, "type": "forced", "opener": "A word."}, timeout=90.0)
        check("a parley is open with a soul of his keep", bool((pr or {}).get("accepted")), str(pr)[:200])
        cm = server.get("/api/parley/chip_menu") or {}
        ask = (cm.get("plot_asks") or {}).get(S) or {}
        check("chip_menu carries plot_asks for her: the plot, the jobs, recruit and backing",
              ask.get("plot_id") == PLOT and ask.get("can_recruit") and ask.get("can_seek_support")
              and bool(ask.get("jobs")) and "invitable" in cm and "debts_to" in cm, str(cm)[:300])
        job_key = (ask.get("jobs") or [{}])[0].get("key", "hand")
        ch = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "plot_recruit", "target_cid": S, "plot_id": PLOT, "job": job_key}]}, timeout=120.0)
        check("a plot_recruit chip over /api/chat is taken (no 500; the sitting-free line is narrated)",
              isinstance(ch, dict) and "put your scheme" in str(ch), str(ch)[:300])
        bad = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "plot_support", "target_cid": S, "plot_id": "plt_nope"}]}, timeout=120.0)
        check("a plot ask for a plot he does not lead is refused in words", isinstance(bad, dict)
              and "They are not for this scheme." in str(bad), str(bad)[:300])
        server.post("/api/parley/leave", {})

        # ============================================================ 3. the sealed invitation
        check("sealed in his hands: the docket lists nothing of the intrigue", not _intrigue_matters(server))
        check("sealed in his hands: the book's invitations are empty", not _book(server).get("invitations"))
        got = server.get(f"/api/letter/{lid}") or {}
        cards = got.get("plot_invites") or []
        check("breaking the seal returns the invitation's chip cards", len(cards) == 1
              and cards[0].get("plot_id") == npl and bool(cards[0].get("choices")), str(got)[:300])
        mm = _intrigue_matters(server)
        check("read: the docket card stands, and the book lists the invitation",
              len(mm) == 1 and len(_book(server).get("invitations") or []) == 1, str(mm)[:200])
        ans = server.post("/api/intrigue/answer", {"plot_id": npl, "choice": "back"})
        check("answering from afar seals a reply that rides (not yet a member)",
              (ans or {}).get("ok") and (ans or {}).get("state") == "reply_riding", str(ans))
        bk = [b for b in (_book(server).get("backing") or []) if b.get("id") == npl]
        check("the book shows the backing as a reply on the road", len(bk) == 1
              and bk[0].get("membership_state") == "reply_riding", str(bk)[:200])
        check("the docket card is cleared", not _intrigue_matters(server))

        member = False
        for _ in range(40):                       # days on the road (the lord's own time buys them)
            server.tick(720, skip_idle=True)
            bk = [b for b in (_book(server).get("backing") or []) if b.get("id") == npl]
            if bk and bk[0].get("membership_state") == "member":
                member = True
                break
        check("only after the rider is home and the leader has read it is he IN_PLOT", member, str(bk)[:200])

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)


if __name__ == "__main__":
    main()
