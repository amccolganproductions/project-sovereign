"""Reusable headless HTTP scenario-test harness for Project Sovereign.

Lifts the shared boot, health-poll, HTTP, pulse-driving, and clean shutdown
boilerplate from the live smoke tests into a reusable context manager.

Key guarantees & invariants:
  1. Boot via python -m uvicorn on main checkout's venv python (never PATH python).
  2. Strict port safety: never port 8000 (the live game); free_port() dynamically
     assigns an ephemeral port and asserts != 8000 even when explicitly passed.
  3. Probe lever: SOVEREIGN_PROBE=1 in the environment whenever probe=True so
     IdlePulseRequest.nudge_cid is honoured (avoiding silent roster fallback).
  4. Pacing: pulse() exposes gap_s (default 5.2s): above the server-side
     PULSE_MIN_GAP_S throttle (1.5s since the conductor) and long enough for the
     pipeline's one background job (a decision, a scene line) to answer between
     two pulses, so each pulse applies the last job and starts the next.
  5. Clean shutdown: shutdown() issues POST /api/quit ({"client_port": null})
     to allow the backend to drain in-flight requests, run pre-exit callbacks,
     flush/close Kuzu safely, and avoid stranding WAL state. TerminateProcess
     is strictly a last resort with a loud warning.
  6. Crash / restart safety: exits with code 42 (RESTART_EXIT_CODE) fail loudly
     instead of hanging or relaunching.
  7. Rich evidence: captures stdout/stderr to <world_dir>/backend.log and exposes
     via log_text().
  8. LLM readiness: wait_llama() polls http://127.0.0.1:8080/v1/models to verify
     weights are loaded before tests begin (no-op when no_llm=True).
  9. Cypher staging: stage_cypher() directly executes statements against world.kuzu
     before boot, ensuring connection/db handles are closed before uvicorn opens them.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

import kuzu


def _normalize_windows_path(p: Optional[str]) -> Optional[str]:
    """Convert MSYS /c/foo paths to C:\\foo.

    Kuzu native binary rejects POSIX/MSYS path syntax on Windows with
    opaque file-not-found / invalid drive errors.
    """
    if not p:
        return p
    p = str(p).strip()
    m = re.match(r"^/([a-zA-Z])(/.*)?$", p)
    if m:
        drive = m.group(1).upper()
        rest = (m.group(2) or "").replace("/", "\\")
        p = f"{drive}:{rest}"
    return os.path.normpath(p)


def find_main_checkout(start_dir: Optional[str] = None) -> str:
    """Locate the main git checkout root via git rev-parse --git-common-dir.

    Handles the critical git rev-parse relative-path trap:
    From a WORKTREE git returns an absolute path. From the MAIN checkout git
    returns a RELATIVE path relative to the directory git ran in (module_dir),
    NOT to os.getcwd(). Calling os.path.abspath() on it directly resolves against
    the wrong base and silently lands one directory level too high. Joining
    against module_dir first is required.
    """
    module_dir = os.path.dirname(os.path.abspath(__file__)) if start_dir is None else os.path.abspath(start_dir)
    try:
        raw = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=module_dir,
            text=True,
            stderr=subprocess.DEVNULL
        ).strip()
        common = raw if os.path.isabs(raw) else os.path.join(module_dir, raw)
        common = os.path.abspath(common)
        if os.path.basename(common) == ".git":
            return os.path.dirname(common)
        return common
    except Exception:
        # Fallback if git is unavailable: assume two levels up from backend/db
        return os.path.abspath(os.path.join(module_dir, "..", ".."))


def find_venv_python(backend_dir: Optional[str] = None) -> str:
    """Locate the Python interpreter in the main checkout's backend/.venv.

    AGENTS.md Law: The interpreter is backend\\.venv\\Scripts\\python.exe in the
    main checkout. Never python off PATH, which is a different, wrong interpreter.
    """
    main_root = find_main_checkout(backend_dir)
    candidates = [
        os.path.join(main_root, "backend", ".venv", "Scripts", "python.exe"),
        os.path.join(main_root, ".venv", "Scripts", "python.exe"),
    ]
    if backend_dir:
        candidates.extend([
            os.path.join(backend_dir, ".venv", "Scripts", "python.exe"),
            os.path.join(os.path.dirname(backend_dir), "backend", ".venv", "Scripts", "python.exe"),
        ])
    for cand in candidates:
        cand_norm = _normalize_windows_path(cand)
        if cand_norm and os.path.exists(cand_norm):
            return cand_norm

    if sys.executable and os.path.exists(sys.executable):
        return sys.executable
    return _normalize_windows_path(candidates[0]) or candidates[0]


def free_port(exclude: Iterable[int] = (8000,)) -> int:
    """Find an available ephemeral TCP port on 127.0.0.1, excluding specific ports.

    Port 8000 is excluded by default because it belongs to the live game server.
    Running test harnesses against port 8000 risks hitting and corrupting the
    player's active save state.
    """
    exclude_set = set(exclude)
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in exclude_set:
            return port


def copy_world(src_world_dir_or_db: str, dest_dir: str) -> str:
    """Copy a world database (.kuzu and .wal) and associated metadata into dest_dir.

    Opening a Kuzu database read-write mutates it by replaying and truncating
    the WAL. Scenarios must operate on a pristine copy to guarantee test isolation.

    Args:
        src_world_dir_or_db: Source world directory or direct path to world.kuzu.
        dest_dir: Target directory where the fresh world copy will be created.

    Returns:
        The normalized dest_dir path.
    """
    src = _normalize_windows_path(src_world_dir_or_db)
    dest_dir = _normalize_windows_path(dest_dir)
    assert src, "src_world_dir_or_db must not be empty"
    assert dest_dir, "dest_dir must not be empty"
    os.makedirs(dest_dir, exist_ok=True)

    if os.path.isfile(src) or src.endswith(".kuzu"):
        src_db = src
        src_dir = os.path.dirname(src)
    else:
        src_db = os.path.join(src, "world.kuzu")
        src_dir = src

    dst_db = os.path.join(dest_dir, "world.kuzu")
    for suffix in ("", ".wal"):
        s_file = src_db + suffix
        d_file = dst_db + suffix
        if os.path.exists(d_file):
            try:
                os.remove(d_file)
            except OSError:
                pass
        if os.path.exists(s_file):
            shutil.copyfile(s_file, d_file)

    meta_src = os.path.join(src_dir, "meta.json")
    meta_dst = os.path.join(dest_dir, "meta.json")
    if os.path.exists(meta_src) and not os.path.exists(meta_dst):
        try:
            shutil.copyfile(meta_src, meta_dst)
        except OSError:
            pass

    return dest_dir


def stage_cypher(world_dir: str, statements: Iterable[Union[Tuple[str, Dict[str, Any]], str]]) -> None:
    """Execute Cypher statements directly against world.kuzu before server boot.

    MUST be called BEFORE ScenarioServer boots: Kuzu is single-writer and
    once uvicorn / main.py boots, it acquires the single-writer lock on
    world.kuzu. Attempting to open the DB while the server runs causes a lock
    collision or WAL corruption.

    Args:
        world_dir: Directory containing world.kuzu, or path to world.kuzu.
        statements: Iterable of (query, params_dict) tuples or query strings.
    """
    world_dir = _normalize_windows_path(world_dir)
    assert world_dir, "world_dir must not be empty"
    db_path = world_dir if world_dir.endswith(".kuzu") else os.path.join(world_dir, "world.kuzu")

    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        for item in statements:
            if isinstance(item, (tuple, list)):
                q = item[0]
                p = item[1] if len(item) > 1 else {}
            else:
                q = item
                p = {}
            conn.execute(q, p or {})
    finally:
        conn.close()
        db.close()


def _read(req, timeout, verb, path):
    """Do the request and ALWAYS carry the response body into the error.

    A bare urllib HTTPError says only "HTTP Error 409: Conflict", and this API
    puts the whole diagnosis in the body: /api/errand/fetch alone answers 409
    with six different reasons (no_fort, page_away, page_busy, page_asleep,
    not_here, ...). Losing that turns a one-line fix into a hunt, which is
    exactly what the project's read-the-logs-first law is about.
    """
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read().decode("utf-8")
            return json.loads(data) if data.strip() else {}
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")[:1000]
        except Exception:
            detail = "<body unreadable>"
        raise RuntimeError(
            f"{verb} {path} -> HTTP {exc.code} {exc.reason}: {detail}") from None


class ScenarioServer:
    """Context manager for driving a headless Project Sovereign backend over HTTP.

    Manages uvicorn subprocess lifecycle on a dedicated ephemeral port, captures
    server logs, provides HTTP helpers (GET/POST/pulse/nudge/who/room), and
    enforces graceful shutdown via POST /api/quit.
    """

    def __init__(
        self,
        backend_dir: str,
        world_dir: str,
        *,
        port: Optional[int] = None,
        probe: bool = True,
        no_llm: bool = True,
        extra_env: Optional[Dict[str, str]] = None
    ) -> None:
        self.backend_dir = _normalize_windows_path(os.path.abspath(backend_dir))
        self.world_dir = _normalize_windows_path(os.path.abspath(world_dir))
        assert self.backend_dir, "backend_dir must not be empty"
        assert self.world_dir, "world_dir must not be empty"

        if port is None:
            self.port = free_port(exclude=(8000,))
        else:
            self.port = int(port)

        # Port 8000 is the live game server. Hardcoding it hits the player's live save.
        assert self.port != 8000, (
            "Port 8000 is reserved for the live game and must never be used by "
            "test scenarios."
        )

        self.probe = bool(probe)
        self.no_llm = bool(no_llm)
        self.extra_env = dict(extra_env) if extra_env else {}
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.log_path = os.path.join(self.world_dir, "backend.log")
        self.python_exe = find_venv_python(self.backend_dir)
        self.proc: Optional[subprocess.Popen] = None
        self._log_file: Optional[Any] = None

    def build_env(self) -> Dict[str, str]:
        """Construct the subprocess environment.

        SOVEREIGN_PROBE=1 is required when probe=True so IdlePulseRequest.nudge_cid
        is honoured. Without it, nudges are silently ignored and pulses go roster-driven.
        """
        env = dict(os.environ)
        env["SOVEREIGN_WORLD_DIR"] = self.world_dir
        # A scenario reads a pass's results right after the tick that ran it (bugs-1121b A):
        # the server's background day passes stay off here.
        env.setdefault("SOVEREIGN_SYNC_DAY_PASSES", "1")
        if self.probe:
            env["SOVEREIGN_PROBE"] = "1"
        else:
            env.pop("SOVEREIGN_PROBE", None)

        if self.no_llm:
            env["SOVEREIGN_NO_LLM"] = "1"
        else:
            env.pop("SOVEREIGN_NO_LLM", None)

        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("SOVEREIGN_LLM", "local")
        if self.extra_env:
            env.update(self.extra_env)
        return env

    def __enter__(self) -> "ScenarioServer":
        """Boot uvicorn subprocess and wait until the health check succeeds."""
        os.makedirs(self.world_dir, exist_ok=True)
        self._log_file = open(self.log_path, "w", encoding="utf-8", errors="replace")

        # Do NOT go through serve.py -- it hardcodes port 8000.
        cmd = [
            self.python_exe,
            "-m", "uvicorn", "main:app",
            "--host", "127.0.0.1",
            "--port", str(self.port)
        ]
        env = self.build_env()
        self.proc = subprocess.Popen(
            cmd,
            cwd=self.backend_dir,
            env=env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT
        )

        try:
            self.wait_healthy()
        except Exception:
            self.shutdown()
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        """Always shut down the backend server cleanly on context exit."""
        self.shutdown()

    def wait_healthy(self, timeout_s: float = 180.0) -> bool:
        """Poll /api/health until the server responds or times out.

        Fails loudly if the process exits with code 42 (RESTART_EXIT_CODE),
        indicating an unexpected world switch or restore was queued.
        """
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc is not None:
                rc = self.proc.poll()
                if rc == 42:
                    raise RuntimeError(
                        f"Server exited with RESTART_EXIT_CODE (42) during startup. "
                        f"A world restart was queued unexpectedly.\n"
                        f"Log tail:\n{self._log_tail()}")
                elif rc is not None:
                    raise RuntimeError(
                        f"Server process terminated prematurely with exit code {rc}.\n"
                        f"Log tail:\n{self._log_tail()}")
            try:
                res = self.get("/api/health", timeout=3.0)
                if isinstance(res, dict):
                    return True
            except Exception:
                pass
            time.sleep(1.0)
        raise TimeoutError(
            f"Server at {self.base_url} failed to answer /api/health within {timeout_s}s.\n"
            f"Log tail:\n{self._log_tail()}")

    def wait_llama(self, timeout_s: float = 300.0) -> bool:
        """Wait for local llama-server to be fully ready with model weights loaded.

        Polls http://127.0.0.1:8080/v1/models rather than /api/health.
        /api/health answers before llama-server has finished loading model weights,
        causing early turns to fail with 503 'Loading model'.
        No-op when no_llm=True.
        """
        if self.no_llm:
            return True

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc is not None:
                rc = self.proc.poll()
                if rc == 42:
                    raise RuntimeError(
                        f"Server exited with RESTART_EXIT_CODE (42) while waiting for llama-server.\n"
                        f"Log tail:\n{self._log_tail()}")
                elif rc is not None:
                    raise RuntimeError(
                        f"Server process died with exit code {rc} while waiting for llama-server.\n"
                        f"Log tail:\n{self._log_tail()}")
            try:
                req = urllib.request.Request("http://127.0.0.1:8080/v1/models", method="GET")
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    if resp.status == 200:
                        return True
            except Exception:
                pass
            time.sleep(2.0)
        raise TimeoutError(
            f"Llama-server at http://127.0.0.1:8080/v1/models not ready after {timeout_s}s.")

    def shutdown(self, timeout_s: float = 20.0) -> None:
        """Gracefully shut down the server via POST /api/quit.

        On Windows, subprocess.Popen.terminate() is TerminateProcess, which kills
        the process instantly without executing atexit handlers or pre-exit callbacks.
        This leaves Kuzu single-writer locks held and uncommitted transactions
        stranded in world.kuzu.wal. POST /api/quit drains active work, executes
        pre-exit callbacks to close Kuzu cleanly, and exits 0. TerminateProcess is
        used strictly as a last resort fallback.
        """
        if self.proc is None:
            if self._log_file and not self._log_file.closed:
                self._log_file.close()
            return

        if self.proc.poll() is None:
            try:
                self.post("/api/quit", {"client_port": None}, timeout=5.0)
            except Exception:
                pass

            try:
                rc = self.proc.wait(timeout=timeout_s)
                if rc == 42:
                    print(
                        "[scenario_harness] WARNING: Server exited with RESTART_EXIT_CODE (42).",
                        file=sys.stderr, flush=True)
            except (subprocess.TimeoutExpired, Exception):
                print(
                    "[scenario_harness] WARNING: Server failed to quit cleanly via /api/quit; "
                    "falling back to terminate().",
                    file=sys.stderr, flush=True)
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5.0)
                except Exception:
                    self.proc.kill()
                    self.proc.wait(timeout=5.0)

        if self._log_file and not self._log_file.closed:
            self._log_file.close()

    def get(self, path: str, timeout: float = 30.0) -> Any:
        """Send a GET request to the backend server and return parsed JSON."""
        if not path.startswith("/"):
            path = "/" + path
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, method="GET")
        return _read(req, timeout, "GET", path)

    def post(self, path: str, payload: Any = None, timeout: float = 30.0) -> Any:
        """Send a POST request with JSON payload to the backend server and return parsed JSON."""
        if not path.startswith("/"):
            path = "/" + path
        url = f"{self.base_url}{path}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        return _read(req, timeout, "POST", path)

    def tick(self, minutes: int = 2, skip_idle: bool = False) -> Any:
        """Spend the LORD's time -- POST /api/tick (tick_engine.py:999).

        THIS IS NOT OPTIONAL FOR ANYTHING THAT NEEDS AN NPC TO WALK. Since the
        player-only-clock epic the world clock is the lord's alone: the pulse
        buys no time. Pulse all you like with the player standing still and the
        background feet never move, because no game minutes are being spent.
        A tow scenario that only pulsed watched its page hunt for four minutes
        of wall-clock, spend almost no game time, and report not_found.
        errand_live_smoke.py has always interleaved ticks with pulses; that was
        not a stylistic choice.
        """
        body = {"minutes": int(minutes)}
        if skip_idle:
            body["skip_idle"] = True
        return self.post("/api/tick", body, timeout=90.0)

    def pulse(self, n: int = 1, gap_s: float = 5.2) -> Any:
        """Send n idle pulses to advance the background world.

        POST /api/idle/pulse is throttled server-side to one pump per
        PULSE_MIN_GAP_S (1.5 s since the conductor; it was 5.0). A tight loop
        returns {"throttled": true} and does nothing. gap_s defaults to 5.2s: a
        genuine pump every time, and time for the pipeline's in-flight job (the
        response's `next_pulse_ms` says when) to finish before the next pulse
        applies it.
        """
        res = None
        for i in range(n):
            if i > 0 and gap_s > 0:
                time.sleep(gap_s)
            res = self.post("/api/idle/pulse", {})
        return res

    def nudge(self, cid: str, intent: str, target_cid: str = "") -> Any:
        """Nudge a specific character into an intent via the probe lever.

        Requires probe=True (SOVEREIGN_PROBE=1 in server environment).
        """
        assert self.probe, "nudge() requires probe=True (SOVEREIGN_PROBE=1) on ScenarioServer"
        payload: Dict[str, Any] = {"nudge_cid": cid, "nudge_intent": intent}
        if target_cid:
            payload["nudge_target_cid"] = target_cid
        return self.post("/api/idle/pulse", payload)

    def idle_log(self, since: int = 0) -> Dict[str, Any]:
        """Retrieve background actor decision entries newer than seq since."""
        return self.get(f"/api/idle/log?since={int(since)}")

    def room(self) -> Dict[str, Any]:
        """Retrieve the current player room state."""
        return self.get("/api/room")

    def who(self, q: str = "") -> Dict[str, Any]:
        """Query present characters via /api/dev/who."""
        if q:
            query = urllib.parse.quote(str(q))
            return self.get(f"/api/dev/who?q={query}")
        return self.get("/api/dev/who")

    def log_text(self) -> str:
        """Read the full text of the server log (<world_dir>/backend.log)."""
        if self._log_file and not self._log_file.closed:
            self._log_file.flush()
        if os.path.exists(self.log_path):
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        return ""

    def _log_tail(self, lines: int = 35) -> str:
        """Return the last N lines of the server log for error diagnostics."""
        text = self.log_text()
        if not text:
            return "<empty log>"
        return "\n".join(text.splitlines()[-lines:])
