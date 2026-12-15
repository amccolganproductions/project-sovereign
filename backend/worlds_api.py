"""
Worlds & wizard API — the registry the start screen lists, the generation
service the New Game wizard drives, activation (which restarts the server
process — see world_manager/serve.py), and named snapshot saves.

Generation runs as a CHILD PROCESS of this server: it opens its own DB file
in the new world's directory (zero contact with the live conn), shares the
llama-server on :8080, and writes structured progress to gen/progress.json.
The child also owns the terminal meta.json status, so a server restart
mid-generation can't strand a world as "generating".
"""
import glob
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import world_manager
from db import world_paths
from db import world_params
from db import religion_catalog
from db import physique

router = APIRouter()

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))

# One generation at a time (per server process). A child spawned before a
# server restart keeps running detached and finalizes its own meta —
# liveness for it is inferred from progress.json freshness below.
_gen_children = {}   # world_id -> subprocess.Popen
_gen_lock = threading.Lock()

# progress.json older than this while status=="generating" and no tracked
# child ⇒ the generator died without writing a terminal state.
_STALE_PROGRESS_SECS = 300


# World ids whose forge made THIS process swap llama-server to the Fast model (E4B)
# model (main.use_forge_model). Cleared, and the player's model restored, when
# that forge ends: success, cancel, failure, or delete.
_forge_switched = set()


def _gpu_backend():
    import llama_launch
    return llama_launch.read_gpu_backend()


def _live_main():
    import mainref
    return mainref.live_main()


def _restore_player_model_async(world_id):
    """If this world's forge swapped the model, put the player's back, on a
    thread (the reload takes a minute and a request must not hold for it). The
    forge child itself never relaunches llama."""
    with _gen_lock:
        if world_id not in _forge_switched:
            return
        _forge_switched.discard(world_id)
    fn = getattr(_live_main(), "restore_player_model", None)
    if fn is not None:
        threading.Thread(target=fn, daemon=True, name="restore-player-model").start()


def forge_in_progress():
    """True while any forge is writing: a tracked live child, or (a child that
    outlived a server restart) a world whose progress.json says 'generating'
    and is fresh. main's boot path must not swap the model under one."""
    with _gen_lock:
        if any(c.poll() is None for c in _gen_children.values()):
            return True
    try:
        for meta in world_manager.list_worlds():
            wid = meta.get("id")
            if meta.get("status") != "generating" or not wid:
                continue
            pp = os.path.join(world_paths.gen_dir(wid), "progress.json")
            prog = world_manager._read_json(pp) or {}
            if prog.get("status") == "generating" and \
                    time.time() - os.path.getmtime(pp) <= _STALE_PROGRESS_SECS:
                return True
    except Exception:
        pass
    return False


def _slug(name):
    s = "".join(ch if ch.isalnum() else "-" for ch in name.lower())
    s = "-".join(p for p in s.split("-") if p)
    return s[:24] or "world"


def _meta_or_404(world_id):
    meta = world_manager.read_meta(world_id)
    if meta is None:
        raise HTTPException(status_code=404, detail=f"No such world '{world_id}'")
    return meta


def _summary(meta):
    return {
        "id": meta.get("id"),
        "name": meta.get("name"),
        "status": meta.get("status"),
        "created_at": meta.get("created_at"),
        "last_played": meta.get("last_played"),
        "game_date": meta.get("game_date"),
        "wizard_params": meta.get("wizard_params"),
        "country_style": meta.get("country_style", "default"),
    }


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------

@router.get("/api/worlds")
def list_worlds():
    return {
        "active_world_id": world_paths.active_world_id(),
        "worlds": [_summary(m) for m in world_manager.list_worlds()],
    }


# The world THIS process opened at boot. A switch writes the pointer first and
# restarts the process after - up to ~7 s later when a background job is still
# running - and in that gap the dying process already answered the NEW id from
# the pointer: the client entered the world against a server that was going
# away and every call failed (bug 20261031-112538). The client waits for
# open_world_id, which only a process booted on the target can report.
_OPEN_WORLD_ID = (os.path.basename(world_paths.env_world_dir())
                  if world_paths.env_world_dir() else world_paths.active_world_id())


# THIS PROCESS, by a fresh id per boot. Restoring a save of the ACTIVE world
# restarts onto the same world, so open_world_id cannot tell the dying process
# from the new one: the saves screen saw /api/health answer from the old process
# mid-quiesce, reloaded into it, and every call failed - read by the player as a
# corrupt save (bug inbox 11-03). The client waits for a boot_id it has not seen.
import uuid as _uuid_boot
_BOOT_ID = _uuid_boot.uuid4().hex


@router.get("/api/worlds/active")
def active_world():
    wid = world_paths.active_world_id()
    meta = world_manager.read_meta(wid) if wid else None
    return {"world_id": wid, "name": meta.get("name") if meta else None,
            "open_world_id": _OPEN_WORLD_ID,
            "boot_id": _BOOT_ID,
            "intro_pending": bool(wid) and os.path.isfile(_intro_marker(wid)),
            "tutorial_of": meta.get("tutorial_of") if meta else None}


# A world shipped ready-made (tools/make_dist.py --world) carries this marker
# so its first opening plays the new-game chronicle. The forge's own flag is
# per-browser localStorage (GenerationScreen), which a copied world never has.
INTRO_MARKER = "intro_pending"


def _intro_marker(world_id):
    return os.path.join(world_paths.world_dir(world_id), INTRO_MARKER)


# ---------------------------------------------------------------------------
# tutorial worlds: fresh templates, copied out per new game
# ---------------------------------------------------------------------------

def _tutorial_dir(tid):
    if not tid or os.sep in tid or "/" in tid or tid.startswith("."):
        return None
    d = os.path.join(world_paths.TUTORIALS_DIR, tid)
    return d if os.path.isfile(os.path.join(d, world_paths.DB_FILENAME)) else None


@router.get("/api/tutorials")
def list_tutorials():
    """The ready-made worlds a new game can start from. Each is a template
    under backend/tutorials/<id>; it is never opened, only copied."""
    out = []
    root = world_paths.TUTORIALS_DIR
    for tid in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not _tutorial_dir(tid):
            continue
        meta = world_manager._read_json(os.path.join(root, tid, "meta.json")) or {}
        out.append({"id": tid, "name": meta.get("name") or tid,
                    "wizard_params": meta.get("wizard_params"),
                    "blurb": meta.get("tutorial_blurb")})
    return {"tutorials": out}


@router.post("/api/tutorials/{tid}/start")
def start_tutorial(tid: str):
    """Copy a tutorial template into the registry as a NEW world and return
    its id; the client then enters it like any world (activate + restart).
    The template itself is never touched, so it starts fresh every time."""
    src = _tutorial_dir(tid)
    if not src:
        raise HTTPException(status_code=404, detail=f"No such tutorial '{tid}'")
    if forge_in_progress():
        raise HTTPException(status_code=409, detail="A world is being forged — try again when it is done")
    meta = world_manager._read_json(os.path.join(src, "meta.json")) or {}
    name = meta.get("name") or tid
    world_id = f"{_slug(name)}-{uuid.uuid4().hex[:6]}"
    dst = world_paths.world_dir(world_id)
    tmp = dst + ".copying"
    shutil.rmtree(tmp, ignore_errors=True)
    # A template holds no WAL (it was closed before it was shelved); never
    # carry one across, and never the saves or a stale intro marker.
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns(
        "*.wal", "saves", INTRO_MARKER, "*.copying"))
    os.replace(tmp, dst)
    now = world_manager._now_iso()
    meta.update(id=world_id, name=name, created_at=now, last_played=None,
                status="ready", tutorial_of=tid)
    world_manager.write_meta(world_id, meta)
    # The new game opens on its chronicle (the intro slides), once.
    open(os.path.join(dst, INTRO_MARKER), "w").close()
    print(f"[tutorial] {tid} -> new world {world_id}")
    return {"world_id": world_id, "name": name}


@router.post("/api/worlds/active/intro-seen")
def active_intro_seen():
    wid = world_paths.active_world_id()
    if wid:
        try:
            os.remove(_intro_marker(wid))
        except FileNotFoundError:
            pass
    # (The January accounts are NOT started here: the slideshow posts /api/player/intro/slides-loaded
    # once its slides are loaded - bug 20261125-180309; the first pulse is the fallback.)
    return {"ok": True}


@router.get("/api/worlds/{world_id}")
def world_detail(world_id: str):
    return _meta_or_404(world_id)


def _kill_gen_child(child):
    if not child or child.poll() is not None:
        return
    if os.name == "nt":
        try: subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception: pass
    for fn in (child.terminate, child.kill):
        try:
            if child.poll() is None: fn()
        except OSError: pass
        try: return child.wait(timeout=5)
        except subprocess.TimeoutExpired: pass


@router.delete("/api/worlds/{world_id}", status_code=204)
def delete_world(world_id: str):
    _meta_or_404(world_id)
    if world_id == world_paths.active_world_id():
        raise HTTPException(status_code=409, detail="Cannot delete the active world")
    with _gen_lock:
        child = _gen_children.pop(world_id, None)
    _kill_gen_child(child)
    _restore_player_model_async(world_id)
    wd = world_paths.world_dir(world_id)
    # Windows: a just-killed child may hold file handles for a beat.
    for attempt in range(3):
        try:
            shutil.rmtree(wd)
            break
        except PermissionError:
            if attempt == 2:
                raise HTTPException(status_code=409, detail="World files are still in use — try again")
            time.sleep(0.5)
    return None


# ---------------------------------------------------------------------------
# generation service
# ---------------------------------------------------------------------------

class NewWorldBody(BaseModel):
    world_name: str
    seed: int | None = None
    map: dict = {}
    player: dict = {}
    enrich: bool = True
    portraits: bool = True
    # Every top-level key from_json reads must be declared here: pydantic drops
    # an undeclared key in model_dump(), and the wizard's choice is then lost
    # silently. Defaults match WorldGenParams (kin_ages_probe pins this).
    kin_marriages: bool = True
    world_faith_mix: str = "historical"


@router.post("/api/worlds", status_code=202)
def create_world(body: NewWorldBody):
    try:
        params = world_params.WorldGenParams.from_json(body.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    try:
        import portrait_engine
        import llama_launch as _ll
        # Only the VULKAN build bakes "no portraits" into the world: its painter
        # can never run. An API install with no painter right now (Claude, no
        # ComfyUI) leaves the flag alone - runtime painting is already stopped by
        # painter_kind(), and the player may switch to NanoGPT later and expect faces.
        if portrait_engine.gpu_blocks_painting() and not _ll.api_mode():
            params.portraits = False
    except Exception as e:
        print(f"[worlds] gpu portrait gate skipped: {e}")

    # The forge's souls are written by the dialogue model. Started with no
    # model up (2026-10-09: the llama boot had died on an old NVIDIA driver),
    # the child fell through to template souls without a word. So wait for the
    # model's bring-up to finish BEFORE any directory or child exists, and
    # refuse honestly if it failed. Skipped when this request does not enrich
    # (the child never calls the model then) and in SOVEREIGN_NO_LLM mode.
    if params.enrich and os.environ.get("SOVEREIGN_NO_LLM") != "1":
        import mainref
        _main = mainref.live_main()
        _wait = getattr(_main, "wait_llama_boot", None)
        if _wait is not None:
            _status, _reason = _wait(90)
            if _status == "failed":
                raise HTTPException(
                    status_code=503,
                    detail="The AI model failed to start, so the souls cannot be written."
                    + ((" Your graphics driver could not start the Vulkan build - "
                        "update your graphics driver and restart the game."
                        if _gpu_backend() == "vulkan" else
                        " Your NVIDIA graphics driver is too old for it - update it "
                        "(NVIDIA app or nvidia.com) and restart the game. With an AMD "
                        "card, choose 'AMD or other (Vulkan)' in Settings -> Graphics card.")
                       if _reason == "driver" else
                       " See logs\\backend.log and backend\\llama_server_log.txt."))
            if _status == "unconfigured":
                raise HTTPException(
                    status_code=503,
                    detail="No model is chosen yet - pick Claude or NanoGPT in Settings > Model.")
            if _status != "ready":
                raise HTTPException(
                    status_code=503,
                    detail="The AI model is still starting - try again in a minute.")
        # The API edition: is the key good and in credit? Asked once, before
        # a world folder exists - a dead key otherwise forges a world of
        # thin souls, every enrichment failing quietly into a default.
        import llama_launch
        if llama_launch.api_mode():
            import llm_util
            try:
                with llm_util.local_httpx_client(timeout=60.0) as _hc:
                    _kc = _hc.get(f"http://127.0.0.1:{llama_launch.PORT}/key-check")
                _ok = _kc.status_code == 200
                _why = (_kc.json() or {}).get("message") if not _ok else None
            except Exception as _kx:
                _ok, _why = False, f"The cloud model bridge did not answer ({_kx})"
            if not _ok:
                raise HTTPException(status_code=503,
                                    detail=(_why or "The cloud API key check failed")
                                    + " - the world was not forged.")

    # THE FORGE USES THE FAST MODEL ON A CARD THAT OFFLOADS (main.use_forge_model;
    # user decision 2026-10-10). The relaunch BLOCKS until the Fast model answers and
    # must finish before the child starts -- the child shares :8080. A forge
    # already running is refused first, so a rejected request never swaps the
    # model; High / Ultra never switch.
    _switched = False
    if params.enrich and os.environ.get("SOVEREIGN_NO_LLM") != "1":
        if forge_in_progress():
            raise HTTPException(status_code=409, detail="A world is already being forged")
        _fn = getattr(_live_main(), "use_forge_model", None)
        if _fn is not None:
            _switched = bool(_fn())

    try:
        with _gen_lock:
            for wid, child in _gen_children.items():
                if child.poll() is None:
                    raise HTTPException(status_code=409, detail=f"A world is already being forged ('{wid}')")

            world_id = f"{_slug(params.world_name)}-{uuid.uuid4().hex[:6]}"
            wd = world_paths.world_dir(world_id)
            os.makedirs(os.path.join(wd, "gen"), exist_ok=True)
            _meta0 = world_manager.new_world_meta(
                world_id, params.world_name, wizard_params=params.to_dict())
            _meta0["age_floor"] = world_manager.AGE_FLOOR    # forged at the floor: the boot pass never runs on it
            world_manager.write_meta(world_id, _meta0)
            params_path = world_paths.params_path(world_id)
            params.save(params_path)

            log_file = open(os.path.join(wd, "gen", "gen.log"), "w", encoding="utf-8")
            env = {**os.environ,
                   "SOVEREIGN_WORLD_DIR": wd,
                   "SOVEREIGN_SHARED_LLM": "1",
                   "PYTHONIOENCODING": "utf-8"}
            child = subprocess.Popen(
                [sys.executable, os.path.join("db", "population_engine.py"), "--params", params_path],
                cwd=BACKEND_DIR, stdout=log_file, stderr=subprocess.STDOUT, env=env)
            _gen_children[world_id] = child
            if _switched:
                _forge_switched.add(world_id)
    except BaseException:
        # No child will run: the Fast model must not be left behind.
        if _switched:
            _fn = getattr(_live_main(), "restore_player_model", None)
            if _fn is not None:
                threading.Thread(target=_fn, daemon=True,
                                 name="restore-player-model").start()
        raise

    return {"world_id": world_id, "status": "generating"}


def _log_tail(world_id, lines=40):
    try:
        with open(os.path.join(world_paths.gen_dir(world_id), "gen.log"), "r",
                  encoding="utf-8", errors="replace") as f:
            return [l.rstrip() for l in f.readlines()[-lines:]]
    except Exception:
        return []


@router.get("/api/worlds/{world_id}/gen-status")
def gen_status(world_id: str):
    meta = _meta_or_404(world_id)
    progress_path = os.path.join(world_paths.gen_dir(world_id), "progress.json")
    progress = world_manager._read_json(progress_path) or \
        {"status": meta.get("status", "generating"), "stage": "init", "pct": 0, "message": "Preparing the forge"}

    if progress.get("status") == "generating":
        with _gen_lock:
            child = _gen_children.get(world_id)
        dead = None
        if child is not None:
            rc = child.poll()
            if rc is not None and rc != 0:
                dead = f"generator exited with code {rc}"
            elif rc == 0:
                dead = "generator exited before finishing"
        else:
            # Untracked (spawned before a server restart): trust progress
            # freshness — the child reports at least once per batch/stage.
            try:
                age = time.time() - os.path.getmtime(progress_path)
                if age > _STALE_PROGRESS_SECS:
                    dead = f"no progress for {int(age)}s — generator presumed dead"
            except OSError:
                pass
        if dead:
            progress = {**progress, "status": "failed", "error": dead}
            world_manager.update_meta(world_id, status="failed")
    # The forge is over (done, failed or dead): the player's model comes back.
    if progress.get("status") in ("ready", "failed", "broken"):
        _restore_player_model_async(world_id)

    out = {"world_id": world_id, **progress}
    if out.get("status") in ("failed", "broken"):
        out["log_tail"] = _log_tail(world_id)
    return out


@router.post("/api/worlds/{world_id}/gen-cancel")
def gen_cancel(world_id: str):
    _meta_or_404(world_id)
    with _gen_lock:
        child = _gen_children.get(world_id)
    _kill_gen_child(child)
    world_manager.update_meta(world_id, status="broken")
    _restore_player_model_async(world_id)
    return {"status": "broken"}


# ---------------------------------------------------------------------------
# activation — restart protocol
# ---------------------------------------------------------------------------

@router.post("/api/worlds/{world_id}/activate", status_code=202)
def activate_world(world_id: str):
    meta = _meta_or_404(world_id)
    if world_id == world_paths.active_world_id():
        world_manager.update_meta(world_id, last_played=world_manager._now_iso())
        return {"restarting": False, "already_active": True}
    if meta.get("status") != "ready":
        raise HTTPException(status_code=409, detail=f"World is {meta.get('status')}, not ready")
    world_manager.write_active_pointer(world_id)
    world_manager.update_meta(world_id, last_played=world_manager._now_iso())
    try:
        from db import world_fold
        world_fold.reset()      # a new world never inherits this one's fold state
    except Exception:
        pass
    world_manager.schedule_restart()
    return {"restarting": True}


# ---------------------------------------------------------------------------
# named snapshot saves
# ---------------------------------------------------------------------------

class SaveBody(BaseModel):
    name: str


def _slot_summary(world_id, slot_id):
    meta = world_manager._read_json(
        os.path.join(world_paths.saves_dir(world_id), slot_id, "meta.json")) or {}
    meta.setdefault("slot_id", slot_id)
    return meta


def _copy_world_files(world_id, slot_dir):
    """Copy the DB (+wal) and the roster-shaped tier3 JSONs into `slot_dir`.
    Rasters are deterministic per settlement seed and are not snapshotted.

    `slot_dir` is a TEMP directory: create_save publishes it under the slot's
    real name only once the copy has been verified, so a slot that exists is a
    slot that is whole. Every file is fsynced. The live WAL is copied only when
    it holds something — after a clean close it is gone, and a stale one laid
    beside the saved file would be replayed onto it. Returns {"db_bytes": n}."""
    os.makedirs(slot_dir, exist_ok=True)
    live_db = world_paths.db_file(world_id)
    dst_db = os.path.join(slot_dir, world_paths.DB_FILENAME)
    for attempt in range(3):
        try:
            world_manager.copy_file_durable(live_db, dst_db)
            break
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(0.5)
    live_wal = live_db + ".wal"
    if os.path.exists(live_wal) and os.path.getsize(live_wal) > 0:
        world_manager.copy_file_durable(live_wal, dst_db + ".wal")
    tier3_json = os.path.join(slot_dir, "tier3_json")
    os.makedirs(tier3_json, exist_ok=True)
    for f in [p for g in ("*.json", "est_*_heightmap.bin") for p in glob.glob(os.path.join(world_paths.tier3_dir(world_id), g))]:
        shutil.copy2(f, os.path.join(tier3_json, os.path.basename(f)))
    return {"db_bytes": os.path.getsize(dst_db)}


@router.get("/api/worlds/{world_id}/saves")
def list_saves(world_id: str):
    _meta_or_404(world_id)
    sd = world_paths.saves_dir(world_id)
    saves = []
    if os.path.isdir(sd):
        for slot in os.listdir(sd):
            # ".<slot>.tmp" is a save still being built (or killed mid-build):
            # not a save yet, and never offered for restore.
            if slot.startswith("."):
                continue
            if os.path.isdir(os.path.join(sd, slot)):
                saves.append(_slot_summary(world_id, slot))
    saves.sort(key=lambda s: s.get("created_at") or "", reverse=True)
    return {"saves": saves}


def _sweep_stale_save_tmp(saves_dir, older_than_s=3600):
    """Remove `.<slot>.tmp` build dirs a killed save left behind (a live save
    finishes in seconds, so anything an hour old is debris)."""
    try:
        for name in os.listdir(saves_dir):
            p = os.path.join(saves_dir, name)
            if (name.startswith(".") and name.endswith(".tmp") and os.path.isdir(p)
                    and time.time() - os.path.getmtime(p) > older_than_s):
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def reopen_active_world(
    reason: str = "reopen",
    *,
    world_id: Optional[str] = None,
    before_close=None,
    while_closed=None,
    raise_on_busy: bool = False,
) -> bool:
    """Quiesce -> checkpoint -> close -> reopen+rebind the ACTIVE world in place.

    Takes the generation lock, sets maintenance, drains in-flight requests, and
    holds the background DB-write gate before closing `conn` and `db`. Refuses
    (returns False, or raises 503 when `raise_on_busy=True`) if a tick, request,
    or background DB write is in flight — never blocks forever. Reopens the
    same `world.kuzu` file, rebinds every module's handle via `main._rebind_conn`,
    and prints `[world] reopened (<reason>)`."""
    # The world THIS process owns. A probe (run_probes) or the forge child
    # names it in SOVEREIGN_WORLD_DIR, and there the active pointer names a
    # different world - the player's live one. Reading the pointer here made
    # world_fold_probe's day-30 fold reopen the live world and run the rest of
    # its 70 days on it (2026-10-30: Tutoria advanced 88 days, its lord died).
    _own_dir = world_paths.env_world_dir()
    world_id = world_id or world_paths.active_world_id()
    _reopen_path = (os.path.join(_own_dir, world_paths.DB_FILENAME) if _own_dir
                    else world_paths.db_file(world_id))
    _get_handles = getattr(world_manager, "get_handles", None)
    if _get_handles is None and _live_main() is None:
        print(f"[world] reopen ({reason}) skipped: no active world handles")
        return False

    import world_api as _world_api
    if not _world_api._generation_lock.acquire(timeout=15):
        print(f"[world] reopen ({reason}) skipped: generation lock busy")
        if raise_on_busy:
            raise HTTPException(status_code=503, detail="World generation in progress — try again")
        return False
    world_manager.maintenance.set()
    world_manager._cancel_builds("save")      # (E5d review B3: before the drain - a request waiting on an estate's
    try:                                      # planning is woken now and answers busy, never holds the save up)
        if not world_manager.wait_for_drain(target=1, timeout=10.0):
            print(f"[world] reopen ({reason}) skipped: requests in flight")
            if raise_on_busy:
                raise HTTPException(status_code=503, detail="World is busy — try again in a moment")
            return False
        gate = world_manager.hold_background()
        try:
            if not gate["writers_idle"]:
                if raise_on_busy:
                    print(f"[saves] save refused: DB writes still in flight: {gate['writers']}")
                    raise HTTPException(
                        status_code=503,
                        detail="The realm is still writing — try again in a moment")
                print(f"[world] reopen ({reason}) skipped: DB writes still in flight: {gate['writers']}")
                return False
            if gate["jobs"]:
                if raise_on_busy:
                    print(f"[saves] background jobs still running at the snapshot "
                          f"(they write to the reopened world): {gate['jobs']}")
                else:
                    print(f"[world] background jobs still running at reopen ({reason}): {gate['jobs']}")

            db, conn = _get_handles() if _get_handles is not None else (None, None)
            if db is None or conn is None:
                _m = _live_main()
                if _m is not None:
                    db = getattr(_m, "db", None)
                    conn = getattr(_m, "conn", None)
            if db is None or conn is None:
                print(f"[world] reopen ({reason}) skipped: handles unavailable")
                if raise_on_busy:
                    raise HTTPException(status_code=503, detail="World is busy — try again in a moment")
                return False

            if before_close is not None:
                before_close(conn)
            # Flush volatile in-memory state to the DB before the close.
            world_manager.run_pre_save_hooks()
            try:
                conn.execute("CHECKPOINT")
            except Exception as exc:
                print(f"[world] checkpoint skipped: {exc}")

            reopened = False
            try:
                conn.close()
                db.close()
                if while_closed is not None:
                    while_closed()
            finally:
                try:
                    import kuzu
                    new_db = kuzu.Database(_reopen_path)
                    new_conn = kuzu.Connection(new_db)
                    _m = _live_main()
                    _rebind = getattr(_m, "_rebind_conn", None) if _m is not None else None
                    if _rebind is None:
                        _rebind = world_manager.rebind_conn
                    _rebind(new_db, new_conn)
                    reopened = True
                    print(f"[world] reopened ({reason})")
                except Exception as exc:
                    print(f"[world] reopen skipped: {exc}")
                    world_manager.schedule_restart(delay=0.1)
            if not reopened:
                if raise_on_busy:
                    raise HTTPException(status_code=503, detail="World is reloading — reconnect in a moment")
                return False
            return True
        finally:
            world_manager.release_background()
    finally:
        world_manager.maintenance.clear()
        _world_api._generation_lock.release()


def _snapshot_active_world(world_id, tmp_dir, slot_meta):
    """The ACTIVE world: quiesce -> checkpoint -> close -> copy -> reopen+rebind.

    A Kuzu file held open cannot be copied at all on Windows (PermissionError,
    proven 2026-10-05), so the copy is of a CLOSED database: close folds the wal
    in, the file on disk is whole, and nothing can write to it while it is
    copied. What could still tear the snapshot is a writer thread caught
    UNDER the close — so before closing:

      * the generation lock (keep prestaff, inn catchment and on-demand tier-3
        builds all hold it across their writes) keeps those builders out;
      * the maintenance flag 503s new requests; the drain waits out in-flight
        ones (this one counts as 1);
      * the background gate closes to new DB write sections and waits for the
        ones in flight (world_manager.hold_background). A section that will
        not finish aborts the save with a 503 rather than closing under it.
        LLM-bound jobs get a short grace only and are logged, not waited on:
        they write later, to the reopened handle.

    Returns the copy report ({"db_bytes": n}). Reopen failure schedules a
    server restart and answers 503, as it always has."""
    copied = [None]

    def _read_slot_meta(conn):
        try:
            res = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
            if res.has_next():
                d, t = res.get_next()
                slot_meta["game_date"] = str(d)
                slot_meta["game_time"] = t
        except Exception as exc:
            print(f"[world] slot_meta read skipped: {exc}")

    def _copy_closed():
        copied[0] = _copy_world_files(world_id, tmp_dir)

    reopen_active_world(
        "snapshot save",
        world_id=world_id,
        before_close=_read_slot_meta,
        while_closed=_copy_closed,
        raise_on_busy=True,
    )
    return copied[0]


def _finish_slot(tmp_dir, slot_dir, slot_meta, copied):
    """VERIFY the copy, then publish it. The saved database is opened read-only
    in a child process and every node table counted (and LocationNode/Character
    scanned) BEFORE success is reported; only then is meta.json written and the
    temp directory renamed into the slot's real name, in one step. Runs after
    the live world is back up and unlocked — it touches only the copy."""
    check = world_manager.verify_db(os.path.join(tmp_dir, world_paths.DB_FILENAME))
    if check["ok"] is False:
        print(f"[saves] the saved copy FAILED verification: {check['detail']}")
        raise HTTPException(
            status_code=500,
            detail=f"The saved copy failed verification ({check['detail']}); nothing was saved.")
    if check["ok"] is None:
        print(f"[saves] could not verify the saved copy ({check['detail']}); keeping it, unverified")
    elif check["scan_clean"] is False:
        print(f"[saves] WARNING: the saved copy opens but is damaged ({check['detail']}) "
              f"- kept as a faithful copy of the world")
    slot_meta["db_bytes"] = copied["db_bytes"]
    slot_meta["verified"] = check["ok"] is True
    slot_meta["scan_clean"] = check["scan_clean"]
    if check["counts"]:
        slot_meta["counts"] = {k: check["counts"][k]
                               for k in ("Character", "LocationNode", "MemoryNode")
                               if k in check["counts"]}
    world_manager.write_json_atomic(os.path.join(tmp_dir, "meta.json"), slot_meta)
    world_manager._retrying(lambda: os.replace(tmp_dir, slot_dir),
                            f"publishing the save {slot_dir}")
    return slot_meta


@router.post("/api/worlds/{world_id}/saves")
def create_save(world_id: str, body: SaveBody):
    _meta_or_404(world_id)
    slot_id = f"{_slug(body.name)}-{uuid.uuid4().hex[:6]}"
    saves_dir = world_paths.saves_dir(world_id)
    slot_dir = os.path.join(saves_dir, slot_id)
    # The snapshot is BUILT in a hidden sibling dir and renamed into place only
    # after it has been verified, so a slot that exists is a slot that is whole
    # (a kill mid-copy used to leave a half-filled slot listed as a save).
    tmp_dir = os.path.join(saves_dir, f".{slot_id}.tmp")
    slot_meta = {"slot_id": slot_id, "name": body.name.strip() or slot_id,
                 "created_at": world_manager._now_iso(),
                 "game_date": None, "game_time": None,
                 "age_floor": (world_manager.read_meta(world_id) or {}).get("age_floor")}
    os.makedirs(saves_dir, exist_ok=True)
    _sweep_stale_save_tmp(saves_dir)
    try:
        if world_id != world_paths.active_world_id():
            # Nothing holds an inactive world's DB — plain file copies.
            copied = _copy_world_files(world_id, tmp_dir)
        else:
            copied = _snapshot_active_world(world_id, tmp_dir, slot_meta)
        return _finish_slot(tmp_dir, slot_dir, slot_meta, copied)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _backup_before_restore(world_id, restoring_slot):
    """OPEN_ITEMS L1865: the world a restore overwrites is kept first, as an
    ordinary save slot ("Before restore", meta before_restore=True), so a regretted
    restore can itself be undone. Bounded to ONE copy: the older ones go once the
    new one is published (never the slot being restored now). It is a whole slot
    (create_save: a verified DB + its wal as one pair, and the tier3 JSONs), so
    no DB ever stands beside another file's WAL. A failed backup does not block
    the restore the player asked for; it says so."""
    try:
        meta = create_save(world_id, SaveBody(name="Before restore"))
        sd = world_paths.saves_dir(world_id)
        meta["before_restore"] = True
        world_manager.write_json_atomic(
            os.path.join(sd, meta["slot_id"], "meta.json"), meta)
        for slot in os.listdir(sd):
            if slot.startswith(".") or slot in (meta["slot_id"], restoring_slot):
                continue
            m = world_manager._read_json(os.path.join(sd, slot, "meta.json")) or {}
            if m.get("before_restore"):
                shutil.rmtree(os.path.join(sd, slot), ignore_errors=True)
        print(f"[saves] the world before this restore kept as {meta['slot_id']}")
    except Exception as exc:
        print(f"[saves] WARNING: no backup kept before the restore: {exc}")


@router.post("/api/worlds/{world_id}/saves/{slot_id}/restore")
def restore_save(world_id: str, slot_id: str):
    _meta_or_404(world_id)
    slot_dir = os.path.join(world_paths.saves_dir(world_id), slot_id)
    if not os.path.isdir(slot_dir):
        raise HTTPException(status_code=404, detail=f"No such save '{slot_id}'")
    # Refuse a slot that cannot be restored NOW (no database, torn copy) rather
    # than restarting the whole server into an op that is certain to fail.
    problem = world_manager.slot_problem(world_id, slot_id)
    if problem:
        raise HTTPException(status_code=409, detail=problem[1])
    # A DAMAGED slot is refused here, before the restart (user 2026-11-03: it
    # crashes the game anyway). Read-only scan in a child, ~0.5 s.
    damaged = world_manager.slot_damage(
        os.path.join(slot_dir, world_paths.DB_FILENAME))
    if damaged:
        print(f"[saves] restore of {world_id}/{slot_id} refused: {damaged}")
        raise HTTPException(status_code=409, detail=damaged)
    _backup_before_restore(world_id, slot_id)
    if world_id == world_paths.active_world_id():
        # Never copy over a live DB in-process: queue it for the fresh boot,
        # which applies file ops before anything opens Kuzu.
        world_manager.set_pending_op({"op": "restore", "world_id": world_id, "slot": slot_id})
        try:
            from db import world_fold
            world_fold.reset()
        except Exception:
            pass
        world_manager.schedule_restart()
        return JSONResponse(status_code=202, content={"restarting": True})
    world_manager._apply_restore(world_id, slot_id)
    return {"restarting": False}


class QuitBody(BaseModel):
    client_port: int | None = 5173


@router.post("/api/quit")
def quit_game(body: QuitBody | None = None):
    """Close the realm properly: fold the wal in, stop Gemma, then exit.

    The Quit button used to be a sentence ("The realm sleeps. You may close
    this window") and nothing else, so every session ended in a force-kill —
    which on Windows runs no atexit, leaves Kuzu open and the session stranded
    in world.kuzu.wal. Answering BEFORE we exit matters: the client needs the
    200 in hand to know it may close its own window.
    """
    port = (body.client_port if body else 5173)
    world_manager.schedule_shutdown(kill_client_port=port)
    return {"quitting": True}


@router.delete("/api/worlds/{world_id}/saves/{slot_id}", status_code=204)
def delete_save(world_id: str, slot_id: str):
    _meta_or_404(world_id)
    slot_dir = os.path.join(world_paths.saves_dir(world_id), slot_id)
    if not os.path.isdir(slot_dir):
        raise HTTPException(status_code=404, detail=f"No such save '{slot_id}'")
    shutil.rmtree(slot_dir)
    return None


# ---------------------------------------------------------------------------
# wizard options — served from generator data, never duplicated client-side
# ---------------------------------------------------------------------------

@router.get("/api/wizard/options")
def wizard_options():
    traits = world_params.pickable_traits()
    physical = world_params.pickable_physical()
    hidden = world_params.pickable_hidden()
    descriptions = world_params.load_traits().get("descriptions", {})
    defaults = world_params.WorldGenParams.defaults().to_dict()
    try:
        import portrait_engine
        import llama_launch
        portraits_blocked = portrait_engine.gpu_blocks_painting()
        blocked_by = "api" if llama_launch.api_mode() else "vulkan"
    except Exception:
        portraits_blocked, blocked_by = False, None
    return {
        # Vulkan (AMD) build or the API edition: the painter cannot run, the
        # Seal greys the switch.
        "portraits_blocked": portraits_blocked,
        "portraits_blocked_by": blocked_by if portraits_blocked else None,
        # The youngest age the wizard may give the lord, a consort or a taste
        # (db/ages.ROMANCE_MIN: 16, or 18 in the API edition).
        "romance_min": __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN,
        "physical_traits": {"groups": physical["groups"], "independent": physical["independent"],
                            "descriptions": descriptions},
        "physical_pick_limit": world_params.MAX_PICKED_PHYSICAL,
        "hidden_traits": {"groups": hidden["groups"], "independent": hidden["independent"],
                          "descriptions": descriptions},
        "hidden_pick_limit": world_params.MAX_PICKED_HIDDEN,
        "sexualities": world_params.SEXUALITIES,
        "family_custom_limits": {k: list(v) for k, v in world_params.FAMILY_CUSTOM_LIMITS.items()},
        "backstory_max_len": world_params.MAX_BACKSTORY_LEN,
        "realm_religions": [{"id": "random", "name": "Roll of Fate"}] +
                           [{"id": r["id"], "name": r["name"]}
                            for r in religion_catalog.wizard_religions()],
        # P6: faiths a lord may keep in SECRET under his public one (atheism);
        # a separate list from `religions` - the wizard UI half is Opus's.
        "secret_religions": religion_catalog.wizard_secret_faiths(),
        "male_names": list(world_params.MALE_NAMES),
        "female_names": list(world_params.FEMALE_NAMES),
        "dynasties": list(world_params.DYNASTIES),
        # carry concubine_cap and marriage_type through — the wizard's household
        # steppers gate on them, and this projection silently dropped the cap
        "religions": [{"id": r["id"], "name": r["name"],
                       "chaplain_title": r["chaplain_title"],
                       "adjective": r["adjective"], "group": r["group"],
                       "summary": r["summary"],
                       "concubine_cap": r.get("concubine_cap", 0),
                       "marriage_type": r.get("marriage_type", "monogamy")}
                      for r in religion_catalog.wizard_payload()],
        "world_faith_mixes": religion_catalog.WORLD_FAITH_MIXES,
        "traits": {"groups": traits["groups"], "independent": traits["independent"],
                   "descriptions": descriptions},
        "trait_pick_limit": world_params.MAX_PICKED_TRAITS,
        "family_presets": world_params.FAMILY_PRESETS,
        "ruler_tiers": world_params.RULER_TIERS,
        "wealth_levels": [{"id": w["id"], "label": w["label"], "description": w["description"]}
                          for w in world_params.WEALTH_LEVELS],
        "country_styles": world_params.COUNTRY_STYLES,
        # ACTUALLY SENT. The household epic shipped a concubine_cap the client
        # defaulted with `?? 0`, so a stepper that had never once rendered
        # looked fed. If this line goes, the scandal chips vanish in silence.
        "scandal_levels": [{"id": s["id"], "label": s["label"],
                            "description": s["description"]}
                           for s in world_params.SCANDAL_LEVELS],
        "marital_statuses": world_params.MARITAL_STATUSES,
        "castle_names": list(world_params.CASTLE_NAMES),
        "map_defaults": dict(world_params.DEFAULT_MAP),
        "map_limits": {k: list(v) for k, v in world_params.MAP_LIMITS.items()},
        "defaults": defaults,
        # THE APPEARANCE STEP (appearance epic; the Contract in
        # plans/appearance.md). Every list is physique.py's own — the axes, the
        # coupling rows ({if, ban, reason}, read both ways) and the trait rows
        # ({trait, locks, bans, reason}; a lock of null = the trait decides) —
        # and the server's allowed() evaluates the very same rows, so the
        # wizard's greying and the forge's gate cannot drift.
        "appearance_axes": physique.wizard_axes(),
        "appearance_rules": physique.wizard_rules(),
        "tastes": physique.wizard_tastes(),
    }
