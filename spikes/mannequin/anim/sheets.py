"""Evidence: contact sheets and short films of the clips, in the game's look.

    python anim/sheets.py                          # every clip in out/anim, on the lady and the king
    python anim/sheets.py Walk_Loop Bow --cats lady,lord
    python anim/sheets.py --film Walk_Loop          # out/anim/sheets/film_Walk_Loop.mp4 + .gif
    python anim/sheets.py --seq "Walk_Loop:2,Sitting_Enter,Sitting_Idle_Loop:1.5" --name walk_into_sit

It only builds query strings and runs spikes/mannequin/view/render_all.mjs
(vite on :5191 from the main checkout's node_modules, headless Chromium), so
any python will do; nothing here reads the downloaded packs.

A sheet is 8 (or n) evenly spaced instants, the top row from the side and the
bottom row three-quarter front, style D, orthographic. Output:
out/anim/sheets/<clip>__<category>.png.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
MANNEQUIN = HERE.parent
ANIM = MANNEQUIN / "out" / "anim"
SHEETS = ANIM / "sheets"
BAKE = MANNEQUIN / "out" / "ship_wardrobe"
RENDER = MANNEQUIN / "view" / "render_all.mjs"

# clip -> sheet settings (frames, metres between frames)
LAYOUT = {
    "Fixing_Kneeling": dict(n=10, gap=1.0),
    "Kneel": dict(n=10, gap=1.0),
    "LayToIdle": dict(n=6, gap=1.9),
    "Death01": dict(n=7, gap=1.7),
    "Farm_Harvest": dict(n=8, gap=1.15),
    "TreeChopping_Loop": dict(n=8, gap=1.2),
    "Sword_Attack": dict(n=8, gap=1.3),
    "Sword_Block": dict(n=8, gap=1.2),
}


def render(args_extra, dpr=2, bake=None):
    """bake: another wardrobe bake to render from (cloth_sheets.py's BEFORE)."""
    import os
    env = dict(os.environ, MQ_DPR=str(dpr))
    cmd = ["node", str(RENDER), "--bake", str(bake or BAKE), "--anim", str(ANIM), "--probe-dir", str(SHEETS)] + args_extra
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    out = (r.stdout or "") + (r.stderr or "")
    for line in out.splitlines():
        if "ERROR" in line or "FAIL" in line or "warnings)" in line and " 0 warnings" not in line:
            print(line)
    if r.returncode != 0:
        print(out[-3000:])
    return r.returncode


def sheet_query(spec, cat, name, style="D", **kw):
    q = {"shot": "clip", "style": style, "seq": spec, "cat": cat, "name": name}
    first = spec.split(",")[0].split(":")[0]
    q.update(LAYOUT.get(first, {}) if "," not in spec else {})
    q.update(kw)
    return "&".join(f"{k}={v}" for k, v in q.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips", nargs="*")
    ap.add_argument("--cats", default="lady,lord")
    ap.add_argument("--seq", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--gap", type=float, default=0)
    ap.add_argument("--film", default="", help="a clip or a run of clips to film walking/playing")
    ap.add_argument("--film-cats", default="lady,lord")
    ap.add_argument("--travel", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=0)
    ap.add_argument("--extra", default="", help="extra query, e.g. yaw=0.2&r=5")
    args = ap.parse_args()
    SHEETS.mkdir(parents=True, exist_ok=True)
    cats = [c for c in args.cats.split(",") if c]
    extra = dict(p.split("=", 1) for p in args.extra.split("&") if "=" in p)

    if args.film:
        spec = args.film
        name = args.name or "film_" + spec.split(",")[0].split(":")[0]
        index = {c["name"]: c for c in json.loads((ANIM / "index.json").read_text())["clips"]}
        total = 0.0
        for part in spec.split(","):
            nm, _, secs = part.partition(":")
            c = index[nm]
            total += float(secs) if secs else (c["frames"] / c["fps"] if c["loop"] else c["duration"])
        seconds = args.seconds or total
        fps = 30
        q = {"shot": "clipplay", "style": "D", "seq": spec, "cats": args.film_cats, "travel": args.travel,
             "follow": 1, "name": name, "film_n": int(round(seconds * fps)), "film_fps": fps, **extra}
        rc = render(["--film", "&".join(f"{k}={v}" for k, v in q.items())], dpr=1)
        frames = SHEETS / name
        if rc == 0 and frames.exists():
            mp4, gif = SHEETS / f"{name}.mp4", SHEETS / f"{name}.gif"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "f_%04d.png"),
                            "-pix_fmt", "yuv420p", "-crf", "20", str(mp4)], check=False)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "f_%04d.png"),
                            "-vf", "fps=15,scale=640:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse",
                            "-loop", "0", str(gif)], check=False)
            # six frames as one still (what can be looked at without a player), then drop the frame folder
            n = int(round(seconds * fps))
            pick = "+".join(f"eq(n,{int(round(k * (n - 1) / 5))})" for k in range(6))
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp4), "-vf",
                            f"select='{pick}',scale=960:-1,tile=3x2", "-frames:v", "1", "-q:v", "3",
                            str(SHEETS / f"{name}__frames.jpg")], check=False)
            shutil.rmtree(frames, ignore_errors=True)
            print("film:", mp4, gif)
        return rc

    queries = []
    if args.seq:
        for cat in cats:
            kw = dict(extra)
            if args.n:
                kw["n"] = args.n
            if args.gap:
                kw["gap"] = args.gap
            queries.append(sheet_query(args.seq, cat, f"{args.name or 'seq'}__{cat}", **kw))
    else:
        # (additive beats and mood postures are not clips to play alone: --extra "over=..." / "moods=...")
        clips = args.clips or [c["name"] for c in json.loads((ANIM / "index.json").read_text())["clips"]
                               if not c.get("additive")]
        for clip in clips:
            for cat in cats:
                kw = dict(extra)
                if args.n:
                    kw["n"] = args.n
                if args.gap:
                    kw["gap"] = args.gap
                queries.append(sheet_query(clip, cat, f"{clip}__{cat}", **kw))
    rc = render(["--probe", ";".join(queries)])
    # the 3200 x 1800 PNGs run to 3 MB each: keep them as JPEG
    for q in queries:
        name = dict(p.split("=", 1) for p in q.split("&"))["name"]
        png = SHEETS / f"{name}.png"
        if png.exists():
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(png), "-q:v", "3", str(SHEETS / f"{name}.jpg")], check=False)
            if (SHEETS / f"{name}.jpg").exists():
                png.unlink()
    print(f"{len(queries)} sheets -> {SHEETS}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
