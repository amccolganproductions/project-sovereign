"""cloud_bridge - the stand-in for llama-server on :8080 when the voices are in the cloud.

The game talks to its dialogue model through the openai SDK pointed at
llama-server (OpenAI(base_url="http://127.0.0.1:8080/v1")): ~60 call sites,
every one a plain [system, user(, user)] chat, one of them streamed. This
process answers on the same port with the same shapes and forwards each call
to ONE upstream, chosen at launch (plan: docs/api_providers_plan.md):

    python cloud_bridge.py --port 8080 --provider claude|nanogpt --model <id>

  claude    the Anthropic Messages API (the Anthropic SDK), per-model request
            shape from llm_providers.CLAUDE_MODELS;
  nanogpt   an OpenAI-compatible server (llm_providers.NANOGPT_BASE, Bearer key).

Started by main.start_ai_server in place of llama-server.exe. It is a
python.exe, never named llama-server.exe, so the painter's
`taskkill /IM llama-server.exe` cannot reach it. Keys: llm_providers.read_key.

What the Claude translation does (measured inventory, 2026-10-30):
  - system messages -> the top-level system prompt, cached (the static
    prefixes the KV warm-up primed on llama are the cache prefix here);
  - every sampling knob (temperature, frequency_penalty, the DRY/min_p
    extra_body, id_slot, thinking_budget_tokens) is dropped: Claude Haiku 5.5
    rejects non-default sampling, and slots/grammars are llama's own;
  - response_format json_schema -> structured outputs (output_config.format),
    falling back to plain JSON instructions if the API refuses the schema;
    json_object -> a JSON-only instruction appended to the system prompt;
  - thinking per model (Haiku disabled, Sonnet between_tools, Opus omitted),
    effort low: the game's own budgets assume a model that answers at once;
  - a refusal comes back as empty content (finish_reason content_filter): the
    game's every lane already treats an empty answer as a model failure.
The NanoGPT adapter builds its body from an allowlist (see _NANO_ALLOW).

Every upstream failure carries a reason (bad_key, no_credit, rate_limited,
overloaded, offline, model_gone) in the error JSON and in GET /status, so the
game can say why its voices went quiet.
"""
import argparse
import json
import os
import sys
import threading
import time
import types
import uuid

import anthropic
import uvicorn
import httpx2
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

import llm_providers as LP

BACKEND = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BACKEND)
PROVIDER = "claude"
MODEL = os.environ.get("SOVEREIGN_CLAUDE_MODEL", LP.DEFAULT_MODEL["claude"])
ROW = LP.model_info(PROVIDER, MODEL) or {}
# Base URL override for whichever adapter is active (the probe's fake upstream).
UPSTREAM = os.environ.get("SOVEREIGN_CLOUD_UPSTREAM", "")
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# What the game reads from /props: per-slot context (the prompt shedding
# ladder and the parley history length key off it) and the slot count (world
# gen's enrichment pool size). Same numbers as the llama tiers: the game's
# prompts were tuned against them, and a bigger window only costs more.
N_CTX_PER_SLOT = 24576
SLOTS = 2

JSON_ONLY = ("Reply with exactly one JSON object and nothing else: no prose "
             "before or after it, no code fences.")

# A system prompt shorter than this is not worth a cache write (and below the
# model's minimum cacheable prefix it would not be cached anyway).
CACHE_MIN_CHARS = 4000


API_KEY = ""
client = None
nano = httpx2.Client(timeout=60.0)
app = FastAPI()


def _scrub(text):
    """Upstream text with the live key (and any key-shaped token) replaced by [key]."""
    return LP.scrub_secrets(text, API_KEY)


def _make_client():
    # Two retries here and NONE in the game's openai client (every error answer
    # carries x-should-retry: false): stacked, the two SDKs turned one outage
    # into ~15 upstream attempts per call.
    kw = {"base_url": UPSTREAM} if UPSTREAM else {}
    return anthropic.Anthropic(api_key=API_KEY or "missing", max_retries=2, timeout=60.0, **kw)


def _custom_row(provider, model):
    """A custom NanoGPT id's row as Settings saved it after looking the id up
    (machine_settings.json "custom_nanogpt", llm_providers.custom_nanogpt_model):
    its prices, reasoning knob and background budget, so a custom reasoning
    model is not spent thinking on short calls and its cost is counted."""
    if provider != "nanogpt":
        return None
    try:
        import llama_launch
        row = llama_launch._read_machine_settings().get("custom_nanogpt")
    except Exception:
        return None
    return row if isinstance(row, dict) and row.get("id") == model else None


def configure(provider, model):
    """Pick the upstream and the model's table row (prices, shape, budget)."""
    global PROVIDER, MODEL, ROW, API_KEY, client, BG_PER_MIN, BG_BURST
    PROVIDER, MODEL = provider, model
    # A model id outside the table (a custom NanoGPT id, an unlisted Claude id)
    # has no prices (cost reads unknown), no reasoning knob and Haiku's shape.
    ROW = LP.model_info(provider, model) or _custom_row(provider, model) or {
        "id": model, "in": None, "out": None, "reasoning": None, "bg_per_min": 2,
        "thinking": "disabled", "effort": "low", "fallbacks": False}
    BG_PER_MIN = float(os.environ.get("SOVEREIGN_CLAUDE_BG_PER_MIN") or ROW.get("bg_per_min") or 4)
    # The burst scales with the rate: a flat 20 let Opus (1 a minute) fire 20
    # unthrottled background calls on every boot before the budget engaged.
    BG_BURST = float(os.environ.get("SOVEREIGN_CLAUDE_BG_BURST") or max(2.0, BG_PER_MIN * 3))
    with _usage_lock:
        _bucket["tokens"] = BG_BURST
    API_KEY = LP.read_key(provider)
    if provider == "claude":
        client = _make_client()


def _ensure_key():
    """The key may be saved after the game started: read it again while it is
    still missing. Returns True when a key is in hand."""
    global API_KEY, client
    if API_KEY:
        return True
    API_KEY = LP.read_key(PROVIDER)
    if API_KEY:
        if PROVIDER == "claude":
            client = _make_client()
        print(f"[cloud] {PROVIDER} API key found", flush=True)
    return bool(API_KEY)


_NO_RETRY = {"x-should-retry": "false"}


def _normalize_schema(node):
    """The game's grammars use two shapes the API's schema subset (and the
    SDK's transform_schema) refuse: a bare {"const": v} and a type LIST
    ("type": ["string", "null"]). Rewrite them; transform_schema then moves
    the remaining unsupported keywords (maxItems, minimum...) into the
    description and closes every object."""
    if isinstance(node, list):
        return [_normalize_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    node = {k: _normalize_schema(v) for k, v in node.items()}
    if "const" in node and "type" not in node:
        v = node.pop("const")
        node["type"] = ("boolean" if isinstance(v, bool) else
                        "integer" if isinstance(v, int) else
                        "number" if isinstance(v, float) else "string")
        node["enum"] = [v]
    t = node.get("type")
    if isinstance(t, list):
        rest = {k: v for k, v in node.items() if k != "type"}
        node = {"anyOf": [{"type": "null"} if ti == "null" else {"type": ti, **rest}
                          for ti in t]}
    return node


# Grammars the API refused as too large to compile, by the game's schema name
# (the dialogue "turn" with a real menu of acts is over the limit): asked once,
# then sent straight as a JSON-only instruction - the 10-31 playtest paid a
# refused round trip on every spoken turn.
_TOO_LARGE = set()


def _api_schema(schema):
    """The game's json_schema in the shape structured outputs accepts, or None
    (then the call falls back to a JSON-only instruction)."""
    try:
        return anthropic.transform_schema(_normalize_schema(schema))
    except Exception as exc:
        print(f"[cloud] schema not convertible ({exc}); JSON instruction instead", flush=True)
        return None

_usage_lock = threading.Lock()
_usage = {"calls": 0, "in": 0, "out": 0, "cache_read": 0, "cache_write": 0, "refusals": 0, "cost": 0.0,
          "lanes": {}}
USAGE_FILE = os.environ.get("SOVEREIGN_CLOUD_USAGE_FILE") or os.path.join(ROOT, "logs", "cloud_usage.txt")


def _priced():
    return ROW.get("in") is not None and ROW.get("out") is not None

# THE BACKGROUND BUDGET (user, 2026-10-31: the idle engine must not "blast
# usage"). Three lanes, told apart by what the game already sends:
#   dialogue  the player's own conversation (the game pins it to slot 0)
#   soul      writing a soul's sheet (whole_soul's prompt) - never throttled:
#             a soul without a sheet cannot speak, and the succession screen
#             waits on these
#   background everything else on slot 1 (idle minds, gossip, scenes, letters)
# Background calls draw on a bucket refilled BG_PER_MIN times a minute with a
# BG_BURST headroom; an empty bucket answers 429 at once (no retry), and the
# lane falls back to the game's rule-based understudy, as it does whenever the
# model fails. The player's dialogue and soul writing never wait on it.
# Measured 10-31 (a 22-minute playtest, unthrottled): background ran ~6 calls
# a minute, ~$0.22 an hour of a ~$0.36 session. The user asked for a tighter
# rein than the local game: 4 a minute caps background near $0.15 an hour.
BG_PER_MIN = float(os.environ.get("SOVEREIGN_CLAUDE_BG_PER_MIN", "4"))
BG_BURST = float(os.environ.get("SOVEREIGN_CLAUDE_BG_BURST", "20"))
_SOUL_MARK_HEAD = "You are an expert medieval world builder writing ONE soul"
_bucket = {"tokens": BG_BURST, "at": time.monotonic(), "throttled": 0}


def _lane(body):
    slot = (body.get("id_slot") if "id_slot" in body
            else (body.get("extra_body") or {}).get("id_slot"))
    if slot == 0:
        return "dialogue"
    for m in body.get("messages") or []:
        if m.get("role") == "system" and str(m.get("content") or "").startswith(_SOUL_MARK_HEAD):
            return "soul"
    return "background"


def _take_background_token():
    """One background call's worth from the bucket; False when it is empty."""
    with _usage_lock:
        now = time.monotonic()
        _bucket["tokens"] = min(BG_BURST, _bucket["tokens"] + (now - _bucket["at"]) * BG_PER_MIN / 60.0)
        _bucket["at"] = now
        if _bucket["tokens"] >= 1.0:
            _bucket["tokens"] -= 1.0
            return True
        _bucket["throttled"] += 1
        return False


def _note_usage(u, refused=False, lane="background"):
    """Running totals, so the person paying can see what a session cost."""
    if u is None:
        return
    inp = getattr(u, "input_tokens", 0) or 0
    out = getattr(u, "output_tokens", 0) or 0
    cr = getattr(u, "cache_read_input_tokens", 0) or 0
    cw = getattr(u, "cache_creation_input_tokens", 0) or 0
    # A model with no listed price costs None (unknown), never another model's.
    if not _priced():
        cost = None
    else:
        cost = (inp * ROW["in"] + out * ROW["out"] + cr * (ROW.get("cache_read") or ROW["in"])
                + cw * (ROW.get("cache_write") or ROW["in"])) / 1_000_000
    with _usage_lock:
        _usage["calls"] += 1
        _usage["in"] += inp
        _usage["out"] += out
        _usage["cache_read"] += cr
        _usage["cache_write"] += cw
        _usage["refusals"] += 1 if refused else 0
        _usage["cost"] += cost or 0.0
        ln = _usage["lanes"].setdefault(lane, {"calls": 0, "cost": 0.0})
        ln["calls"] += 1
        ln["cost"] += cost or 0.0
        snap = dict(_usage)
        lanes = {k: dict(v) for k, v in _usage["lanes"].items()}
        throttled = _bucket["throttled"]
    try:
        os.makedirs(os.path.dirname(USAGE_FILE), exist_ok=True)
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            f.write(f"Cloud API use this session (provider: {PROVIDER}, model: {MODEL})\n"
                    f"calls: {snap['calls']}  refusals: {snap['refusals']}\n"
                    f"tokens in: {snap['in']}  out: {snap['out']}  "
                    f"cache read: {snap['cache_read']}  cache write: {snap['cache_write']}\n"
                    + (f"estimated cost: ${snap['cost']:.4f}\n" if _priced()
                       else "estimated cost: unknown (no listed price for this model)\n")
                    + "".join(f"  {k}: {v['calls']} calls, ${v['cost']:.4f}\n"
                              for k, v in sorted(lanes.items()))
                    + f"background calls turned away by the budget "
                      f"({BG_PER_MIN:g}/min): {throttled}\n")
    except OSError:
        pass


# The dialogue prompt's per-soul part starts here (main.py builds it): what
# comes before is the same for every speaker, so it is cached on its own.
_SOUL_MARK = "===================== WHO YOU ARE ====================="


def _note_refused(e, name):
    """A grammar refused for its SIZE is remembered by name (see _TOO_LARGE)."""
    if name and "too large" in (getattr(e, "message", "") or "").lower():
        if name not in _TOO_LARGE:
            print(f"[cloud] the '{name}' grammar is too large for the API - "
                  "JSON instruction from now on", flush=True)
        _TOO_LARGE.add(name)


def _system_blocks(text):
    """The system prompt as cache-friendly blocks. The API caches only at a
    cache_control boundary, so ONE block per prompt meant the ~7k shared
    dialogue rules were re-written to the cache for every speaker."""
    if not text:
        return []
    parts = [text]
    k = text.find(_SOUL_MARK)
    if k > 0:
        parts = [text[:k], text[k:]]
    out = []
    for part in parts:
        block = {"type": "text", "text": part}
        if len(part) >= CACHE_MIN_CHARS:
            block["cache_control"] = {"type": "ephemeral"}
        out.append(block)
    return out


def _thinking():
    """The model's `thinking` field (llm_providers.CLAUDE_MODELS): Haiku takes
    disabled, Sonnet rejects it and takes between_tools, Opus cannot turn
    thinking off and gets no field at all (None)."""
    mode = ROW.get("thinking") or "disabled"
    return None if mode == "omit" else {"type": mode}


def _think_room():
    return 1024 if ROW.get("thinking") == "omit" else 0


def _translate(body):
    """OpenAI chat body -> (Messages API kwargs, wants_stream)."""
    system_parts, messages = [], []
    for m in body.get("messages") or []:
        role = m.get("role")
        content = m.get("content")
        if isinstance(content, list):          # never sent today; be tolerant
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
        content = content or ""
        if role == "system":
            system_parts.append(content)
        elif role in ("user", "assistant"):
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += "\n\n" + content   # [system, user, user]
            else:
                messages.append({"role": role, "content": content})
    if not messages or messages[0]["role"] != "user":
        messages.insert(0, {"role": "user", "content": "Begin."})
    if messages[-1]["role"] == "assistant":
        # No prefill on this model: the game never sends one, but do not 400.
        messages.append({"role": "user", "content": "Continue."})

    output_config = {"effort": ROW.get("effort") or "low"}
    rf = body.get("response_format") or {}
    json_tail = False
    if rf.get("type") == "json_schema":
        _name = (rf.get("json_schema") or {}).get("name") or ""
        schema = (None if _name and _name in _TOO_LARGE
                  else _api_schema((rf.get("json_schema") or {}).get("schema")))
        if schema:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        else:
            json_tail = True
    elif rf.get("type") == "json_object":
        json_tail = True

    system_text = "\n\n".join(p for p in system_parts if p)
    kwargs = {
        "model": MODEL,
        # The game's caps were sized for llama's tokenizer and a model that
        # answers in one go; a truncated JSON object is a failed turn, and
        # unused headroom costs nothing.
        # A model whose thinking cannot be turned off spends max_tokens on it.
        "max_tokens": max(int((body.get("max_tokens") or 1024) * 1.5), 256) + _think_room(),
        "messages": messages,
    }
    if _thinking():
        kwargs["thinking"] = _thinking()
    kwargs["output_config"] = output_config
    blocks = _system_blocks(system_text)
    if json_tail:
        blocks.append({"type": "text", "text": JSON_ONLY})   # after the cached prefix
    if blocks:
        kwargs["system"] = blocks
    # Not an API field: _create/_open_stream pop it (the schema's name, so a
    # grammar refused for size is remembered).
    kwargs["_rf_name"] = (rf.get("json_schema") or {}).get("name") or ""
    return kwargs, bool(body.get("stream"))


def _without_format(kwargs):
    """The same call with the schema replaced by a JSON-only instruction."""
    k = dict(kwargs)
    k["output_config"] = {kk: vv for kk, vv in k["output_config"].items() if kk != "format"}
    k["system"] = [dict(b) for b in k.get("system") or []] + [{"type": "text", "text": JSON_ONLY}]
    return k


def _call(kwargs, stream=False):
    """Send (or open a stream of) one Messages call. A model flagged `fallbacks`
    goes through the beta endpoint with the server-side refusal fallback, so a
    dark scene that one model refuses is answered by its fallback."""
    k = dict(kwargs)
    api = client.messages
    if ROW.get("fallbacks"):
        api = client.beta.messages
        k["betas"] = [FALLBACK_BETA]
        k["fallbacks"] = "default"
    return api.stream(**k) if stream else api.create(**k)


def _create(kwargs):
    rf_name = kwargs.pop("_rf_name", "")
    try:
        return _call(kwargs)
    except anthropic.BadRequestError as e:
        if "format" not in kwargs.get("output_config", {}):
            raise
        _note_refused(e, rf_name)
        print(f"[cloud] schema refused ({_scrub(e.message)[:160]}); JSON instruction instead", flush=True)
        return _call(_without_format(kwargs))


def _text_of(msg):
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


_FINISH = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length",
           "refusal": "content_filter"}


def _status_of(e):
    """The HTTP status to hand the game. Timeouts and dead connections get
    504/503 (not a 4xx a caller could mistake for a refused grammar); a key
    with no credit gets 402."""
    msg = (getattr(e, "message", None) or str(e)).lower()
    if isinstance(e, anthropic.APITimeoutError):
        return 504
    if isinstance(e, anthropic.APIConnectionError):
        return 503
    if isinstance(e, anthropic.BadRequestError) and "credit balance" in msg:
        return 402
    return getattr(e, "status_code", None) or 502


# ------------------------------------------------------------ why a call failed
class Upstream(Exception):
    """A failed NanoGPT call (the Anthropic SDK raises its own)."""

    def __init__(self, status, message, offline=False):
        super().__init__(message)
        self.status, self.message, self.offline = status, message, offline


def _reason_of(status, msg):
    """The one-word reason for an upstream failure, from its status AND body."""
    m = (msg or "").lower()
    if (status == 402 or "credit balance" in m
            or ("insufficient" in m and any(w in m for w in ("balance", "fund", "credit")))):
        return "no_credit"
    if status in (401, 403):
        return "bad_key"
    if status == 404:
        return "model_gone"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "overloaded"
    return "bad_request"          # a refused grammar and the like: the game falls back


def _info(e):
    """(HTTP status for the game, reason, message) of any upstream failure."""
    # Scrubbed HERE, once: the message goes to the log, the last-error banner,
    # the game's error body and (through the backend) a bug report, and a 401
    # can echo the key it refused.
    msg = _scrub(getattr(e, "message", None) or str(e))
    status = e.status if isinstance(e, Upstream) else _status_of(e)
    offline = getattr(e, "offline", False) or isinstance(e, anthropic.APIConnectionError)
    reason = "offline" if offline else _reason_of(status, msg)
    if reason == "no_credit":
        status = 402              # NanoGPT answers an empty balance with a 400; the game keys on 402
    return status, reason, msg


# The newest failure, for GET /status (and, through the backend, the player's
# one quiet system line). seq rises once per failure EPISODE: calls that fail in
# a row for the same reason are one episode; a dialogue-lane success closes it
# and stamps cleared_at. A refused grammar (bad_request) is not an outage.
last_error = None
_episode_open = False


def _record(reason, msg):
    global last_error, _episode_open
    if reason == "bad_request":
        return
    with _usage_lock:
        if not _episode_open or last_error is None or last_error["reason"] != reason:
            last_error = {"seq": (last_error or {}).get("seq", 0) + 1, "reason": reason,
                          "message": msg[:300], "at": time.time()}
            _episode_open = True
        else:
            last_error["message"] = msg[:300]


def _ok(lane):
    global _episode_open
    if lane == "dialogue" and _episode_open:
        with _usage_lock:
            if last_error is not None:
                last_error["cleared_at"] = time.time()
            _episode_open = False


def _error(e):
    status, reason, msg = _info(e)
    _record(reason, msg)
    print(f"[cloud] {PROVIDER} error {status} ({reason}): {msg[:300]}", flush=True)
    return JSONResponse(status_code=status, headers=_NO_RETRY,
                        content={"error": {"message": msg, "type": reason}})


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": "default", "object": "model", "owned_by": MODEL}]}


@app.get("/status")
def status():
    with _usage_lock:
        calls, cost = _usage["calls"], _usage["cost"]
        err = dict(last_error) if last_error else None
    return {"provider": PROVIDER, "model": MODEL, "last_error": err,
            "session_cost": cost if _priced() else None, "calls": calls,
            "throttled": _bucket["throttled"]}


@app.get("/key-check")
def key_check():
    """One tiny call through the active adapter: is the key good and in credit?
    The forge asks before it starts (worlds_api), so a bad key is said plainly,
    not as a world of thin souls. Not recorded as a failure episode."""
    name = "Claude" if PROVIDER == "claude" else "NanoGPT"
    if not _ensure_key():
        return JSONResponse(status_code=401, content={
            "ok": False, "message": f"No {name} API key - save one in Settings > Model"})
    probe = [{"role": "user", "content": "."}]
    try:
        if PROVIDER == "claude":
            k = {"model": MODEL, "max_tokens": 64 if _think_room() else 1, "messages": probe,
                 "output_config": {"effort": ROW.get("effort") or "low"}}
            if _thinking():
                k["thinking"] = _thinking()
            _call(k)
        else:
            _nano_post(_nano_body({"max_tokens": 1, "messages": probe}, False))
        return {"ok": True}
    except (anthropic.APIError, Upstream) as e:
        status, reason, msg = _info(e)
        why = {"bad_key": f"The {name} API key was refused - check it in Settings > Model",
               "no_credit": f"The {name} API key has no credit left",
               "model_gone": f"{name} does not offer the model {MODEL}",
               "rate_limited": f"{name} is rate limiting this key - try again in a minute",
               "bad_request": f"{name} refused the check: {msg[:160]}"}.get(
                   reason, f"{name} could not be reached - check the internet connection")
        print(f"[cloud] key check failed ({status}, {reason}): {msg}", flush=True)
        return JSONResponse(status_code=status, content={"ok": False, "message": why})


@app.get("/props")
def props():
    return {"total_slots": SLOTS, "default_generation_settings": {"n_ctx": N_CTX_PER_SLOT},
            "model_path": MODEL, "bridge": LP.BRIDGE_MARKER, "provider": PROVIDER}


# ------------------------------------------------- the OpenAI-compatible adapter
# The body is built from an ALLOWLIST. The game's extras (id_slot,
# thinking_budget_tokens, min_p, dry_*) arrive flattened at the top level (the
# openai SDK flattens extra_body) and prompt_editor_api sends a literal
# "extra_body" key: a denylist would forward what a server may 400 on.
_NANO_ALLOW = ("model", "messages", "temperature", "max_tokens", "stream",
               "response_format", "frequency_penalty")
_NANO_REFUSED = set()          # json_schema names the upstream 400'd (cf. _TOO_LARGE)


def _nano_body(body, stream):
    out = {k: body[k] for k in _NANO_ALLOW if body.get(k) is not None}
    out["model"] = MODEL                       # the game sends "default"
    rf = out.get("response_format") or {}
    if rf.get("type") == "json_schema":
        js = rf.get("json_schema") or {}
        if js.get("name") in _NANO_REFUSED or not js.get("schema"):
            out["response_format"] = {"type": "json_object"}
        else:
            out["response_format"] = {"type": "json_schema", "json_schema": {
                **js, "schema": _normalize_schema(js["schema"])}}
    if ROW.get("reasoning") is not None:       # the lowest effort the model takes
        out["reasoning_effort"] = ROW["reasoning"]
        if out.get("max_tokens"):
            out["max_tokens"] += 512           # a reasoning model spends some on it
    if stream:
        out["stream_options"] = {"include_usage": True}
    return out


def _nano_post(payload, stream=False):
    url = (UPSTREAM or LP.NANOGPT_BASE).rstrip("/") + "/chat/completions"
    try:
        r = nano.send(nano.build_request("POST", url, json=payload,
                                         headers={"Authorization": f"Bearer {API_KEY}"}),
                      stream=stream)
        if r.status_code >= 400 or not stream:
            r.read()
    except httpx2.TimeoutException:
        raise Upstream(504, "NanoGPT did not answer in time", True)
    except httpx2.TransportError as e:
        raise Upstream(503, f"NanoGPT could not be reached ({type(e).__name__})", True)
    if r.status_code >= 400:
        r.close()
        try:
            j = r.json()
            err = j.get("error") if isinstance(j, dict) else None
            m = (err.get("message") if isinstance(err, dict) else err) or (
                j.get("message") if isinstance(j, dict) else None)
        except ValueError:
            m = None
        raise Upstream(r.status_code, str(m or r.text[:300] or f"HTTP {r.status_code}"))
    return r


def _nano_call(body, stream):
    """Send the call; a json_schema the upstream 400s is retried ONCE as
    json_object and remembered by name for the life of the process."""
    payload = _nano_body(body, stream)
    try:
        return _nano_post(payload, stream)
    except Upstream as e:
        rf = payload.get("response_format") or {}
        if e.status != 400 or rf.get("type") != "json_schema" or _reason_of(e.status, e.message) != "bad_request":
            raise
        name = (rf.get("json_schema") or {}).get("name") or ""
        if name:
            _NANO_REFUSED.add(name)
        print(f"[cloud] schema '{name}' refused ({_scrub(e.message)[:160]}); json_object from now on", flush=True)
        payload["response_format"] = {"type": "json_object"}
        return _nano_post(payload, stream)


def _nano_reply(r, body, cid, created, lane):
    try:
        data = r.json()
        ch = (data.get("choices") or [{}])[0]
        m = ch.get("message") or {}
        u = data.get("usage") or {}
    except (ValueError, AttributeError, TypeError):
        raise Upstream(502, "NanoGPT sent an unreadable reply")
    text = m.get("content") or ""
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    if text and (body.get("response_format") or {}).get("type") in ("json_object", "json_schema"):
        text = _json_only(text)
    finish = ch.get("finish_reason") or "stop"
    pt, ct = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    _note_usage(types.SimpleNamespace(input_tokens=pt, output_tokens=ct), finish == "content_filter", lane)
    _ok(lane)
    msg = {"role": "assistant", "content": text}
    if m.get("reasoning_content"):             # a few callers read it
        msg["reasoning_content"] = m["reasoning_content"]
    return {"id": cid, "object": "chat.completion", "created": created, "model": MODEL,
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}}


def _nano_stream(resp, cid, created, lane="dialogue"):
    """Upstream OpenAI chunks re-sent in the framing _stream gives Claude's."""
    yield _chunk(cid, created, {"role": "assistant", "content": ""})
    sent, finish, usage = False, "stop", {}
    try:
        try:
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                if isinstance(ev.get("error"), (dict, str)):
                    err = ev["error"]
                    msg = err.get("message", "") if isinstance(err, dict) else err
                    raise Upstream(502, str(msg or "NanoGPT stream error"))
                usage = ev.get("usage") or usage
                for ch in ev.get("choices") or []:
                    t = (ch.get("delta") or {}).get("content")
                    if t:
                        sent = True
                        yield _chunk(cid, created, {"content": t})
                    finish = ch.get("finish_reason") or finish
        finally:
            resp.close()
    except (httpx2.HTTPError, Upstream) as e:
        _, reason, msg = _info(e)
        _record(reason, msg)
        print(f"[cloud] stream broke ({reason}): {msg}", flush=True)
        yield "data: " + json.dumps({"error": {"message": msg, "type": reason}}) + "\n\n"
        return
    refused = finish == "content_filter"
    _note_usage(types.SimpleNamespace(input_tokens=int(usage.get("prompt_tokens") or 0),
                                      output_tokens=int(usage.get("completion_tokens") or 0)),
                refused, lane)
    _ok(lane)
    if refused and sent:
        yield "data: " + json.dumps({"error": {"message": "refusal", "type": "content_filter"}}) + "\n\n"
        return
    yield _chunk(cid, created, {}, finish)
    yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    if not _ensure_key():
        return _error(Upstream(401, f"no {PROVIDER} API key - save one in Settings > Model"))
    lane = _lane(body)
    if lane == "background" and not _take_background_token():
        return JSONResponse(status_code=429, headers=_NO_RETRY, content={"error": {
            "message": "background budget spent for this minute", "type": "budget"}})
    stream = bool(body.get("stream"))
    cid = "chatcmpl-" + uuid.uuid4().hex[:24]
    created = int(time.time())
    import anyio
    try:
        if PROVIDER == "nanogpt":
            r = await anyio.to_thread.run_sync(_nano_call, body, stream)
            if stream:
                return StreamingResponse(_nano_stream(r, cid, created, lane),
                                         media_type="text/event-stream")
            return _nano_reply(r, body, cid, created, lane)
        kwargs, _ = _translate(body)
        if stream:
            # Open it first: an error before the first token (a bad key, no
            # credit, no network) then answers with its own status, not a 200
            # that dies in-band - which the game read as a refused grammar.
            opened = await anyio.to_thread.run_sync(_open_stream, kwargs)
            return StreamingResponse(_stream(opened, cid, created, lane), media_type="text/event-stream")
        msg = await anyio.to_thread.run_sync(_create, kwargs)
    except (anthropic.APIError, Upstream) as e:
        return _error(e)
    refused = msg.stop_reason == "refusal"
    if refused:
        det = getattr(msg, "stop_details", None)
        print(f"[cloud] refusal ({getattr(det, 'category', None)}): the game gets an empty answer", flush=True)
    _note_usage(msg.usage, refused, lane)
    _ok(lane)
    text = "" if refused else _text_of(msg)
    if text and (body.get("response_format") or {}).get("type") in ("json_object", "json_schema"):
        # A fenced or prefaced object still parses: one call site runs bare
        # json.loads on the content.
        text = _json_only(text)
    u = msg.usage
    prompt_tokens = (u.input_tokens or 0) + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0)
    return {
        "id": cid, "object": "chat.completion", "created": created, "model": MODEL,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                     "finish_reason": _FINISH.get(msg.stop_reason, "stop")}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": u.output_tokens or 0,
                  "total_tokens": prompt_tokens + (u.output_tokens or 0)},
    }


def _chunk(cid, created, delta, finish=None):
    return "data: " + json.dumps({
        "id": cid, "object": "chat.completion.chunk", "created": created, "model": MODEL,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }) + "\n\n"


def _json_only(text):
    a, b = text.find("{"), text.rfind("}")
    return text[a:b + 1] if 0 <= a < b else text


def _open_stream(kwargs):
    """Enter the Messages stream (the request is sent here); a schema the API
    refuses is retried once with a JSON-only instruction. Returns (ctx, stream)."""
    rf_name = kwargs.pop("_rf_name", "")
    try:
        ctx = _call(kwargs, stream=True)
        return ctx, ctx.__enter__()
    except anthropic.BadRequestError as e:
        if "format" not in kwargs.get("output_config", {}):
            raise
        _note_refused(e, rf_name)
        print(f"[cloud] schema refused ({_scrub(e.message)[:160]}); JSON instruction instead", flush=True)
        ctx = _call(_without_format(kwargs), stream=True)
        return ctx, ctx.__enter__()


def _stream(opened, cid, created, lane="dialogue"):
    """The one streamed lane (the parley turn): Claude text deltas re-sent as
    OpenAI chunks, which SpeechStreamer reads exactly as it read llama's."""
    ctx, stream = opened
    yield _chunk(cid, created, {"role": "assistant", "content": ""})
    sent = False
    try:
        try:
            for text in stream.text_stream:
                if text:
                    sent = True
                    yield _chunk(cid, created, {"content": text})
            final = stream.get_final_message()
        finally:
            ctx.__exit__(None, None, None)
    except (anthropic.APIError, httpx2.HTTPError) as e:
        # Headers are already sent: say it in-band, the way llama-server does.
        _, reason, msg = _info(e)
        _record(reason, msg)
        print(f"[cloud] stream broke ({reason}): {msg}", flush=True)
        yield "data: " + json.dumps({"error": {"message": msg, "type": reason}}) + "\n\n"
        return
    refused = final.stop_reason == "refusal"
    _note_usage(final.usage, refused, lane)
    _ok(lane)
    if refused:
        print("[cloud] refusal mid-stream", flush=True)
        if sent:
            # Half a line then nothing would be read as a whole turn: fail it.
            yield "data: " + json.dumps({"error": {"message": "refusal",
                                                   "type": "content_filter"}}) + "\n\n"
            return
    yield _chunk(cid, created, {}, _FINISH.get(final.stop_reason, "stop"))
    yield "data: [DONE]\n\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--provider", choices=LP.CLOUD, default="claude")
    ap.add_argument("--model", default="")
    args, _unknown = ap.parse_known_args()     # llama-style flags are ignored
    model = args.model or (os.environ.get("SOVEREIGN_CLAUDE_MODEL") if args.provider == "claude" else "") \
        or LP.DEFAULT_MODEL[args.provider]
    configure(args.provider, model)
    print(f"[cloud] bridge for {args.provider}/{MODEL} on {args.host}:{args.port}; "
          f"API key {'found' if API_KEY else 'MISSING - save one in Settings > Model'}", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
