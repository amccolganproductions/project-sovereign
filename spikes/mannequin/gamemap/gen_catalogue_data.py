"""Generate catalogue_data.json from the game's backend/db/outfit_catalogue.py.

    python spikes/mannequin/gamemap/gen_catalogue_data.py [path/to/outfit_catalogue.py]

The Anny venv must never import backend code, so the dye / trim / fabric tables
and the per-garment facts the map needs are copied once, here, into a small
data file (catalogue_data.json) that adapter.py and coverage.py read. The
catalogue module is a pure-data file (typing only), so it is loaded BY PATH as
a stand-alone module; nothing from the `backend` package is imported.

Re-run it when the game's catalogue changes; coverage.py fails if the map and
this file disagree about the garment ids.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
# worktree root = spikes/mannequin/gamemap -> three up
DEFAULT_SRC = HERE.parents[2] / "backend" / "db" / "outfit_catalogue.py"
OUT = HERE / "catalogue_data.json"


def load(path):
    spec = importlib.util.spec_from_file_location("_outfit_catalogue_data", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def main():
    src = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SRC
    m = load(src)
    garments = {}
    for gid, v in m.CATALOGUE.items():
        garments[gid] = {
            "slot": v["slot"],
            "noun": v["noun"],
            "shape": v.get("shape"),
            "sex": v.get("sex"),
            "ages": list(v.get("ages") or []),
            "faiths": list(v["faiths"]) if v.get("faiths") else None,
            "roles": list(v["roles"]) if v.get("roles") else None,
            "stations": list(v["stations"]) if v.get("stations") else None,
            "fabrics": list(v.get("fabrics") or []),
            "params": {k: list(p) for k, p in (v.get("params") or {}).items()},
        }
    data = {
        "source": "backend/db/outfit_catalogue.py",
        "slots": list(m.SLOTS),
        "dyes": {k: {"hex": d["hex"], "tier": d["tier"], "word": d["word"]} for k, d in m.DYES.items()},
        "trims": {k: {"tier": d["tier"], "word": d["word"]} for k, d in m.TRIMS.items()},
        "fabrics": {k: {"tier": d["tier"], "word": d["word"]} for k, d in dict(m.FABRICS).items()},
        "patterns": list(m.PATTERNS),
        "open_front": sorted(m.OPEN_FRONT),
        "garments": garments,
    }
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    print(f"{len(garments)} garments, {len(data['dyes'])} dyes -> {OUT}")


if __name__ == "__main__":
    main()
