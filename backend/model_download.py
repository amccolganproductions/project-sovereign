"""Resumable Hugging Face GGUF downloader for unbundled local installs."""
import os, re, shutil, threading, time
import httpx
import llama_launch

_HF = "https://huggingface.co"
_RANGE_RE = re.compile(r"bytes\s+(?:(\d+)-\d+|\*)/(\d+|\*)", re.I)

def _hf(repo, fn, sz, label):
    return {"filename": fn, "url": f"{_HF}/{repo}/resolve/main/{fn}", "expected_bytes": sz, "label": label}

DOWNLOADABLE_MODELS = [
    {"id": "e4b", "label": "Fast (E4B)", "vram_hint": "8 GB+ VRAM",
     "note": "Fastest responses, smallest download; great on 8 GB cards.",
     "files": [_hf("unsloth/gemma-4-E4B-it-qat-GGUF", "gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf", 4215695776, "Fast (E4B) weights"),
               _hf("unsloth/gemma-4-E4B-it-qat-GGUF", "mtp-gemma-4-E4B-it.gguf", 59678016, "Fast (E4B) drafter")]},
    {"id": "26b", "label": "Full (26B)", "vram_hint": "12 GB+ VRAM",
     "note": "Recommended dialogue quality; MoE runs smoothly on 12 GB+ cards.",
     "files": [_hf("unsloth/gemma-4-26B-A4B-it-qat-GGUF", "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf", 14249047104, "Full (26B) weights"),
               _hf("unsloth/gemma-4-26B-A4B-it-qat-GGUF", "mtp-gemma-4-26B-A4B-it.gguf", 251939328, "Full (26B) drafter")]},
    {"id": "31b", "label": "Ultra (31B)", "vram_hint": "32 GB VRAM",
     "note": "Dense 31B for maximum writing depth on 32 GB cards (Ultra tier).",
     "files": [_hf("unsloth/gemma-4-31B-it-qat-GGUF", "gemma-4-31B-it-qat-UD-Q4_K_XL.gguf", 17287670048, "Ultra (31B) weights")]},
]
_BY_ID = {m["id"]: m for m in DOWNLOADABLE_MODELS}
_LOCK, _CANCEL, _WORKER = threading.Lock(), threading.Event(), None
_STATE = {"state": "idle", "model_id": "", "file_label": "", "downloaded_bytes": 0,
          "total_bytes": 0, "speed_bps": 0.0, "eta_s": None, "error": ""}

def _models_dir(base=None): return os.path.join(base or llama_launch.backend_dir(), "models")
def _fsize(p): return os.path.getsize(p) if os.path.isfile(p) else 0
def get_status():
    with _LOCK: return dict(_STATE)
def _set_state(**kw):
    with _LOCK: _STATE.update(kw)

def catalog_status(base=None):
    mdir = _models_dir(base)
    return [{"id": m["id"], "label": m["label"], "note": m["note"], "vram_hint": m["vram_hint"],
             "size_bytes": sum(f["expected_bytes"] for f in m["files"]),
             "installed": _fsize(os.path.join(mdir, m["files"][0]["filename"])) > 0,
             "file": m["files"][0]["filename"]} for m in DOWNLOADABLE_MODELS]

def _parse_cr(val):
    m = _RANGE_RE.match((val or "").strip())
    return (None, None) if not m else (int(m.group(1)) if m.group(1) is not None else None,
                                       int(m.group(2)) if m.group(2).isdigit() else None)

def _replace_atomic(src, dst):
    for i in range(5):
        try: os.replace(src, dst); return
        except PermissionError: time.sleep(0.05 * (i + 1))
    os.replace(src, dst)

def _rm_quiet(path):
    try: os.remove(path)
    except OSError: pass

def _min_ok(expected, override):
    return max(1, int(expected * 0.9)) if (not override and expected) else 1

def _download_one(client, url, dst, expected, override, prior_done, idx, totals, meter):
    part, cur_sz, min_sz = dst + ".part", _fsize(dst), _min_ok(expected, override)
    if cur_sz >= min_sz:
        totals[idx] = cur_sz
        _set_state(downloaded_bytes=prior_done + cur_sz, total_bytes=sum(totals))
        return cur_sz
    for retry in range(2):
        offset = _fsize(part)
        headers = {"User-Agent": "ProjectSovereign/1.0"}
        if offset > 0: headers["Range"] = f"bytes={offset}-"
        with client.stream("GET", url, headers=headers) as resp:
            code = resp.status_code
            if code == 416 and offset > 0:
                _, cr_total = _parse_cr(resp.headers.get("content-range"))
                if cr_total == offset and offset >= min_sz:
                    totals[idx] = offset
                    _set_state(downloaded_bytes=prior_done + offset, total_bytes=sum(totals))
                    _replace_atomic(part, dst)
                    return offset
                _rm_quiet(part)
                if retry == 0: continue
                raise RuntimeError(f"Server rejected resume offset ({code})")
            if code not in (200, 206):
                raise RuntimeError(f"Download failed (HTTP {code})")
            if code == 206:
                start, server_total = _parse_cr(resp.headers.get("content-range"))
                if start != offset:
                    if retry == 0: _rm_quiet(part); continue
                    raise RuntimeError(f"Unexpected Content-Range start ({start} != {offset})")
                mode = "ab"
            else:
                offset, cl, mode = 0, resp.headers.get("content-length"), "wb"
                server_total = int(cl) if (cl and cl.isdigit()) else None
            if server_total is not None: totals[idx] = server_total
            written = offset
            meter["t"], meter["b"] = time.monotonic(), written
            _set_state(downloaded_bytes=prior_done + written, total_bytes=sum(totals))
            with open(part, mode) as fh:
                for chunk in resp.iter_bytes():
                    if _CANCEL.is_set(): return None
                    if not chunk: continue
                    fh.write(chunk)
                    written += len(chunk)
                    now = time.monotonic()
                    dt, total_all = now - meter["t"], max(sum(totals), prior_done + written)
                    if dt >= 0.2:
                        inst = (written - meter["b"]) / dt
                        meter["ewma"] = inst if meter["ewma"] <= 0 else (0.3 * inst + 0.7 * meter["ewma"])
                        meter["t"], meter["b"] = now, written
                        eta = int(max(0, total_all - prior_done - written) / meter["ewma"]) if meter["ewma"] > 1.0 else None
                        _set_state(downloaded_bytes=prior_done + written, total_bytes=total_all, speed_bps=round(meter["ewma"], 1), eta_s=eta)
                    else:
                        _set_state(downloaded_bytes=prior_done + written, total_bytes=total_all)
            if _CANCEL.is_set(): return None
            actual = _fsize(part)
            if actual <= 0 or (server_total is not None and actual != server_total):
                raise RuntimeError(f"Incomplete download ({actual} of {server_total} bytes)")
            if actual < min_sz:
                raise RuntimeError(f"Unexpected file size ({actual} < minimum {min_sz} bytes)")
            totals[idx] = actual
            _replace_atomic(part, dst)
            return actual
    raise RuntimeError("Download could not resume cleanly")

def _worker(model, mdir, override):
    files, prior_done = model["files"], 0
    totals = [0 if override else f["expected_bytes"] for f in files]
    try:
        os.makedirs(mdir, exist_ok=True)
        if not override:
            need = sum(max(0, f["expected_bytes"] - _fsize(os.path.join(mdir, f["filename"]) + ".part"))
                       for f in files if _fsize(os.path.join(mdir, f["filename"])) < _min_ok(f["expected_bytes"], False))
            free = shutil.disk_usage(mdir).free
            if free < need + 256 * 1024 * 1024:
                raise RuntimeError(f"Not enough disk space (need {need / 1024**3:.1f} GB, have {free / 1024**3:.1f} GB).")
        is_loop = (override or files[0]["url"]).startswith(("http://127.0.0.1", "http://localhost"))
        with httpx.Client(follow_redirects=True, trust_env=not is_loop, timeout=httpx.Timeout(20.0, read=60.0)) as client:
            for idx, f in enumerate(files):
                if _CANCEL.is_set():
                    return _set_state(state="cancelled", speed_bps=0.0, eta_s=None, error="")
                _set_state(file_label=f["label"])
                url = f"{override.rstrip('/')}/{f['filename']}" if override else f["url"]
                done_sz = _download_one(client, url, os.path.join(mdir, f["filename"]), f["expected_bytes"],
                                        bool(override), prior_done, idx, totals, {"t": time.monotonic(), "b": 0, "ewma": 0.0})
                if done_sz is None or _CANCEL.is_set():
                    return _set_state(state="cancelled", speed_bps=0.0, eta_s=None, error="")
                prior_done += done_sz
        total_final = max(prior_done, sum(totals))
        _set_state(state="done", downloaded_bytes=total_final, total_bytes=total_final, speed_bps=0.0, eta_s=0, error="")
    except Exception as exc:
        if _CANCEL.is_set(): _set_state(state="cancelled", speed_bps=0.0, eta_s=None, error="")
        else: _set_state(state="error", speed_bps=0.0, eta_s=None, error=str(exc)[:240])

def start_download(model_id, base=None, base_url_override=None):
    global _WORKER
    mid = (model_id or "").strip().lower()
    model = _BY_ID.get(mid)
    if not model: raise ValueError(f"Unknown model id: {model_id!r}")
    override = base_url_override or os.environ.get("SOVEREIGN_MODEL_DOWNLOAD_BASE", "").strip()
    mdir = _models_dir(base)
    with _LOCK:
        if _STATE["state"] == "downloading" or (_WORKER is not None and _WORKER.is_alive()):
            raise RuntimeError("A model download is already in progress.")
        _CANCEL.clear()
        _STATE.update(state="downloading", model_id=mid, file_label=model["files"][0]["label"], downloaded_bytes=0,
                      total_bytes=0 if override else sum(f["expected_bytes"] for f in model["files"]),
                      speed_bps=0.0, eta_s=None, error="")
        _WORKER = threading.Thread(target=_worker, args=(model, mdir, override), name=f"model-dl-{mid}", daemon=True)
        _WORKER.start()
        return dict(_STATE)

def cancel_download():
    _CANCEL.set()
    with _LOCK: w = _WORKER
    if w is not None and w.is_alive(): w.join(timeout=1.5)
    return get_status()
