"""Lane T: a close look at one shoulder of a GLB in the viewer's `stand`.

    python ship/tailor_close.py <glb> <out.png> [view] [scale]
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import tailor_sheets as ts  # noqa: E402
import glb  # noqa: E402
import common  # noqa: E402


def main():
    src, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    view = sys.argv[3] if len(sys.argv) > 3 else "threequarter"
    sc = float(sys.argv[4]) if len(sys.argv) > 4 else 0.3
    pp = ts._posed(src, "stand", ts.TAILOR / "posed" / f"close_{src.parent.parent.name}_{src.stem}.glb")
    js, parts, skin = glb.load_parts(pp)
    import numpy as np
    B = parts[0]["positions"]
    H = B[:, 1].max()
    m = (B[:, 1] > 0.75 * H) & (B[:, 1] < 0.85 * H)
    x = B[m, 0].max() * 0.8
    job = {"items": [{"glb": str(pp), "x": 0.0}], "res": [900, 900],
           "views": [{"out": str(out), "dir": ts.dw.VIEWS[view], "target": [float(x), float(0.8 * H), 0.0],
                      "ortho_scale": sc}]}
    jp = out.with_suffix(".json")
    jp.write_text(json.dumps(job))
    r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P", str(SPIKE / "wardrobe" / "blender_wardrobe.py"),
                        "--", str(jp)], capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    print([l for l in r.stdout.splitlines() if l.startswith("RENDERED")] or r.stdout[-1500:])


if __name__ == "__main__":
    main()
