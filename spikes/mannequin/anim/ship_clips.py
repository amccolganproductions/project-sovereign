"""Ship the clips into the game (people-look P4).

Copies every clip file of `spikes/mannequin/out/anim/` (the `sovereign-clip-1`
JSONs), its `index.json` and `emote_table.json` into `game/public/people/anim/`,
where the game loads them lazily (render/people/clip.ts, catalog.ts). The
sheets, the stick drawings, the logs and the reports (`_*.json`, `_*.txt`)
stay behind. Files in the target that are no longer in the source are removed,
so the game's set is always the source's set.

    python spikes/mannequin/anim/ship_clips.py            # copy
    python spikes/mannequin/anim/ship_clips.py --check    # exit 1 if the game's copies differ

Run it after any change to the clips (anim/handmade.py, carriage.py, p35.py,
retarget.py, p35_emotes.py) and commit the copies with the change.
"""
from __future__ import annotations

import argparse
import filecmp
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'out' / 'anim'
REPO = HERE.parents[2]
DST = REPO / 'game' / 'public' / 'people' / 'anim'


def wanted() -> list[Path]:
    """The clip files, the index and the emote table: nothing else."""
    out: list[Path] = []
    for p in sorted(SRC.glob('*.json')):
        if p.name.startswith('_'):
            continue
        if p.name in ('index.json', 'emote_table.json'):
            out.append(p)
            continue
        try:
            with p.open(encoding='utf-8') as f:
                head = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(head, dict) and head.get('format') == 'sovereign-clip-1':
            out.append(p)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--check', action='store_true', help='only compare; exit 1 on any difference')
    args = ap.parse_args()
    files = wanted()
    if not any(p.name == 'index.json' for p in files) or not any(p.name == 'emote_table.json' for p in files):
        print(f'no index.json / emote_table.json under {SRC}', file=sys.stderr)
        return 2
    names = {p.name for p in files}
    stale = [p for p in DST.glob('*.json')] if DST.exists() else []
    stale = [p for p in stale if p.name not in names]
    differ = [p for p in files if not (DST / p.name).exists() or not filecmp.cmp(p, DST / p.name, shallow=False)]
    if args.check:
        for p in differ:
            print(f'differs: {p.name}')
        for p in stale:
            print(f'stale: {p.name}')
        return 1 if differ or stale else 0
    DST.mkdir(parents=True, exist_ok=True)
    for p in differ:
        shutil.copyfile(p, DST / p.name)
    for p in stale:
        p.unlink()
    total = sum((DST / p.name).stat().st_size for p in files)
    print(f'{len(files)} files in {DST} ({total / 1e6:.1f} MB): {len(differ)} copied, {len(stale)} removed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
