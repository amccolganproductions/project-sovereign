"""Offline Test Harness for Edge Memories 2.0.

Selects exactly the pairs the Turn-0 forge would select (`select_turn0_pairs`),
runs the engine's TWO-call generation per pair against local llama-server,
and produces an HTML report for user inspection.

Report only: it never writes a MemoryNode. The world it reads is a throwaway
copy made by `probe_harness.fresh_world`, so nothing it touches survives.
"""
import argparse
import datetime
import html
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Dict, Any, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
_REPO_ROOT = os.path.dirname(_BACKEND)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from openai import OpenAI

from db import edge_memory_engine as eme
from db import probe_harness
from db.run_probes import is_game_server_running

# The forge generates Turn 0 memories on the world's first day; the ages the
# prompts count back from are computed against it, so the report must use it.
GAME_DATE = datetime.date(1066, 1, 1)


def wait_for_llama(base_url="http://127.0.0.1:8080/v1", timeout=120):
    """Wait for llama-server to be healthy and responsive."""
    import urllib.request
    print(f"Waiting for llama-server on {base_url}...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            req = urllib.request.Request("http://127.0.0.1:8080/health")
            with urllib.request.urlopen(req, timeout=2) as resp:
                if resp.status == 200:
                    print("Llama-server is ready!")
                    return True
        except Exception:
            time.sleep(2)
    print("Timed out waiting for llama-server.")
    return False


def _abs_from_root(path: str) -> str:
    """Resolve a path against the REPO ROOT, never the cwd."""
    if os.path.isabs(path):
        return os.path.normpath(path)
    return os.path.normpath(os.path.join(_REPO_ROOT, path))


def resolve_world_dir(world_arg: Optional[str]) -> str:
    """The world directory to read: --world-dir, else the ACTIVE world."""
    if world_arg:
        return _abs_from_root(world_arg)
    active_ptr = os.path.join(_REPO_ROOT, "backend", "worlds", "active_world.json")
    if not os.path.exists(active_ptr):
        print(f"Error: no --world-dir given and {active_ptr} does not exist.")
        sys.exit(2)
    try:
        with open(active_ptr, "r", encoding="utf-8") as f:
            wid = json.load(f).get("world_id")
    except Exception as ex:
        print(f"Error: could not read {active_ptr}: {ex}")
        sys.exit(2)
    if not wid:
        print(f"Error: {active_ptr} carries no 'world_id'.")
        sys.exit(2)
    return os.path.join(_REPO_ROOT, "backend", "worlds", wid)


# ---------------------------------------------------------------- rendering

def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _as_list(v: Any) -> List[str]:
    if not v:
        return []
    if isinstance(v, str):
        return [v]
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if x]
    return [str(v)]


def _regard_html(phrases: Any) -> str:
    items = _as_list(phrases)
    if not items:
        return '<div class="regard-sub regard-none">no regard scored</div>'
    pills = "".join(f'<span class="regard-pill">{_esc(p)}</span>' for p in items)
    return f'<div class="regard-row">{pills}</div>'


def _perspective_column(css_class: str, letter: str, card: Dict[str, Any],
                        regard: Any, persp: str, verdict: str,
                        dropped: bool) -> str:
    traits = " &bull; ".join(_esc(t) for t in (card.get("visible_traits") or [])[:3])
    body = _esc(persp) if persp else '<em class="muted">(no telling)</em>'
    if dropped:
        body = ('<em class="leak-note">telling dropped — it retold the other soul\'s '
                'secret</em>')
    return f"""
                <div class="perspective-column {css_class}">
                    <div class="speaker-header">
                        <div class="speaker-avatar">{letter}</div>
                        <div class="speaker-info">
                            <h3>{_esc(card.get('name'))} ({_esc(card.get('station_role'))})</h3>
                            <div class="traits-sub">{_esc(card.get('gender'))}, age {_esc(card.get('age'))} &mdash; {traits}</div>
                        </div>
                    </div>
                    {_regard_html(regard)}
                    <div class="perspective-body">
                        <h4>Perspective &amp; Recollection:</h4>
                        <p class="prose-text">{body}</p>
                    </div>
                    <div class="summary-box">
                        <strong>Verdict / Dossier Quote:</strong>
                        <p class="quote">&ldquo;{_esc(verdict)}&rdquo;</p>
                    </div>
                </div>"""


_CSS = """
        :root {
            --bg: #0e1117;
            --card-bg: #161b22;
            --border: #30363d;
            --text-primary: #e6edf3;
            --text-muted: #8b949e;
            --gold: #d29922;
            --blue: #58a6ff;
            --red: #f85149;
            --green: #3fb950;
            --purple: #bc8cff;
        }
        body {
            background-color: var(--bg);
            color: var(--text-primary);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            margin: 0;
            padding: 30px;
            line-height: 1.5;
        }
        .container { max-width: 1280px; margin: 0 auto; }
        header {
            border-bottom: 1px solid var(--border);
            padding-bottom: 20px;
            margin-bottom: 30px;
        }
        h1 { font-size: 28px; margin: 0 0 8px 0; color: #f0f6fc; }
        .header-desc { color: var(--text-muted); font-size: 15px; margin: 0; }
        .pair-card {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 24px;
            margin-bottom: 32px;
            box-shadow: 0 4px 12px rgba(0,0,0,0.3);
        }
        .pair-header {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            border-bottom: 1px solid var(--border);
            padding-bottom: 16px;
            margin-bottom: 16px;
        }
        .pair-category {
            display: inline-block;
            background: rgba(88, 166, 255, 0.15);
            color: var(--blue);
            font-size: 12px;
            font-weight: 600;
            padding: 2px 8px;
            border-radius: 12px;
            margin-bottom: 6px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }
        .pair-names { margin: 0 0 4px 0; font-size: 22px; color: #fff; }
        .pair-status { color: var(--text-muted); font-size: 14px; }
        .tone-tag { color: var(--gold); }
        .perf-stats {
            text-align: right;
            font-size: 13px;
            color: var(--text-muted);
            background: #0d1117;
            padding: 8px 12px;
            border-radius: 6px;
            border: 1px solid var(--border);
        }
        .error-box {
            background: rgba(248, 81, 73, 0.12);
            border: 1px solid var(--red);
            color: #ffb4b0;
            padding: 10px 14px;
            border-radius: 6px;
            margin-bottom: 16px;
            font-size: 14px;
        }
        .leak-flag {
            background: rgba(210, 153, 34, 0.15);
            border: 1px solid var(--gold);
            color: var(--gold);
            padding: 8px 12px;
            border-radius: 6px;
            margin-bottom: 16px;
            font-size: 13px;
            font-weight: 600;
        }
        .moments-row {
            display: flex;
            align-items: center;
            gap: 8px;
            margin-bottom: 16px;
            flex-wrap: wrap;
        }
        .moments-row .label { font-size: 13px; font-weight: 600; color: var(--text-muted); }
        .moment-pill {
            background: rgba(210, 153, 34, 0.15);
            color: var(--gold);
            border: 1px solid rgba(210, 153, 34, 0.4);
            font-size: 12px;
            padding: 3px 10px;
            border-radius: 14px;
        }
        .history-box {
            background: #0d1117;
            border-left: 3px solid var(--blue);
            padding: 12px 16px;
            border-radius: 0 6px 6px 0;
            margin-bottom: 20px;
        }
        .box-label {
            font-size: 12px;
            text-transform: uppercase;
            font-weight: 700;
            color: var(--blue);
            margin-bottom: 4px;
        }
        .history-text { margin: 0; font-size: 14px; color: #c9d1d9; font-style: italic; }
        .perspectives-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
        @media (max-width: 900px) { .perspectives-grid { grid-template-columns: 1fr; } }
        .perspective-column {
            background: #0d1117;
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 16px;
            display: flex;
            flex-direction: column;
        }
        .col-a { border-top: 3px solid var(--purple); }
        .col-b { border-top: 3px solid var(--green); }
        .speaker-header {
            display: flex;
            align-items: center;
            gap: 12px;
            border-bottom: 1px solid var(--border);
            padding-bottom: 12px;
            margin-bottom: 12px;
        }
        .speaker-avatar {
            width: 36px;
            height: 36px;
            border-radius: 50%;
            background: #21262d;
            border: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: bold;
            color: #f0f6fc;
            flex: 0 0 auto;
        }
        .speaker-info h3 { margin: 0; font-size: 16px; color: #f0f6fc; }
        .traits-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }
        .regard-row { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
        .regard-pill {
            background: rgba(188, 140, 255, 0.12);
            border: 1px solid rgba(188, 140, 255, 0.35);
            color: #d2b3ff;
            font-size: 12px;
            padding: 2px 8px;
            border-radius: 12px;
        }
        .regard-sub { font-size: 12px; color: var(--text-muted); margin-bottom: 12px; }
        .regard-none { font-style: italic; }
        .perspective-body h4 {
            margin: 0 0 8px 0;
            font-size: 13px;
            color: var(--text-muted);
            text-transform: uppercase;
        }
        .prose-text {
            font-size: 14px;
            line-height: 1.6;
            color: #e6edf3;
            margin: 0 0 16px 0;
            flex-grow: 1;
            white-space: pre-wrap;
        }
        .summary-box {
            background: #161b22;
            border: 1px solid var(--border);
            padding: 10px 14px;
            border-radius: 6px;
            font-size: 13px;
        }
        .summary-box strong {
            color: var(--text-muted);
            font-size: 11px;
            text-transform: uppercase;
            display: block;
            margin-bottom: 4px;
        }
        .quote { margin: 0; color: #ffdf5d; font-style: italic; }
        .muted { color: var(--text-muted); }
        .leak-note { color: var(--gold); }
        details.prompts {
            margin-top: 20px;
            border: 1px solid var(--border);
            border-radius: 6px;
            background: #0d1117;
        }
        details.prompts > summary {
            cursor: pointer;
            padding: 10px 14px;
            font-size: 13px;
            font-weight: 600;
            color: var(--text-muted);
        }
        details.prompts pre {
            margin: 0;
            padding: 12px 16px;
            border-top: 1px solid var(--border);
            font-size: 12px;
            line-height: 1.45;
            color: #c9d1d9;
            white-space: pre-wrap;
            word-break: break-word;
        }
        details.prompts h5 {
            margin: 0;
            padding: 8px 16px 0 16px;
            font-size: 11px;
            text-transform: uppercase;
            color: var(--blue);
        }
"""


def generate_html_report(results: List[Dict[str, Any]], output_html_path: str,
                         world_label: str = ""):
    """Render the per-pair inspection artifact."""
    cards_html = []
    for res in results:
        payload = res["payload"]
        p_a = payload["person_a"]
        p_b = payload["person_b"]
        dyn = payload["dynamics"]
        out = res.get("output") or {}
        err = res.get("error")

        tone = out.get("relationship_tone") or "&mdash;"
        moments_badge = "".join(
            f'<span class="moment-pill">{_esc(m)}</span>'
            for m in _as_list(out.get("defining_moments"))
        ) or '<span class="muted">none</span>'

        shared_history = out.get("shared_history") or ""
        dropped = out.get("leak_dropped_side")

        err_html = ""
        if err:
            err_html = f'<div class="error-box"><strong>FAILED:</strong> {_esc(err)}</div>'

        leak_html = ""
        if dropped:
            leak_html = (f'<div class="leak-flag">leak_dropped_side = {_esc(dropped)} '
                         f'&mdash; that side retold the other soul\'s secret and its '
                         f'telling was dropped</div>')

        stage1_user = payload.get("user_prompt") or ""
        stage2_user = out.get("stage2_user_prompt") or "(stage 2 not reached)"

        col_a = _perspective_column(
            "col-a", "A", p_a, dyn.get("regard_a_to_b"),
            out.get("person_a_perspective") or "", out.get("summary_a_to_b") or "",
            dropped == "a")
        col_b = _perspective_column(
            "col-b", "B", p_b, dyn.get("regard_b_to_a"),
            out.get("person_b_perspective") or "", out.get("summary_b_to_a") or "",
            dropped == "b")

        card = f"""
        <div class="pair-card">
            <div class="pair-header">
                <div class="pair-title-block">
                    <span class="pair-category">{_esc(res.get('reason'))}</span>
                    <h2 class="pair-names">{_esc(p_a.get('name'))} &amp; {_esc(p_b.get('name'))}</h2>
                    <div class="pair-status">{_esc(dyn.get('status'))} &mdash; <strong class="tone-tag">{_esc(tone) if tone != "&mdash;" else tone}</strong></div>
                </div>
                <div class="perf-stats">
                    <div><strong>Time:</strong> {_esc(res.get('elapsed_sec', 'N/A'))}s</div>
                </div>
            </div>

            {err_html}
            {leak_html}

            <div class="moments-row">
                <span class="label">Defining Moments:</span>
                {moments_badge}
            </div>

            <div class="history-box">
                <div class="box-label">The Chronicler's Account</div>
                <p class="history-text">{_esc(shared_history)}</p>
            </div>

            <div class="perspectives-grid">{col_a}
{col_b}
            </div>

            <details class="prompts">
                <summary>Prompts sent to the model (stage 1 &amp; stage 2 user prompts)</summary>
                <h5>Stage 1 user prompt</h5>
                <pre>{_esc(stage1_user)}</pre>
                <h5>Stage 2 user prompt</h5>
                <pre>{_esc(stage2_user)}</pre>
            </details>
        </div>
        """
        cards_html.append(card)

    ok = sum(1 for r in results if not r.get("error"))
    head = (f"{len(results)} pairs from the Turn-0 selector"
            + (f" &mdash; world {_esc(world_label)}" if world_label else "")
            + f" &mdash; {ok} generated, {len(results) - ok} failed.")

    html_doc = ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n"
                "    <meta charset=\"UTF-8\">\n"
                "    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">\n"
                "    <title>Edge Memories 2.0 &mdash; Offline Quality Review</title>\n"
                "    <style>" + _CSS + "    </style>\n"
                "</head>\n<body>\n    <div class=\"container\">\n        <header>\n"
                "            <h1>Edge Memories 2.0 &mdash; Offline Test Harness</h1>\n"
                "            <p class=\"header-desc\">" + head + " Each pair is two LLM calls: "
                "the chronicler's account plus the first soul's telling, then the second soul's "
                "telling standing on the same events.</p>\n        </header>\n"
                + "".join(cards_html) +
                "\n    </div>\n</body>\n</html>\n")

    with open(output_html_path, "w", encoding="utf-8") as f:
        f.write(html_doc)
    print(f"\nSaved HTML inspection report to: {output_html_path}")


# ---------------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description="Edge Memories 2.0 Offline Test Suite")
    parser.add_argument("--world-dir", default=None,
                        help="World directory (default: the active world from "
                             "backend/worlds/active_world.json)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Build payloads and the report shell without calling the LLM")
    parser.add_argument("--html-out", default="edge_memories_review.html",
                        help="Path for the generated HTML report (relative paths resolve "
                             "against the repo root)")
    parser.add_argument("--json-out", default=None,
                        help="Also write one JSON row per pair (reason, names, both "
                             "tellings and verdicts, the dealt warmth/lens/day/turn, "
                             "the_day and the deed id minted on the throwaway copy)")
    parser.add_argument("--pairs-limit", type=int, default=18,
                        help="Max pairs, matching the forge's Turn-0 cap")
    args = parser.parse_args()

    # Opening a world read-write while uvicorn holds the single-writer lock
    # corrupts it. The copy below reads the source file, so refuse outright.
    if is_game_server_running():
        print("Error: the game server is listening on 127.0.0.1:8000 and the active "
              "world is locked. Stop the game before running this harness.")
        sys.exit(2)

    world_dir = resolve_world_dir(args.world_dir)
    world_kuzu = os.path.join(world_dir, "world.kuzu")
    if not os.path.exists(world_kuzu):
        print(f"Error: world.kuzu not found in {world_dir}")
        sys.exit(2)

    html_out = _abs_from_root(args.html_out)
    world_label = os.path.basename(world_dir.rstrip("\\/"))

    td = tempfile.mkdtemp(prefix="edge_mem_harness_")
    db = conn = None
    try:
        copy_path = probe_harness.fresh_world(td, world_kuzu, "edge_memories")
        db, conn = probe_harness.open_world(copy_path)
        print(f"Loaded world copy: {copy_path} (source: {world_dir})")

        pairs = eme.select_turn0_pairs(conn, max_pairs=args.pairs_limit,
                                       game_date=GAME_DATE)
        if not pairs:
            print("select_turn0_pairs returned nothing — no player, or every pair "
                  "already carries its edge memories.")
            sys.exit(1)
        print(f"Selected {len(pairs)} pairs (limit {args.pairs_limit}):")
        for idx, (_a, _b, reason) in enumerate(pairs, 1):
            print(f"  {idx}. {reason}")

        test_data = []
        # ONE DEALER for the whole run, as the forge does: the days, lenses,
        # turns and shapes are dealt across a rememberer's pairs without repeats.
        dealer = {}
        for a_id, b_id, reason in pairs:
            payload = eme.build_pair_payload(conn, a_id, b_id, GAME_DATE, dealer=dealer)
            if payload:
                test_data.append({"a_id": a_id, "b_id": b_id, "reason": reason,
                                  "payload": payload, "output": {}, "error": None,
                                  "elapsed_sec": 0.0})
            else:
                print(f"  ! no payload for {reason} ({a_id} / {b_id}) — skipped")

        if args.dry_run:
            print("\n=== DRY RUN: payloads only, no LLM ===")
            if test_data:
                sample = test_data[0]["payload"]
                print("--- SYSTEM PROMPT (stage 1, truncated) ---")
                print(sample["system_prompt"][:500] + "...\n")
                print("--- USER PROMPT (stage 1) ---")
                print(sample["user_prompt"])
            generate_html_report(test_data, html_out, world_label)
            _copy_to_root(html_out)
            return

        if not wait_for_llama(timeout=60):
            print("Error: llama-server is not up on 127.0.0.1:8080; nothing generated.")
            sys.exit(1)
        client = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="not-needed")

        for idx, item in enumerate(test_data, 1):
            p_a_name = item["payload"]["person_a"]["name"]
            p_b_name = item["payload"]["person_b"]["name"]
            print(f"\n[{idx}/{len(test_data)}] {item['reason']}: {p_a_name} & {p_b_name}...")
            t0 = time.time()
            try:
                data = eme.generate_pair(client, item["payload"], item["reason"])
                item["output"] = data
                # The copy is throwaway: mint the invented day on it so the row
                # can name the deed (the real forge does this after the write).
                try:
                    _pl = item["payload"]
                    item["minted_deed_id"] = eme.mint_day_deed(
                        conn, _pl["person_a"], _pl["person_b"], _pl["dynamics"],
                        data.get("the_day"), game_date=GAME_DATE)
                except Exception as _me:
                    print(f"  ! mint skipped: {_me}")
                item["elapsed_sec"] = round(time.time() - t0, 2)
                print(f"  -> {item['elapsed_sec']}s | Tone: {data.get('relationship_tone')}")
                print(f"  -> Moments: {data.get('defining_moments')}")
                if data.get("leak_dropped_side"):
                    print(f"  -> LEAK: side {data['leak_dropped_side']} telling dropped")
                print(f"  -> {p_a_name}: {data.get('summary_a_to_b', '')}")
                print(f"  -> {p_b_name}: {data.get('summary_b_to_a', '')}")
            except Exception as ex:
                item["error"] = f"{type(ex).__name__}: {ex}"
                item["elapsed_sec"] = round(time.time() - t0, 2)
                print(f"  !! FAILED after {item['elapsed_sec']}s: {item['error']}")

        generate_html_report(test_data, html_out, world_label)
        _copy_to_root(html_out)
        if args.json_out:
            rows = []
            for it in test_data:
                pl, out, dyn = it["payload"], it.get("output") or {}, it["payload"]["dynamics"]
                rows.append({
                    "reason": it["reason"],
                    "a": pl["person_a"].get("name"), "b": pl["person_b"].get("name"),
                    "a_perspective": out.get("person_a_perspective"),
                    "a_verdict": out.get("summary_a_to_b"),
                    "b_perspective": out.get("person_b_perspective"),
                    "b_verdict": out.get("summary_b_to_a"),
                    "warmth_a": dyn.get("warmth_a"), "lens_a": dyn.get("lens_a"),
                    "day_a": dyn.get("day_a"), "turn_a": dyn.get("turn_a"),
                    "the_day": out.get("the_day"),
                    "minted_deed_id": it.get("minted_deed_id"),
                })
            with open(_abs_from_root(args.json_out), "w", encoding="utf-8") as jf:
                json.dump(rows, jf, indent=2, default=str, ensure_ascii=False)
            print(f"Wrote {len(rows)} rows to {args.json_out}")

        failed = sum(1 for r in test_data if r.get("error"))
        print(f"\n{len(test_data) - failed} generated, {failed} failed.")

    finally:
        if conn is not None or db is not None:
            probe_harness.close_world(db, conn)
        shutil.rmtree(td, ignore_errors=True)


def _copy_to_root(html_out: str):
    root_out = os.path.join(_REPO_ROOT, "edge_memories_review.html")
    if os.path.abspath(html_out) != os.path.abspath(root_out):
        try:
            shutil.copyfile(html_out, root_out)
            print(f"Also copied HTML report to: {root_out}")
        except Exception as ex:
            print(f"Could not copy report to repo root: {ex}")


if __name__ == "__main__":
    main()
