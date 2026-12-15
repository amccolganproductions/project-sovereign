"""Settings > Model: the /api/llm/* routes (docs/api_providers_plan.md section 12).

The backend side of the Model tab: what the tab shows (state), the key store
(key), "does this key work" (key-check, which makes its OWN tiny call so it
works with no bridge running), the custom NanoGPT model lookup, applying a
choice (a provider change restarts the backend, a model change relaunches the
bridge), the allowlisted guide-link opener and the bridge's status.

Keys never leave this module in a response, a log line or an exception text:
the client sees only llm_providers.key_hint().
"""

import os
import threading
import time
import webbrowser
from urllib.parse import urlparse

import httpx2
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

import llama_launch
import llm_providers as LP
import mainref
import model_download

router = APIRouter()

_ROW_KEYS = ("id", "label", "band", "warn", "note", "subscription", "custom", "structured_output", "reasoning")


def _upstream():
    # tests point this at a fake; the bridge honours the same variable
    return os.environ.get("SOVEREIGN_CLOUD_UPSTREAM", "")


def _client_row(row):
    """A model row reduced to what the client needs: never a price beyond its band."""
    return {k: row[k] for k in _ROW_KEYS if k in row}


def _custom_row():
    row = llama_launch._read_machine_settings().get("custom_nanogpt")
    return row if isinstance(row, dict) and row.get("id") else None


def _bridge_status():
    """The running bridge's /status, or None (2 s). Only :8080's bridge answers it."""
    try:
        import llm_util
        with llm_util.local_httpx_client(timeout=2.0) as _hc:
            r = _hc.get(f"http://127.0.0.1:{llama_launch.PORT}/status")
        j = r.json() if r.status_code == 200 else None
        return j if isinstance(j, dict) and "provider" in j else None
    except Exception:
        return None


@router.get("/api/llm/state")
def llm_state():
    provider = llama_launch.llm_provider()
    st = _bridge_status() if provider in LP.CLOUD else None
    m = mainref.live_main()
    custom = _custom_row()
    return {
        "provider": provider,
        "configured": provider != "unconfigured",
        # SOVEREIGN_LLM in the environment (a launcher) pins the provider: a switch
        # saved from Settings is silently overridden at the next boot.
        "env_pinned": bool(os.environ.get("SOVEREIGN_LLM", "").strip()),
        "local_available": llama_launch.local_available(),
        "local_runtime_available": llama_launch.local_runtime_available(),
        "local_models": model_download.catalog_status(),
        "download": model_download.get_status(),
        "custom_gguf": llama_launch.custom_gguf_display(llama_launch.read_custom_gguf()),
        "available_ggufs": llama_launch.list_local_ggufs(),
        # An unlisted row (LP "listed": False) shows only while it is the chosen one.
        "models": {p: [_client_row(r) for r in LP.models_of(p)
                       if r.get("listed", True) or r["id"] == llama_launch.cloud_model(p)]
                   for p in LP.CLOUD},
        "chosen_model": {p: llama_launch.cloud_model(p) for p in LP.CLOUD},
        "custom_nanogpt": _client_row(custom) if custom else None,
        "key_hint": {p: LP.key_hint(p) for p in LP.CLOUD},
        "boot_status": getattr(m, "LLAMA_BOOT_STATUS", "booting") if m else "booting",
        "session_cost": (st or {}).get("session_cost"),
        "last_error": (st or {}).get("last_error"),
    }


class KeyBody(BaseModel):
    provider: str
    key: str = ""


@router.post("/api/llm/key")
def llm_key(body: KeyBody):
    if body.provider not in LP.CLOUD:
        raise HTTPException(400, f"unknown provider: {body.provider}")
    problem = LP.key_shape_problem(body.provider, body.key)
    if problem:
        raise HTTPException(400, problem)
    LP.write_key(body.provider, body.key)
    out = {"ok": True, "key_hint": LP.key_hint(body.provider)}
    if body.provider == "nanogpt":
        # The painter's usage cache is not keyed by the key: a swapped key must
        # not read the old one's quota (either tab), nor stay halted by its 401/402.
        try:
            import portrait_engine
            with portrait_engine._NANO_LOCK:
                portrait_engine._NANO.update(at=0.0, fails=0, halt=False)
        except Exception:
            pass
    # The bridge on :8080 holds the key it read at launch (cloud_bridge._ensure_key
    # only re-reads while it has none): a key replaced on the provider IN USE must
    # relaunch it, or every turn keeps failing on the old dead key while the tab
    # says "the key works". In a thread so this call returns at once.
    m = mainref.live_main()
    try:
        in_use = body.provider == llama_launch.llm_provider()
        forging = bool(m and m.worlds_api.forge_in_progress())
    except Exception:
        in_use, forging = False, True
    if m is not None and in_use and not forging:
        def _relaunch():
            try:
                m.relaunch_cloud_bridge(llama_launch.cloud_model(body.provider))
            except Exception as exc:
                print(f"[llm] bridge relaunch after a key change failed: "
                      f"{LP.scrub_secrets(str(exc))}")
        threading.Thread(target=_relaunch, name="llm-key-relaunch", daemon=True).start()
        out["relaunching"] = True
    return out


# ------------------------------------------------------------------ key check
class CheckBody(BaseModel):
    provider: str
    model: str
    key: Optional[str] = None
    # a custom NanoGPT model not yet saved (Check key before Use) has no row to
    # read its reasoning effort from: the client sends the one its lookup found
    reasoning_effort: Optional[str] = None


def _why(name, model, reason, msg, key=""):
    return {"bad_key": f"The {name} key was refused - check it and paste it again.",
            "no_credit": f"The {name} key has no credit left.",
            "model_gone": f"{name} does not offer the model {model}.",
            "rate_limited": f"{name} is rate limiting this key - try again in a minute.",
            "overloaded": f"{name} is overloaded right now - try again shortly.",
            "bad_request": f"{name} refused the check: {LP.scrub_secrets(msg, key)[:160]}"}.get(
                reason, f"{name} could not be reached - check the internet connection.")


def _check_claude(model, key):
    import anthropic
    row = LP.model_info("claude", model) or {"thinking": "disabled", "effort": "low"}
    up = _upstream()
    client = anthropic.Anthropic(api_key=key, max_retries=0, timeout=30.0,
                                 **({"base_url": up} if up else {}))
    omit = row.get("thinking") == "omit"
    kw = {"model": model, "max_tokens": 64 if omit else 1,
          "messages": [{"role": "user", "content": "."}],
          "output_config": {"effort": row.get("effort") or "low"}}
    if not omit:
        kw["thinking"] = {"type": row.get("thinking") or "disabled"}
    try:
        client.messages.create(**kw)
        return None
    except anthropic.APIConnectionError as e:
        return "offline", str(e)
    except anthropic.APIStatusError as e:
        return e.status_code, getattr(e, "message", None) or str(e)


def _check_nanogpt(model, key, effort=None):
    row = LP.model_info("nanogpt", model) or _custom_row() or {}
    body = {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "."}]}
    if row.get("reasoning") is not None and row.get("id") == model:
        body["reasoning_effort"] = row["reasoning"]
        body["max_tokens"] += 512
    elif effort:
        body["reasoning_effort"] = str(effort)
        body["max_tokens"] += 512
    url = (_upstream() or LP.NANOGPT_BASE).rstrip("/") + "/chat/completions"
    try:
        r = httpx2.post(url, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=30.0)
    except Exception:
        return "offline", "NanoGPT could not be reached"
    if r.status_code >= 400:
        try:
            j = r.json()
            err = j.get("error") if isinstance(j, dict) else None
            msg = (err.get("message") if isinstance(err, dict) else err) or r.text[:300]
        except ValueError:
            msg = r.text[:300]
        return r.status_code, str(msg)
    return None


@router.post("/api/llm/key-check")
def llm_key_check(body: CheckBody):
    """One tiny real call straight to the provider. Needs no bridge (the player
    is on Local, on first run, or switching), never raises for an upstream
    failure, never echoes the key."""
    if body.provider not in LP.CLOUD:
        raise HTTPException(400, f"unknown provider: {body.provider}")
    name = "Claude" if body.provider == "claude" else "NanoGPT"
    key = LP.clean_key(body.key) or LP.read_key(body.provider)
    if not key:
        return {"ok": False, "reason": "bad_key", "message": f"No {name} key entered yet."}
    try:
        res = (_check_claude(body.model, key) if body.provider == "claude"
               else _check_nanogpt(body.model, key, body.reasoning_effort))
    except Exception as e:           # an SDK surprise: say "unreachable", not a trace with a key in it
        print(f"[llm] key check failed unexpectedly: {type(e).__name__}")
        res = ("offline", "")
    if res is None:
        return {"ok": True, "reason": "", "message": f"The {name} key works."}
    status, msg = res
    import cloud_bridge
    reason = "offline" if status == "offline" else cloud_bridge._reason_of(status, msg)
    print(f"[llm] {body.provider} key check: {reason}")
    return {"ok": False, "reason": reason, "message": _why(name, body.model, reason, msg, key)}


# ------------------------------------------------------ NanoGPT's model list
_MODELS_CACHE = {"at": 0.0, "data": None}
_cache_lock = threading.Lock()


def _nano_entry(model_id):
    """NanoGPT's live /models?detailed=true entry for an id (cached 10 min).
    Returns the entry, None when not listed; raises OSError when unreachable."""
    with _cache_lock:
        if _MODELS_CACHE["data"] is None or time.time() - _MODELS_CACHE["at"] > 600:
            url = (_upstream() or LP.NANOGPT_BASE).rstrip("/") + "/models?detailed=true"
            try:
                r = httpx2.get(url, timeout=20.0)
                data = r.json().get("data") if r.status_code == 200 else None
            except Exception as e:
                raise OSError("unreachable") from e
            if not isinstance(data, list):
                raise OSError("unreachable")
            _MODELS_CACHE.update(at=time.time(), data=data)
        return next((e for e in _MODELS_CACHE["data"] if isinstance(e, dict) and e.get("id") == model_id), None)


@router.get("/api/llm/nanogpt/model")
def llm_nano_model(id: str = ""):
    mid = (id or "").strip()
    if not mid:
        return {"ok": False, "message": "Enter a model id."}
    try:
        entry = _nano_entry(mid)
    except OSError:
        return {"ok": False, "message": "Could not reach NanoGPT."}
    if entry is None:
        return {"ok": False, "message": f"NanoGPT does not list {mid}."}
    return {"ok": True, "row": _client_row(LP.custom_nanogpt_model(entry))}


# ---------------------------------------------------------------------- apply
class ApplyBody(BaseModel):
    provider: str
    model: str = ""


@router.post("/api/llm/apply")
def llm_apply(body: ApplyBody):
    provider, model = body.provider, (body.model or "").strip()
    if provider not in LP.PROVIDERS:
        raise HTTPException(400, f"unknown provider: {provider}")
    m = mainref.live_main()
    req_local = ""
    if provider == "local":
        if not llama_launch.local_available():
            raise HTTPException(400, "No local model installed yet. Download a Gemma 4 model or pick a custom .gguf first.")
        cand = llama_launch.LEGACY_MODELS.get(model.lower(), model.lower())
        if cand in (*llama_launch.MODELS, "custom") and llama_launch.local_model_installed(cand):
            req_local = cand
        model = ""
    elif not model:
        model = llama_launch.cloud_model(provider)
    elif provider == "claude" and not LP.model_info("claude", model):
        raise HTTPException(400, f"unknown Claude model: {model}")
    elif provider == "nanogpt" and not LP.model_info("nanogpt", model):
        # A custom id: the bridge reads its prices and reasoning knob from the
        # row saved here (cloud_bridge._custom_row), looked up live, else the
        # one already saved for this id.
        saved = _custom_row()
        try:
            entry = _nano_entry(model)
        except OSError:
            entry = None
            if not (saved and saved.get("id") == model):
                raise HTTPException(503, "Could not reach NanoGPT to look that model up.")
        if entry is not None:
            row = LP.custom_nanogpt_model(entry)
        elif saved and saved.get("id") == model:
            row = saved
        else:
            raise HTTPException(400, f"NanoGPT does not list {model}.")
        import world_manager
        data = llama_launch._read_machine_settings()
        data["custom_nanogpt"] = row
        world_manager.write_json_atomic(llama_launch.machine_settings_path(), data)
    cur = llama_launch.llm_provider()
    if provider != cur:
        if provider == "local" and req_local:
            data = llama_launch._read_machine_settings()
            data["dialogue_model"] = req_local
            llama_launch._write_machine_settings(data)
        return m.switch_provider(provider, model or None)
    if provider in LP.CLOUD:
        if model == llama_launch.cloud_model(provider):
            return {"restart": False}
        return m.relaunch_cloud_bridge(model)
    if req_local:
        if m is not None and req_local != m._running_model():
            m.set_dialogue_model(m.DialogueModelRequest(model=req_local))
        else:
            data = llama_launch._read_machine_settings()
            data["dialogue_model"] = req_local
            llama_launch._write_machine_settings(data)
    return {"restart": False}


# ------------------------------------------------ local download & custom GGUF
class DownloadBody(BaseModel):
    model_id: str

@router.post("/api/llm/download")
def llm_download_start(body: DownloadBody):
    try:
        return {"ok": True, "download": model_download.start_download((body.model_id or "").strip().lower())}
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))

@router.post("/api/llm/download/cancel")
def llm_download_cancel():
    return {"ok": True, "download": model_download.cancel_download()}

@router.get("/api/llm/download/status")
def llm_download_status():
    return {"download": model_download.get_status(), "local_available": llama_launch.local_available(),
            "local_models": model_download.catalog_status()}

class CustomGgufBody(BaseModel):
    path: str = ""

@router.post("/api/llm/custom-gguf")
def llm_custom_gguf(body: CustomGgufBody):
    was_saved_custom = llama_launch._read_machine_settings().get("dialogue_model") == "custom"
    m = mainref.live_main()
    was_running_custom = bool(m is not None and m._running_model() == "custom")
    try:
        stored = llama_launch.write_custom_gguf(body.path)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    local_avail = llama_launch.local_available()
    if not stored and llama_launch.llm_provider() == "local" and not local_avail and m is not None:
        with m._MODEL_LIFECYCLE:
            if m.llama_process:
                m.stop_llama()
            elif m._port_owner_pids(int(llama_launch.PORT)):
                m._stop_orphan_llama()
            m._boot_done("failed", "missing")
    return {
        "ok": True, "custom_gguf": stored, "local_available": local_avail,
        "available_ggufs": llama_launch.list_local_ggufs(),
        "was_active": bool(not stored and (was_saved_custom or was_running_custom)),
    }


# ------------------------------------------------------------------- the rest
class UrlBody(BaseModel):
    url: str


@router.post("/api/llm/open-url")
def llm_open_url(body: UrlBody):
    try:
        u = urlparse((body.url or "").strip())
        host = (u.hostname or "").lower()
    except ValueError:
        raise HTTPException(400, "That link can't be opened.")
    if u.scheme != "https" or not any(host == h or host.endswith("." + h) for h in LP.LINK_HOSTS):
        raise HTTPException(400, "That link can't be opened.")
    webbrowser.open(u.geturl())
    return {"ok": True}


@router.get("/api/llm/status")
def llm_status():
    provider = llama_launch.llm_provider()
    if llama_launch.api_mode():
        st = _bridge_status()
        if st:
            return st
    return {"provider": provider}


@router.get("/api/llm/sub-usage")
def llm_sub_usage():
    none = {"subscribed": False, "images_left": None}
    key = LP.read_key("nanogpt")
    if not key:
        return none
    # ONE parser for both tabs: the painter's (cached 60 s there), so the Model
    # tab and Settings > General can never disagree about the subscription.
    try:
        import portrait_engine
        q = portrait_engine.nanogpt_quota()
    except Exception:
        return none
    return {"subscribed": bool(q.get("subscribed")), "images_left": q.get("images_left"),
            "recommended_mode": q.get("recommended_mode")}


class _PaidPortraits(BaseModel):
    on: bool


@router.post("/api/llm/paid-portraits")
def set_paid_portraits(body: _PaidPortraits):
    """NanoGPT without a subscription (or past today's quota): may the painter
    spend the player's balance on portraits (~$0.012 each)? Off unless the
    player opts in (portrait_engine reads machine_settings nanogpt_paid_portraits)."""
    import world_manager
    data = llama_launch._read_machine_settings()
    data["nanogpt_paid_portraits"] = bool(body.on)
    world_manager.write_json_atomic(llama_launch.machine_settings_path(), data)
    return {"ok": True, "on": bool(body.on)}
