"""Regression probe: GET /api/worlds/active exposes meta.json's `tutorial_of`.

Verifies `worlds_api.active_world()` returns `tutorial_of` when present
('tutoria', 'tutrix') and None when absent or missing, without touching live worlds.

Run: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe tutorial_meta_probe
"""
import json
import os
import shutil
import sys
import tempfile

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

PASS = 0
FAIL = 0


def check(label, ok):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if ok else (PASS, FAIL + 1)
    print(f"{'PASS' if ok else 'FAIL'} {label}")


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def main():
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    if base:
        os.makedirs(base, exist_ok=True)
        scratch = tempfile.mkdtemp(prefix="tutorial_meta_", dir=base)
    else:
        scratch = tempfile.mkdtemp(prefix="tutorial_meta_probe_")
    try:
        os.environ["SOVEREIGN_WORLDS_DIR"] = scratch
        from db import world_paths
        import worlds_api

        check("isolated worlds registry points to scratch dir",
              os.path.abspath(world_paths.WORLDS_DIR) == os.path.abspath(scratch))

        # 1. No active pointer
        r0 = worlds_api.active_world()
        check("no active world: world_id is None", r0.get("world_id") is None)
        check("no active world: tutorial_of is None", "tutorial_of" in r0 and r0["tutorial_of"] is None)

        # 2. Tutoria copy with intro_pending
        wid_tut = "tutoria-abc123"
        _write_json(os.path.join(scratch, wid_tut, "meta.json"),
                    {"id": wid_tut, "name": "Tutoria", "status": "ready", "tutorial_of": "tutoria"})
        open(os.path.join(scratch, wid_tut, worlds_api.INTRO_MARKER), "w").close()
        _write_json(os.path.join(scratch, "active_world.json"), {"world_id": wid_tut})
        r1 = worlds_api.active_world()
        check("tutoria: world_id & name match", r1.get("world_id") == wid_tut and r1.get("name") == "Tutoria")
        check("tutoria: tutorial_of is 'tutoria'", r1.get("tutorial_of") == "tutoria")
        check("tutoria: intro_pending is True", r1.get("intro_pending") is True)

        # 3. Tutrix copy without intro_pending
        wid_tx = "tutrix-def456"
        _write_json(os.path.join(scratch, wid_tx, "meta.json"),
                    {"id": wid_tx, "name": "Tutrix", "status": "ready", "tutorial_of": "tutrix"})
        _write_json(os.path.join(scratch, "active_world.json"), {"world_id": wid_tx})
        r2 = worlds_api.active_world()
        check("tutrix: tutorial_of is 'tutrix'", r2.get("tutorial_of") == "tutrix")
        check("tutrix: intro_pending is False", r2.get("intro_pending") is False)

        # 4. Custom forged world lacking tutorial_of
        wid_custom = "albion-7890ab"
        _write_json(os.path.join(scratch, wid_custom, "meta.json"),
                    {"id": wid_custom, "name": "Albion", "status": "ready"})
        _write_json(os.path.join(scratch, "active_world.json"), {"world_id": wid_custom})
        r3 = worlds_api.active_world()
        check("custom world: name matches", r3.get("name") == "Albion")
        check("custom world: tutorial_of is None", "tutorial_of" in r3 and r3["tutorial_of"] is None)

        # 5. Missing meta.json
        _write_json(os.path.join(scratch, "active_world.json"), {"world_id": "missing-meta-000"})
        r4 = worlds_api.active_world()
        check("missing meta.json: name & tutorial_of are None",
              r4.get("name") is None and "tutorial_of" in r4 and r4["tutorial_of"] is None)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
