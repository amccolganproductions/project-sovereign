r"""
Prompt Bench — Interactive workbench for tweaking and testing dialogue prompts.

Can be run directly via:
    .\.venv\Scripts\python.exe prompt_bench.py

If the game backend is already running on :8000, this opens the editor in your browser.
If the game is stopped, it starts a dedicated workbench server on port 8198.
"""

import os
import sys
import time
import webbrowser
import httpx
import uvicorn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BENCH_PORT = 8198
GAME_PORT = 8000


def is_port_open(port):
    try:
        r = httpx.get(f"http://127.0.0.1:{port}/api/prompt-editor/config", timeout=1.0)
        return r.status_code == 200
    except Exception:
        return False


def main():
    print("=" * 60)
    print("      PROJECT SOVEREIGN — UNIVERSAL PROMPT WORKBENCH")
    print("=" * 60)

    # 1. Check if the live game backend is already running on 8000
    if is_port_open(GAME_PORT):
        url = f"http://127.0.0.1:{GAME_PORT}/prompt-editor"
        print(f"\n[bench] Game backend is ACTIVE on port {GAME_PORT}!")
        print(f"[bench] Opening Universal Prompt Workbench: {url}\n")
        webbrowser.open(url)
        return 0

    # 2. Otherwise run standalone bench on port 8198
    print(f"\n[bench] Game backend is not running on :{GAME_PORT}.")
    print(f"[bench] Booting standalone Prompt Workbench on port {BENCH_PORT}...")
    
    # Import main (boots world & DB) and prompt_editor_api
    import main as game_main
    import prompt_editor_api

    app = game_main.app
    # Ensure router included
    app.include_router(prompt_editor_api.router)

    url = f"http://127.0.0.1:{BENCH_PORT}/prompt-editor"
    print(f"\n[bench] Workbench ready! Opening in browser: {url}\n")
    print("Press Ctrl+C to close workbench.\n")

    # Open browser after a brief delay
    import threading
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host="127.0.0.1", port=BENCH_PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
