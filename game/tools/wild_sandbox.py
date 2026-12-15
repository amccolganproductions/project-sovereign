"""Wild sandbox: shoot the outdoor renderer (game/src/world/wild) on synthetic places.

    <MAIN>/backend/.venv/Scripts/python.exe <checkout>/game/tools/wild_sandbox.py [--label NAME]
        [--places cliffs,forest,hills] [--times noon,dusk,night,winter] [--poses wide,approach]
        [--quality high|medium] [--gfx high|medium] [--engine auto|webgl2] [--size 1600x900]

No backend and no world: game/dev/wildSynth.ts builds the heightmaps and the
`wild_layout`s the spike contract describes, and game/dev/wild-sandbox.html
renders them with the game's own atmosphere, house grade and cascaded sun
shadows. The browser half (game/dev/wild_sandbox_driver.mjs) serves THIS
checkout's game/ with vite on --vite-port (default 5185) from the MAIN
checkout's node_modules — never a link in a worktree — and drives headless
Chromium through the Playwright library, as game/tools/look_bench.py does.

PNGs (+ a perf JSON each) land in game/test/out/wild-sandbox/<label>/ (git-ignored).
"""
import argparse
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))  # <checkout>/game/tools
GAME = os.path.dirname(HERE)
DRIVER = os.path.join(GAME, "dev", "wild_sandbox_driver.mjs")
OUT_ROOT = os.path.join(GAME, "test", "out", "wild-sandbox")
LIVE_PORTS = (5173, 5174, 8000)

# the look bench's helpers, when importable (it is a sibling tool; never edited here)
sys.path.insert(0, HERE)
try:
    import look_bench as _lb  # noqa: E402

    _port_busy = _lb._port_busy
except Exception:  # pragma: no cover - the bench may move; this tool must not care
    def _port_busy(port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex(("127.0.0.1", port)) == 0

TIMES = {
    # date, clock, snow
    "noon": ("1066-07-15", "12:30", 0.0),
    "dusk": ("1066-09-20", "18:20", 0.0),
    "night": ("1066-07-15", "23:30", 0.0),
    "winter": ("1066-01-12", "12:00", 0.85),
    "autumn": ("1066-10-18", "14:00", 0.0),
}


def main_checkout():
    raw = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()
    common = raw if os.path.isabs(raw) else os.path.join(HERE, raw)
    return os.path.dirname(os.path.abspath(common))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default=None)
    ap.add_argument("--places", default="cliffs,forest,hills")
    ap.add_argument("--times", default="noon")
    ap.add_argument("--poses", default="", help="comma list; default every pose the place defines")
    ap.add_argument("--quality", default="high", choices=["high", "medium"])
    ap.add_argument("--gfx", default="high", choices=["high", "medium", "low"])
    ap.add_argument("--engine", default="auto", choices=["auto", "webgl2"])
    ap.add_argument("--size", default="1600x900")
    ap.add_argument("--settle-ms", type=int, default=1500)
    ap.add_argument("--vite-port", type=int, default=5185)
    args = ap.parse_args()

    if args.vite_port in LIVE_PORTS:
        sys.exit(f"[wild-sandbox] port {args.vite_port} belongs to the live game or the look bench")
    if _port_busy(args.vite_port):
        sys.exit(f"[wild-sandbox] port {args.vite_port} is busy")
    main = main_checkout()
    main_game = os.path.join(main, "game")
    node = shutil.which("node")
    if not node:
        sys.exit("[wild-sandbox] node not found on PATH")
    label = args.label or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.join(OUT_ROOT, label)
    os.makedirs(out_dir, exist_ok=True)
    w, h = (int(v) for v in args.size.lower().split("x"))
    poses = [p for p in args.poses.split(",") if p]
    shots = []
    for place in [p for p in args.places.split(",") if p]:
        for t in [t for t in args.times.split(",") if t]:
            date, clock, snow = TIMES[t]
            shots.append({"name": f"{place}_{t}", "place": place, "date": date, "time": clock, "snow": snow, "poses": poses})
    scratch = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.join(GAME, "test", "out", "wild-sandbox", "_scratch")
    os.makedirs(scratch, exist_ok=True)
    job = {
        "mainGame": main_game,
        "wtGame": GAME,
        "vitePort": args.vite_port,
        "viteCacheDir": os.path.join(scratch, "vite_cache"),
        "outDir": out_dir,
        "width": w,
        "height": h,
        "quality": args.quality,
        "gfx": args.gfx,
        "engine": args.engine,
        "settleMs": args.settle_ms,
        "shots": shots,
    }
    job_path = os.path.join(scratch, "job.json")
    with open(job_path, "w", encoding="utf-8") as f:
        json.dump(job, f, indent=2)
    print(f"[wild-sandbox] {len(shots)} shot(s) -> {out_dir}")
    rc = subprocess.call([node, DRIVER, job_path], cwd=GAME)
    sys.exit(rc)


if __name__ == "__main__":
    main()
