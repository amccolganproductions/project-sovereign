"""
World lifecycle: registry, legacy migration, pending file operations, and
the restart protocol that switches the active world.

Design contract (see also db/world_paths.py):
  - The active world is immutable for the lifetime of a server process.
  - Anything that must touch world files while no DB is open (restore, the
    initial legacy migration) happens HERE, at boot, before main.py opens
    Kuzu — or as a pending_op consumed by the NEXT boot.
  - Switching worlds = write the pointer + exit with RESTART_EXIT_CODE;
    serve.py relaunches uvicorn. os._exit skips atexit on purpose so the
    shared llama-server survives the restart.
"""
import datetime
import functools
import glob
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid

from db import world_paths

RESTART_EXIT_CODE = 42
SCHEMA_VERSION = 1
APP_VERSION = "menus-epic-1"
# meta.json's `age_floor`: the romance floor (db/ages.ROMANCE_MIN) the world's
# souls were brought up to. A freshly forged world is stamped; an older one is
# brought up once at boot (main.py, tools/api_age_floor.py) and then stamped.
AGE_FLOOR = 18

# Flipped while the server is quiescing (save snapshot, imminent restart).
# main.py's middleware answers 503 to game routes while set.
maintenance = threading.Event()

# Callbacks to run just before a scheduled restart exits the process
# (main.py registers "close the DB cleanly" here).
_pre_exit_callbacks = []

# Callbacks that tear down the CHILD PROCESSES (llama-server, ComfyUI). Kept
# apart from _pre_exit_callbacks because a restart deliberately leaves them
# running — reloading Gemma into VRAM costs a minute or two, so a world switch
# hands the same llama-server to the next process. Only a real quit stops them.
_final_exit_callbacks = []

# Callbacks to flush volatile in-memory state to the DB BEFORE a snapshot save
# copies the files, and BEFORE a quit closes the connection. main.py registers
# its scene_company snapshot here.
_pre_save_callbacks = []

# Callbacks that SETTLE live, memory-only state against the DB as the realm
# closes (quit / restart) - see register_exit_settle. Not run for a named save.
_exit_settle_callbacks = []

# Set by main.py once every consumer is configured: rebind_conn(new_db,
# new_conn) re-points every conn holder after a snapshot save reopens the
# DB; get_handles() returns the CURRENT (db, conn) pair.
rebind_conn = None
get_handles = None

# ---------------------------------------------------------------------------
# in-flight request tracking (save quiesce / restart drain)
# ---------------------------------------------------------------------------

_inflight = 0
_inflight_lock = threading.Lock()


def request_started():
    global _inflight
    with _inflight_lock:
        _inflight += 1


def request_finished():
    global _inflight
    with _inflight_lock:
        _inflight -= 1


def inflight_count():
    with _inflight_lock:
        return _inflight


def wait_for_drain(target=1, timeout=10.0):
    """Wait until at most `target` requests are in flight (the caller's own
    request counts as one). Returns False on timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if inflight_count() <= target:
            return True
        time.sleep(0.05)
    return False


# ---------------------------------------------------------------------------
# background writers — the quiesce gate (named save, quit, restart)
# ---------------------------------------------------------------------------
#
# In-flight HTTP requests are counted above, but the world's database is also
# written by daemon threads no request owns: a soul's memory reflection, a thin
# soul's enrichment, the referee, the bond settle, the ambient slot's jobs. They
# share ONE Kuzu connection with every request and the tick, and nothing
# serialised them against a save or a quit — conn.close() could land under a
# statement. (Streamed chat turns are the same hole from the other side: the
# middleware's in-flight count ends when the response HEADERS go out, so the
# turn's worker thread outlives it; main.py counts those workers as requests.)
#
# Two kinds of marker, because the two kinds of work differ in length by three
# orders of magnitude:
#
#   writing(name)         a DB WRITE SECTION. Short, and never wraps an LLM
#                         call. HARD: a save will not close the connection while
#                         one is in flight, and while the gate is closed a new
#                         one WAITS (save: "hold") or is REFUSED (exit: "stop").
#   background_job(name)  a whole LLM-bound job: a minute of model, then a few
#                         writes. SOFT: a save or quit gives these a bounded
#                         grace and LOGS what was still running. Making a save
#                         wait for one outright would fail every save made
#                         after a conversation for as long as its reflection ran.
#
# Callers honour the answer:  `with writing("x") as ok:  if not ok: return`.
# False means the process is on its way out; skipping the write is right (the
# work was already doomed — os._exit is next) and writing anyway is not.

_bg_cv = threading.Condition()
_bg_running = {}          # token -> (kind, name, monotonic start)
_bg_seq = [0]
_bg_gate = [None]         # None (open) | "hold" (a save is closing) | "stop" (exiting)
_closing = threading.Event()
_bg_refused = set()       # names already reported as refused (one log line each)
_bg_tls = threading.local()
HOLD_GATE_WAIT_S = 20.0   # a write section never waits on a save longer than this

# Locks that a writer holds across its whole write (world_api's generation lock:
# keep prestaff, inn catchment and on-demand tier-3 builds all hold it while they
# write). An exit takes each, bounded, so it cannot close under one of them.
_writer_locks = []        # [(name, lock)]


def register_writer_lock(name, lock):
    _writer_locks.append((name, lock))


# In-flight PURE planning (db/estate: a lone castle's estate, planned on a thread that holds no lock and writes nothing)
# is CANCELLED by a save and by a quit / restart (a world switch or load restarts): its result is dropped, never
# committed into a world it was not gathered from; the next visit plans again.
_build_cancels = []


def register_build_cancel(fn):
    _build_cancels.append(fn)


def _cancel_builds(label):
    for fn in _build_cancels:
        try:
            fn(label)
        except Exception as exc:
            print(f"[world_manager] {label}: a build cancel failed: {exc}")


class _BgMarker:
    __slots__ = ("kind", "name", "_token", "_nested")

    def __init__(self, kind, name):
        self.kind = kind
        self.name = name
        self._token = None
        self._nested = False

    def __enter__(self):
        if self.kind == "write" and getattr(_bg_tls, "writing", 0) > 0:
            # Already inside a registered write section on this thread: pass
            # straight through. Waiting at the gate here would deadlock — the
            # quiesce is waiting for the OUTER section, which is waiting for us.
            _bg_tls.writing += 1
            self._nested = True
            return True
        with _bg_cv:
            if self.kind == "write" and _bg_gate[0] == "hold":
                end = time.monotonic() + HOLD_GATE_WAIT_S
                while _bg_gate[0] == "hold" and time.monotonic() < end:
                    _bg_cv.wait(timeout=0.25)
                if _bg_gate[0] == "hold":
                    print(f"[world_manager] write '{self.name}' waited "
                          f"{HOLD_GATE_WAIT_S:.0f}s on a save and is going ahead")
            if _bg_gate[0] == "stop":
                if self.name not in _bg_refused:
                    _bg_refused.add(self.name)
                    print(f"[world_manager] {self.kind} '{self.name}' refused: "
                          f"the realm is closing")
                return False
            _bg_seq[0] += 1
            self._token = _bg_seq[0]
            _bg_running[self._token] = (self.kind, self.name, time.monotonic())
        if self.kind == "write":
            _bg_tls.writing = 1
        return True

    def __exit__(self, *exc):
        if self._nested:
            _bg_tls.writing -= 1
        elif self._token is not None:
            if self.kind == "write":
                _bg_tls.writing = 0
            with _bg_cv:
                _bg_running.pop(self._token, None)
                _bg_cv.notify_all()
        return False


def writing(name):
    """Mark a DB WRITE SECTION (short, no LLM call inside)."""
    return _BgMarker("write", name)


def background_job(name):
    """Mark a whole background job (LLM-bound; it writes when its model answers)."""
    return _BgMarker("job", name)


def job(name):
    """Decorator form of background_job. The wrapped function is SKIPPED
    (returns None) once the realm is closing — a job that has not started has
    nothing to lose, and one started into a shutdown would only race the close."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            with background_job(name) as ok:
                if not ok:
                    return None
                return fn(*a, **kw)
        return wrapper
    return deco


def _describe(running):
    now = time.monotonic()
    return [f"{n} ({now - t:.1f}s)" for _k, n, t in running]


def _wait_background(kind, deadline):
    """Wait until no `kind` marker is in flight or `deadline` (monotonic)
    passes. Returns (idle, [what is still running])."""
    with _bg_cv:
        while True:
            running = [r for r in _bg_running.values() if r[0] == kind]
            if not running:
                return True, []
            left = deadline - time.monotonic()
            if left <= 0:
                return False, _describe(running)
            _bg_cv.wait(timeout=min(left, 0.25))


def live_conn(fallback=None):
    """The CURRENT Kuzu connection. A background job that captured `conn` before
    a model call (or before a long wait) must re-read it after: a save's or the
    world fold's reopen swaps the handle and closes the old one (belt and braces
    beside the fold's own deferral while a job marker is open)."""
    try:
        if get_handles is not None:
            _db, _conn = get_handles()
            if _conn is not None:
                return _conn
    except Exception:
        pass
    return fallback


def background_running():
    """Descriptions of every marker in flight (diagnostics, tests)."""
    with _bg_cv:
        out = _describe(list(_bg_running.values()))
    est = sys.modules.get("db.estate")
    if est is not None and callable(getattr(est, "busy", None)) and est.busy():
        out.append("estate planning")
    return out


def hold_background(write_timeout=8.0, job_grace=3.0):
    """A SAVE is about to close the connection: close the gate to new write
    sections and wait out the ones in flight.

    Returns {"writers_idle": bool, "writers": [...], "jobs": [...]}. When
    writers_idle is False a DB write is still in progress and the caller MUST
    NOT close the connection. `jobs` is informational (LLM-bound work that was
    still running after the grace; it writes later, to the reopened handle).
    Always pair with release_background() in a finally."""
    with _bg_cv:
        _bg_gate[0] = "hold"
    _cancel_builds("save")
    w_ok, w_left = _wait_background("write", time.monotonic() + write_timeout)
    j_left = []
    if w_ok:
        _j_ok, j_left = _wait_background("job", time.monotonic() + job_grace)
    return {"writers_idle": w_ok, "writers": w_left, "jobs": j_left}


def release_background():
    with _bg_cv:
        _bg_gate[0] = None
        _bg_refused.clear()
        _bg_cv.notify_all()


EXIT_QUIESCE_S = 7.0      # drain + job grace, before the two short floors below


def quiesce_for_exit(label, budget=EXIT_QUIESCE_S):
    """Bounded, best-effort: stop the world's writers before the DB is closed.

    Order matters. (1) maintenance: no new HTTP work; drain what is in flight.
    (2) Give LLM-bound jobs the rest of the budget to FINISH — with the gate
    still open they can write their results, which is the point of waiting.
    (3) Close the gate ("stop"): from here a write section is refused, so
    nothing new starts. (4) Wait (short floor) for sections already inside.
    (5) Take each registered writer lock (floor 1 s each). Total <= ~10 s;
    anything still running is LOGGED and the close goes ahead — a stuck writer
    must never be able to hold a quit forever."""
    t0 = time.monotonic()
    deadline = t0 + budget
    notes = []
    _closing.set()
    maintenance.set()
    _cancel_builds(label)
    if not wait_for_drain(target=0, timeout=min(5.0, budget)):
        notes.append(f"{inflight_count()} request(s) in flight")
    _j_ok, j_left = _wait_background("job", deadline)
    notes += [f"job {x}" for x in j_left]
    with _bg_cv:
        _bg_gate[0] = "stop"
    _w_ok, w_left = _wait_background("write", max(deadline, time.monotonic() + 2.0))
    notes += [f"WRITE {x}" for x in w_left]
    for name, lock in _writer_locks:
        try:
            got = lock.acquire(timeout=1.0)
        except Exception:
            got = True
        if not got:
            notes.append(f"{name} lock still held (a build is writing)")
    _cancel_builds(label)
    elapsed = time.monotonic() - t0
    if notes:
        print(f"[world_manager] {label}: after {elapsed:.1f}s still running: "
              f"{'; '.join(notes)} - closing anyway", flush=True)
    else:
        print(f"[world_manager] {label}: writers quiet after {elapsed:.1f}s", flush=True)
    return notes


def checkpoint_now(label=""):
    """Fold the WAL into world.kuzu with an explicit CHECKPOINT, so a failure to
    do so is visible (the close that follows would try anyway, silently)."""
    if get_handles is None:
        return False
    try:
        _db, _conn = get_handles()
        _conn.execute("CHECKPOINT")
        return True
    except Exception as exc:
        print(f"[world_manager] {label} CHECKPOINT failed ({exc}); "
              f"the close will fold the wal")
        return False


# ---------------------------------------------------------------------------
# small file helpers
# ---------------------------------------------------------------------------

def write_json_atomic(path, data):
    # Unique tmp per write: concurrent writers must never share a tmp file
    # (Windows os.replace throws WinError 32 when they do). Retries cover
    # transient destination locks (antivirus, a concurrent replace).
    tmp = f"{path}.{uuid.uuid4().hex[:6]}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    os.replace(tmp, path)


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


_COPY_CHUNK = 8 * 1024 * 1024


def copy_file_durable(src, dst):
    """Copy src to dst and make the bytes DURABLE before returning: flush, then
    fsync. Raises if the copy is short. A world file is the player's save — a
    copy that merely reached the OS cache is not one a power cut cannot take.

    Callers copy to a TEMP name and os.replace it into place; this function
    never writes a name that anything else reads. (shutil.copy2 into a locked
    or dying destination leaves a truncated file at the final name — it was
    seen leaving a 0-byte `copy` when Windows refused the open source.)"""
    want = os.path.getsize(src)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            buf = fi.read(_COPY_CHUNK)
            if not buf:
                break
            fo.write(buf)
        fo.flush()
        os.fsync(fo.fileno())
    got = os.path.getsize(dst)
    if got != want:
        raise OSError(f"short copy {src} -> {dst}: {got} of {want} bytes")


# The read-only child that proves a database file is whole. It runs in ANOTHER
# process for the same reason main's damage scan does: a damaged Kuzu column is
# an access violation, not an exception, and nothing in-process can catch that.
# It prints the node-table row counts BEFORE the full scan, so a crash in the
# scan still leaves "it opened and counted" on record (opens fine, scan unsafe).
_VERIFY_SRC = r'''
import json, sys
import kuzu
db = kuzu.Database(sys.argv[1], read_only=True)
conn = kuzu.Connection(db)
def rows(q):
    r = conn.execute(q)
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out
counts = {}
for row in rows("CALL show_tables() RETURN *"):
    if str(row[2]).upper() == "NODE":
        counts[row[1]] = rows("MATCH (n:`%s`) RETURN count(n)" % row[1])[0][0]
game = None
try:
    g = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if g:
        game = [str(g[0][0]), g[0][1]]
except Exception:
    pass
print("COUNTS " + json.dumps({"counts": counts, "game": game}), flush=True)
scanned = {}
for table in ("LocationNode", "Character"):
    if table not in counts:
        continue
    r = conn.execute("MATCH (n:%s) RETURN n" % table)
    n = 0
    while r.has_next():
        r.get_next()
        n += 1
    scanned[table] = n
print("SCAN " + json.dumps(scanned), flush=True)
'''


def verify_db(db_path, timeout=120.0):
    """Open `db_path` READ-ONLY in a child process, count every node table and
    full-scan LocationNode and Character. (A read-only open replays a WAL
    sitting beside the file in memory and never truncates it.)

    Returns {"ok": True|False|None, "scan_clean": True|False|None, "counts":
    {table: n}|None, "game": [date, minute]|None, "detail": str}.
      ok True    the file opened and every node table counted
      ok False   the file would not open / count: it is NOT a usable database
      ok None    the verifier itself could not run (spawn failure, timeout, no
                 kuzu in the child): says nothing about the file
      scan_clean False  it opened but the full scan crashed or its row counts
                 disagree with count(): readable, but damaged
    """
    out = {"ok": None, "scan_clean": None, "counts": None, "game": None, "detail": ""}
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _VERIFY_SRC, db_path],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        out["detail"] = f"verifier could not run: {exc}"
        return out
    stdout = proc.stdout or ""
    err = (proc.stderr or "").strip()
    counts_line = next((l for l in stdout.splitlines() if l.startswith("COUNTS ")), None)
    scan_line = next((l for l in stdout.splitlines() if l.startswith("SCAN ")), None)
    if counts_line is None:
        tail = err.splitlines()[-1] if err else f"exit {proc.returncode}"
        if "ModuleNotFoundError" in err or "ImportError" in err:
            out["detail"] = f"verifier has no kuzu: {tail}"
            return out
        out["ok"] = False
        out["detail"] = f"would not open read-only: {tail}"
        return out
    try:
        body = json.loads(counts_line[len("COUNTS "):])
        out["counts"] = body.get("counts") or {}
        out["game"] = body.get("game")
        out["ok"] = True
        scanned = json.loads(scan_line[len("SCAN "):]) if scan_line else None
    except Exception as exc:
        out["ok"] = False
        out["detail"] = f"verifier output unreadable: {exc}"
        return out
    if proc.returncode == 0 and scanned is not None and all(
            scanned.get(t) == out["counts"].get(t) for t in scanned):
        out["scan_clean"] = True
    else:
        out["scan_clean"] = False
        out["detail"] = (f"opened and counted, but the full scan "
                         f"{'crashed (exit %s)' % proc.returncode if proc.returncode else 'disagrees with the counts'}")
    return out


# ---------------------------------------------------------------------------
# active pointer
# ---------------------------------------------------------------------------

def write_active_pointer(world_id, pending_op=None):
    os.makedirs(world_paths.WORLDS_DIR, exist_ok=True)
    write_json_atomic(world_paths.ACTIVE_WORLD_FILE,
                      {"world_id": world_id, "pending_op": pending_op})


def set_pending_op(op):
    data = world_paths.read_active_pointer() or {"world_id": None}
    data["pending_op"] = op
    write_json_atomic(world_paths.ACTIVE_WORLD_FILE, data)


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------

def read_meta(world_id):
    return _read_json(world_paths.meta_path(world_id))


def write_meta(world_id, meta):
    write_json_atomic(world_paths.meta_path(world_id), meta)


_meta_lock = threading.Lock()


def update_meta(world_id, **patch):
    with _meta_lock:
        meta = read_meta(world_id) or {"id": world_id}
        meta.update(patch)
        write_meta(world_id, meta)
        return meta


def list_worlds():
    """All worlds with a readable meta.json, most recently played first."""
    worlds = []
    if not os.path.isdir(world_paths.WORLDS_DIR):
        return worlds
    for name in os.listdir(world_paths.WORLDS_DIR):
        wd = os.path.join(world_paths.WORLDS_DIR, name)
        if not os.path.isdir(wd):
            continue
        meta = _read_json(os.path.join(wd, "meta.json"))
        if not meta:
            continue
        meta.setdefault("id", name)
        worlds.append(meta)
    worlds.sort(key=lambda m: m.get("last_played") or m.get("created_at") or "", reverse=True)
    return worlds


def new_world_meta(world_id, name, wizard_params=None, status="generating"):
    return {
        "id": world_id,
        "name": name,
        "created_at": _now_iso(),
        "last_played": None,
        "status": status,
        "schema_version": SCHEMA_VERSION,
        "app_version": APP_VERSION,
        "wizard_params": wizard_params,
        "country_style": (wizard_params or {}).get("player", {}).get("country_style", "default"),
    }


# ---------------------------------------------------------------------------
# legacy migration — runs once, at boot, before any DB is opened
# ---------------------------------------------------------------------------

_GENERATED_RASTERS = (
    "heightmap.bin", "colormap.png",
    "local_heightmap.bin", "local_colormap.png", "local_meta.json",
)


def ensure_migrated():
    """
    First boot after the worlds feature lands: adopt the single legacy world
    (backend/db/kuzu_data + repo assets) as worlds/legacy/.

    Idempotent — every step is guarded, so a migration that failed halfway
    (e.g. a file was still locked) resumes on the next boot. Never raises:
    on failure everything not yet moved stays where it was and the process
    continues in legacy single-world mode (world_paths falls back).
    """
    if os.path.exists(world_paths.ACTIVE_WORLD_FILE):
        return
    try:
        _migrate_legacy()
    except Exception as e:
        print(f"[world_manager] Legacy migration failed, staying in legacy mode: {e}")


def _migrate_legacy():
    legacy_db = world_paths.LEGACY_DB_FILE
    os.makedirs(world_paths.WORLDS_DIR, exist_ok=True)

    world_id = "legacy"
    wd = os.path.join(world_paths.WORLDS_DIR, world_id)
    migrated_db = os.path.join(wd, world_paths.DB_FILENAME)

    if not os.path.exists(legacy_db) and not os.path.exists(migrated_db):
        # Fresh install: no world yet, start screen will offer New Game only.
        write_active_pointer(None)
        print("[world_manager] Fresh install: no legacy world to migrate.")
        return

    assets_dst = os.path.join(wd, "assets")
    os.makedirs(assets_dst, exist_ok=True)

    # The DB file (or directory, for pre-single-file Kuzu) + WAL. os.rename on
    # the same volume is instant; it also fails loudly if another process
    # still holds the DB open, which aborts the migration safely (and this
    # function reruns from the top on the next boot).
    if os.path.exists(legacy_db):
        os.rename(legacy_db, migrated_db)
    if os.path.exists(legacy_db + ".wal"):
        os.rename(legacy_db + ".wal", migrated_db + ".wal")

    # Generated overworld rasters + the multi-GB tier3 cache move into the
    # world; static art that ships with the repo stays in assets/.
    static_assets = world_paths.STATIC_ASSETS_DIR
    tier3_src = os.path.join(static_assets, "tier3")
    if os.path.isdir(tier3_src):
        os.rename(tier3_src, os.path.join(assets_dst, "tier3"))
    for fname in _GENERATED_RASTERS:
        src = os.path.join(static_assets, fname)
        if os.path.exists(src):
            os.rename(src, os.path.join(assets_dst, fname))

    legacy_dump = os.path.join(world_paths.BACKEND_DIR, "db", "realm_dump.json")
    if os.path.exists(legacy_dump):
        os.rename(legacy_dump, os.path.join(wd, "realm_dump.json"))

    if read_meta(world_id) is None:
        meta = new_world_meta(world_id, "Legacy World", wizard_params=None, status="ready")
        meta["last_played"] = _now_iso()
        write_meta(world_id, meta)
    write_active_pointer(world_id)
    print(f"[world_manager] Migrated legacy world -> worlds/{world_id}")


# ---------------------------------------------------------------------------
# pending ops — applied at boot, before any DB is opened
# ---------------------------------------------------------------------------

# A restore that cannot finish is retried on the next boot rather than dropped:
# the usual cause is a dying process still holding the old world's files, and
# the next boot is exactly when that lock is gone. Bounded so a genuinely
# broken slot (deleted, unreadable) cannot wedge the game in a restart loop.
PENDING_OP_MAX_ATTEMPTS = 3


def apply_pending_ops():
    pointer = world_paths.read_active_pointer()
    if not pointer or not pointer.get("pending_op"):
        return
    op = pointer["pending_op"]
    attempt = int(op.get("attempts") or 0) + 1
    done = True
    try:
        if op.get("op") == "restore":
            _apply_restore(op["world_id"], op["slot"])
            print(f"[world_manager] Applied pending restore: {op['world_id']}/{op['slot']}")
        else:
            print(f"[world_manager] Unknown pending_op {op!r}, ignoring.")
    except SlotDamaged as e:
        # Raised at STAGE, before anything at a live name changed: the live
        # world is whole, and no retry can make a damaged slot sound.
        print(f"[world_manager] Pending restore refused: {e}")
    except Exception as e:
        # A HALF-FINISHED RESTORE IS RETRIED, NOT ACCEPTED. _apply_restore is
        # ordered so that no crash point pairs a wal with a database that is not
        # its own (see its docstring) — but the states it can stop in are the
        # old world at its last checkpoint or the snapshot short of its wal
        # tail, neither of which is what the player asked for. Keeping the op
        # means the next boot finishes the job.
        done = attempt >= PENDING_OP_MAX_ATTEMPTS
        print(f"[world_manager] Pending op failed (attempt {attempt}/"
              f"{PENDING_OP_MAX_ATTEMPTS}): {e}")
        if done:
            print("[world_manager] Giving up on the pending op — the world may "
                  "be half-restored. Load the save again.")
        else:
            print("[world_manager] It will be retried on the next boot.")
    finally:
        if done:
            pointer["pending_op"] = None
        else:
            op["attempts"] = attempt
            pointer["pending_op"] = op
        write_json_atomic(world_paths.ACTIVE_WORLD_FILE, pointer)


def _retrying(fn, what, attempts=6, delay=0.5):
    """Run a file op that a dying process may still be blocking.

    Windows holds a file until the LAST handle on it closes, so a restart that
    overlaps a zombie uvicorn (or a llama child that inherited the handle) sees
    PermissionError for a beat and then succeeds. Everything else raises at
    once — a missing slot is not going to appear on the fourth try.
    """
    for i in range(attempts):
        try:
            return fn()
        except PermissionError as e:
            if i == attempts - 1:
                raise RuntimeError(
                    f"{what}: still locked after {attempts} attempts "
                    f"({delay * attempts:.1f}s) — is another copy of the game "
                    f"still running? ({e})") from e
            time.sleep(delay)


def _remove_if_exists(path, what):
    if os.path.exists(path):
        _retrying(lambda: os.remove(path), what)


def slot_problem(world_id, slot_id):
    """Why this save slot cannot be restored, as (exception class, message), or
    None when it can. Checked when a restore is REQUESTED (so the server is not
    restarted into an op that cannot succeed) and again when it is applied.

    A slot saved by this code records its database's size; a mismatch is a torn
    copy (killed mid-save, or a disk that lost the tail). Older slots carry no
    size and are taken on trust, as they always were."""
    slot_dir = os.path.join(world_paths.saves_dir(world_id), slot_id)
    if not os.path.isdir(slot_dir):
        return FileNotFoundError, f"Save slot missing: {slot_dir}"
    slot_db = os.path.join(slot_dir, world_paths.DB_FILENAME)
    if not os.path.exists(slot_db):
        return FileNotFoundError, f"Save slot has no database: {slot_db}"
    want = (_read_json(os.path.join(slot_dir, "meta.json")) or {}).get("db_bytes")
    if want is not None and os.path.getsize(slot_db) != int(want):
        return RuntimeError, (
            f"Save slot {slot_id} is torn: its database is "
            f"{os.path.getsize(slot_db)} bytes, the save recorded {want}. "
            f"Refusing to restore it; the live world is untouched.")
    return None


class SlotDamaged(RuntimeError):
    """The slot's database is DAMAGED (the scan crashes, or rows hold another
    row's data). Final: retrying a restore of it can never succeed."""


def slot_damage(db_path):
    """Why the database at `db_path` must not be restored, or None when it may.

    A DAMAGED SLOT IS NEVER LAID DOWN (user, 2026-11-03). It used to be
    restored "as asked" with a warning in the log: the herlote 20-09 slot
    crashed its scan on LocationNode, was copied over a CLEAN live world, and
    the game then died on the first join read and had to be restarted, with the
    good world gone. The boot doctor's own scanner (db/damage_scan.py) gives the
    verdict, so the restore and the boot can never disagree about a file. A scan
    that could not run ("skipped") says nothing about the file: not refused."""
    from db import damage_scan
    v = damage_scan.scan_world(db_path)
    if v["kind"] in ("crash", "scrambled"):
        print(f"[world_manager] slot scan {v['kind']}: {v.get('note', '')} ({db_path})")
        return ("This save is damaged and would crash the game if loaded, so it "
                "cannot be restored. Your current world is untouched.")
    return None


def _apply_restore(world_id, slot_id):
    """
    Lay a snapshot's database down over the live world, ATOMICALLY. Only ever
    called while no process holds the DB (fresh boot for the active world; any
    time for an inactive one).

    THE WAL IS PART OF THE DATABASE, NOT A CACHE, AND KUZU NEVER CHECKS THAT IT
    BELONGS TO THE FILE BESIDE IT. Proven 2026-10-05 on 0.11.3: a WAL written
    for database A, copied next to a different database B, is replayed onto B
    without a murmur (B opened, plus A's rows). So the one thing this function
    must guarantee is that no crash point leaves a WAL beside a database that
    is not its own — that is how a world gets corrupted. Kuzu only folds the
    WAL into the .kuzu on a clean close, so a hard-killed game leaves its whole
    last session in the WAL, and laying a snapshot down without clearing it
    restores nothing (the replay puts the old session back on top).

    THE ORDER, AND WHY EACH CRASH POINT IS SAFE:

      STAGE   copy the slot's database to `world.kuzu.restore.tmp` in the SAME
              directory, flush, fsync, size-check it, and open it read-only in
              a child to prove it is a database. The slot's own wal, if it has
              one, is staged the same way. NOTHING at a live name has changed,
              so a crash here leaves the pre-restore pair (live .kuzu + live
              .wal) exactly as it was; the next boot retries.

      COMMIT  1. delete the live .wal (and any .shadow — the debris of a
                 checkpoint that died mid-way; it too belongs to one file)
              2. os.replace(tmp -> world.kuzu)   atomic: the live name is the
                 whole old file or the whole new one, never a half copy
              3. os.replace(tmp wal -> world.kuzu.wal), only if the slot had one

              The live WAL is removed BEFORE the replace and the slot's WAL is
              laid down AFTER it, so the two never coexist with the wrong file:
                after 1, before 2   old .kuzu, no wal: the pre-restore world at
                                    its last checkpoint — consistent, merely
                                    missing the unfolded tail; retried
                after 2, before 3   new .kuzu, no wal: the snapshot at ITS
                                    checkpoint (only a slot that carried a WAL
                                    is short by that tail); retried
                after 3             the snapshot, complete
              There is no instant at which the new file stands beside the old
              session's WAL, or the old file beside the slot's. (NTFS journals
              the delete and the rename in order; Windows has no directory
              fsync to ask for.)

    The pending op stays in active_world.json until this function RETURNS, so
    every one of those states is finished by the next boot, never left as the
    answer. A failure in either half raises.
    """
    problem = slot_problem(world_id, slot_id)
    if problem:
        raise problem[0](problem[1])

    slot_dir = os.path.join(world_paths.saves_dir(world_id), slot_id)
    live_db = world_paths.db_file(world_id)
    slot_db = os.path.join(slot_dir, world_paths.DB_FILENAME)
    live_wal = live_db + ".wal"
    live_shadow = live_db + ".shadow"
    slot_wal = slot_db + ".wal"
    tmp_db = live_db + ".restore.tmp"
    tmp_wal = live_wal + ".restore.tmp"
    has_slot_wal = os.path.exists(slot_wal) and os.path.getsize(slot_wal) > 0

    # Debris of an earlier restore that was killed mid-copy.
    for stale in (tmp_db, tmp_wal):
        _remove_if_exists(stale, f"clearing leftover {stale}")

    try:
        # ---- STAGE ---------------------------------------------------------
        _retrying(lambda: copy_file_durable(slot_db, tmp_db),
                  f"staging {slot_db} -> {tmp_db}")
        if has_slot_wal:
            _retrying(lambda: copy_file_durable(slot_wal, tmp_wal),
                      f"staging {slot_wal} -> {tmp_wal}")
        check = verify_db(tmp_db)
        if check["ok"] is False:
            raise RuntimeError(
                f"Save slot {slot_id}'s database is not usable ({check['detail']}). "
                f"Refusing to restore it; the live world is untouched.")
        if check["ok"] is None:
            print(f"[world_manager] restore: could not verify the staged copy "
                  f"({check['detail']}); going ahead on the size check alone")
        elif check["scan_clean"] is False:
            raise SlotDamaged(
                f"This save is damaged ({check['detail']}) and would crash the game "
                f"if loaded. Refusing to restore it; the live world is untouched.")
        # The request route already refused a damaged slot; this is the
        # backstop for a pending op queued before that check existed, and the
        # content check verify_db does not make (a scrambled column reads clean).
        damaged = slot_damage(tmp_db)
        if damaged:
            raise SlotDamaged(damaged)

        # ---- COMMIT (the order is the whole point; see the docstring) ------
        _remove_if_exists(live_wal, f"clearing stale wal {live_wal}")
        _remove_if_exists(live_shadow, f"clearing stale shadow {live_shadow}")
        _retrying(lambda: os.replace(tmp_db, live_db),
                  f"restoring {slot_db} -> {live_db}")
        if has_slot_wal:
            _retrying(lambda: os.replace(tmp_wal, live_wal),
                      f"restoring {slot_wal} -> {live_wal}")
    finally:
        for leftover in (tmp_db, tmp_wal):
            try:
                if os.path.exists(leftover):
                    os.remove(leftover)
            except OSError:
                pass   # the next restore clears it; it is not a name Kuzu reads

    # Nothing may be left of the old session. Cheap, and it turns a silent
    # half-restore into a loud, retryable failure.
    if not has_slot_wal and os.path.exists(live_wal):
        raise RuntimeError(
            f"Restore left a stale wal behind ({live_wal}) — the snapshot "
            f"would be overwritten by the previous session on open.")

    # A snapshot taken before the world was brought up to the romance floor
    # carries no stamp: drop the world's own, so the next boot brings it up.
    try:
        slot_meta = _read_json(os.path.join(slot_dir, "meta.json")) or {}
        if slot_meta.get("age_floor") != AGE_FLOOR:
            update_meta(world_id, age_floor=None)
    except Exception as exc:
        print(f"[world_manager] restore: could not clear the age-floor stamp: {exc}")

    # tier3 JSONs (layouts + castle plans) are roster-shaped: replace the live
    # set with the snapshot's. Rasters are deterministic per settlement seed
    # and are not snapshotted. Each file lands by temp + replace, so a kill
    # leaves whole files only (and the op is retried, finishing the set).
    tier3_live = world_paths.tier3_dir(world_id)
    tier3_slot = os.path.join(slot_dir, "tier3_json")
    slot_files = set(os.listdir(tier3_slot)) if os.path.isdir(tier3_slot) else set()
    if slot_files:
        os.makedirs(tier3_live, exist_ok=True)
    for f in sorted(slot_files, key=lambda n: (n.endswith(".json"), n)):
        dst = os.path.join(tier3_live, f)
        tmp = dst + ".restore.tmp"
        copy_file_durable(os.path.join(tier3_slot, f), tmp)
        os.replace(tmp, dst)
    for f in [p for g in ("*.json", "est_*_heightmap.bin", "est_*.failed") for p in glob.glob(os.path.join(tier3_live, g))]:
        if os.path.basename(f) not in slot_files:
            os.remove(f)


# ---------------------------------------------------------------------------
# restart protocol
# ---------------------------------------------------------------------------

def register_pre_exit(fn):
    _pre_exit_callbacks.append(fn)


def is_closing():
    """True once a quit (or a restart) has begun closing the realm: nothing
    new may start - in particular no fresh model launch (main's boot ladder)."""
    return _closing.is_set() or _bg_gate[0] == "stop"


def register_final_exit(fn):
    _final_exit_callbacks.append(fn)


# The one function that stops whatever model server this process holds or
# shares on :8080 (main.py registers it). Only a PROVIDER-change restart runs
# it (schedule_restart(stop_model=True)); a world switch leaves the model up.
_model_stop = [None]


def register_model_stop(fn):
    _model_stop[0] = fn


def register_exit_settle(fn):
    """Register a callback that SETTLES live, memory-only state against the DB
    as the realm closes (a quit or a restart - never a named save, where the
    game goes on). Run right after the writers are quiet and BEFORE the
    pre-save hooks, the checkpoint and the DB close, so what it writes is
    folded in. It must be DB bookkeeping only: no model call, nothing slow
    (the exit budget is ~10 s). The live background scene registers here
    (npc_scene.close_for_exit): a date quit mid-scene is otherwise lost and
    its arc re-runs the same date number after the reload."""
    _exit_settle_callbacks.append(fn)


def run_exit_settle(label):
    """Run every exit-settle callback; a failure is logged, never fatal."""
    for fn in _exit_settle_callbacks:
        t0 = time.monotonic()
        try:
            fn()
        except Exception as e:
            print(f"[world_manager] {label}: exit-settle callback failed: {e}",
                  flush=True)
        took = time.monotonic() - t0
        if took > 2.0:
            print(f"[world_manager] {label}: an exit-settle callback took "
                  f"{took:.1f}s", flush=True)
    # os._exit follows and skips stdio's flush: without this the settle's own
    # log lines ([scene]/[romance]) die in the buffer, and the log is the
    # session's only record of what the quit settled.
    try:
        sys.stdout.flush()
    except Exception:
        pass


def register_pre_save(fn):
    """Register a callback that flushes volatile state to the DB.

    Called BEFORE a snapshot-save copies the DB files and BEFORE a quit
    closes the connection, so the written data is captured by both paths.
    """
    _pre_save_callbacks.append(fn)


def run_pre_save_hooks():
    """Run every registered pre-save callback.  Called from worlds_api
    (snapshot save) and from schedule_shutdown (quit)."""
    for fn in _pre_save_callbacks:
        try:
            fn()
        except Exception as e:
            print(f"[world_manager] pre-save callback failed: {e}")


def schedule_shutdown(delay=0.35, kill_client_port=None):
    """Quit for real: drain, fold the wal in, stop the children, exit.

    THIS IS THE ONLY HONEST WAY OUT. Killing the server (Stop Game.bat's
    Stop-Process -Force, the task manager, closing the console window) is
    TerminateProcess on Windows, which runs no atexit and no finally — Kuzu
    never closes, so the session stays in world.kuzu.wal and the .kuzu file it
    belongs to is never written. The world survives that (the wal is replayed
    on the next open) but it is the state a restore then has to clear out from
    under itself, and an unfolded wal grows for the life of the world.

    Exits 0, which serve.py does not relaunch — unlike RESTART_EXIT_CODE.

    The close is preceded by a BOUNDED quiesce (quiesce_for_exit, <= ~10 s):
    new background writes are refused, the writers already in flight are waited
    for, and whatever is still running after that is logged, never waited on
    forever. The wal is then folded with an explicit CHECKPOINT before the
    connection closes.
    """
    def _go():
        time.sleep(delay)
        quiesce_for_exit("quit")
        # Settle the live background scene's bookkeeping (a date quit mid-scene)
        # while the connection is still open.
        run_exit_settle("quit")
        # Flush volatile state to the DB while the connection is still open.
        run_pre_save_hooks()
        checkpoint_now("quit")
        # The world first: this is the one that matters.
        for fn in _pre_exit_callbacks:
            try:
                fn()
            except Exception as e:
                print(f"[world_manager] pre-exit callback failed: {e}")
        for fn in _final_exit_callbacks:
            try:
                fn()
            except Exception as e:
                print(f"[world_manager] final-exit callback failed: {e}")
        if kill_client_port:
            _kill_listener_detached(kill_client_port)
        print("[world_manager] The realm sleeps.")
        os._exit(0)

    threading.Thread(target=_go, daemon=True, name="world-shutdown").start()


def _kill_listener_detached(port):
    """Hand the client's dev server its notice from a process that outlives us.

    We cannot wait for it — we are about to exit — so this is fire-and-forget:
    a detached PowerShell that pauses long enough for the browser to have gone,
    then closes whatever still holds the port. Best effort by design; a stray
    vite costs a port, and the launcher clears 5173 on the way in anyway.
    """
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
             f"Start-Sleep -Seconds 3; "
             f"Get-NetTCPConnection -LocalPort {int(port)} -State Listen "
             f"-ErrorAction SilentlyContinue | "
             f"Select-Object -ExpandProperty OwningProcess -Unique | "
             f"ForEach-Object {{ Stop-Process -Id $_ -Force "
             f"-ErrorAction SilentlyContinue }}"],
            # CREATE_NO_WINDOW ALONE. Combining it with DETACHED_PROCESS is a
            # contradiction on Windows -- one asks for a hidden console, the
            # other for no console at all -- and CreateProcess rejects the
            # pair, so the kill never ran and vite outlived the quit. A child
            # already survives its parent here without being detached.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True)
    except Exception as e:
        print(f"[world_manager] could not schedule the client's close: {e}")


def schedule_restart(delay=0.5, stop_model=False):
    """
    Exit with RESTART_EXIT_CODE shortly after the current response flushes.
    serve.py relaunches the server, which then reads the (new) active pointer
    and applies any pending ops. os._exit skips atexit so the llama-server
    child survives. The close is quiesced exactly as a quit's is: this is the
    path a restore and a world switch leave by, and it closed the DB under
    background writers just the same.

    stop_model=True is a PROVIDER change (local / Claude / NanoGPT): the model
    server on :8080 belongs to the OLD provider and the next process would
    adopt it (a cloud bridge keeps spending credit; a local server answers
    for free), so it is stopped first. A world switch leaves it up, as ever.
    """
    def _go():
        time.sleep(delay)
        quiesce_for_exit("restart")
        run_exit_settle("restart")
        # Volatile state (scene company, sightings snapshots) is flushed to the
        # DB by the pre-save hooks. The restart path skipped them, so every
        # world switch dropped it; the quit path runs them (schedule_shutdown).
        try:
            run_pre_save_hooks()
        except Exception as e:
            print(f"[world_manager] pre-save hooks failed on restart: {e}")
        checkpoint_now("restart")
        for fn in _pre_exit_callbacks:
            try:
                fn()
            except Exception as e:
                print(f"[world_manager] pre-exit callback failed: {e}")
        if stop_model and _model_stop[0]:
            try:
                _model_stop[0]()
            except Exception as e:
                print(f"[world_manager] model stop failed: {e}")
        os._exit(RESTART_EXIT_CODE)

    threading.Thread(target=_go, daemon=True, name="world-restart").start()
