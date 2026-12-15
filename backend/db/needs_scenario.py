"""Headless HTTP needs scenario — live-smoke for the six needs bars.

Drives the castle day from 09:30 to 17:30 across both meal boards (10:00, 17:00)
with real tick and pulse turns over HTTP. Proves league activation, meal refills,
lazy arithmetic drift, model idle decisions, and HTTP inspection contracts.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\needs_scenario.py [backend_dir] [work_dir] [port]
"""
import os
import sys
import time
from collections import Counter
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def main() -> None:
    backend_dir = (os.path.abspath(sys.argv[1])
                   if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else _BACKEND)
    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    if not os.path.exists(src_db):
        print(f"REFUSING to run: source world does not exist: {src_db}", flush=True)
        sys.exit(2)

    work_dir = (os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2]
                else os.path.abspath(os.path.join(os.path.dirname(__file__), "needs_scenario_tmp")))
    port = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else None

    # 1. Clean copy & pre-boot clock staging: 09:30 so 10:00 board is crossed early
    sh.copy_world(src_db, work_dir)
    sh.stage_cypher(work_dir, [
        ("MATCH (g:GameState) SET g.current_time = $t", {"t": 9 * 60 + 30}),
    ])

    # 2. Boot server with probe lever and real dialogue model
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=False) as server:
        print("[scenario] server booted, waiting for health check...", flush=True)
        server.wait_healthy(timeout_s=180.0)
        check("the realm answers on a world copy", True)

        print("[scenario] waiting for llama-server model weights...", flush=True)
        server.wait_llama(timeout_s=300.0)
        check("the dialogue model is ready (llama /v1/models)", True)

        server.room()  # populate initial placement once

        # 3. The Day Loop: 24 iterations (09:30 -> 17:30) or 20m wall-clock budget
        t0 = time.monotonic()
        deadline = t0 + 1200.0
        last_seq = 0
        all_entries: List[Dict[str, Any]] = []
        sampled_dumps: Dict[str, List[Dict[str, Any]]] = {}

        print("[scenario] day loop started (24 iterations, 20m budget)...", flush=True)
        for i in range(1, 25):
            if time.monotonic() >= deadline:
                print(f"[scenario] wall budget reached after {i - 1} iterations", flush=True)
                break

            server.tick(20)
            server.pulse(1, gap_s=5.2)

            try:
                log_data = server.idle_log(since=last_seq) or {}
                entries = log_data.get("entries", [])
                for e in entries:
                    all_entries.append(e)
                    seq = e.get("seq", 0)
                    if seq > last_seq:
                        last_seq = seq
                head_seq = log_data.get("seq", 0)
                if head_seq > last_seq:
                    last_seq = head_seq
            except Exception as exc:
                print(f"[scenario] idle_log warning iter {i}: {exc}", flush=True)

            if i % 4 == 0:
                try:
                    c_res = server.get("/api/clock")
                    game_min = c_res.get("minutes", 570 + 20 * i) if isinstance(c_res, dict) else (570 + 20 * i)
                except Exception:
                    game_min = 570 + 20 * i

                distinct_cids: List[str] = []
                for e in all_entries:
                    cid = e.get("cid") or e.get("id")
                    if cid and cid not in distinct_cids:
                        distinct_cids.append(cid)
                    if len(distinct_cids) >= 6:
                        break

                for cid in distinct_cids:
                    try:
                        dump = server.get(f"/api/character/{cid}/debug_dump")
                        if isinstance(dump, dict):
                            sampled_dumps.setdefault(cid, []).append({
                                "minute": game_min,
                                "needs": dump.get("needs"),
                                "node": dump.get("node") or {},
                            })
                    except Exception as exc:
                        print(f"[scenario] debug_dump warning {cid[:8]}: {exc}", flush=True)

            print(f"[scenario] iter {i}/24 done (game_min={570 + 20 * i}, "
                  f"entries={len(all_entries)}, elapsed={time.monotonic() - t0:.0f}s)",
                  flush=True)

        # 4. Log text parsing & metrics
        log_text = server.log_text()
        log_lines = log_text.splitlines()

        needs_lines = [l for l in log_lines if "[needs]" in l]
        league_lines = [l for l in log_lines if "league +" in l]
        board_lines = [l for l in log_lines if "at the board" in l]
        forced_lines = [l for l in log_lines if "is forced to" in l]
        skipped_lines = [l for l in log_lines if "[needs]" in l and "skipped" in l]
        tracebacks = log_text.count("Traceback (most recent call last)")
        error_lines = [l for l in log_lines if ("Error" in l or "failed" in l) and "daily cap" not in l]

        intent_hist = Counter(e.get("intent") for e in all_entries)
        applied_hist = Counter(e.get("applied") for e in all_entries)
        target_intents = {"eat", "rest", "pastime", "seek_company"}
        needs_entries = [e for e in all_entries if e.get("intent") in target_intents]
        body_heart_lines = [l for l in log_lines if "your_body_and_heart" in l]

        # 5. Assertions
        check("the league switched bars on", len(league_lines) >= 1,
              f"count={len(league_lines)}")
        check("the 10:00 board fed the live souls", len(board_lines) >= 1,
              f"count={len(board_lines)}")
        check("no [needs] lane was skipped by an exception", len(skipped_lines) == 0,
              f"skipped={skipped_lines}")
        check("no traceback in the server log", tracebacks == 0,
              f"tracebacks={tracebacks}")
        model_decisions = sum(1 for e in all_entries if e.get("intent"))
        check("at least one idle decision was made by the model", model_decisions >= 1,
              f"count={model_decisions}")

        changed_soul = False
        changed_detail = ""
        for cid, samples in sampled_dumps.items():
            live_samples = [
                s["needs"] for s in samples
                if isinstance(s.get("needs"), dict) and s["needs"].get("live") is True
            ]
            if len(live_samples) >= 2:
                s_first, s_last = live_samples[0], live_samples[-1]
                diffs = [
                    f"{k} {s_first.get(k)}->{s_last.get(k)}"
                    for k in ("hunger", "energy", "social", "ease", "love", "purpose")
                    if s_first.get(k) != s_last.get(k)
                ]
                if diffs:
                    changed_soul = True
                    changed_detail = f"{cid[:8]}: " + ", ".join(diffs)
                    break
        check("a live soul's bars are readable over HTTP and changed across the day",
              changed_soul, changed_detail or f"sampled_souls={len(sampled_dumps)}")

        check("the forced lane never fired on a fed and rested household",
              len(forced_lines) == 0, f"forced={forced_lines}")

        adult_bars_ok = True
        adult_bars_detail = ""
        live_count = 0
        for cid, samples in sampled_dumps.items():
            for s in samples:
                n = s.get("needs")
                if isinstance(n, dict) and n.get("live") is True:
                    live_count += 1
                    for bar in ("hunger", "energy", "social", "ease", "purpose"):
                        val = n.get(bar)
                        if not isinstance(val, int) or isinstance(val, bool):
                            adult_bars_ok = False
                            adult_bars_detail = f"{cid[:8]} {bar}={val!r}"
                            break
                if not adult_bars_ok:
                    break
            if not adult_bars_ok:
                break
        if live_count == 0:
            adult_bars_ok = False
            adult_bars_detail = "no live sampled dumps found"
        check("no bar read as None for a live adult", adult_bars_ok,
              adult_bars_detail or f"verified {live_count} live dumps")

        # 6. Always print diagnostics before pass/fail summary
        print("\n--- Needs Scenario Diagnostics ---", flush=True)
        print(f"[intent histogram] ({sum(intent_hist.values())} decisions):", flush=True)
        for intent, count in intent_hist.most_common():
            print(f"  {intent!r}: {count}", flush=True)

        print(f"\n[applied histogram] ({sum(applied_hist.values())} decisions):", flush=True)
        for applied, count in applied_hist.most_common():
            print(f"  {applied!r}: {count}", flush=True)

        print(f"\n[needs-related decisions] ({len(needs_entries)} total):", flush=True)
        for e in needs_entries:
            print(f"  {e.get('name')}: intent={e.get('intent')}, "
                  f"applied={e.get('applied')}, doing={e.get('doing')}", flush=True)
        if not needs_entries:
            print("  <none>", flush=True)

        print(f"\n[needs lines] count={len(needs_lines)} (showing 8 samples):", flush=True)
        for l in needs_lines[:8]:
            print(f"  {l}", flush=True)

        print(f"\n[error/failed lines] count={len(error_lines)} (showing up to 30):", flush=True)
        for l in error_lines[:30]:
            print(f"  {l}", flush=True)
        if not error_lines:
            print("  <none>", flush=True)

        if body_heart_lines:
            print(f"\n[your_body_and_heart lines] count={len(body_heart_lines)}:", flush=True)
            for l in body_heart_lines[:5]:
                print(f"  {l}", flush=True)
        else:
            print("\n[your_body_and_heart] none logged (decide payload is logged when log level prints it; not a failure)", flush=True)

        if FAILED:
            print(f"\n[DIAGNOSIS] Scenario failed. Log tail:\n{server._log_tail(80)}", flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
