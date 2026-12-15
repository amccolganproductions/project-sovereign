r"""Render the game-bake souls as lineups (style D), a few at a time, into out/game_bake/.

    C:\Users\afoot\Documents\sovereign-envs\anny\Scripts\python.exe gamemap/render_lineups.py

view/render_all.mjs --only lineup stands EVERY soul of a bake in one row, and 19 do not fit the
camera. This makes small sub-bakes (out/game_bake/lineup_<n>/: the group's dressed GLBs, souls.json
and poses.json -- copies; out/game_bake/ itself is untouched) and runs

    node spikes/mannequin/view/render_all.mjs --bake <sub-bake> --only lineup --styles D

for each, then copies view/out/D/lineup.png to out/game_bake/lineup_<n>.png.
"""
import json
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
WT = SPIKE.parents[1]
GB = SPIKE / "out" / "game_bake"
SIZE = 6


def main():
    souls = [s for s in json.loads((GB / "souls.json").read_text(encoding="utf-8")) if s["cid"] != "neutral"]
    groups = [souls[i:i + SIZE] for i in range(0, len(souls), SIZE)]
    for n, grp in enumerate(groups, 1):
        sub = GB / f"lineup_{n}"
        if sub.exists():
            shutil.rmtree(sub)
        sub.mkdir()
        shutil.copy2(GB / "poses.json", sub / "poses.json")
        for s in grp:
            shutil.copy2(GB / f"dressed_{s['cid']}.glb", sub / f"dressed_{s['cid']}.glb")
        (sub / "souls.json").write_text(json.dumps(grp, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        cmd = ["node", str(SPIKE / "view" / "render_all.mjs"), "--bake", str(sub), "--only", "lineup", "--styles", "D"]
        print(" ".join(cmd), flush=True)
        subprocess.run(cmd, check=True, cwd=str(WT))
        shutil.copy2(SPIKE / "view" / "out" / "D" / "lineup.png", GB / f"lineup_{n}.png")
        print(f"lineup_{n}.png: " + ", ".join(s["name"] for s in grp), flush=True)


if __name__ == "__main__":
    main()
