"""Headless HTTP council scenario — the sitting advances on the LORD's own turns.

THE BUG THIS DISCRIMINATES:
`_council_chair_beat` (which calls `parley_session.note_turn()` — the phase
clock itself) was emitted from /api/banter and /api/parley/interject but NOT
from /api/chat. A lord who actually took part in his own council never
advanced it: `turns_in_phase` sat at zero through the whole sitting, the
chair never judged the matter talked out, no motion was ever moved, and the
council could not reach a division. Pre-fix, this scenario's core assertion
(turns_in_phase rises across player /api/chat turns) fails; post-fix it
passes.

Also pinned while we are here, both formerly broken:
  * a formal sitting NEVER settle-closes — a quiet bid round is a lull
    (`settled: False, lull: True`), and the register stays live through it;
  * the /api/chat turn dict carries the `council_hint` key at a sitting.

REAL LLM REQUIREMENT: the bidding round and the councillors' replies are
model calls over HTTP (`ai_client` is unconditional on this path), so:
`no_llm=False` and `wait_llama()` before starting.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\council_scenario.py [backend_dir] [world_copy_dir] [port]
"""
import os
import sys
import tempfile
import time
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph      # noqa: E402
from db import scenario_harness as sh   # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


LINES = [
    "Speak plainly, all of you — what stands worst in this matter?",
    "And what would it cost us to act before the thaw?",
    "I hear you. Who bears the burden if we do nothing?",
    "Say on — I would have every voice at this table heard.",
    "Then let us weigh it properly. What says the rest of the board?",
    "Is there more, or has the matter been chewed to the bone?",
    "Give me your counsel, each of you, and spare me no truth.",
    "Well then. Where does the table stand?",
]


def main() -> None:
    backend_dir = (os.path.abspath(sys.argv[1])
                   if len(sys.argv) > 1 and os.path.isdir(sys.argv[1])
                   else _BACKEND)
    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    # copy_world silently skips a missing source and Kuzu then mints an EMPTY
    # database at connect — the boot dies on "Table LocationNode does not
    # exist" three layers away from the real mistake. Fail here, loudly.
    # (From a worktree there is no worlds/ dir: set SOVEREIGN_PROBE_SRC_DB or
    # SOVEREIGN_WORLD_DIR to the main checkout's world.)
    if not os.path.exists(src_db):
        print(f"REFUSING to run: source world does not exist: {src_db}",
              flush=True)
        sys.exit(2)
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR"),
                                "council_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="council_scenario_")
    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None

    sh.copy_world(src_db, work_dir)

    with sh.ScenarioServer(backend_dir, work_dir, port=port,
                           probe=True, no_llm=False) as server:
        print("[scenario] server booted, waiting for health check...", flush=True)
        server.wait_healthy(timeout_s=180.0)
        check("the realm answers on a world copy", True)
        print("[scenario] waiting for llama-server model weights...", flush=True)
        server.wait_llama(timeout_s=300.0)
        check("the dialogue model is ready (llama /v1/models)", True)

        server.room()   # populate live placement once

        conv = server.post("/api/council/convene", {}) or {}
        check("the council convenes", bool(conv.get("convened")),
              f"payload={conv}")
        rid = ((conv.get("room") or {}).get("id")) or ""
        seated_n = len(conv.get("seated") or []) + len(conv.get("walking") or [])
        check("a table worth the name (2+ councillors)", seated_n >= 2,
              f"seated+walking={seated_n}")
        if rid:
            # The lord takes his place at the board (the household pass may
            # have stood him elsewhere; membership rides on being there).
            server.get(f"/api/dev/teleport/{rid}")
        # Let summoned councillors walk in; _council_absorb seats them.
        for _ in range(3):
            try:
                server.post("/api/idle/pulse", {})
            except Exception:
                break

        st0 = server.get("/api/council/state") or {}
        check("the register is live", bool(st0.get("live")))
        check("a sitting opens on a MATTER, not a motion",
              (st0.get("phase") or "matter") == "matter")
        t0 = int(st0.get("turns_in_phase") or 0)

        spoken = 0
        lulls = 0
        hint_key_seen = False
        never_settled = True
        stayed_live = True
        for i, line in enumerate(LINES):
            try:
                r = server.post("/api/chat", {"message": line}, timeout=120.0) or {}
            except Exception as exc:
                print(f"[scenario] turn {i + 1} failed: {exc}", flush=True)
                continue
            if r.get("settled"):
                never_settled = False
                print(f"[scenario] turn {i + 1}: SETTLED — {r}", flush=True)
                break
            if r.get("lull"):
                lulls += 1
                print(f"[scenario] turn {i + 1}: a lull — "
                      f"{r.get('narration')}", flush=True)
            elif r.get("turn"):
                spoken += 1
                if "council_hint" in (r.get("turn") or {}):
                    hint_key_seen = True
                w = (r.get("turn") or {}).get("winner_name")
                print(f"[scenario] turn {i + 1}: {w} spoke "
                      f"(hint={r['turn'].get('council_hint')})", flush=True)
            st = server.get("/api/council/state") or {}
            if not st.get("live"):
                stayed_live = False
                print(f"[scenario] the register DIED after turn {i + 1}",
                      flush=True)
                break
            if spoken >= 4:
                break

        check("councillors actually spoke (the scenario can discriminate)",
              spoken >= 2, f"spoken={spoken}, lulls={lulls}")
        check("a formal sitting NEVER settle-closes", never_settled)
        check("the register survives every turn", stayed_live)
        check("the /api/chat turn dict carries the chair's council_hint key",
              hint_key_seen)

        st1 = server.get("/api/council/state") or {}
        t1 = int(st1.get("turns_in_phase") or 0)
        check("THE PHASE CLOCK TICKS ON THE LORD'S OWN TURNS "
              f"(turns_in_phase {t0} -> {t1} across {spoken} spoken turns)",
              t1 >= t0 + max(1, spoken - 1))

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("  FAILED: " + f, flush=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
