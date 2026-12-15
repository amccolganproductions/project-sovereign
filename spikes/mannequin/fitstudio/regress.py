"""Does the fit still give the same cloth?  A fingerprint of the eight sample
people's dressed figures (every primitive's rest positions), to compare
before and after a change that must not move anything at the defaults.

    python fitstudio/regress.py write <file.json>      # take a fingerprint
    python fitstudio/regress.py check <file.json>      # compare with one

Run with the Anny venv from spikes/mannequin/. Saved tweaks are IGNORED here
(MANNEQUIN_FIT_TWEAKS=off): this checks the code's defaults.
"""
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile

os.environ["MANNEQUIN_FIT_TWEAKS"] = "off"
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ship"))

import numpy as np  # noqa: E402

import dress_wardrobe as dw  # noqa: E402
import glb  # noqa: E402


def fingerprint():
    bodies, souls = dw.load()
    neutral = bodies["neutral"]
    tmp = pathlib.Path(tempfile.mkdtemp())
    out = {}
    try:
        for s0 in souls:
            cid = s0["cid"]
            if cid == "neutral":
                continue
            s = dict(s0)
            spec = dw.outfit(cid)
            spec = spec + dw.head(s0, s, spec)
            items = dw.make_items(spec, neutral)
            dw.assemble(cid, bodies[cid], neutral, items, tmp / "d.glb")
            _, parts, _ = glb.load_parts(tmp / "d.glb")
            out[s0["name"]] = {p["name"]: [hashlib.sha1(np.ascontiguousarray(p["positions"], np.float32).tobytes()).hexdigest()[:16],
                                           np.round(np.asarray(p["positions"], float).mean(0), 6).tolist(), int(len(p["indices"]))]
                               for p in parts}
            print(s0["name"], len(parts), "parts", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def main():
    mode, path = sys.argv[1], pathlib.Path(sys.argv[2])
    fp = fingerprint()
    if mode == "write":
        path.write_text(json.dumps(fp, indent=1), encoding="utf-8")
        print("wrote", path)
        return
    old = json.loads(path.read_text(encoding="utf-8"))
    bad = 0
    for name, parts in old.items():
        for pn, (h, mean, nt) in parts.items():
            new = fp.get(name, {}).get(pn)
            if new is None:
                print(f"MISSING  {name} / {pn}")
                bad += 1
            elif new[0] != h or new[2] != nt:
                d = np.abs(np.array(new[1]) - np.array(mean)).max()
                print(f"CHANGED  {name} / {pn}: mean moved {d * 1000:.3f} mm, tris {nt} -> {new[2]}")
                bad += 1
    print("IDENTICAL" if not bad else f"{bad} primitives differ")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
