"""Where the voices come from: the one table of dialogue-model providers.

Plan: docs/api_providers_plan.md (user, 2026-11-21). The player picks, in
Settings > Model, a LOCAL model (llama-server on :8080, the tiers and models in
llama_launch.py), CLAUDE (their own Anthropic key) or NANOGPT (their own
NanoGPT key, OpenAI-compatible). Cloud providers are answered on :8080 by
backend/cloud_bridge.py, so no call site in the game knows which model speaks.

This module is DATA plus the key store. It holds no network code and imports
nothing from the game, so the bridge, the backend and the probes can all read
it. Every model id, price and request shape lives here and nowhere else.

Prices are USD per million tokens (list prices, 11-21). They feed the
"this session so far" estimate and the cost band the Settings tab shows; they
are never a promise, and the bands are what the player reads.
"""

import json
import os
import re

BACKEND = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BACKEND)

PROVIDERS = ("local", "claude", "nanogpt")
CLOUD = ("claude", "nanogpt")

# A cloud bridge's /props carries this marker, so the backend can tell its own
# bridge from a llama-server on :8080 without guessing from a model name.
BRIDGE_MARKER = "sovereign-cloud"

NANOGPT_BASE = "https://nano-gpt.com/api/v1"
NANOGPT_SUB_USAGE = "https://nano-gpt.com/api/subscription/v1/usage"
NANOGPT_IMAGE_MODEL = "z-image-turbo"       # the model local ComfyUI paints with
NANOGPT_IMAGE_PROMPT_MAX = 1200             # characters, from its /image-models entry

# The only hosts the in-game guide pages may open in the player's browser.
LINK_HOSTS = ("platform.claude.com", "nano-gpt.com")

# Claude request shapes differ by model (Claude API, 11-21): Haiku 5.5 takes
# thinking disabled; Sonnet 5.5 rejects "disabled" and turns thinking off with
# "between_tools"; Opus 5.5 cannot turn it off at all, so "thinking" is omitted
# and effort kept low. Sonnet and Opus get the server-side refusal fallback so a
# dark scene refused by one model is retried instead of going silent.
#   thinking: "disabled" | "between_tools" | "omit"
#   bg_per_min: background-lane budget (dialogue is never throttled)
CLAUDE_MODELS = (
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5",
     "in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125,
     "band": "$", "thinking": "disabled", "effort": "low", "fallbacks": False,
     "bg_per_min": 4, "warn": ""},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5",
     "in": 2.0, "out": 10.0, "cache_read": 0.10, "cache_write": 2.5,
     "band": "$$$", "thinking": "between_tools", "effort": "low", "fallbacks": True,
     "bg_per_min": 2, "warn": ""},
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5",
     "in": 4.0, "out": 20.0, "cache_read": 0.20, "cache_write": 5.0,
     "band": "$$$$", "thinking": "omit", "effort": "low", "fallbacks": True,
     "bg_per_min": 1, "listed": False,
     "warn": "About $14 for an hour of play - the dearest choice."},
)
# "listed": False (user 11-22: Argon and Opus "too dang expensive" for the
# recommended lists) keeps a row valid - a saved choice still works, at its
# real price - but the Settings dropdown shows it only while it is the one
# chosen (llm_api.llm_state). NanoGPT's Advanced id reaches either.

# NanoGPT standard list (user, 11-21; ids and subscription coverage read from
# the live /api/v1/models on 11-21). Opus is deliberately not here; it and any
# other model are reachable through the custom id (custom_nanogpt_model).
#   reasoning: the lowest reasoning effort the model accepts, sent so short
#   calls are not spent thinking; None = the model does not reason.
NANOGPT_MODELS = (
    {"id": "google/gemma-4-31b-it", "label": "Gemma 4 31B",
     "in": 0.11, "out": 0.33, "band": "$", "subscription": True,
     "reasoning": None, "bg_per_min": 4, "warn": "",
     "note": "The model the game's prompts were tuned on."},
    {"id": "deepseek/deepseek-v4.1-flash-1017", "label": "DeepSeek V4.1 Flash",
     "in": 0.10, "out": 0.60, "band": "$", "subscription": True,
     "reasoning": "none", "bg_per_min": 4, "warn": "", "note": ""},
    {"id": "google/gemini-4-hydrogen", "label": "Gemini 4 Hydrogen",
     "in": 1.5, "out": 7.5, "band": "$$$", "subscription": False,
     "reasoning": "low", "bg_per_min": 2, "warn": "", "note": ""},
    {"id": "google/gemini-4-argon", "label": "Gemini 4 Argon",
     "in": 2.0, "out": 10.0, "band": "$$$", "subscription": False,
     "reasoning": "low", "bg_per_min": 1, "warn": "", "note": "", "listed": False},
)

DEFAULT_MODEL = {"claude": "claude-haiku-5-5", "nanogpt": "google/gemma-4-31b-it"}


def models_of(provider):
    return {"claude": CLAUDE_MODELS, "nanogpt": NANOGPT_MODELS}.get(provider, ())


def model_info(provider, model_id):
    """The table row for a model, or None. A NanoGPT id outside the standard
    list is a custom model: callers build its row with custom_nanogpt_model."""
    for m in models_of(provider):
        if m["id"] == model_id:
            return m
    return None


def custom_nanogpt_model(entry):
    """A row for a custom NanoGPT id from its live /api/v1/models entry (the
    backend looks the id up when the player saves it). Unknown prices stay
    None and the session cost reads 'unknown' rather than a wrong number."""
    p = (entry or {}).get("pricing") or {}
    caps = (entry or {}).get("capabilities") or {}
    efforts = (entry or {}).get("reasoning_efforts") or []
    reasoning = None
    if caps.get("reasoning"):
        reasoning = "none" if "none" in efforts else ("low" if "low" in efforts else None)
    sub = ((entry or {}).get("subscription") or {}).get("included")
    out = p.get("completion")
    return {"id": entry.get("id"), "label": entry.get("name") or entry.get("id"),
            "in": p.get("prompt"), "out": out,
            "band": band_for(out), "subscription": bool(sub),
            "reasoning": reasoning, "bg_per_min": 1 if (out or 99) > 5 else 4,
            "warn": "" if caps.get("structured_output") else
            "This model may garble the game's replies - bugs on it aren't the game's.",
            "note": "", "custom": True,
            "structured_output": bool(caps.get("structured_output"))}


def band_for(out_price):
    if out_price is None:
        return "?"
    if out_price <= 1:
        return "$"
    if out_price <= 4:
        return "$$"
    if out_price <= 12:
        return "$$$"
    return "$$$$"


# ---------------------------------------------------------------- the key store
# API_KEYS.json at the install root (gitignored): {"claude": "...", "nanogpt": "..."}.
# Never under backend/worlds/ (bug reports and world copies live there) and never
# sent to the client: the backend shows only key_hint(). Old API-edition installs
# keep working: CLAUDE_API_KEY.txt and ANTHROPIC_API_KEY are still read.

KEYS_FILE = os.environ.get("SOVEREIGN_API_KEYS_FILE") or os.path.join(ROOT, "API_KEYS.json")
_ENV = {"claude": "ANTHROPIC_API_KEY", "nanogpt": "NANOGPT_API_KEY"}


def clean_key(raw):
    """Trim what a paste brings along: whitespace, quotes, a 'Bearer ' prefix."""
    k = (raw or "").strip().strip('"').strip("'").strip()
    if k.lower().startswith("bearer "):
        k = k[7:].strip()
    return k


def _legacy_claude_key():
    path = os.environ.get("SOVEREIGN_API_KEY_FILE") or os.path.join(ROOT, "CLAUDE_API_KEY.txt")
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


def _read_file():
    try:
        with open(KEYS_FILE, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def read_key(provider):
    env = (os.environ.get(_ENV.get(provider, "")) or "").strip()
    if env:
        return env
    k = clean_key(_read_file().get(provider))
    if k:
        return k
    if provider == "claude":
        return clean_key(_legacy_claude_key())
    return ""


def write_key(provider, key):
    """Store (or with an empty key, forget) one provider's key. Atomic."""
    if provider not in CLOUD:
        raise ValueError(f"no key for provider {provider!r}")
    data = _read_file()
    key = clean_key(key)
    if key:
        data[provider] = key
    else:
        data.pop(provider, None)
    tmp = KEYS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, KEYS_FILE)


def key_hint(provider):
    """What the client may see of a stored key: its last four characters."""
    k = read_key(provider)
    return ("..." + k[-4:]) if len(k) >= 8 else ("set" if k else "")


def key_shape_problem(provider, key):
    """A plain-words reason a pasted key is the wrong shape, or ''. Catches the
    commonest slip: a NanoGPT key pasted into the Claude box or the reverse."""
    k = clean_key(key)
    if not k:
        return "No key entered."
    if provider == "claude" and not k.startswith("sk-ant-"):
        return "That doesn't look like a Claude key - those start with sk-ant-."
    if provider == "nanogpt" and k.startswith("sk-ant-"):
        return "That's a Claude key - paste it under Claude instead."
    return ""


# ------------------------------------------------------------------ secrets
# An upstream 401 can echo the key it refused ("Incorrect API key provided:
# sk-..."), and the bridge's log, a bug report's log copy and the last-error
# banner all carry upstream text. Every place that prints, records or returns
# such text passes it through scrub_secrets.
_SECRET_RE = re.compile(
    r"sk-ant-[A-Za-z0-9_\-]{6,}"                    # an Anthropic key
    r"|\bsk-[A-Za-z0-9_\-]{16,}"                    # any other sk- key (NanoGPT)
    r"|\b[Bb]earer\s+[A-Za-z0-9._\-]{16,}"          # an Authorization header echoed back
    r"|(?i:\bx-api-key\s*[:=]\s*)[A-Za-z0-9._\-]{6,}")  # unquoted x-api-key header
# A {"key": "..."} JSON field, also when the JSON itself sits escaped inside a string
# (a recorded request body in client.json): the optional backslashes cover that.
_KEY_FIELD_RE = re.compile(
    r'(\\*"(?:key|api_key|apiKey|x-api-key|authorization|token|secret)\\*"\s*:\s*\\*")[^"\\]{6,}', re.I)


def scrub_secrets(text, *extra_keys):
    """`text` with every stored API key, the extra keys given (the bridge's live
    one), any sk-ant-/sk- token, any Bearer token and the value of a JSON "key"
    field replaced by [key]. Never raises; non-strings come back as str."""
    if text is None:
        return text
    try:
        s = text if isinstance(text, str) else str(text)
        keys = set(k for k in extra_keys if isinstance(k, str))
        for p in CLOUD:
            keys.add(read_key(p))
        keys.update(clean_key(v) for v in _read_file().values() if isinstance(v, str))
        for k in sorted((k for k in keys if k and len(k) >= 8), key=len, reverse=True):
            s = s.replace(k, "[key]")
        s = _KEY_FIELD_RE.sub(r"\1[key]", s)
        return _SECRET_RE.sub("[key]", s)
    except Exception:
        return "[text withheld]"
