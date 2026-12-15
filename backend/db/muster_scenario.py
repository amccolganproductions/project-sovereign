"""Headless HTTP muster scenario — the party gathers on the idle PULSE alone.

THE PLAYTEST (2026-09-23): the lord planned a journey from his keep and went
down to the muster. His party only came when he clicked "A minute": the
gathering and the companions' answers ran only when the GAME clock moved, and
the clock moves only on his own acts. A companion's answer arrived as a toast
the instant she decided, from across the castle.

WHAT THIS DRIVES: a real uvicorn on a copy of the probe testbed. It plans and
confirms a trip with guards and two companions — one staged warm toward the
lord, one staged cold — stands the lord at the muster, and then sends ONLY
POST /api/idle/pulse (never /api/tick), reading /api/travel/pending after
each. It asserts:

  * the game clock never moves (the pulse buys no time, ever);
  * every guard and the companion who said yes reach the muster (`arrived`);
  * no ride answer appears in any pulse's events (no toast, no canned line);
  * the decliner reads `awaiting` until her runner's word is due — at least
    two pulses after she refused (read off the idle decision log) — and then
    `declined`;
  * `gathered` is true exactly when every guard and every yes stands at the
    muster, and is true at the end;
  * the pulse response carried `muster: true` at least once.

THE ANSWERS ARE THE UNDERSTUDY'S, ON PURPOSE. main.py builds its LLM client
unconditionally against 127.0.0.1:8080, and a llama-server may well be up
there (the user's). SOVEREIGN_NO_LLM=1 stops the boot from starting or
touching one; a dead HTTP proxy in the server's environment makes every model
call fail fast, so each summons falls to idle_engine's understudy, which is
deterministic on regard: +100 opinion/trust/fear always rides, -100 never
does. States are asserted, never words.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\muster_scenario.py [--keep]

The source world is SOVEREIGN_PROBE_SRC_DB if set, else the main checkout's
probe testbed (backend/db/probe_testbed.json). Scratch goes under
SOVEREIGN_PROBE_WORK_DIR when set, else a temp dir (removed unless --keep).
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []

MAX_PULSES = 60
# Words that would mean a ride answer reached the feed: the old toasts, and
# the understudy's old canned lines.
ANSWER_MARKERS = ("will ride with you", "begs off", "ride with you gladly",
                  "cannot leave the keep")


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS: " if cond else "FAIL: ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def _source_db() -> str:
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return sh._normalize_windows_path(env)
    main_root = sh.find_main_checkout()
    tb = os.path.join(main_root, "backend", "db", "probe_testbed.json")
    with open(tb, "r", encoding="utf-8") as f:
        wid = json.load(f)["world_id"]
    return sh._normalize_windows_path(
        os.path.join(main_root, "backend", "worlds", wid, "world.kuzu"))


def _pick_companions(conn, pid, fort):
    """Two souls the planner will offer (_seat_companions: under this roof,
    not a guard, family or met) who will be ASKED rather than obey (no
    bound servant), can answer (not an infant) and need no enrichment."""
    from db.roster import fort_roster
    roster = fort_roster(conn, fort, deep=True)
    met = {r[0] for r in ph.rows(
        conn, "MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character) "
              "RETURN DISTINCT b.id", {"p": pid})}
    kin = {r[0] for r in ph.rows(
        conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO|IS_PARENT_OF|"
              "IS_CHILD_OF]-(b:Character) RETURN DISTINCT b.id", {"p": pid})}
    today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    out = []
    for r in sorted(roster, key=lambda r: r["id"]):
        cid = r["id"]
        roles = [str(x).lower() for x in (r.get("roles") or [])]
        if cid == pid or r.get("is_placeholder"):
            continue
        if any(x in ("guard", "guard sergeant", "gate guard", "captain of the guard") for x in roles):
            continue
        if cid not in met and cid not in kin:
            continue
        row = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, "
                            "coalesce(c.serves_cid, ''), "
                            "coalesce(c.is_dead, false)", {"c": cid})
        if not row or row[0][2] or row[0][1]:
            continue            # dead, or a bound servant (their yes is written in)
        dob = row[0][0]
        if not dob or (today - dob).days < 16 * 365:
            continue
        out.append(cid)
        if len(out) == 2:
            break
    return out


def _regard(a, b, score):
    stmts = []
    for table in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
        stmts.append((f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                      f"(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b}))
        stmts.append((f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                      f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                      {"a": a, "b": b, "s": score}))
    return stmts


def _states(pending: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {r["id"]: r for r in (pending.get("muster_status") or [])}


def main() -> None:
    keep = "--keep" in sys.argv
    src = _source_db()
    print(f"[scenario] source world: {src}", flush=True)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work = (os.path.join(base, "muster_scenario") if base
            else tempfile.mkdtemp(prefix="muster_scenario_"))
    if os.path.isdir(work) and base:
        shutil.rmtree(work, ignore_errors=True)
    sh.copy_world(src, work)

    # --- phase 0: read the copy, pick the cast, stage the regard ----------
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        pid, fort = ph.world_ids(conn)
        comps = _pick_companions(conn, pid, fort)
    finally:
        ph.close_world(db, conn)
    print(f"[scenario] lord {pid[:10]} at fort {fort}; companions {comps}",
          flush=True)
    if len(comps) < 2:
        check("substrate: two askable companions under the lord's roof", False,
              f"found {comps}")
        return _finish(work, keep)
    WARM, COLD = comps
    stmts = _regard(WARM, pid, 100) + _regard(COLD, pid, -100)
    stmts.append(("MATCH (g:GameState) SET g.current_time = 600", {}))
    sh.stage_cypher(work, stmts)
    try:
        # No plan may stand already (a column the boot adds; absent is fine).
        sh.stage_cypher(work, [("MATCH (g:GameState) SET g.pending_trip = ''", {})])
    except Exception:
        pass

    env = {"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
           "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
           "NO_PROXY": "", "no_proxy": ""}
    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True,
                           extra_env=env) as server:
        check("the realm answers on a world copy", True)
        hud = server.get("/api/player/hud")
        home = (hud.get("home") or {}).get("id") or fort
        server.get(f"/api/dev/teleport/{home}")

        opts = server.get("/api/travel/plan/options")
        offered = {c["id"] for c in (opts.get("companions") or [])}
        check("substrate: the planner offers both companions",
              WARM in offered and COLD in offered,
              f"offered={sorted(offered)[:12]}")
        n_guards = min(3, int((opts.get("caps") or {}).get("guards") or 0))
        check("substrate: at least one guard may ride", n_guards >= 1,
              f"caps={opts.get('caps')}")

        # A destination: the nearest settlement a plan will take at all.
        world = server.get("/api/world/overworld")
        nav = (hud.get("location") or {}).get("nav") or {}
        px, py = float(nav.get("x") or 0), float(nav.get("y") or 0)
        setts = sorted((l for l in world.get("locations", [])
                        if l.get("type") == "Settlement"),
                       key=lambda l: (l["x"] - px) ** 2 + (l["y"] - py) ** 2)
        body = None
        for s in setts[:25]:
            b = {"target_id": s["id"], "mode": "horse",
                 "companions": [WARM, COLD], "guards": n_guards,
                 "provision_days": 3, "depart": "asap"}
            try:
                pv = server.post("/api/travel/plan/preview", b, timeout=60.0)
            except RuntimeError:
                continue
            if pv.get("ok") and not pv.get("trivial"):
                b["plan_token"] = pv.get("plan_token")
                body = b
                break
        check("substrate: a destination the planner accepts", body is not None)
        if body is None:
            return _finish(work, keep)
        conf = server.post("/api/travel/plan/confirm", body, timeout=120.0)
        muster = (conf.get("pending") or {}).get("muster") or {}
        check("the plan is confirmed and the muster stands at once",
              bool(conf.get("ok")) and (conf.get("pending") or {}).get("mustered"),
              f"conf={conf}")
        node = muster.get("node")
        print(f"[scenario] muster at {muster}", flush=True)
        server.get(f"/api/dev/teleport/{node}")

        clock0 = server.get("/api/player/hud")
        clock0 = (clock0.get("date"), clock0.get("time"))
        pend = server.get("/api/travel/pending")
        check("the lord stands at the muster (the panel's rows are served)",
              pend.get("at_muster") is True and pend.get("muster_status") is not None,
              f"pending={pend}")
        guards = [r["id"] for r in (pend.get("muster_status") or []) if r.get("guard")]
        print(f"[scenario] guards {guards}; clock {clock0}", flush=True)

        # --- the pulse phase: NO /api/tick from here on -------------------
        history: Dict[str, List[str]] = {}
        gathered_ok = True
        gathered_detail = ""
        answer_leaks: List[str] = []
        clock_moves: List[Any] = []
        muster_flags = 0
        refuse_pulse: Optional[int] = None
        first_declined: Optional[int] = None
        seq = 0
        last = pend
        for k in range(1, MAX_PULSES + 1):
            if k > 1:
                time.sleep(5.2)
            res = server.post("/api/idle/pulse", {}, timeout=60.0)
            if res.get("muster"):
                muster_flags += 1
            for e in res.get("events") or []:
                if any(m in str(e).lower() for m in ANSWER_MARKERS):
                    answer_leaks.append(str(e))
            log = server.idle_log(since=seq)
            seq = int(log.get("seq") or seq)
            for ent in log.get("entries") or []:
                if ent.get("cid") == COLD and "summons" in str(ent.get("applied")) \
                        and refuse_pulse is None:
                    refuse_pulse = k
            last = server.get("/api/travel/pending")
            h = server.get("/api/player/hud")
            if (h.get("date"), h.get("time")) != clock0:
                clock_moves.append((k, h.get("date"), h.get("time")))
            st = _states(last)
            for cid, row in st.items():
                seen = history.setdefault(cid, [])
                if not seen or seen[-1] != row["state"]:
                    seen.append(row["state"])
            if st.get(COLD, {}).get("state") == "declined" and first_declined is None:
                first_declined = k
            # gathered is true exactly when every guard and every yes stands here
            coming = [r for r in st.values()
                      if r["state"] not in ("awaiting", "declined")]
            expect = bool(st) and all(r["state"] == "arrived" for r in coming)
            if bool(last.get("gathered")) != expect:
                gathered_ok = False
                gathered_detail = f"pulse {k}: gathered={last.get('gathered')} rows={st}"
            print(f"[pulse {k:2d}] muster={bool(res.get('muster'))} "
                  f"gathered={last.get('gathered')} "
                  + " ".join(f"{c[:8]}={r['state']}" for c, r in st.items()),
                  flush=True)
            done = (all(st.get(g, {}).get("state") == "arrived" for g in guards)
                    and st.get(WARM, {}).get("state") == "arrived"
                    and st.get(COLD, {}).get("state") == "declined")
            if done:
                break

        st = _states(last)
        check("the game clock never moved on a pulse", not clock_moves,
              f"moves={clock_moves}")
        check("every guard reached the muster on pulses alone",
              bool(guards) and all(st.get(g, {}).get("state") == "arrived"
                                   for g in guards),
              f"guards={ {g[:8]: history.get(g) for g in guards} }")
        check("the companion who said yes reached the muster",
              st.get(WARM, {}).get("state") == "arrived",
              f"warm={history.get(WARM)}")
        check("no ride answer reached any pulse's events", not answer_leaks,
              f"leaks={answer_leaks}")
        cold_hist = history.get(COLD) or []
        check("the decliner read 'awaiting' before 'declined', and ends declined",
              "declined" in cold_hist and "awaiting" in cold_hist
              and cold_hist.index("awaiting") < cold_hist.index("declined")
              and cold_hist[-1] == "declined",
              f"cold={cold_hist}")
        if refuse_pulse is not None and first_declined is not None:
            check("her word came at least two pulses after she refused "
                  "(the runner's walk)", first_declined - refuse_pulse >= 2,
                  f"refused on pulse {refuse_pulse}, declined read on "
                  f"{first_declined}")
        else:
            check("the refusal was found in the idle decision log",
                  False, f"refuse_pulse={refuse_pulse} "
                         f"first_declined={first_declined}")
        check("gathered is true exactly when every guard and yes is here",
              gathered_ok, gathered_detail)
        check("gathered is true at the end", bool(last.get("gathered")),
              f"last={last}")
        check("the pulse told the panel the muster changed (muster: true)",
              muster_flags >= 1, f"flags={muster_flags}")
        if FAILED:
            print(f"[DIAGNOSIS] history={history}", flush=True)
            print(f"[DIAGNOSIS] log tail:\n{server._log_tail(60)}", flush=True)
    return _finish(work, keep)


def _finish(work: str, keep: bool) -> None:
    if not keep and not os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
