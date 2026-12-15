"""
llm_meter_api.py - the debug-mode token meter's one endpoint (user, 2026-10-31:
"a small toks speed checker in the top right ... when debug mode is on", for
seeing what the model is doing on a slow card).

GET /api/perf/llm -> {ok, t, slots, prompt, decodes, why}
    t        this server's monotonic clock (s) when llama was read; the client
             divides counter deltas by deltas of THIS, not its own clock, so a
             slow poll does not distort the rate
    slots    [{id, busy, decoded}] from llama-server's /slots: `decoded` is the
             live count of tokens the slot has written for its current task
             (0 while it is still reading the prompt)
    prompt   {tokens, seconds} running totals from /metrics, or null when the
             server runs without --metrics (a shared server launched by an
             older build). They advance once per prompt, when its reading ends,
             so a delta is that prompt's exact reading speed
    decodes  /metrics n_decode_total (llama_decode calls; live), or null

Stateless and read-only: two 1-second GETs to :8080, nothing stored, nothing
written, no world access. Under the Claude API edition :8080 is the bridge,
which has no /slots: ok is false with a reason and the meter says so.
"""
import json
import time
import urllib.request

from fastapi import APIRouter

router = APIRouter()
_BASE = "http://127.0.0.1:8080"


def _get(path, timeout=1.0):
    import llm_util
    with llm_util.local_urllib_open(_BASE + path, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _metrics():
    """{name: float} from llama's Prometheus text, or None (no --metrics)."""
    try:
        txt = _get("/metrics")
    except Exception:
        return None
    out = {}
    for line in txt.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("llamacpp:"):
            try:
                out[parts[0][9:]] = float(parts[1])
            except ValueError:
                pass
    return out


@router.get("/api/perf/llm")
def llm_meter():
    try:
        import llama_launch
        if llama_launch.api_mode():
            return {"ok": False, "why": "Cloud model: no local model to meter"}
    except Exception:
        pass
    try:
        raw = json.loads(_get("/slots"))
    except Exception as exc:
        return {"ok": False, "why": f"model not answering ({type(exc).__name__})"}
    t = time.monotonic()
    slots = []
    for s in raw if isinstance(raw, list) else []:
        nt = s.get("next_token")
        nt = nt[0] if isinstance(nt, list) and nt else (nt if isinstance(nt, dict) else {})
        slots.append({"id": s.get("id"), "busy": bool(s.get("is_processing")),
                      "decoded": int(nt.get("n_decoded") or 0)})
    m = _metrics()
    prompt = None
    decodes = None
    if m:
        if "prompt_tokens_total" in m and "prompt_seconds_total" in m:
            prompt = {"tokens": m["prompt_tokens_total"], "seconds": m["prompt_seconds_total"]}
        decodes = m.get("n_decode_total")
    return {"ok": True, "t": t, "slots": slots, "prompt": prompt, "decodes": decodes}
