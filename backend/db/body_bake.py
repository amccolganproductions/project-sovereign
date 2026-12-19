"""
Server-side body bake service (People in the Game, phase P2 / B1).

Implements the server contract in spikes/mannequin/gamemap/GAME_INTERFACE.md:
  - Evaluates once whether baking is enabled (off under SOVEREIGN_BODIES=0,
    SOVEREIGN_NO_LLM=1, SOVEREIGN_PROBE=1, missing Anny Python, missing
    bake_worker.py, or legacy world with no folder).
  - Builds one soul's pure JSON snapshot from the caller's Kuzu connection
    (read-only, never stored across threads) and hashes its 16-hex cache key.
  - Maintains a thread-safe in-memory index cid -> (key, ready, palette), writing atomic
    job files under <world_dir>/bodies/_jobs/<key>.json when a body is needed,
    only rewriting an existing job to lower its priority number, and unlinking
    superseded waiting jobs when a soul's key changes so rapid wardrobe changes
    never block the newest outfit.
  - Owns the CPU-only Anny worker subprocess lifecycle (start_worker,
    stop_worker, resume).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time

from db import world_paths

# 2: the 29 new pieces (11-14) changed what a worn set maps to; older files are stale
# 3: the key hashes GEOMETRY only (the adapter's mapped pieces); colour is a palette sent with the payload,
#    and the worker bakes one part per piece (no merge by colour signature). Older files are stale.
# 5 (2026-11-15): belt-hung pieces find a girdle / a cord as their belt, the pouch swings
#    out from its straps instead of standing off the hip, and hair under a brimmed hat is the
#    style's own mass cut at the hat's band (was the coif's cut: bare scalp). Older files are stale.
# 6 (2026-11-15, hair bug batch): hanging hair rests on the clothes (hairmass.settle), the coils
#    rest on the head, braids and balding styles show under a brimmed hat, and the hide mask keeps
#    skin next to a garment's opening (the hole under a coif's brow). Older files are stale.
# 7 (2026-11-15, hair follow-up): a plait starts in the cap's hair (the occiput, or behind the ear
#    for two) and lies on the cap and the nape; the coils over the ears are bent to the head and
#    rest on it all round. Older files are stale.
# 8 (2026-11-15, the carved look): hair and beards are CARVED (spikes/mannequin/garments/carve.py:
#    strands down the fall, lines gathered to the braid on bound hair, chips on short hair, the
#    wash in the cuts riding
#    COLOR_0.G) and every hem ends in a few big lobes seeded per soul (hairmass.lock_drop, the
#    `locks` param from head_plan). Older files are stale.
# 9 (2026-11-15, heads shape): the sheet's nose / mouth / jaw / eye_shape (and a Homely or Hideous
#    soul's dealt flaws, a Giant's heavy jaw) carve the head's form; the long face no longer narrows;
#    each soul's head is seeded. Older files are stale.
# 10 (2026-11-15, the carved hand): every hand is ONE mitten (spikes/mannequin/garments/mitten.py:
#    a block with the thumb cut free and three cut lines for the fingers, scaled to the body's
#    own hand, sewn to the wrist; the cuts ride COLOR_0.G like the hair's). Older files are stale.
# 11 (2026-11-15, fringe under a coif): the fringe's free edge runs uncut (hairmass.calm_hem), so its
#    curl no longer folds out through a groove at the brow; and the hide mask keeps skin that only
#    LOOKS under a curled edge (fit.hide_mask). Older files are stale.
# 12 (2026-11-20, barbette_fillet hair): hair renders below a barbette & fillet via HAIR_UNDER_BAND
#    (instead of hidden / coils_only), and the fillet and cheek strap lift cleanly over the hair.
#    Older files are stale.
BAKE_VERSION = 12

_DB_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_DB_DIR)
_REPO_DIR = os.path.dirname(_BACKEND_DIR)
_SPIKE_DIR = os.path.join(_REPO_DIR, "spikes", "mannequin")
_WORKER_SCRIPT = os.path.join(_SPIKE_DIR, "gamemap", "bake_worker.py")
_LOG_PATH = os.path.join(_REPO_DIR, "logs", "bodies.log")

_CID_RE = re.compile(r"^[0-9A-Za-z_-]{8,64}$")

_lock = threading.Lock()
_ENABLED: bool | None = None
_WORLD_DIR: str | None = None

# cid -> (key, ready, palette | None)
_index: dict[str, tuple[str, bool, dict | None]] = {}
# Monotonic timestamp of the last disk re-check for a not-ready cid (<= 1/s).
_checked_at: dict[str, float] = {}
# Lowest priority number already written for cid's current job (-1 if failed).
_job_prio: dict[str, int] = {}
# Most recent key queued/seen for cid; kept across invalidate() to drop stale jobs.
_last_key: dict[str, str] = {}
# Per-cid invalidation generation so an in-flight read cannot repopulate stale data.
_gen: dict[str, int] = {}

_worker_procs: list = []
_worker_log = None
# A dead worker slot is spawned again (a worker exits on its memory bound, or crashes), at most once a
# minute per slot, and given up after 5 in 10 minutes (a crash loop must not fork-bomb the PC).
_spawn_ctx: dict = {}                     # bdir, env, flags: what start_worker spawned with
_respawns: dict[int, list] = {}           # slot -> monotonic times of its respawns
_gave_up: set = set()
_next_check = 0.0


def _worker_count() -> int:
    """SOVEREIGN_BODY_WORKERS, else one worker per 4 logical cores, 1..4 (a 4-core PC gets 1)."""
    try:
        n = int(os.environ.get("SOVEREIGN_BODY_WORKERS", ""))
    except ValueError:
        n = max(1, min(4, (os.cpu_count() or 4) // 4))
    return max(1, min(16, n))


def _anny_python() -> str:
    env_py = os.environ.get("SOVEREIGN_ANNY_PY")
    if env_py:
        return os.path.abspath(os.path.expandvars(os.path.expanduser(env_py)))
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(home, "Documents", "sovereign-envs", "anny", "Scripts", "python.exe")


def enabled() -> bool:
    """True when the body bake service is active for this server process."""
    global _ENABLED, _WORLD_DIR
    if _ENABLED is not None:
        return _ENABLED
    with _lock:
        if _ENABLED is not None:
            return _ENABLED
        try:
            # SOVEREIGN_BODIES=1 forces the service ON past the NO_LLM / PROBE gates:
            # the HTTP smoke of the service itself runs model-less on a world copy.
            # Nothing else may set it (a probe that left bodies/ in its copy would).
            forced = os.environ.get("SOVEREIGN_BODIES") == "1"
            if os.environ.get("SOVEREIGN_BODIES") == "0" or (not forced and (
                os.environ.get("SOVEREIGN_NO_LLM") == "1"
                or os.environ.get("SOVEREIGN_PROBE") == "1"
            )):
                _ENABLED = False
                return False
            wd = world_paths.world_dir()
            if not wd:
                _ENABLED = False
                return False
            if not os.path.isfile(_anny_python()):
                _ENABLED = False
                return False
            if not os.path.isfile(_WORKER_SCRIPT):
                _ENABLED = False
                return False
            _WORLD_DIR = os.path.abspath(wd)
            _ENABLED = True
        except Exception:
            _ENABLED = False
        return _ENABLED


def bodies_dir() -> str | None:
    """<world_dir>/bodies with _jobs and _failed created on demand, or None."""
    if not enabled() or not _WORLD_DIR:
        return None
    bdir = os.path.join(_WORLD_DIR, "bodies")
    os.makedirs(os.path.join(bdir, "_jobs"), exist_ok=True)
    os.makedirs(os.path.join(bdir, "_failed"), exist_ok=True)
    return bdir


def _face_flaws(cid, physical_traits) -> list | None:
    """The concrete flaws portrait.py deals a Homely / Hideous soul (seeded `ugly:{cid}`, the soul's OWN
    cid, as the dossier does - so a twin's figure matches its own words): the figure's face follows the
    dealt flaws. portrait's OWN function, never a copy of its pool (the worker env cannot import the
    backend). None when they cannot be dealt: the caller then bakes nothing rather than caching an
    immutable figure without them (the GLB key hashes the flaws)."""
    out = []
    try:
        from db import portrait
        for t in ("Homely", "Hideous"):
            if t in (physical_traits or []):
                out += list(portrait._ugly_features(cid, t))
    except Exception as exc:
        print(f"[bodies] dealt face flaws unavailable for {cid!r}: {exc}")
        return None
    return out


def snapshot(conn, cid) -> dict | None:
    """Build one soul's job snapshot dict using the caller's Kuzu connection."""
    if conn is None or not isinstance(cid, str) or not _CID_RE.match(cid):
        return None
    from db import outfit_store, physique

    res = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.name, c.gender, c.dob, c.roles, coalesce(c.is_noble, false), c.physical_traits, c.physique, c.outfit",
        {"id": cid},
    )
    if not res.has_next():
        return None
    name, gender, dob, roles, is_noble, physical_traits, raw_phys, raw_outfit = res.get_next()

    p = physique.get_physique(raw_phys)
    if not p or not p.get("height_cm"):
        return None

    if not raw_outfit:
        return None
    try:
        o = json.loads(raw_outfit)
    except (TypeError, ValueError):
        return None
    if not isinstance(o, dict):
        return None
    worn = o.get("worn")
    # UNDRESSED (bug inbox 20261116-235829, user 11-17): nothing worn BECAUSE
    # it came off (dressing.undress keeps the set in `last`) is a body too -
    # the bare carved figure, or a linen shift under 18 (the adapter decides).
    # An outfit that was simply never filled still fails closed.
    stripped = isinstance(worn, dict) and not worn \
        and isinstance(o.get("last"), dict) and bool(o.get("last"))
    if not isinstance(worn, dict) or (not worn and not stripped):
        return None

    today = outfit_store._today(conn)
    age = outfit_store._age_on(dob, today)
    if age is None:
        return None
    # an old sheet lacks nose / mouth / jaw: derive them as the dossier and the portrait do (same stream).
    # Fail closed: a figure baked without them would be cached under a key that never changes.
    p = dict(p)
    if not all(p.get(k) for k in ("nose", "mouth", "jaw")):
        try:
            for k, v in physique.face_marks(p, cid=cid, sex=gender, age=age).items():
                p.setdefault(k, v)
        except Exception as exc:
            print(f"[bodies] face marks unavailable for {cid!r}: {exc}")
            return None
    face_flaws = _face_flaws(cid, physical_traits)
    if face_flaws is None:
        return None
    s_age = physique.shown_age(p, age)
    if s_age is None:
        s_age = age

    soul = outfit_store.soul_of(conn, cid, today=today)
    titles = list((soul.get("title_tiers") if soul else None) or [])
    religion_id = soul.get("religion_id") if soul else None

    # Fortnightly pregnancy bump (OI-4773): 14-day quantized gestation float
    # 0.0..1.0 from week 16 (day 112) to term (day 280) -> ~12 steps max.
    pregnant = 0.0
    if today is not None:
        try:
            pres = conn.execute(
                "MATCH (c:Character {id: $id}) RETURN c.pregnant_due, c.pregnant_since",
                {"id": cid},
            )
            if pres.has_next():
                pdue, psince = pres.get_next()
                if pdue is not None:
                    since_ord = psince.toordinal() if psince else (pdue.toordinal() - 280)
                    days_gone = max(0, today.toordinal() - since_ord)
                    if days_gone >= 112:
                        bucket = (days_gone - 112) // 14
                        pregnant = round(min(1.0, (bucket + 1) / 12.0), 3)
        except Exception:
            pregnant = 0.0

    return {
        "cid": cid,
        "face_flaws": face_flaws,
        "name": name or "",
        "gender": gender,
        "age": age,
        "shown_age": s_age,
        "roles": list(roles or []),
        "is_noble": bool(is_noble),
        "physical_traits": list(physical_traits or []),
        "physique": p,
        "outfit": {"worn": worn},
        "station": o.get("station"),
        "band": o.get("band"),
        "religion_id": religion_id,
        "titles": titles,
        "pregnant": pregnant,
    }


_ADAPTER = None  # the pure outfit adapter module; False once an import has failed


def _adapter():
    """spikes/mannequin/gamemap/adapter.py (PURE: json, pathlib, garment_map), imported by path under
    private names so it cannot collide with a backend module. None if it cannot be imported."""
    global _ADAPTER
    if _ADAPTER is None:
        try:
            import importlib.util
            import sys
            gm_dir = os.path.join(_SPIKE_DIR, "gamemap")
            mods = {}
            for name in ("garment_map", "adapter"):
                spec = importlib.util.spec_from_file_location(
                    "_sov_gamemap_" + name, os.path.join(gm_dir, name + ".py"))
                mod = importlib.util.module_from_spec(spec)
                if name == "adapter":
                    # adapter tries `from . import garment_map` and, run as a script, `import garment_map`:
                    # hand it ours for the second form, only for the span of the load
                    prev = sys.modules.get("garment_map")
                    sys.modules["garment_map"] = mods["garment_map"]
                    try:
                        spec.loader.exec_module(mod)
                    finally:
                        if prev is None:
                            sys.modules.pop("garment_map", None)
                        else:
                            sys.modules["garment_map"] = prev
                else:
                    spec.loader.exec_module(mod)
                mods[name] = mod
            _ADAPTER = mods["adapter"]
        except Exception as exc:
            print(f"[bodies] adapter import failed, keys fall back to the whole worn set: {exc}")
            _ADAPTER = False
    return _ADAPTER or None


def _shape_physique(p) -> dict:
    """The physique as the key hashes it: without the regrowth book-keeping (`hair_natural`, the
    length before a barber's cut, and `hair_grow_*`, its cursor) - they change no shape, and a key
    they moved would re-bake a figure for nothing (bugs/triaged/20261120-220110-i-would-like-to-
    be-able-to-change-my-hai). A sheet without them is returned as it is (no key moves)."""
    if not isinstance(p, dict) or not any(k == "hair_natural" or k.startswith("hair_grow_") for k in p):
        return p
    return {k: v for k, v in p.items() if k != "hair_natural" and not k.startswith("hair_grow_")}


def _body_fields(snap) -> list:
    raw_age = snap.get("shown_age")
    if raw_age is None:
        raw_age = snap.get("age", 30)
    age_i = int(raw_age)
    fields = [
        BAKE_VERSION,
        snap.get("gender"),
        age_i // 2,
        age_i >= 13,     # the child face rule ends at 13 (mapping.face_locals); 12 // 2 == 13 // 2
        age_i >= 18,
        _shape_physique(snap.get("physique") or {}),
        sorted(str(x) for x in (snap.get("physical_traits") or [])),
        snap.get("station"),
        snap.get("band"),
        snap.get("religion_id"),
        bool(snap.get("is_noble")),
        sorted(str(x) for x in (snap.get("roles") or [])),
        sorted(str(x) for x in (snap.get("titles") or [])),
        sorted(str(x) for x in (snap.get("face_flaws") or [])),
    ]
    preg = round(max(0.0, min(1.0, float(snap.get("pregnant") or 0.0))), 3)
    if preg > 0.0:
        # Append ONLY when > 0.0 so non-pregnant cached GLB keys never churn.
        # Version 2 marks the Fit2 post-solve pregnancy bump so older flat bakes refresh.
        fields.append(["pregnant", 2, preg])
    if str(snap.get("gender") or "")[:1].lower() != "f":
        # Append ONLY for non-female figures so cached female GLB keys never churn
        # (mapping.CHEST_MALE + fit2 male chest-depth cap & bust-circ gate leave
        # females and NEUTRAL bit-for-bit identical).
        fields.append(["male_chest", 1])
    return fields


def _hash16(parts) -> str:
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(canonical).hexdigest()[:16]


def _palette_of(adapted) -> dict:
    """The contract palette from adapter.adapt()'s: keyed by the piece id, which is the string the worker
    bakes into parts[i].extras.garment (one part per piece); the head covering's colours are in it."""
    pal = {}
    for g, p in (adapted.get("palette") or {}).items():
        raw_pat = str(p.get("pattern") or "").strip().lower()
        if raw_pat == "heraldic":
            pat = "heraldic"
        elif raw_pat in ("mi_parti", "mi-parti") or p.get("dye2_hex"):
            pat = "mi_parti"
        else:
            pat = "plain"
        pal[g] = {
            "hex": p.get("dye_hex"),
            "dye2_hex": p.get("dye2_hex"),
            "trim_hex": p.get("trim_hex"),
            "lining_hex": p.get("lining_hex"),
            "fabric": p.get("fabric"),
            "pattern": pat,
        }
    return pal


def key_and_palette(snap) -> tuple[str, dict | None]:
    """(key, palette). The key hashes the body fields plus the adapter's `mapped_pieces` (piece id + params:
    the shape of the dressed figure); dye, dye2, trim and lining colours, fabric and the mi-parti pattern
    are NOT in it: they are the palette. If the adapter cannot be used the key is the whole worn set (as
    before) and the palette is None (the client then paints from the file)."""
    ad = _adapter()
    if ad is not None:
        try:
            out = ad.adapt(snap)
            return _hash16(_body_fields(snap) + ["geometry", out["mapped_pieces"]]), _palette_of(out)
        except Exception as exc:
            print(f"[bodies] adapt failed for {snap.get('cid')!r}, whole-worn-set key: {exc}")
    return _hash16(_body_fields(snap) + ["worn", (snap.get("outfit") or {}).get("worn") or {}]), None


def key_of(snap) -> str:
    """16 lowercase hex chars (first 16 of SHA-1): the geometry key (see key_and_palette)."""
    return key_and_palette(snap)[0]


def _write_job_atomic(jobs_dir: str, key: str, job: dict) -> None:
    tmp_path = os.path.join(jobs_dir, f"{key}.json.tmp")
    job_path = os.path.join(jobs_dir, f"{key}.json")
    payload = json.dumps(job, ensure_ascii=False, separators=(",", ":"))
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(payload)
    try:
        os.replace(tmp_path, job_path)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _lower_job_priority(jobs_dir: str, key: str, priority: int, out_path: str | None = None) -> int:
    """Lower a queued job's priority - and, given `out_path`, point it at THIS world's figure file.
    A job's "out" is an absolute path, and a world copied from another (a tutorial template, a backup,
    a probe copy) carries the source's jobs: 11-22, tutoria shipped Lachlan Combe's job aimed at the dev
    PC's test world, every player's worker refused it ("out is outside the bodies folder") and his page
    stayed a wisp in every new game."""
    job_path = os.path.join(jobs_dir, f"{key}.json")
    if not os.path.exists(job_path):
        return priority
    try:
        with open(job_path, "r", encoding="utf-8") as f:
            job = json.load(f)
    except (OSError, ValueError, TypeError):
        return priority
    if not isinstance(job, dict):
        return priority
    try:
        cur_prio = int(job.get("priority", 2))
    except (TypeError, ValueError):
        cur_prio = 2
    moved = bool(out_path) and os.path.normcase(os.path.abspath(str(job.get("out") or ""))) \
        != os.path.normcase(os.path.abspath(out_path))
    if moved:
        job["out"] = os.path.abspath(out_path)
    if priority < cur_prio or moved:
        job["priority"] = int(min(priority, cur_prio))
        try:
            _write_job_atomic(jobs_dir, key, job)
        except OSError:
            return cur_prio
        return int(min(priority, cur_prio))
    return cur_prio


def _failed_for_path(failed_path: str) -> bool:
    """True when a _failed record is the worker refusing a job whose "out" lay outside its bodies
    folder (bake_worker: 'out is outside the bodies folder') - a stale copied path, not a failed bake."""
    try:
        with open(failed_path, "r", encoding="utf-8") as f:
            return "out is outside the bodies folder" in f.read()
    except OSError:
        return False


def _unlink_if_owned(job_path: str, cid: str) -> None:
    try:
        with open(job_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("cid") == cid:
            os.unlink(job_path)
    except (OSError, ValueError, TypeError):
        pass


def _drop_stale_jobs(jobs_dir: str, cid: str, keep_key: str) -> None:
    """Remove waiting job files for `cid` superseded by `keep_key`."""
    prev_k = _last_key.get(cid)
    if prev_k is not None:
        if prev_k != keep_key:
            _unlink_if_owned(os.path.join(jobs_dir, f"{prev_k}.json"), cid)
    else:
        # First sight of cid in this process: sweep any pre-restart stale job for cid.
        keep_name = f"{keep_key}.json"
        try:
            with os.scandir(jobs_dir) as it:
                for entry in it:
                    if entry.is_file() and entry.name.endswith(".json") and entry.name != keep_name:
                        _unlink_if_owned(entry.path, cid)
        except OSError:
            pass
    _last_key[cid] = keep_key


def _out(key, ready, palette) -> dict:
    out = {"key": key, "ready": ready}
    if palette is not None:
        out["palette"] = palette
    return out


def body_for(conn, cid, priority=2) -> dict | None:
    """Return {"key": k, "ready": bool, "palette": {...}} (queuing a job if needed), or None.
    "palette" is absent when the adapter is unavailable."""
    try:
        if not enabled() or not isinstance(cid, str) or not _CID_RE.match(cid):
            return None
        _respawn_dead_workers()
        prio = int(priority)
        for attempt in range(2):
            now = time.monotonic()
            with _lock:
                cached = _index.get(cid)
                if cached is not None:
                    k, ready, pal = cached
                    if ready:
                        return _out(k, True, pal)
                    bdir = bodies_dir()
                    if not bdir:
                        return None
                    prev_prio = _job_prio.get(cid, 999)
                    if prev_prio >= 0 and prio < prev_prio:
                        _job_prio[cid] = _lower_job_priority(os.path.join(bdir, "_jobs"), k, prio)
                    if now - _checked_at.get(cid, 0.0) >= 1.0:
                        glb_path = os.path.join(bdir, cid, f"{k}.glb")
                        if os.path.exists(glb_path):
                            _index[cid] = (k, True, pal)
                            _checked_at.pop(cid, None)
                            _job_prio.pop(cid, None)
                            return _out(k, True, pal)
                        _checked_at[cid] = now
                    return _out(k, False, pal)
                gen0 = _gen.get(cid, 0)

            snap = snapshot(conn, cid)
            if snap is None:
                return None
            k, pal = key_and_palette(snap)

            bdir = bodies_dir()
            if not bdir:
                return None
            cid_dir = os.path.join(bdir, cid)
            glb_path = os.path.join(cid_dir, f"{k}.glb")
            jobs_dir = os.path.join(bdir, "_jobs")
            failed_path = os.path.join(bdir, "_failed", f"{k}.json")

            with _lock:
                if _gen.get(cid, 0) != gen0 and attempt == 0:
                    continue

                _drop_stale_jobs(jobs_dir, cid, k)

                if os.path.exists(glb_path):
                    _index[cid] = (k, True, pal)
                    _checked_at.pop(cid, None)
                    _job_prio.pop(cid, None)
                    return _out(k, True, pal)

                if os.path.exists(failed_path) and _failed_for_path(failed_path):
                    # failed only because the job aimed outside this world (a copied
                    # world's stale path, see _lower_job_priority): not a bake failure
                    try:
                        os.unlink(failed_path)
                    except OSError:
                        pass
                if os.path.exists(failed_path):
                    eff_prio = -1
                else:
                    os.makedirs(cid_dir, exist_ok=True)
                    job_path = os.path.join(jobs_dir, f"{k}.json")
                    if os.path.exists(job_path):
                        eff_prio = _lower_job_priority(jobs_dir, k, prio, out_path=glb_path)
                    else:
                        _write_job_atomic(
                            jobs_dir,
                            k,
                            {
                                "cid": cid,
                                "key": k,
                                "priority": prio,
                                "out": os.path.abspath(glb_path),
                                "snapshot": snap,
                            },
                        )
                        eff_prio = prio

                _index[cid] = (k, False, pal)
                _checked_at[cid] = time.monotonic()
                _job_prio[cid] = eff_prio
                return _out(k, False, pal)
        return None
    except Exception as exc:
        print(f"[bodies] body_for({cid!r}) failed: {exc}")
        return None


def invalidate(cid) -> None:
    """Drop one cid from the in-memory index so the next body_for recomputes its key."""
    try:
        if not cid:
            return
        with _lock:
            _index.pop(cid, None)
            _checked_at.pop(cid, None)
            _job_prio.pop(cid, None)
            _gen[cid] = _gen.get(cid, 0) + 1
    except Exception:
        pass


def invalidate_many(cids) -> None:
    """Drop multiple cids from the in-memory index. Never raises."""
    try:
        if not cids:
            return
        items = list(cids)
        with _lock:
            for cid in items:
                if cid:
                    _index.pop(cid, None)
                    _checked_at.pop(cid, None)
                    _job_prio.pop(cid, None)
                    _gen[cid] = _gen.get(cid, 0) + 1
    except Exception:
        pass


def status(conn, cids) -> dict:
    """Poll status for up to 64 character ids, raising pending jobs to priority 1."""
    if not cids:
        return {}
    out = {}
    for cid in list(cids)[:64]:
        out[cid] = body_for(conn, cid, priority=1)
    return out


def start_worker() -> None:
    """Spawn the CPU-bound Anny bake workers (N of them) if enabled and not already running."""
    global _worker_procs, _worker_log
    try:
        if not enabled():
            return
        bdir = bodies_dir()
        if not bdir:
            return
        with _lock:
            if any(p.poll() is None for p in _worker_procs):
                return
            stop_file = os.path.join(bdir, "_stop")
            try:
                os.unlink(stop_file)
            except OSError:
                pass
            os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
            if _worker_log is not None:
                try:
                    _worker_log.close()
                except Exception:
                    pass
            _worker_log = open(_LOG_PATH, "a", encoding="utf-8")
            # Measured 11-14 on a 32-core PC: a body solve is NOT thread-bound (the same four jobs took
            # 18.1 s at 8 threads and 17.5 s at 2), so threads buy nothing and more PROCESSES are the lever:
            # N workers (SOVEREIGN_BODY_WORKERS, default one per 4 cores, 1..4) with 2 threads each.
            env = os.environ.copy()
            env["OMP_NUM_THREADS"] = "2"
            env["MKL_NUM_THREADS"] = "2"
            env["CUDA_VISIBLE_DEVICES"] = "-1"
            # The body model's built cache (~2.6 GB of safetensors) beside the
            # venv the workers run in: <envs>/anny-cache in dev, runtime/anny-cache
            # in the distributable. spikes/mannequin/common.py's own default is a
            # path on the dev PC; on any other machine its mkdir is refused and
            # every worker dies (Neon, dist-8 review 11-22).
            if not env.get("ANNY_CACHE_DIR"):
                _venv = os.path.dirname(os.path.dirname(_anny_python()))
                env["ANNY_CACHE_DIR"] = os.path.join(os.path.dirname(_venv), "anny-cache")
            env.pop("SOVEREIGN_FACE_V1", None)   # the look sheets' BEFORE switch: never in the game's bake
            flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) if os.name == "nt" else 0
            _spawn_ctx.update(bdir=bdir, env=env, flags=flags)
            _respawns.clear()
            _gave_up.clear()
            _worker_procs = [_spawn(i) for i in range(_worker_count())]
    except Exception as exc:
        print(f"[bodies] start_worker failed: {exc}")


def _spawn(i):
    c = _spawn_ctx
    return subprocess.Popen(
        [_anny_python(), _WORKER_SCRIPT, "--bodies", c["bdir"]],
        cwd=_SPIKE_DIR,
        stdout=_worker_log,
        stderr=_worker_log,
        env=dict(c["env"], SOVEREIGN_WORKER_INDEX=str(i)),
        creationflags=c["flags"],
    )


def _respawn_dead_workers() -> None:
    """Spawn a dead worker slot again (checked at most every 5 s, from body_for). Never while
    stopping: stop_worker empties _worker_procs first, and the _stop file is honoured."""
    global _next_check
    now = time.monotonic()
    if now < _next_check or not _worker_procs:
        return
    _next_check = now + 5.0
    try:
        with _lock:
            if not _worker_procs or not _spawn_ctx or os.path.exists(os.path.join(_spawn_ctx["bdir"], "_stop")):
                return
            for i, p in enumerate(_worker_procs):
                if p.poll() is None or i in _gave_up:
                    continue
                hist = [t for t in _respawns.get(i, []) if now - t < 600.0]
                _respawns[i] = hist
                if hist and now - hist[-1] < 60.0:
                    continue
                if len(hist) >= 5:
                    _gave_up.add(i)
                    print(f"[bodies] !!! worker {i} died 6 times in 10 min (last exit {p.returncode}): "
                          f"NOT respawning it; see {_LOG_PATH}")
                    continue
                print(f"[bodies] worker {i} died (exit {p.returncode}): respawning ({len(hist) + 1} in 10 min)")
                _worker_procs[i] = _spawn(i)
                hist.append(now)
    except Exception as exc:
        print(f"[bodies] worker respawn failed: {exc}")


def stop_worker() -> None:
    """Signal <bodies>/_stop, wait up to 3s in all, and terminate any worker still alive."""
    global _worker_procs, _worker_log
    try:
        with _lock:
            procs = _worker_procs
            _worker_procs = []
            log_fh = _worker_log
            _worker_log = None
        if not enabled() and not procs:
            return
        if enabled() and _WORLD_DIR:
            bdir = bodies_dir()
            if bdir:
                try:
                    with open(os.path.join(bdir, "_stop"), "a", encoding="utf-8"):
                        pass
                except OSError:
                    pass
        deadline = time.monotonic() + 3.0
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        if log_fh is not None:
            try:
                log_fh.close()
            except Exception:
                pass
    except Exception as exc:
        print(f"[bodies] stop_worker failed: {exc}")


def resume() -> int:
    """Clean *.tmp leftovers in _jobs and <cid>/ folders and return waiting job count."""
    try:
        if not enabled():
            return 0
        bdir = bodies_dir()
        if not bdir:
            return 0
        waiting = 0
        with _lock:
            jobs_dir = os.path.join(bdir, "_jobs")
            with os.scandir(jobs_dir) as it:
                for entry in it:
                    if not entry.is_file():
                        continue
                    if entry.name.endswith(".tmp"):
                        try:
                            os.unlink(entry.path)
                        except OSError:
                            pass
                    elif entry.name.endswith(".json"):
                        waiting += 1
            with os.scandir(bdir) as it:
                for entry in it:
                    if not entry.is_dir() or not _CID_RE.match(entry.name):
                        continue
                    try:
                        with os.scandir(entry.path) as sub:
                            for f in sub:
                                if f.is_file() and f.name.endswith(".tmp"):
                                    try:
                                        os.unlink(f.path)
                                    except OSError:
                                        pass
                    except OSError:
                        pass
        return waiting
    except Exception as exc:
        print(f"[bodies] resume failed: {exc}")
        return 0
