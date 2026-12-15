"""Headless HTTP tow scenario — regression test for the lady tow bug (07a95f5).

THE BUG:
The lord bids his page fetch a lady. The page walks to her, they talk, and her
own spoken "resolve" armed a `goto` to the lord's solar -- which cut the `follow`
tail the errand had put her on, so she arrived under her own power before the page
had set out. Worse, the page's search lane still held a stale `trailer_cid` naming
her, so his next step TELEPORTED her back out of the solar; a barred door then
killed the phantom tail and her standing order walked her in a second time.
The lord saw her arrive, leave, and arrive.

REAL LLM REQUIREMENT:
`main.py` builds `ai_client` unconditionally and passes the object into
`idle_engine.pump()`, so the `ai_client is None` fast path that offline probes use
is never taken over HTTP. With llama down, the scene turn returns FALLBACK_SPEECH,
which `npc_scene` explicitly discards -- and the resolve lane that carries this bug
never executes at all. Thus: `no_llm=False` and `wait_llama()` before starting.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\tow_scenario.py [backend_dir] [world_copy_dir] [port]


STATUS 2026-08-16: GREEN 7/7 -- BUT IT IS A PATH TEST, NOT A REGRESSION TEST
----------------------------------------------------------------------------
This drives the whole errand end to end over HTTP with no browser: fetch ->
hunt -> scene -> summons -> tail -> arrival, and asserts she arrives exactly
once and stays. That is worth having, and it is the first thing in this project
to exercise a pulse-driven lane automatically.

IT DOES NOT DISCRIMINATE THE TOW FIX, AND YOU SHOULD NOT PRETEND IT DOES.
Run against af222be, with the fix's guards removed from idle_engine.py and
parley_turn.py, it still passes 7/7. The reason is in the server log:

    "resolve": null

The bug needs HER OWN SPOKEN RESOLVE naming the lord's room -- that is what
armed the goto that cut the tail. Whether the model volunteers a `resolve` on
any given turn is chance. In the live incident it did ("I shall attend him");
across these runs it did not. Nothing the scenario can do over HTTP forces it.

An earlier attempt made this worse rather than better. Pinning her with a
standing order held her in place nicely -- and made the bug IMPOSSIBLE, because
a soul already under an order has her resolve refused outright:

    [scene] <her> resolve refused: last_at_the_post

A refused resolve never arms the goto, so both engines looked identical and the
test was green for the wrong reason. The instrument was suppressing the disease.

SO THE TWO TIERS HAVE DIFFERENT JOBS, and that is the right architecture:
  * tow_probe.py (offline, no LLM, deterministic) PROVES THE FIX -- it goes
    3-red on af222be and green after. That is the regression net.
  * this scenario proves the PATH still works with the real model in the loop,
    which no offline probe can claim.

If you ever want this to discriminate too, the missing piece is a way to force a
scene turn's `resolve` -- a probe-only injection, not a prompt tweak.
"""
import os
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

# Insert backend root into sys.path
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import follow_probe as fp
from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def _room_of(server, cid):
    """That soul's live room id, straight from the server, or None."""
    try:
        for row in (server.get("/api/dev/who") or {}).get("souls", []):
            if row.get("cid") == cid or row.get("id") == cid:
                return row.get("room") or row.get("room_id")
    except Exception:
        pass
    return None


def main() -> None:
    # 1. Resolve paths and destination copy directory
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        backend_dir = os.path.abspath(sys.argv[1])
    else:
        backend_dir = _BACKEND

    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)

    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR"), "tow_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="tow_scenario_")

    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None

    # Guarantee clean world copy
    sh.copy_world(src_db, work_dir)

    # 2. Phase 0: Inspect world fixtures directly with Kuzu before boot
    db, conn = fp.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        pid, fort = fp.world_ids(conn)

        prow = fp.rows(conn,
                       "MATCH (p:Character) WHERE p.serves_cid = $c "
                       "AND coalesce(p.is_dead, false) = false "
                       "RETURN p.id, p.name ORDER BY p.id LIMIT 1",
                       {"c": pid})
        assert prow, "the player keeps no page in this world"
        PAGE, PAGE_NAME = prow[0]

        # Find an enriched, non-placeholder, already-met third soul (the lady)
        # Prefer fort residents so walking stays within fort topology
        resident_ids = {r[0] for r in fp.rows(conn, """
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure'
            RETURN c.id""", {"fid": fort})}

        cand_rows = fp.rows(conn, """
            MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $pid})
            WHERE coalesce(a.is_placeholder, false) = false
              AND coalesce(a.is_dead, false) = false
              AND a.id <> $page_id
              AND NOT 'Player' IN a.roles
            RETURN DISTINCT a.id, a.name ORDER BY a.id LIMIT 20""",
            {"pid": pid, "page_id": PAGE})
        assert cand_rows, "no met, enriched souls found to fetch in this world"

        # SHE MUST LIVE IN HIS FORT, with no fallback. /api/errand/fetch resolves
        # its target against the fort roster (`rmap`) and answers a bare
        # HTTP 409 {"reason": "not_here"} for anyone outside it. Falling back to
        # cand_rows[0] picked a soul the lord had merely MET -- possibly a
        # neighbour half a realm away -- and the errand was refused before the
        # scenario had tested anything at all.
        lady_cand = next((c for c in cand_rows if c[0] in resident_ids), None)
        assert lady_cand, ("no met, enriched, non-placeholder soul RESIDENT in "
                           "the lord's own fort -- cannot stage the fetch here")
        LADY, LADY_NAME = lady_cand[0], lady_cand[1]

        chain = fp.fort_room_chain(conn, fort, want=5)
        check("substrate: room chain exists in fort", bool(chain) and len(chain) >= 3,
              f"chain={chain}")
        if not chain or len(chain) < 3:
            raise SystemExit("no usable room chain in fort")

        R0 = chain[0]  # Lord and Page start here
        R1 = chain[1]  # ...and the lord is moved HERE, two hops off her
        R2 = chain[2]  # Lady starts here (at least 2 hops away)
        print(f"[scenario] Lord ({pid[:8]}), Page {PAGE_NAME} ({PAGE[:8]}) placed in R0={R0}",
              flush=True)
        print(f"[scenario] Lady {LADY_NAME} ({LADY[:8]}) placed in R2={R2}", flush=True)

    finally:
        # Crucial: release Kuzu locks before booting server or staging cypher
        fp.close_world(db, conn)

    # 3. Stage initial state via Cypher directly against world.kuzu before server boot.
    # The lady MUST NOT start in the lord's or page's room. If co-located, the errand
    # short-circuits into its mechanical path and never opens npc_scene(tone="errand").
    statements = [
        # Place Lord in R0
        ("MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"cid": pid}),
        ("MATCH (c:Character {id: $cid}), (l:LocationNode {id: $rid}) CREATE (c)-[:LOCATED_IN]->(l)",
         {"cid": pid, "rid": R0}),
        # Place Page in R0
        ("MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"cid": PAGE}),
        ("MATCH (c:Character {id: $cid}), (l:LocationNode {id: $rid}) CREATE (c)-[:LOCATED_IN]->(l)",
         {"cid": PAGE, "rid": R0}),
        # Place Lady in R2
        ("MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"cid": LADY}),
        ("MATCH (c:Character {id: $cid}), (l:LocationNode {id: $rid}) CREATE (c)-[:LOCATED_IN]->(l)",
         {"cid": LADY, "rid": R2}),
        # Warm her OPINION_OF and TRUST_OF toward the lord so summons is accepted
        ("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = 100",
         {"a": LADY, "b": pid}),
        ("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = 100",
         {"a": LADY, "b": pid}),
        # Midday clock: no night door-bars interfere
        ("MATCH (g:GameState) SET g.current_time = 600", {}),
    ]
    sh.stage_cypher(work_dir, statements)

    # 4. Boot headless server with probe=True (SOVEREIGN_PROBE=1) and real LLM (no_llm=False)
    _last_room = [None, None]
    timeline: List[str] = ["away"]   # presence in the LORD's room
    stages_seen = set()
    outcome: Optional[str] = None
    done = False
    deadline = time.monotonic() + 420.0  # ~7 minute wall-clock budget

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=False) as server:
        print("[scenario] server booted, waiting for health check...", flush=True)
        server.wait_healthy(timeout_s=180.0)
        check("the realm answers on a world copy", True)

        print("[scenario] waiting for llama-server model weights to load...", flush=True)
        server.wait_llama(timeout_s=300.0)
        check("the dialogue model is ready (llama /v1/models)", True)

        # Populate world placement once
        server.room()

        # THE PRE-BOOT STAGING DOES NOT SURVIVE THE BOOT, so re-assert it here.
        # Writing LOCATED_IN before uvicorn starts is necessary but not
        # sufficient: start-up runs the household pass ("the household stood up:
        # 52 souls took their rooms for 14:00") and every soul is re-placed on
        # the hour's rota, the page included. The first run of this scenario
        # died on a bare HTTP 409 whose body read {"reason": "page_away"} --
        # the lord was asking a page who was no longer beside him.
        #
        # /api/dev/bring is the right instrument: it moves a soul to the
        # PLAYER's own room, which is exactly the relation the fetch requires.
        # BUILD THE GEOMETRY AFTER BOOT, WITH THE DEV DOORS, IN THIS ORDER.
        # Pre-boot Cypher is not enough: start-up runs the household pass and
        # every soul takes the hour's rota room. Two 409s were spent learning
        # this -- {"reason": "page_away"} (the page was no longer beside the
        # lord) and then {"reason": "not_here"} (the lady had been placed
        # outside the fort, and /api/errand/fetch resolves its target against
        # the live fort roster, not against who the lord has met).
        #
        #   1. bring the LADY to the lord  -> she is now demonstrably in his
        #      fort and materialised, which is what the roster check wants;
        #   2. teleport the LORD to R0     -> he leaves her standing there;
        #   3. bring the PAGE to the lord  -> the page is at his side, as he
        #      would be when the order is given.
        # The result is lord+page in R0 and the lady one room away, which is the
        # shape the bug needs: co-located, the errand short-circuits and never
        # opens the scene that carries it.
        # Park him somewhere KNOWN first. The obvious order -- bring her, then
        # teleport him away -- silently failed: he was already standing in R0,
        # so "move him to R0" was a no-op and she stayed at his elbow. The
        # can-this-test-fail guard below caught it, which is why it is there.
        server.get(f"/api/dev/teleport/{R1}")          # the lord, in R1
        server.get(f"/api/dev/bring/{PAGE}")           # his page beside him
        # DO NOT PIN HER, AND THIS IS THE WHOLE POINT OF THE TEST.
        #
        # The pin (a standing goto order) DOES hold her against _castle_pass,
        # and with it the scenario ran green -- on BOTH the fixed engine and
        # af222be, which makes it no test at all. The log said why:
        #
        #     [scene] ... falls into talk with ... [errand] (sought them out)
        #     [scene] <her> resolve refused: last_at_the_post
        #
        # Her spoken resolve was REFUSED because she was already under an
        # order -- mine. A refused resolve never arms the goto, and the goto is
        # the very thing the fix guards, so the bug could not occur and both
        # engines looked identical. The instrument was suppressing the disease.
        #
        # So let the rota put her where it likes (it is a Room -- measured, the
        # council hall), then simply TELL THE PAGE WHERE SHE IS. The sighting
        # is what he lacked; belief, not omniscience, is the design. Her word
        # stays her own, which is what the bug needs.
        # Place her (she has no live position otherwise -- the household pass
        # seats only a subset, and /api/dev/where reports None for the rest),
        # tell the page she is there, and DO NOT PIN. Then fetch at once, before
        # a tick can let _castle_pass move her: the page is already hunting by
        # then, and a hunt re-aims on belief.
        server.get(f"/api/dev/place/{LADY}/{R0}?seen_by={PAGE}")
        for _who, _cid in (("lord", pid), ("page", PAGE), ("lady", LADY)):
            _w = server.get(f"/api/dev/where/{_cid}")
            print(f"[stage] {_who}: room={_w.get('room')} "
                  f"({_w.get('room_type')}) anchor_type={_w.get('anchor_type')}",
                  flush=True)

        # ...and she must NOT be beside him, or the errand short-circuits into
        # its mechanical co-located path and never opens the npc_scene that
        # carries the bug. Read her REAL room back rather than trusting the
        # staging, and refuse to run a test that cannot fail.
        here_now = [n.get("id") for n in (server.room() or {}).get("npcs", [])]
        if LADY in here_now:
            raise SystemExit(
                "the lady is still in the lord's room after the staging dance "
                "-- the errand would short-circuit and the test could not fail")
        print(f"[scenario] staged: lord in {R1}, page present="
              f"{PAGE in here_now}, lady elsewhere", flush=True)

        # Issue the fetch errand for the lady
        r = server.post("/api/errand/fetch", {"target_cid": LADY}, timeout=60.0)
        errand_accepted = bool(r and r.get("errand"))
        check("the fetch errand is accepted by the court", errand_accepted, f"resp={r}")
        if not errand_accepted:
            raise SystemExit("fetch errand was rejected")

        t0 = time.monotonic()
        print(f"[scenario] pump loop started (budget={deadline - t0:.0f}s)...", flush=True)

        # Loop: spend the lord's time, then pump, then read the world back.
        #
        # THE TICK IS LOAD-BEARING. The first working run of this scenario
        # pulsed for four minutes without ticking and the page reported
        # not_found: since the player-only-clock epic the pulse buys NO game
        # time, so with the lord standing still nobody's feet move at all. The
        # errand aged out having crossed nothing. Spending his minutes is what
        # a real player does while he waits, and it is what lets the page walk.
        while time.monotonic() < deadline and not done:
            server.tick(2)
            server.pulse(1, gap_s=5.2)

            # IS SHE IN THE ROOM WITH HIM? Ask /api/room, which lists the souls
            # in the LORD's own room. The first draft polled /api/dev/who, which
            # returns id/name/gender/dob/roles/serves/noble and NO ROOM AT ALL --
            # so the timeline never filled and the arrival assertion could not
            # have failed, whatever the engine did. A test that cannot fail is
            # worse than no test.
            #
            # Presence is also the honest shape of the claim: the complaint was
            # that she appeared, vanished and appeared again in the room the
            # lord was standing in.
            try:
                _w = server.get(f"/api/dev/where/{LADY}")
                _r, _t = _w.get("room"), _w.get("room_type")
                if _r != _last_room[0]:
                    print(f"[where] lady -> {_r} ({_t})", flush=True)
                    _last_room[0] = _r
                _wp = server.get(f"/api/dev/where/{PAGE}")
                _rp = _wp.get("room")
                if _rp != _last_room[1]:
                    print(f"[where] PAGE -> {_rp} ({_wp.get('room_type')})",
                          flush=True)
                    _last_room[1] = _rp
            except Exception as _wex:
                print(f"[where] warning: {_wex}", flush=True)
            try:
                here = any(n.get("id") == LADY
                           for n in (server.room() or {}).get("npcs", []))
                state = "here" if here else "away"
                if state != timeline[-1]:
                    timeline.append(state)
                    print(f"[timeline] Lady {timeline[-2]} -> {state}", flush=True)
            except Exception as exc:
                print(f"[scenario] room query warning: {exc}", flush=True)

            # Query errand state
            try:
                st = server.get("/api/errand/state", timeout=30.0)
                rec = (st.get("errand") or {}) if isinstance(st, dict) else {}
                if rec.get("stage"):
                    stages_seen.add(rec["stage"])
                outcome = rec.get("outcome") or outcome
                if rec.get("stage") == "done":
                    done = True
                    break
            except Exception as exc:
                print(f"[scenario] errand state warning: {exc}", flush=True)

        took = time.monotonic() - t0
        print(f"[scenario] loop finished in {took:.1f}s: done={done}, "
              f"outcome={outcome}, stages={sorted(stages_seen)}, timeline={timeline}",
              flush=True)

        # 5. Assertions
        # (a) Errand reached stage == "done" with outcome == "accepted"
        check("errand reached stage == 'done' with outcome == 'accepted'",
              done and outcome == "accepted",
              f"done={done} outcome={outcome} stages={sorted(stages_seen)}")

        # (b) EXACTLY ONE CONTIGUOUS ARRIVAL -- R0 appears in the timeline as a transition
        # exactly once, and is the final entry. Pre-fix produced [R2, R0, <page_room>, R0];
        # post-fix is [R2, R0] or [R2, R1, R0].
        # She must appear in his room ONCE and still be there at the end.
        # Pre-fix the shape was ["away", "here", "away", "here"] -- arrived under
        # her own goto, was teleported out by the page's stale trailer_cid, and
        # walked back in on her standing order. Post-fix it is ["away", "here"].
        contiguous_arrival = (timeline[-1] == "here"
                              and timeline.count("here") == 1)
        check("exactly one contiguous arrival (no bounce or teleport back out)",
              contiguous_arrival, f"timeline={timeline}")

        # (c) From idle_log, no goto lane line for the lady fires before her follow tail
        # is established.
        idle_log_data = server.idle_log(since=0)
        entries = idle_log_data.get("entries", [])
        lady_entries = [e for e in entries if e.get("cid") == LADY or e.get("name") == LADY_NAME]

        goto_entries = [
            e for e in lady_entries
            if e.get("kind") == "goto" or str(e.get("applied") or "").startswith("goto")
        ]
        follow_entries = [
            e for e in lady_entries
            if e.get("kind") == "follow" or str(e.get("applied") or "").startswith("follow")
        ]

        if goto_entries:
            first_goto_seq = min(e.get("seq", 0) for e in goto_entries)
            first_follow_seq = min(e.get("seq", 0) for e in follow_entries) if follow_entries else float("inf")
            no_premature_goto = first_goto_seq >= first_follow_seq
        else:
            no_premature_goto = True

        check("no premature goto lane for the lady before follow tail is established",
              no_premature_goto,
              f"gotos={[(e.get('seq'), e.get('applied'), e.get('doing')) for e in goto_entries]} "
              f"follows={[(e.get('seq'), e.get('applied'), e.get('doing')) for e in follow_entries]}")

        if FAILED:
            print(f"\n[DIAGNOSIS] Scenario failed. Full timeline: {timeline}", flush=True)
            print(f"[DIAGNOSIS] Stages seen: {sorted(stages_seen)}, Outcome: {outcome}", flush=True)
            print(f"[DIAGNOSIS] Log tail:\n{server._log_tail(50)}", flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
