"""
World-aware path resolution — the single authority for where the active
world's database and generated assets live.

Every world is a directory under backend/worlds/:

    backend/worlds/<world_id>/
        world.kuzu (+ world.kuzu.wal)   the Kuzu database
        meta.json / params.json         registry entry + wizard params
        assets/                          per-world terrain rasters
        assets/tier3/                    per-settlement layout caches
        gen/                             generation progress + log
        saves/<slot_id>/                 named snapshots
        realm_dump.json                  dev export

Which world a process serves is decided ONCE, at import time, and never
changes within the process (world switching restarts the backend — see
world_manager.py / serve.py). Resolution order:

    1. SOVEREIGN_WORLD_DIR env var  (set for generation child processes)
    2. backend/worlds/active_world.json  (written by the worlds API)
    3. legacy single-world layout: backend/db/kuzu_data + repo-root assets/

Static art that ships with the repo (e.g. water_diffuse.png) always lives in
the repo-root assets/ — per-world asset lookups should fall back there.
"""
import json
import os

_DB_DIR = os.path.dirname(os.path.abspath(__file__))          # backend/db
BACKEND_DIR = os.path.dirname(_DB_DIR)                        # backend
REPO_DIR = os.path.dirname(BACKEND_DIR)                       # repo root
# SOVEREIGN_WORLDS_DIR moves the whole registry (the world dirs AND
# active_world.json). It exists for the save/restore scenario, which must drive
# the REAL named-save and restore endpoints against a throwaway registry: those
# endpoints key everything off the registry's active pointer, and writing a test
# pointer into backend/worlds would clobber the player's own. Unset in play.
WORLDS_DIR = (os.path.abspath(os.environ["SOVEREIGN_WORLDS_DIR"])
              if os.environ.get("SOVEREIGN_WORLDS_DIR")
              else os.path.join(BACKEND_DIR, "worlds"))
ACTIVE_WORLD_FILE = os.path.join(WORLDS_DIR, "active_world.json")

# TUTORIAL TEMPLATES (user, 2026-10-31): ready-made worlds kept OUTSIDE the
# registry, so nothing ever opens - and so nothing can ever advance - the
# fresh original. "Start" copies one into WORLDS_DIR as a new world
# (worlds_api.start_tutorial); the copy is an ordinary world from then on.
TUTORIALS_DIR = os.path.join(BACKEND_DIR, "tutorials")

LEGACY_DB_FILE = os.path.join(_DB_DIR, "kuzu_data")
STATIC_ASSETS_DIR = os.path.join(REPO_DIR, "assets")

DB_FILENAME = "world.kuzu"


def env_world_dir():
    d = os.environ.get("SOVEREIGN_WORLD_DIR")
    return os.path.abspath(d) if d else None


def read_active_pointer():
    """Contents of active_world.json, or None. Never raises."""
    try:
        with open(ACTIVE_WORLD_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def active_world_id():
    data = read_active_pointer()
    return data.get("world_id") if isinstance(data, dict) else None


def world_dir(world_id=None):
    """
    Directory of the given world; with no argument, the process's world
    (env override first, then the active pointer). None in legacy mode.
    """
    if world_id is None:
        env = env_world_dir()
        if env:
            return env
        world_id = active_world_id()
    return os.path.join(WORLDS_DIR, world_id) if world_id else None


def db_file(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, DB_FILENAME) if wd else LEGACY_DB_FILE


def assets_dir(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, "assets") if wd else STATIC_ASSETS_DIR


def tier3_dir(world_id=None):
    return os.path.join(assets_dir(world_id), "tier3")


def portraits_dir(world_id=None):
    """Painted faces, one PNG per soul. Deterministic from the cid (the same
    doctrine as the tier3 rasters), so they are NOT snapshotted — a save that
    loses them simply repaints."""
    return os.path.join(assets_dir(world_id), "portraits")


def static_assets_dir():
    return STATIC_ASSETS_DIR


def meta_path(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, "meta.json") if wd else None


def params_path(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, "params.json") if wd else None


def saves_dir(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, "saves") if wd else None


def gen_dir(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, "gen") if wd else None


def realm_dump_path(world_id=None):
    wd = world_dir(world_id)
    return os.path.join(wd, "realm_dump.json") if wd else os.path.join(_DB_DIR, "realm_dump.json")
