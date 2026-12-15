"""The ONE place a llama-server command line is built.

Pure and stdlib-only, no side effects at import: main.py (the game server),
db/population_engine.py (the headless forge) and the offline probe all ask
here, so the flags can never drift apart between them again.

THE TIERS (what the Settings menu calls Low / Mid / ... / Ultra)
----------------------------------------------------------------
Written for llama.cpp b11541. MEASURED 2026-10-10 on an RTX 2070 8 GB /
i7-8086K / DDR4-3200 PC:

  * The old 'lowvram' recipe (--n-cpu-moe 35 --no-mmap --mlock, -ub 512,
    --swa-full) gave 172 t/s prefill and 6-10 t/s decode on a 7.4k-token
    prompt: ~90 s per cold parley turn.
  * llama.cpp's own `--fit on` (auto-split the model to the card, leaving
    --fit-target MiB free) beat every hand-picked --n-cpu-moe: prefill 1164
    t/s, decode 16.3 t/s.
  * MTP speculative decoding (Gemma-4's multi-token-prediction drafter,
    `-md <drafter> --spec-type draft-mtp --spec-draft-n-max N`) added
    +20-30% decode. --fit CANNOT measure the drafter ("failed to measure the
    memory of the extra model, fitting without it"), so the fit margin must
    include it: drafter ~512 MiB + the game's own client ~500 MiB + ~200 MiB
    slack => --fit-target 1200.
  * -ub 2048 beats -ub 512/1024 for prefill; --swa-full does not fit on 8 GB
    with the 26B and is not used there.
  * CONTEXT CHECKPOINTS (MEASURED later on 2026-10-10, four consecutive
    recorded dialogue turns on one slot): a NEW speaker re-read ~12,000 tokens
    with `--ctx-checkpoints 1` (the earlier "neutral" guess was WRONG -- that
    was measured on one repeated prompt), ~7,600 with llama.cpp's default (32),
    and ~5,600 with --swa-full (the whole ~6.7k shared prefix reused). So the
    fit tiers now pass NO --ctx-checkpoints (the default 32 stands).
  * RAM PROMPT CACHE: llama-server's `--cache-ram` (default 8192 MiB in b11541)
    restores a RETURNING speaker: A,B,C,A -> "A again" re-read 5 tokens with
    the cache, 2,049 without. The fit tiers pinned it to 4096 MiB until
    2026-10-31, when it was found to WEDGE the server: with two sheet
    writers queued on slot 1 and talk on slot 0, the next task given slot 1
    never starts (0 tokens, forever; every later slot-1 request waits behind
    it). Reproduced on the 26B and on Qwen 9B, stalled after 2 sheets; with
    --cache-ram 0 both ran 40 sheets + 100+ turns clean. Every tier now
    passes --cache-ram 0: a returning speaker is re-read instead.
  * SLOT SIZE: dialogue prompts of 12.0-12.4k tokens overflowed the Low tier's
    12,288-token slot ("request (12420 tokens) exceeds the available context
    size"), so every fit tier now runs c = 49152 (24k per slot, as 'performance').
  * The E4B is small enough that --swa-full fits on every non-ultra tier and
    is ALWAYS passed for it (whole shared prefix reused, see above).
  * The Gemma-4 E4B QAT model (4.2 GB, dense, fits any 8 GB card whole) runs
    65-73 t/s, prefill ~2300 -- ~3.5x faster, lower quality: the "Fast"
    dialogue model. Qwen 3.5 9B replaced it on 2026-10-31 ("the E4B simply
    can't handle the game"); re-tested 2026-11-10, its "random silver" was the
    acts grammar (fixed separately) and its "thus" is gone on today's prompts,
    so it is back as Fast for a playtest and Qwen is on trial again.

`--fit` refuses to adjust anything the user set, so a fit tier passes NO
--n-gpu-layers and NO --n-cpu-moe (that is why b9412's fit aborted on the
2070). b11541 renamed two flags: `--no-mmap` is now `--load-mode none` and
`--mlock` is `--load-mode mlock`; no tier here uses either (the old
lowvram/cpu tiers were their only users). `--cache-reuse` is still accepted
but this model's context disables it with a warning; it stays (harmless, and
it still applies to non-SWA contexts).

The performance and ultra tiers are the pre-b11541 argv, flag for flag, plus
`--cache-ram 0 --load-mode none` (2026-10-11: the default RAM prompt cache and
the memory-mapped weights let one server grow past 40 GB of system RAM; see
build_argv).
"""
import json
import os
import sys
import tempfile

PORT = "8080"

# Tier id -> spec. ORDER matters: the Settings menu lists them in this order.
#   fit        : pass `--fit on --fit-target <fit_target>`; no -ngl / --n-cpu-moe
#   c, np      : total context and slot count (per-slot = c // np)
#   swa_full   : pass --swa-full (full sliding-window KV; see main.py notes)
#   ub, b      : -ub / -b (fit tiers only; --ctx-checkpoints is left at the default)
#   mtp        : --spec-draft-n-max for the 26B drafter (0 = none)
#   ngl        : --n-gpu-layers for the non-fit tiers
#   model      : weights the tier insists on (ultra runs the dense 31B)
TIERS = {
    "low":         {"label": "Low, 8 GB", "fit": True, "fit_target": 1200,
                    "c": 49152, "np": 2, "swa_full": False,
                    "ub": 2048, "b": 2048, "mtp": 2},
    "balanced":    {"label": "Mid, 12 GB", "fit": True, "fit_target": 1200,
                    "c": 49152, "np": 2, "swa_full": False,
                    "ub": 2048, "b": 2048, "mtp": 2},
    "mid16":       {"label": "16 GB", "fit": True, "fit_target": 1200,
                    "c": 49152, "np": 2, "swa_full": False,
                    "ub": 2048, "b": 2048, "mtp": 2},
    "performance": {"label": "High, 24 GB", "fit": False, "ngl": 99,
                    "c": 49152, "np": 2, "swa_full": True, "mtp": 0},
    # ultra: 32GB-class cards. The DENSE 31B, full-GPU. swa_full OFF: dense
    # full-SWA KV runs ~0.36 MiB/token and at 73728 it overcommitted the card
    # into CUDA sysmem spill (2.5 t/s!); without it KV is ~0.03 MiB/token and
    # the SWA context checkpoints still carry turn-to-turn prefix reuse.
    "ultra":       {"label": "Ultra, 32 GB", "fit": False, "ngl": 99,
                    "c": 73728, "np": 2, "swa_full": False, "mtp": 0,
                    "model": "gemma-4-31B-it-qat-UD-Q4_K_XL.gguf"},
}

# The dialogue-model choice. Ultra ignores it (always the 31B).
#   fits     : the model sits whole on an 8 GB card (SMALL_FIT_TARGET, a fit
#              tier everywhere below ultra; sheets need not queue one at a time)
#   optional : a model under TRIAL - offered only when its file is installed,
#              and make_dist does not ship it (see UNSHIPPED). A saved trial
#              model whose file is gone reads as the Fast model (installed_choice).
#   args     : extra llama-server flags for this model alone
#   swa      : False for a model with no sliding-window layers (no --swa-full)
#   swa_full : True for a model small enough that --swa-full fits on every
#              non-ultra tier, so it is ALWAYS passed there (the E4B; see top)
#   mtp      : this model's own --spec-draft-n-max (else the tier's)
#   heart_key: True for a small model that fills the `feelings` slot by reflex
#              (the E4B: 37 of 40 mundane turns). Its turns carry a three-step
#              `heart` key before `feelings`, and only "changed" lets a shift
#              count (main._heart_key_on, deed_menu.HEART_STEPS). NOT for the
#              26B / 31B: measured 11-10, any question before that slot cut
#              the 31B's shifts on charged scenes from 19 of 33 to 5 of 35.
MODELS = {
    "26b": {"label": "Full (26B)", "file": "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf",
            "drafter": "mtp-gemma-4-26B-A4B-it.gguf"},
    # The Gemma-4 E4B, the Fast model (again since 2026-11-10; see top). A
    # missing drafter only costs the speculative decoding (build_argv notes it).
    "e4b": {"label": "Fast (E4B)", "file": "gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf",
            "drafter": "mtp-gemma-4-E4B-it.gguf", "fits": True,
            "swa_full": True, "mtp": 3, "heart_key": True},
}
DEFAULT_MODEL = "26b"
# The small model the forge and the succession screen swap to on an offload tier.
FAST_MODEL = "e4b"
# The model a tier runs when the player has never picked one (user, 2026-10-31:
# "minimum recommended for the 26b should be 12g ... allow it to be changed in
# the menu but not defaulted to it"). An 8 GB card defaults to the Fast model.
DEFAULT_MODEL_BY_TIER = {"low": FAST_MODEL}


def default_model_for(tier, paths=None):
    """The unpicked default for `tier`, falling back to whichever local model is installed."""
    m = DEFAULT_MODEL_BY_TIER.get(tier, DEFAULT_MODEL)
    for cand in (m, DEFAULT_MODEL, FAST_MODEL, "custom"):
        if model_available(cand, paths):
            return cand
    return DEFAULT_MODEL
# A player who had the trial Qwen saved gets the Fast model, never the slow 26B.
LEGACY_MODELS = {"qwen9b": "e4b"}
# Weights make_dist leaves out (stray or on-trial files).
UNSHIPPED = {"Qwen3.5-9B-UD-Q4_K_XL.gguf"} | {
    m["file"] for m in MODELS.values() if m.get("optional")
}
SMALL_FIT_TARGET = 900   # a model that fits whole; only the client's margin
FILE_31B = TIERS["ultra"]["model"]

# A manual pick that fails steps DOWN this ladder (richest to leanest).
FALLBACK_LADDER = ["ultra", "performance", "mid16", "balanced", "low"]

# Saved tiers from before b11541; the old machine_settings.json may hold them.
LEGACY_TIERS = {"lowvram": "auto", "cpu": "auto"}

MIN_TOTAL_GB = 7.0   # below this the 8 GB tier is not expected to fit

# --reasoning off is THE thinking switch, server-wide. Every lane already
# sends thinking_budget_tokens 0, and that is NOT off: the default (auto)
# renders Gemma-4's <|think|> marker into every prompt, then the budget slams
# the channel shut -- a model told to think and denied the channel thinks IN
# THE ANSWER (an intro slide came out as a bulleted plan, content non-empty,
# so prose_or_none passed it). MEASURED 2026-09-08 on the dense 31B, exact
# self-page prompt, 12 runs: budget 0 -> 2/12 leaked (~3500 chars of outline,
# finish=length); enable_thinking false -> 0/12 and 5x faster. 'off' sets
# enable_thinking=false for the template, so the thought channel is
# pre-closed and there is nothing to slam. The three lanes that asked for a
# small hidden budget (door_engine 120, idle_engine 160/120) lose it; their
# deliberation already lives in a visible JSON key.
_REASONING = ["--reasoning", "off"]


def backend_dir():
    return os.path.dirname(os.path.abspath(__file__))


# The llama.cpp build per GPU backend. The PLAYER picks it in Settings (user,
# 2026-10-30: no vendor auto-detection); Vulkan runs on AMD, Intel and NVIDIA.
GPU_BACKENDS = {"cuda": "ai", "vulkan": "ai-vulkan"}
DEFAULT_GPU_BACKEND = "cuda"


def normalize_gpu_backend(value):
    value = (value or "").strip().lower()
    return value if value in GPU_BACKENDS else DEFAULT_GPU_BACKEND


def machine_settings_path(base=None):
    """The ONE machine_settings.json. SOVEREIGN_WORLDS_DIR (set only by the
    save/restore scenario, same lever as world_paths.WORLDS_DIR) moves it;
    unset in play, so a player's file stays at <backend>/worlds. An explicit
    `base` (the probes' fake backend dir) keeps its own worlds/ folder."""
    if base:
        return os.path.join(base, "worlds", "machine_settings.json")
    wd = os.environ.get("SOVEREIGN_WORLDS_DIR")
    wd = os.path.abspath(wd) if wd else os.path.join(backend_dir(), "worlds")
    return os.path.join(wd, "machine_settings.json")


def _read_machine_settings(base=None):
    try:
        with open(machine_settings_path(base), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_machine_settings(data, base=None):
    import world_manager
    path = machine_settings_path(base)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    world_manager.write_json_atomic(path, data)

def _models_dir(base=None): return os.path.join(base or backend_dir(), "models")


def read_gpu_backend(base=None):
    """The saved choice in machine_settings.json. Read from the file every
    time: the world-gen child and the probes share no state with main.py, and
    this is only read at a launch."""
    return normalize_gpu_backend(_read_machine_settings(base).get("gpu_backend"))


def gpu_backend_available(gpu, base=None):
    base = base or backend_dir()
    return os.path.isfile(os.path.join(base, GPU_BACKENDS[gpu], "llama-server.exe"))


def local_runtime_available(base=None):
    return any(gpu_backend_available(g, base) for g in GPU_BACKENDS)

def list_local_ggufs(base=None):
    mdir = _models_dir(base)
    if not os.path.isdir(mdir):
        return []
    out = []
    for fn in sorted(os.listdir(mdir), key=str.lower):
        lo, full = fn.lower(), os.path.abspath(os.path.join(mdir, fn))
        if lo.endswith(".gguf") and not lo.startswith("mtp-") and "lora" not in lo and os.path.isfile(full):
            out.append({"name": fn, "path": full, "size_bytes": os.path.getsize(full)})
    return out

def custom_gguf_display(abs_path, base=None):
    if not abs_path:
        return ""
    mdir = os.path.normcase(os.path.abspath(_models_dir(base)))
    return os.path.basename(abs_path) if os.path.normcase(os.path.dirname(abs_path)) == mdir else abs_path

def read_custom_gguf(base=None):
    raw = _read_machine_settings(base).get("custom_gguf")
    raw = raw.strip() if isinstance(raw, str) else ""
    if not raw or not raw.lower().endswith(".gguf"):
        return ""
    p = os.path.abspath(os.path.join(_models_dir(base), raw) if not os.path.dirname(raw) else raw)
    return p if os.path.isfile(p) else ""

def write_custom_gguf(path_or_empty, base=None):
    raw = (path_or_empty or "").strip().strip('"').strip("'")
    data = _read_machine_settings(base)
    if not raw:
        data.pop("custom_gguf", None)
        if data.get("dialogue_model") == "custom":
            data.pop("dialogue_model", None)
        _write_machine_settings(data, base)
        return ""
    if not raw.lower().endswith(".gguf"):
        raise ValueError("Custom model must be a .gguf file.")
    cand = os.path.abspath(os.path.join(_models_dir(base), raw) if not os.path.dirname(raw) else raw)
    if not os.path.isfile(cand):
        raise ValueError(f"Custom GGUF file not found: {raw}")
    stored = custom_gguf_display(cand, base)
    data["custom_gguf"] = stored
    _write_machine_settings(data, base)
    return stored

def local_model_installed(model, base=None):
    if model == "custom":
        return bool(read_custom_gguf(base))
    m = MODELS.get(model)
    return bool(m) and os.path.isfile(os.path.join(_models_dir(base), m["file"]))

def local_available(base=None):
    base = base or backend_dir()
    if not local_runtime_available(base):
        return False
    md = _models_dir(base)
    return (os.path.isfile(os.path.join(md, FILE_31B)) or bool(read_custom_gguf(base))
            or any(os.path.isfile(os.path.join(md, m["file"])) for m in MODELS.values() if not m.get("optional")))


_PROVIDER = None


def _reset_provider_cache():
    global _PROVIDER
    _PROVIDER = None


def llm_provider():
    """'local' | 'claude' | 'nanogpt' | 'unconfigured', cached per process (a
    provider change is always a backend restart). Order: env SOVEREIGN_LLM
    (probes, harness, old API installs); probes are local; the saved
    machine_settings.json choice; else an install with no local model uses
    Claude when a key is already on file (the API edition's CLAUDE_API_KEY.txt),
    otherwise 'unconfigured'; else local."""
    global _PROVIDER
    if _PROVIDER is not None:
        return _PROVIDER
    import llm_providers
    env = os.environ.get("SOVEREIGN_LLM", "").strip().lower()
    saved = _read_machine_settings().get("llm_provider")
    if env in llm_providers.PROVIDERS:
        p = env
    elif os.environ.get("SOVEREIGN_PROBE") == "1":
        p = "local"
    elif saved in llm_providers.PROVIDERS and (saved != "local" or local_available()):
        p = saved
    elif not local_available():
        p = "claude" if llm_providers.read_key("claude") else "unconfigured"
    else:
        p = "local"
    _PROVIDER = p
    return p


def api_mode():
    """True when the dialogue model is not a local llama-server: Claude or
    NanoGPT over the network (answered on :8080 by the cloud bridge), or no
    provider chosen yet ('unconfigured': nothing launches). The provider is
    llm_provider(): env SOVEREIGN_LLM, else the Settings choice."""
    return llm_provider() != "local"


def cloud_model(provider):
    """The chosen model id for a cloud provider, read fresh (not cached)."""
    import llm_providers
    saved = _read_machine_settings().get("llm_model")
    m = saved.get(provider) if isinstance(saved, dict) else None
    return m if isinstance(m, str) and m else llm_providers.DEFAULT_MODEL.get(provider)


def write_provider_setting(provider, model=None):
    """Merge the provider (and optionally its model) into machine_settings.json."""
    import llm_providers
    if provider not in llm_providers.PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")
    if (model is not None and provider == "claude"
            and not llm_providers.model_info(provider, model)):
        raise ValueError(f"unknown {provider} model {model!r}")
    data = _read_machine_settings()
    data["llm_provider"] = provider
    if model:
        models = data.get("llm_model")
        models = models if isinstance(models, dict) else {}
        models[provider] = model
        data["llm_model"] = models
    _write_machine_settings(data)


def bridge_path(base=None):
    base = base or backend_dir()
    cloud = os.path.join(base, "cloud_bridge.py")
    return cloud if os.path.isfile(cloud) else os.path.join(base, "claude_bridge.py")


def default_paths(base=None, gpu=None):
    """The exe and every model/drafter file under <backend>/ai (or ai-vulkan) and /models."""
    base = base or backend_dir()
    if api_mode():
        # No weights on disk: the bridge script stands in for the one model,
        # so every "is the dialogue model there?" check finds it, and the
        # Fast-model forge swap and the 31B are simply absent.
        out = {"exe": sys.executable, "model_31b": ""}
        for mid in MODELS:
            out["model_" + mid] = out["drafter_" + mid] = ""
        out["model_26b"] = bridge_path(base)
        return out
    models = os.path.join(base, "models")
    gpu = normalize_gpu_backend(gpu) if gpu else read_gpu_backend(base)
    out = {"exe": os.path.join(base, GPU_BACKENDS[gpu], "llama-server.exe"),
           "model_31b": os.path.join(models, FILE_31B),
           "model_custom": read_custom_gguf(base)}
    for mid, m in MODELS.items():
        out["model_" + mid] = os.path.join(models, m["file"])
        out["drafter_" + mid] = os.path.join(models, m["drafter"]) if m.get("drafter") else ""
    return out


def _custom_path(paths):
    p = paths["model_custom"] if "model_custom" in paths else read_custom_gguf()
    return p if (p and os.path.exists(p)) else ""


def model_available(model, paths=None):
    if model == "custom":
        return bool(_custom_path(paths) if paths is not None else read_custom_gguf())
    paths = paths or default_paths()
    p = paths.get("model_" + model, "")
    return bool(p) and os.path.exists(p)


def normalize_model(model):
    model = LEGACY_MODELS.get(model, model)
    if model == "custom" or model in MODELS:
        return model
    return DEFAULT_MODEL


def installed_choice(model, paths=None):
    """A saved choice as it can run here: legacy ids map through LEGACY_MODELS,
    'custom' holds while its file exists, and an `optional` trial model whose
    file is gone reads as the Fast model when installed."""
    model = normalize_model(model)
    if model == "custom":
        if model_available("custom", paths):
            return "custom"
        return FAST_MODEL if model_available(FAST_MODEL, paths) else DEFAULT_MODEL
    if (MODELS[model].get("optional") and not model_available(model, paths)
            and model_available(FAST_MODEL, paths)):
        return FAST_MODEL
    return model


def resolve_dialogue_model_path(choice, base=None):
    """Resolve weights path for `choice` ('26b'|'e4b'|'custom'); fallback e4b->26b->custom->31b."""
    paths = default_paths(base)
    if api_mode():
        return os.path.abspath(paths["model_26b"]) if paths.get("model_26b") else ""
    choice = LEGACY_MODELS.get(choice, choice)
    custom = read_custom_gguf(base)
    order = ([custom] if choice == "custom" else
             [paths.get("model_" + choice, "")] if choice in MODELS else [])
    order += [paths.get("model_" + FAST_MODEL, ""), paths.get("model_" + DEFAULT_MODEL, ""),
              custom, paths.get("model_31b", "")]
    for p in order:
        if p and os.path.exists(p):
            return os.path.abspath(p)
    return os.path.abspath(paths["model_26b"]) if paths.get("model_26b") else ""


def normalize_tier_setting(saved):
    """A saved perf-mode value -> 'auto' or a real tier id. Legacy -> 'auto'."""
    saved = LEGACY_TIERS.get(saved, saved)
    return saved if (saved == "auto" or saved in TIERS) else "auto"


def below_minimum(total_gb):
    return total_gb < MIN_TOTAL_GB


def auto_tier(total_gb, free_gb):
    """Richest tier whose FREE-VRAM need is met (free, not total: a painter or
    another app may be holding the card).

    AUTO NEVER PICKS ULTRA -- by design, not by threshold. Ultra (the 31B dense
    model) is a deliberate hand-pick for quality over speed, reachable only
    from the Settings menu. It is not that it spills on its own: MEASURED on
    the 5090 (2026-07-24) the dense 31B sits at 23.6GB resident, runs healthy
    (decode ~67 t/s), leaves ~7.6GB free. The honest reason it is off auto:
    ultra buys dense depth by paying ~2.2x on every turn (67 t/s vs the MoE's
    145) on thin headroom, so 'High' is the right default for a capable
    machine. Below MIN_TOTAL_GB this still answers 'low'; the caller logs
    below_minimum() so the player is told.
    """
    if free_gb >= 22.0:
        return "performance"
    if free_gb >= 14.0:
        return "mid16"
    if free_gb >= 10.0:
        return "balanced"
    return "low"


def _have(paths, key):
    p = paths.get(key)
    return bool(p) and os.path.exists(p)


def build_argv(tier, model, paths, fit_target_extra=0):
    """(argv, notes) for llama-server. argv[0] is the exe.

    `notes` are human lines for the log: a drafter that was missing, weights
    that fell back. `fit_target_extra` widens the fit margin (the one retry a
    'low' OOM gets).
    """
    notes = []
    if api_mode():
        prov = llm_provider()
        return ([sys.executable, bridge_path(), "--port", PORT, "--provider", prov,
                 "--model", cloud_model(prov)], [f"the {prov} cloud bridge"])
    tier = tier if tier in TIERS else "performance"
    spec = TIERS[tier]
    model = normalize_model(model)
    custom_file = _custom_path(paths)

    def _custom_argv(note):
        return ([paths["exe"], "-m", custom_file, "--port", PORT, "--metrics", "-c", "49152", "-np", "2",
                 "--slot-prompt-similarity", "0.6", "--cache-reuse", "256", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
                 *_REASONING, "--fit", "on", "--fit-target", str(1200 + int(fit_target_extra)),
                 "-ub", "2048", "-b", "2048", "--cache-ram", "0", "--load-mode", "none"], notes + [note])

    if model == "custom":
        if custom_file:
            return _custom_argv(f"custom GGUF {os.path.basename(custom_file)} (generic fit, no drafter)")
        notes.append("custom GGUF is missing -- falling back to an installed model")
        model = FAST_MODEL if _have(paths, "model_" + FAST_MODEL) else DEFAULT_MODEL

    use_model, drafter_key = model, None
    if tier == "ultra":
        if _have(paths, "model_31b"):
            model_file = paths["model_31b"]
        elif custom_file and not any(_have(paths, "model_" + m_) for m_ in ("26b", FAST_MODEL)):
            return _custom_argv(f"{tier} wants {FILE_31B} -- using custom GGUF {os.path.basename(custom_file)}")
        else:
            use_model = next((m_ for m_ in ("26b", FAST_MODEL) if _have(paths, "model_" + m_)), "26b")
            model_file = paths.get("model_" + use_model, "")
            notes.append(f"{tier} wants {FILE_31B} but it is not in models/ -- "
                         + ("keeping the default weights" if use_model == "26b" else f"using {MODELS[use_model]['label']}"))
    else:
        if not _have(paths, "model_" + use_model):
            alt = next((m_ for m_ in ("26b", FAST_MODEL) if m_ != use_model and _have(paths, "model_" + m_)), None)
            lbl = MODELS[use_model]["label"]
            if alt:
                notes.append(f"the {lbl} model is not in models/ -- using the {MODELS[alt]['label']} model")
                use_model = alt
            elif custom_file:
                return _custom_argv(f"the {lbl} model is not in models/ -- using custom GGUF {os.path.basename(custom_file)}")
            elif _have(paths, "model_31b"):
                notes.append(f"the {lbl} model is not in models/ -- using Ultra (31B)")
                use_model = "31b"
            elif use_model != "26b":
                notes.append(f"the {lbl} model is not in models/ -- using the Full (26B) model")
                use_model = "26b"
        model_file = paths.get("model_" + use_model, "")
        drafter_key = "drafter_" + use_model if use_model in MODELS else None

    # A model that sits whole on the card (the E4B, Qwen 9B) takes the small
    # fit margin and makes every non-ultra tier a fit tier. Ultra ignores the
    # model's own keys (it is always the 31B, or the 26B fallback).
    m = MODELS.get(use_model, {}) if tier != "ultra" else {}
    small = bool(m.get("fits"))
    c, np_ = spec["c"], spec["np"]
    # swa_full, fit, ub... come from the tier; a small model changes the fit
    # margin and the draft length (and makes every non-ultra tier a fit tier).
    # The E4B ALWAYS runs --swa-full (it fits; whole-prefix reuse, measured);
    # Qwen has no sliding-window layers, so never --swa-full.
    fit = spec["fit"] or small
    # --swa-full is Gemma's (sliding-window layers); `swa: False` opts a model out,
    # and the dense 31B never uses --swa-full (KV spill).
    swa_full = (False if use_model == "31b" else
                (m.get("swa_full") or spec["swa_full"]) and MODELS.get(use_model, {}).get("swa", True))

    # --metrics: /metrics feeds the debug-mode token meter (llm_meter_api.py); it
    # only counts, costs nothing measurable, and changes no generation.
    argv = [paths["exe"], "-m", model_file, "--port", PORT, "--metrics"]
    if not fit:
        argv += ["--n-gpu-layers", str(spec["ngl"])]
    argv += ["-c", str(c), "-np", str(np_),
             "--slot-prompt-similarity", "0.6", "--cache-reuse", "256"]
    if swa_full:
        argv.append("--swa-full")
    argv += ["-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0"]
    argv += _REASONING
    if tier != "ultra":
        argv += list(MODELS.get(use_model, {}).get("args") or [])

    if fit:
        target = (SMALL_FIT_TARGET if small else spec["fit_target"]) + int(fit_target_extra)
        ub = spec.get("ub", 2048)
        argv += ["--fit", "on", "--fit-target", str(target),
                 "-ub", str(ub), "-b", str(spec.get("b", ub)),
                 # No --ctx-checkpoints: llama.cpp's default (32) re-reads ~7,600
                 # tokens for a new speaker where 1 re-read ~12,000 (see top).
                 # NO RAM prompt cache: --cache-ram 4096 wedged slot 1 under
                 # two queued sheet writers (b11541, 2026-10-31; see top).
                 "--cache-ram", "0",
                 # Read the weights into RAM rather than memory-mapping them: the
                 # experts --fit leaves in system RAM are read on EVERY token, and
                 # a mapped file lets Windows page them out under pressure (the old
                 # offload tiers' --no-mmap, renamed in b11541). Every 8 GB bench
                 # number on 2026-10-10 was measured with this flag.
                 "--load-mode", "none"]
    else:
        # THE FULL-GPU TIERS' RAM (MEASURED 2026-10-11, the 26B 'performance'
        # argv over the 47 recorded game prompts, twice; RTX + 61.6 GB PC). With
        # b11541's DEFAULT --cache-ram (8192 MiB) and the weights memory-mapped,
        # the server took ~22 GB of system RAM after one pass (a long session
        # reached 42 GB and starved the machine); the RAM prompt cache bought no
        # speed here (2nd pass 2.30 s/request either way - two 24k slots with
        # --swa-full already hold the talk). Cache off + no mmap: under 1 GB of
        # system RAM, 2.27 s/request. Every weight is on the GPU, so nothing is
        # lost by not mapping the file.
        argv += ["--cache-ram", "0", "--load-mode", "none"]

    mtp_n = m.get("mtp") or spec.get("mtp", 0)
    if mtp_n and drafter_key and MODELS.get(use_model, {}).get("drafter"):
        if _have(paths, drafter_key):
            argv += ["-md", paths[drafter_key], "--spec-type", "draft-mtp",
                     "--spec-draft-n-max", str(mtp_n)]
        else:
            notes.append(f"MTP drafter {os.path.basename(paths.get(drafter_key, '') or drafter_key)} "
                         "is not in models/ -- launching without speculative decoding")
    return argv, notes


def launched_model(argv, paths, requested=None):
    """Identify the model id ('31b' | 'custom' | key in MODELS) that `argv` launches."""
    try:
        launched = argv[argv.index("-m") + 1]
    except (ValueError, IndexError):
        return DEFAULT_MODEL
    if not launched:
        return DEFAULT_MODEL
    norm = os.path.normcase(os.path.abspath(launched))

    def _same(p):
        return bool(p) and os.path.normcase(os.path.abspath(p)) == norm

    custom_file = _custom_path(paths) if paths is not None else ""
    if requested == "custom" and _same(custom_file):
        return "custom"
    if _same((paths or {}).get("model_31b")):
        return "31b"
    for mid in MODELS:
        if _same((paths or {}).get("model_" + mid)):
            return mid
    if _same(custom_file):
        return "custom"
    return DEFAULT_MODEL


def argv_ctx_slots(argv, default_c=49152, default_np=2):
    """Return (ctx_total, slots) parsed from `-c` and `-np` in `argv`, else defaults."""
    def _flag_int(flag, default):
        try:
            return int(argv[argv.index(flag) + 1])
        except (ValueError, IndexError):
            return default
    return _flag_int("-c", default_c), max(1, _flag_int("-np", default_np))


# A real 2026-10-09 crash on an old driver:
#   "ggml-cuda.cu:103: CUDA error" / "E CUDA error: the provided PTX was
#   compiled with an unsupported toolchain."
_OOM_MARKERS = ("out of memory", "failed to allocate", "cudamalloc failed",
                "erroroutofdevicememory", "cannot allocate memory")
_DRIVER_MARKERS = ("unsupported toolchain", "the provided ptx",
                   "cuda driver version is insufficient",
                   "no cuda-capable device", "no kernel image is available",
                   "ggml_cuda_init: failed",
                   # The Vulkan build (ai-vulkan): no usable device or driver.
                   "errorincompatibledriver", "errorinitializationfailed",
                   "errordevicelost", "ggml_vulkan: device lost",
                   "ggml_vulkan: no devices")


def classify_crash(log_tail):
    """'oom' | 'driver' | 'unknown' from the tail of llama_server_log.txt.

    OOM is checked FIRST: "CUDA error: out of memory" carries the bare words
    "CUDA error" but is a memory problem a smaller tier can fix, whereas a
    driver fault is one no tier can.
    """
    t = (log_tail or "").lower()
    if any(m in t for m in _OOM_MARKERS):
        return "oom"
    if any(m in t for m in _DRIVER_MARKERS) or "cuda error" in t or "vulkan error" in t:
        return "driver"
    return "unknown"


def tail_of(path, nbytes=16384):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            return f.read().decode("utf-8", errors="replace")
    except Exception:
        return ""


def runtime_path():
    return os.path.join(backend_dir(), "worlds", "llama_runtime.json")


def write_runtime(data, path=None):
    """Record what is actually running ({tier, model, argv}) so a headless
    forge can replay the very same launch."""
    path = path or runtime_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_runtime(path=None):
    try:
        with open(path or runtime_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None
