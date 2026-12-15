"""LIVE idle-loops scenario - the real model, real HTTP, no browser.

WHAT IT WATCHES (2026-10-06, the idle-loops fix): the places where a soul
decided something sensible and the engine threw it away or looped it. idle_loops_probe
pins the MECHANICS offline with the model scripted; this lets the real model
drive ~60 idle pulses on a COPY of a world and COUNTS, from the backend log and
the idle feed:

  * resolves rejected        (`resolve rejected`, and the older `not among her
                              reach` wording) - fix 1/2/3/4;
  * spent_today refusals     per soul (`word refused: spent_today`) - fix 5;
  * seek_company walks       per soul, and company-arrival ping-pong (a soul's
                              arrivals alternating A, B, A, B) - fix 6;
  * brood-by-demotion lines  (the intent the model wrote, demoted) - fix 7;
  * a few lane counters      (the knock at the lord's door, a sickbed's call).

With `--compare` the SAME run is made twice on separate world copies, the first
on the MAIN checkout's code (pre-fix), the second on this checkout's, and the
counts are printed side by side. The model is not deterministic - the numbers
are EVIDENCE, never a verdict; the only hard assertions are that the realm
boots, the pulses run, and no UnboundLocalError reaches the log.

Pulses buy no game time since the player-only clock; the lord's own minutes
move the feet (db/scenario_harness.ScenarioServer.tick), so each pulse is
followed by a few game minutes.

Needs llama-server on :8080. If it does not answer, a MAIN-checkout backend (on
its own world copy) is booted first to hold llama up - a worktree has no
backend/ai to launch it from. Never port 8000: if the game is listening there
the scenario does not run.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\idle_loops_scenario.py
        [--pulses 60] [--world netherbyholt-192068] [--work <dir>]
        [--compare | --code main|worktree] [--tick-min 4]
"""
import argparse
import collections
import os
import re
import socket
import sys
import tempfile
import time
import urllib.request
from typing import Any, Dict, List

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _listening(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _llama_up() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                    timeout=3.0) as r:
            return r.status == 200
    except Exception:
        return False


_ACTOR = re.compile(r"^\[actor\] (?P<name>.+?)(?:: | word refused| gives)")


def count_log(log_text: str, feed: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The counts, from a backend log and the idle feed's entries."""
    lines = log_text.splitlines()
    rejected = [ln for ln in lines
                if "resolve rejected" in ln
                or "which is not among her reach" in ln]
    no_resolve = [ln for ln in lines if "no resolve in" in ln]
    withheld = [ln for ln in lines if "word for the" in ln
                and "withheld" in ln]
    spent = collections.Counter()
    for ln in lines:
        m = re.match(r"^\[actor\] (.+?)'s word refused: spent_today", ln)
        if m:
            spent[m.group(1)] += 1
    walks = collections.Counter()
    for ln in lines:
        m = re.match(r"^\[actor\] (.+?): seek_company -> seek_company:walk",
                     ln)
        if m:
            walks[m.group(1)] += 1
    demoted = collections.Counter()
    for ln in lines:
        if "brood by demotion" in ln:
            m = re.search(r"intent '([^']*)'|intent \"([^\"]*)\"", ln)
            demoted[(m.group(1) or m.group(2)) if m else "(other)"] += 1
    arrivals: Dict[str, List[str]] = collections.defaultdict(list)
    arrived_empty = arrived_company = 0
    for e in feed:
        ap_ = e.get("applied") or ""
        txt = e.get("doing") or ""
        if ap_ == "seek_company:arrived":
            arrived_empty += 1
        elif ap_ == "seek_company:company":
            arrived_company += 1
        if ap_ in ("seek_company:arrived", "seek_company:company"):
            m = re.search(r"reaches the (.+?)(?: looking| and keeps)", txt)
            arrivals[e.get("name") or "?"].append(m.group(1) if m else "?")
    pingpong = 0
    for _who, seq in arrivals.items():
        for i in range(2, len(seq)):
            if seq[i] == seq[i - 2] and seq[i] != seq[i - 1]:
                pingpong += 1
    return {
        "rejected": len(rejected),
        "no_resolve": len(no_resolve),
        "withheld": len(withheld),
        "spent_today_total": sum(spent.values()),
        "spent_today_by_soul": dict(spent),
        "company_walks_total": sum(walks.values()),
        "company_walks_by_soul": dict(walks),
        "company_arrivals_empty": arrived_empty,
        "company_arrivals_with_company": arrived_company,
        "company_pingpong": pingpong,
        "brood_by_demotion": sum(demoted.values()),
        "demoted_intents": dict(demoted),
        "lord_knocks": sum(1 for ln in lines
                           if "goes to have it out with the lord" in ln),
        "lord_brood_no_basis": sum(1 for ln in lines
                                   if "has it out with the lord? no" in ln),
        "sickbed_calls": sum(1 for ln in lines if " sends for " in ln
                             and ln.startswith("[physician]")),
        "unbound_local": sum(1 for ln in lines if "UnboundLocalError" in ln),
        "tracebacks": sum(1 for ln in lines if ln.startswith("Traceback")),
    }


def run_one(label: str, backend_dir: str, world_dir: str, pulses: int,
            tick_min: int, extra_env: Dict[str, str]) -> Dict[str, Any]:
    """Boot `backend_dir` on `world_dir`, drive `pulses` idle pulses, count."""
    srv_cm = sh.ScenarioServer(backend_dir, world_dir, probe=False,
                               no_llm=False, extra_env=extra_env)
    server = srv_cm.__enter__()
    feed: List[Dict[str, Any]] = []
    try:
        check(f"[{label}] the realm answers on a world copy", True)
        server.wait_llama(timeout_s=300.0)
        server.room()       # populate placement
        seq, n = 0, 0
        t_end = time.monotonic() + 40 * 60
        while n < pulses and time.monotonic() < t_end:
            r = server.post("/api/idle/pulse", {}, timeout=240.0)
            if r.get("throttled"):
                time.sleep(1.0)
                continue
            n += 1
            try:
                lg = server.idle_log(seq)
                seq = lg.get("seq", seq)
                feed.extend(lg.get("entries") or [])
            except Exception:
                pass
            try:
                server.tick(minutes=tick_min)
            except Exception as exc:
                print(f"[{label}] tick failed: {exc}", flush=True)
            if n % 10 == 0:
                print(f"[{label}] {n}/{pulses} pulses", flush=True)
        log_text = server.log_text()
        counts = count_log(log_text, feed)
        counts["pulses"] = n
        counts["feed_rows"] = len(feed)
        return counts
    finally:
        try:
            srv_cm.__exit__(None, None, None)
        except Exception as exc:
            print(f"[{label}] backend shutdown: {exc}", flush=True)


def show(label: str, c: Dict[str, Any]) -> None:
    print(f"\n----- {label} -----", flush=True)
    for k in ("pulses", "feed_rows", "rejected", "no_resolve", "withheld",
              "spent_today_total", "company_walks_total",
              "company_arrivals_empty", "company_arrivals_with_company",
              "company_pingpong", "brood_by_demotion", "lord_knocks",
              "lord_brood_no_basis", "sickbed_calls", "unbound_local",
              "tracebacks"):
        print(f"  {k:32} {c.get(k)}", flush=True)
    print(f"  spent_today by soul              {c.get('spent_today_by_soul')}",
          flush=True)
    print(f"  company walks by soul            {c.get('company_walks_by_soul')}",
          flush=True)
    print(f"  demoted intents                  {c.get('demoted_intents')}",
          flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pulses", type=int, default=60)
    ap.add_argument("--world", default="netherbyholt-192068")
    ap.add_argument("--work", default="")
    ap.add_argument("--tick-min", type=int, default=4,
                    help="game minutes spent after each pulse (feet move on "
                         "the lord's minutes only)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--compare", action="store_true",
                   help="run the MAIN checkout's code first (pre-fix), then "
                        "this checkout's, and print both")
    g.add_argument("--code", choices=("main", "worktree"), default="worktree")
    args = ap.parse_args()

    # --- the live game's port is never touched -----------------------------
    if _listening(8000):
        print("SKIP: something is listening on :8000 - the game may be "
              "running. The scenario does not run beside it.", flush=True)
        return 0

    backend_dir = _BACKEND
    main_root = sh.find_main_checkout(backend_dir)
    main_backend = os.path.join(main_root, "backend")
    src_world = os.path.join(main_backend, "worlds", args.world)
    if not os.path.isdir(src_world):
        print(f"SKIP: no such world {src_world}", flush=True)
        return 0
    work = (os.path.abspath(args.work) if args.work
            else tempfile.mkdtemp(prefix="idle_loops_scn_"))
    os.makedirs(work, exist_ok=True)
    print(f"[scenario] code under test: {backend_dir}\n"
          f"[scenario] main checkout:   {main_backend}\n"
          f"[scenario] worlds (COPIES of {src_world}) in {work}", flush=True)

    runs = []   # (label, backend dir)
    if args.compare:
        runs = [("PRE-FIX (main checkout)", main_backend),
                ("POST-FIX (this checkout)", backend_dir)]
    elif args.code == "main":
        runs = [("MAIN checkout", main_backend)]
    else:
        runs = [("THIS checkout", backend_dir)]

    extra_env = {"SOVEREIGN_PROMPT_LOG_DIR": work}
    holder = None
    results: List[Any] = []
    try:
        if _llama_up():
            print("[scenario] llama-server already answers on :8080",
                  flush=True)
        else:
            w_llm = sh.copy_world(src_world, os.path.join(work, "llm"))
            print("[scenario] llama is down: booting a MAIN-checkout backend "
                  "(its own world copy) to hold it up...", flush=True)
            holder = sh.ScenarioServer(main_backend, w_llm, probe=False,
                                       no_llm=False, extra_env=extra_env)
            holder.__enter__()
            holder.wait_llama(timeout_s=420.0)
        check("the dialogue model is ready (llama /v1/models)", _llama_up())

        for i, (label, bdir) in enumerate(runs):
            w = sh.copy_world(src_world, os.path.join(work, f"run{i}"))
            # Midday: nobody asleep, no night door-bars.
            db, conn = ph.open_world(os.path.join(w, "world.kuzu"))
            try:
                conn.execute("MATCH (g:GameState) SET g.current_time = 600")
            finally:
                ph.close_world(db, conn)
            print(f"\n[scenario] === {label}: {args.pulses} pulses, "
                  f"{args.tick_min} game minutes after each ===", flush=True)
            c = run_one(label, bdir, w, args.pulses, args.tick_min,
                        extra_env)
            results.append((label, c))
            show(label, c)
            check(f"[{label}] the pulses ran", c["pulses"] >= min(
                args.pulses, 10), str(c["pulses"]))
            check(f"[{label}] no UnboundLocalError reached the log",
                  c["unbound_local"] == 0, str(c["unbound_local"]))
    finally:
        if holder is not None:
            try:
                holder.__exit__(None, None, None)
            except Exception as exc:
                print(f"[scenario] llama holder shutdown: {exc}")

    if len(results) == 2:
        (la, a), (lb, b) = results
        print("\n================ SIDE BY SIDE (evidence, not a verdict) "
              "================", flush=True)
        print(f"{'':32} {la[:24]:>26} {lb[:24]:>26}", flush=True)
        for k in ("pulses", "rejected", "no_resolve", "withheld",
                  "spent_today_total", "company_walks_total",
                  "company_arrivals_empty", "company_arrivals_with_company",
                  "company_pingpong", "brood_by_demotion", "lord_knocks",
                  "lord_brood_no_basis", "sickbed_calls", "tracebacks"):
            print(f"{k:32} {a.get(k)!s:>26} {b.get(k)!s:>26}", flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print(f"  FAILED: {f}", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
