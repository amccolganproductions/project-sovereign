"""Headless HTTP scenario: the conception debug line reaches the turn payload.

User 11-17, asked for three times: in Debug mode the parley box must say
whether a child came of every player roll. The box prints the turn's
`debug_conceived` (core/parley.ts conceivedNotice); this drives the real
endpoints model-less and reads that field off the turn the client gets.

Steps: the lord and a woman in his room; a talk opened with her; a COUPLING
hold between them (/api/dev/hold, the real handshake.settle, nature
coupling); then the lord's line carrying a `let_go` token with `finish` -
the road of bug inbox 20261117-010730. The turn must carry
{"attempted": true, "conceived": bool}.

Model-less (SOVEREIGN_NO_LLM=1), probe levers on (SOVEREIGN_PROBE=1). A
scenario, not a probe: in no run_probes tier; run by hand.

Usage:
    <main>\\backend\\.venv\\Scripts\\python.exe backend\\db\\conception_line_scenario.py [--world <dir>] [--keep]
"""
import json
import os
import shutil
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" -- {detail}" if detail and not cond else ""), flush=True)


def _src_db():
    if "--world" in sys.argv:
        return sys.argv[sys.argv.index("--world") + 1]
    return os.path.join(_BACKEND, "worlds", "greyrockgard-fd886b")


def main():
    _wd = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work = tempfile.mkdtemp(prefix="conception_line_scenario_",
                            dir=_wd if _wd and os.path.isdir(_wd) else None)
    try:
        _run(_src_db(), work)
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    sys.exit(1 if FAILED else 0)


def _run(src, work):
    sh.copy_world(src, work)
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        pid, fort = ph.world_ids(conn)
        women = ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles
              AND c.gender IN ['Female', 'female', 'F']
              AND coalesce(c.is_dead, false) = false
              AND coalesce(c.is_placeholder, false) = false
            RETURN c.id, c.dob ORDER BY c.id LIMIT 30""", {"f": fort})
        prow = ph.rows(conn, "MATCH (c:Character {id: $p}) RETURN c.gender", {"p": pid})
    finally:
        ph.close_world(db, conn)
    print("[stage] player gender:", prow, flush=True)
    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        her = None
        for c, _dob in women:
            server.get(f"/api/dev/bring/{c}")
            if any(n["id"] == c for n in (server.room() or {}).get("npcs", [])):
                her = c
                break
        assert her, "no woman to stage"
        print("[stage] her:", her, flush=True)
        opened = server.post("/api/chat", {"message": "A word.", "to_npc": her}, timeout=120)
        check("a talk opens with her", isinstance(opened, dict), str(opened)[:300])
        h = server.get(f"/api/dev/hold/embrace/{her}?nature=coupling")
        check("a coupling hold is staged", bool((h or {}).get("ok")), str(h)[:300])
        # The road of bug 20261117-010730: the lord's own line lets go, finishing.
        t = server.post("/api/chat", {"message": "There.", "to_npc": her,
                                      "tokens": [{"verb": "let_go", "finish": "finish"}]},
                        timeout=180)
        dc = (t or {}).get("debug_conceived")
        print("[turn] debug_conceived:", json.dumps(dc), flush=True)
        _tt = (t or {}).get("turn") if isinstance((t or {}).get("turn"), dict) else None
        print("[turn] keys:", sorted((t or {}).keys())[:60], flush=True)
        if _tt is not None:
            print("[turn] inner debug_conceived:", json.dumps(_tt.get("debug_conceived")), flush=True)
            dc = dc or _tt.get("debug_conceived")
        check("the turn carries debug_conceived after a finished coupling",
              isinstance(dc, dict) and dc.get("attempted") is True
              and isinstance(dc.get("conceived"), bool), json.dumps(dc))
        log = server.log_text()
        rolled = [ln for ln in log.splitlines() if "they lay together" in ln]
        print("[log]", rolled[-1:] if rolled else "no roll line", flush=True)
        check("the server rolled (the log says so)", bool(rolled))


if __name__ == "__main__":
    main()
