"""
Supervisor for the game server.

uvicorn exits with RESTART_EXIT_CODE (42) when the active world changes or a
snapshot restore is queued (see world_manager.schedule_restart); any other
exit code ends the session. Launched by Start Game.bat instead of uvicorn
directly so world switches don't need a human to relaunch anything.
"""
import os
import subprocess
import sys
import time

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
RESTART_EXIT_CODE = 42


def main():
    py = os.path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
    if not os.path.exists(py):
        py = sys.executable
    while True:
        # SOVEREIGN_LOG_STAMPS: the game's own backend.log gets a wall-clock time
        # on every line (main.py), so a bug report's log lines up against the
        # client's call times. Only here: harnesses and smokes that read their
        # own backend.log launch uvicorn directly and keep the bare format.
        rc = subprocess.call(
            [py, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8000"],
            cwd=BACKEND_DIR,
            env={**os.environ, "SOVEREIGN_LOG_STAMPS": "1"},
        )
        if rc != RESTART_EXIT_CODE:
            return rc
        print("[serve] World switch requested - relaunching the realm...")
        time.sleep(0.5)  # let the socket fully release before rebinding


if __name__ == "__main__":
    sys.exit(main())
