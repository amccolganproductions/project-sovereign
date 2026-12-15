"""The bake worker: one long-lived process that turns job files into packed figure files.

    cd spikes/mannequin
    <anny python> gamemap/bake_worker.py --bodies <world_dir>/bodies

The contract is gamemap/GAME_INTERFACE.md ("The worker"). Per job: solve THIS soul's body from
job["snapshot"] (the same solver and baker as gamemap/bake_bodies.py, for [soul, neutral]), dress it
through adapter.adapt (the same dressing as gamemap/dress_game.py), pack it (shipasset/pack.py),
write job["out"] atomically, delete the job.

Paths. Several workers may share one <bodies> folder. A worker CLAIMS a job by creating
_jobs/_claimed/<key>.json with O_CREAT|O_EXCL and its pid inside (exclusive: the loser gets
FileExistsError and takes the next job). NOT by renaming the job away: measured 11-14, os.replace
of one source to different names from four processes "succeeds" in several of them on Windows (400
files claimed 1321 times). The job file stays in _jobs until the bake is done, as with one worker;
workers skip jobs that have a claim. A worker that finds claims of dead workers (pid gone, or older
than 20 min) deletes them on start, which makes their jobs waiting again. Every intermediate lives in the worker's OWN scratch <bodies>/_work/w<pid>/
(bake/ is its MANNEQUIN_OUT: bodies_cache, souls, poses, shape2; deleted when it exits, and dead
workers' folders are swept on start). SHARED, read-mostly and written atomically (tmp + os.replace):
the garment bindings in _work/garments/ (a binding built by one worker is reused by the others; the
ship bake's are COPIED in, read-only on it) and the solve cache in _work/solve_cache/ (per-soul fits
and the neutral's). Nothing is written to spikes/mannequin/out/ (one empty-dir mkdir by the shared
modules aside, which already exist there).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import sys
import threading
import time
import traceback

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
SHIP = SPIKE / "out" / "ship_bake"

_ap = argparse.ArgumentParser()
_ap.add_argument("--bodies", required=True)
ARGS = _ap.parse_args()
BODIES = pathlib.Path(ARGS.bodies).resolve()
JOBS = BODIES / "_jobs"
FAILED = BODIES / "_failed"
STOP = BODIES / "_stop"
CLAIMED = JOBS / "_claimed"
WORKDIR = BODIES / "_work" / f"w{os.getpid()}"       # this worker's own scratch
CACHE_DIR = BODIES / "_work" / "solve_cache"          # shared, atomic writes
SHARED_GARMENTS = BODIES / "_work" / "garments"       # shared bindings, atomic writes
OLD_GARMENTS = BODIES / "_work" / "bake" / "garments"  # the single-worker layout: read as a seed
GB = WORKDIR / "bake"                                 # MANNEQUIN_OUT: per worker (bodies, poses, shape2)
for d in (JOBS, FAILED, CLAIMED, SHARED_GARMENTS, CACHE_DIR, WORKDIR, GB):
    d.mkdir(parents=True, exist_ok=True)
WORKER_TAG = os.environ.get("SOVEREIGN_WORKER_INDEX", "")   # a log prefix, set by the server


def pid_alive(pid):
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.OpenProcess.restype = ctypes.c_void_p
            k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            h = k.OpenProcess(0x1000, False, int(pid))         # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_uint32()
            k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            k.CloseHandle.argtypes = [ctypes.c_void_p]
            k.CloseHandle(ctypes.c_void_p(h))
            return bool(ok) and code.value == 259               # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def sweep_dead_workers():
    """Drop the claims of dead workers (their jobs wait again) and delete their scratch folders."""
    for c in list(CLAIMED.glob("*.json")):
        try:
            pid = int(c.read_text(encoding="utf-8").strip() or 0)
            if not pid_alive(pid) or (time.time() - c.stat().st_mtime) > 1200:
                c.unlink()
                print(f"dropped the claim of dead worker {pid}: {c.stem}", flush=True)
        except (OSError, ValueError):
            pass
    for d in (BODIES / "_work").glob("w[0-9]*"):
        try:
            if d.is_dir() and int(d.name[1:]) != os.getpid() and not pid_alive(int(d.name[1:])):
                shutil.rmtree(d, ignore_errors=True)
        except ValueError:
            pass


def safe_replace(tmp, dst):
    """os.replace that rides out Windows' PermissionError while another worker has dst open (a reader
    mid-np.load); if it never lets go, dst already holds an identical file: drop the tmp."""
    for _ in range(40):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            time.sleep(0.05)
    pathlib.Path(tmp).unlink(missing_ok=True)
    if not pathlib.Path(dst).exists():
        raise PermissionError(f"could not write {dst}")


def atomic_copy(src, dst):
    tmp = dst.with_name(f"{dst.name}.{os.getpid()}.tmp")
    shutil.copy2(src, tmp)
    safe_replace(tmp, dst)

os.environ["MANNEQUIN_OUT"] = str(GB)
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
for p in (HERE, SPIKE / "shape2", SPIKE / "ship", SPIKE):
    sys.path.insert(0, str(p))

_T0 = time.perf_counter()
import numpy as np  # noqa: E402
import torch  # noqa: E402

import common  # noqa: E402  (OUT = GB)
from garments import base  # noqa: E402  (GOUT = GB/garments)
import bodies as bodies_mod  # noqa: E402
import fit2  # noqa: E402  (its OUT = GB/shape2)
import mapping as mapping_mod  # noqa: E402  (hashed into _FIT_SRC)

assert common.OUT == GB, common.OUT

# the bindings are SHARED between the workers: every write is tmp + os.replace, so a reader never sees
# half a file, and one worker's new binding serves the others. (base.GOUT is read at call time.)
base.GOUT = SHARED_GARMENTS


def _atomic_save_binding(key, data, meta):
    final = base.GOUT / f"{key}.npz"
    tmp = base.GOUT / f"{key}.{os.getpid()}.tmp.npz"
    np.savez_compressed(tmp, **data, meta=json.dumps(meta))
    safe_replace(tmp, final)
    return final


base.save_binding = _atomic_save_binding


def _drop_stale_bindings():
    """A binding is cached by garment id, so a CHANGED garment module would go on being worn in
    its old shape for ever (11-14: the great helm stayed 27 cm wide after its fix until its .npz
    was deleted by hand). Stamp the cache with a hash of the garment sources; on a mismatch drop
    every cached binding (they rebuild on first use; the ship bake's are re-seeded below).
    The stamp is written FIRST, so of several workers starting together only one clears."""
    import hashlib
    h = hashlib.sha1()
    for f in sorted((SPIKE / "garments").glob("*.py")) + [SPIKE / "head_plan.py"]:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    want = h.hexdigest()
    stamp = SHARED_GARMENTS / ".sources"
    try:
        if stamp.exists() and stamp.read_text(encoding="utf-8").strip() == want:
            return
        SHARED_GARMENTS.mkdir(parents=True, exist_ok=True)
        tmp = SHARED_GARMENTS / f".sources.{os.getpid()}.tmp"
        tmp.write_text(want, encoding="utf-8")
        safe_replace(tmp, stamp)
        n = 0
        for d in (SHARED_GARMENTS, OLD_GARMENTS):
            for f in d.glob("*.npz"):
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
        print(f"garment sources changed: dropped {n} cached bindings", flush=True)
    except OSError as ex:
        print(f"binding stamp check skipped: {ex}", flush=True)


_drop_stale_bindings()

# seed the bindings the ship bake authored (read-only on the ship bake), and a single-worker layout's
for src_dir in (SHIP / "garments", OLD_GARMENTS):
    for f in src_dir.glob("*.npz"):
        dst = SHARED_GARMENTS / f.name
        if not dst.exists():
            try:
                atomic_copy(f, dst)
            except OSError:
                pass
shutil.copy2(SHIP / "poses.json", GB / "poses.json")

# bake_ship and dress_wardrobe each assert common.OUT == the ship bake while they import (and
# bake_ship resets MANNEQUIN_OUT): step round that for the two imports only, as dress_game does
common.OUT = SHIP
import bake_ship  # noqa: E402
import dress_wardrobe as dw  # noqa: E402

common.OUT = GB
os.environ["MANNEQUIN_OUT"] = str(GB)
assert base.OUT == GB

# ONE PART PER PIECE. dress_wardrobe.assemble merges small accessories (belt, pouch, dagger...) that share
# a colour signature into one primitive, so two pieces that happen to share a colour could never be
# re-dyed apart, and the merge would make the geometry depend on colour. The palette (a dye change with no
# re-bake) needs every piece its own part, named by its own garment string. merge_small only ever merges;
# the identity is exactly its output for a worn set whose signatures are all different. Patched HERE, in
# this worker process; the spike's batch scripts (own processes) keep the merge.
dw.merge_small = lambda gparts: gparts

import adapter  # noqa: E402
from garments import REGISTRY  # noqa: E402

sys.path.insert(0, str(SPIKE / "shipasset"))
import pack  # noqa: E402

# the solve depends on fit2.py AND the tables (mapping.py) and model builder (common.py) it reads:
# hashing fit2 alone silently reused stale solves after a mapping edit
_FIT_SRC = hashlib.sha1(b"".join(pathlib.Path(f).read_bytes() for f in
                                 (fit2.__file__, mapping_mod.__file__, common.__file__))).hexdigest()
_REF = common.build_model(common.REF_TOPOLOGY)
_LOD = common.build_model(common.LOD_TOPOLOGY)
_NEUTRAL_REF = None     # the ship bake's neutral vertices, for the per-job sanity check
try:
    _z = np.load(SHIP / "bodies_cache.npz")
    _NEUTRAL_REF = _z["V"][list(_z["cids"]).index("neutral")]
except Exception:
    pass


def log(msg):
    print(f"[w{WORKER_TAG}] {msg}" if WORKER_TAG else msg, flush=True)


# ---- parent / stop -------------------------------------------------------------------------
class ParentWatch:
    def __init__(self):
        self.ppid = os.getppid()
        self.h = None
        if os.name == "nt":
            try:
                import ctypes
                k = ctypes.windll.kernel32
                k.OpenProcess.restype = ctypes.c_void_p
                k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
                self.h = k.OpenProcess(0x00100000, False, self.ppid)   # SYNCHRONIZE
                self.k = k
            except Exception:
                self.h = None

    def gone(self):
        if self.h:
            return self.k.WaitForSingleObject(self.h, 0) == 0         # signalled = exited
        return os.getppid() != self.ppid


WATCH = ParentWatch()


# ---- the memory bound ----------------------------------------------------------------------
# No one job may eat the machine (12-09: a hair binding whose boundary walk never closed grew the
# worker ~5 GB every 30 s to 69 GB commit and ran the PC out of memory, twice). A watcher thread reads
# this process's private bytes; over the bound DURING a job it raises JobTooBig in the main thread,
# which fails the job into _failed through the ordinary path (and the worker exits after it if the
# memory does not come back); if the main thread is stuck in native code and does not let go, it
# writes the _failed record itself, drops the job, its claim and out.tmp, and exits the worker.
# JobTooBig is a BaseException: the bake's own `except Exception:` fallbacks must not swallow it and
# ship a half-made figure. It can only fire before the figure is published (_end_job, under _LOCK,
# clears the job and cancels a pending one), so a published .glb never gets a _failed record. A normal figure peaks ~1-2 GB (measured 12-09); a list or array growing by
# reallocation briefly holds old and new copies, so the peak can pass the bound by ~1.7x before the
# job unwinds (measured: bound 4 GB, peak 7.6 GB, back to 0.8 GB). SOVEREIGN_BAKE_MEM_GB overrides.
MEM_LIMIT_GB = float(os.environ.get("SOVEREIGN_BAKE_MEM_GB", "6"))


class JobTooBig(BaseException):
    pass


def private_gb():
    """This process's private (commit) bytes, GB; 0 where it cannot be read (off Windows: the game
    ships for Windows only, and a peak-RSS reading would trip every job after one big one)."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes
        import ctypes.wintypes as wt

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
                "PrivateUsage")]
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD]
        m = PMC()
        m.cb = ctypes.sizeof(m)
        if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(m), m.cb):
            return 0.0
        return m.PrivateUsage / 2 ** 30
    except Exception:
        return 0.0


_ACTIVE = {}       # the job in hand: key, cid, job/claim/out paths (empty between jobs and once published)
_TRIPPED = {}      # the bound's message for the JobTooBig it raised (an async exception has no text)
_LOCK = threading.Lock()
_MAIN_ID = threading.main_thread().ident


def _async_exc(exc):
    import ctypes
    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(_MAIN_ID),
                                               ctypes.py_object(exc) if exc is not None else None)


def _end_job():
    """The job leaves the guard's reach: no JobTooBig fires for it from here, and a pending one is
    cancelled. Called before the figure is published and again as the job's handling ends."""
    with _LOCK:
        if _ACTIVE.pop("fired", False):
            _async_exc(None)
        _ACTIVE.clear()


def _mem_guard():
    while True:
        time.sleep(0.5)
        job = dict(_ACTIVE)
        if not job or job.get("fired") or private_gb() <= MEM_LIMIT_GB:
            continue
        gb = private_gb()
        msg = (f"JobTooBig: the worker reached {gb:.1f} GB private bytes (bound {MEM_LIMIT_GB:g} GB, "
               f"SOVEREIGN_BAKE_MEM_GB) baking {job['cid']} key {job['key']}")
        with _LOCK:
            if _ACTIVE.get("key") != job["key"] or _ACTIVE.get("fired"):
                continue                           # published or ended meanwhile
            _ACTIVE["fired"] = True
            _TRIPPED["msg"] = msg
            _async_exc(JobTooBig)
        log(f"MEMORY BOUND {msg}")
        for _ in range(30):                        # 15 s for the main thread to unwind the job
            time.sleep(0.5)
            if _ACTIVE.get("key") != job["key"]:
                break
        else:
            if private_gb() > MEM_LIMIT_GB and not pathlib.Path(job["out"]).exists():
                # stuck in native code: fail it from here and go
                write_failed(job["key"], job["cid"], msg + " (stuck: the worker exited)")
                for f in (job["path"], job["claim"], job["out"] + ".tmp"):
                    pathlib.Path(f).unlink(missing_ok=True)
                log(f"FAILED {job['cid']} key {job['key']}: {msg}; the worker exits")
                os._exit(3)


def should_exit():
    return STOP.exists() or WATCH.gone()


# ---- the one-soul pipeline -----------------------------------------------------------------
def _load_or_solve(path, records):
    """A Fit2 over `records`, cached whole in `path`."""
    if path.exists():
        try:
            c = torch.load(path, weights_only=False)
            fit = fit2.Fit2.__new__(fit2.Fit2)
            fit.__dict__.update(c["state"])
            return fit, True
        except Exception:
            path.unlink(missing_ok=True)
    fit = fit2.Fit2(_REF, records, verbose=False)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    torch.save({"state": fit.__dict__}, tmp)
    safe_replace(tmp, path)
    return fit, False


def merge_fits(fa, fb):
    """One Fit2 state for the batch [fa's records, fb's records] from two separately solved fits.
    Each record's solve is independent in Fit2 (Adam on a summed loss, per-record parameters), so this
    only concatenates along the batch axis; a control label one fit left inactive is 0 there (tanh(0))."""
    m = fit2.Fit2.__new__(fit2.Fit2)
    m.__dict__.update(fa.__dict__)
    cat = lambda x, y: torch.cat([x, y], 0)
    m.records = list(fa.records) + list(fb.records)
    m.tone = list(fa.tone) + list(fb.tone)
    m.neutral = list(fa.neutral) + list(fb.neutral)
    for k in ("scale", "h_param", "w_param", "rest_vertices", "heads", "height_m", "mass_kg", "t_h", "t_m"):
        setattr(m, k, cat(getattr(fa, k), getattr(fb, k)))
    for k in ("fixed", "t_g", "measured"):
        setattr(m, k, {g: cat(getattr(fa, k)[g], getattr(fb, k)[g]) for g in getattr(fa, k)})
    active = list(dict.fromkeys(list(fa.active) + list(fb.active)))
    m.active = active
    zero = lambda f: torch.zeros(len(f.records), dtype=torch.float32)
    m.locals = {l: cat(fa.locals[l] if l in fa.locals else zero(fa), fb.locals[l] if l in fb.locals else zero(fb))
                for l in active}
    m.prior = {l: cat(fa.prior[l] if l in fa.prior else zero(fa), fb.prior[l] if l in fb.prior else zero(fb))
               for l in active}
    return m


_NEUTRAL_FIT = None


def neutral_fit():
    """The neutral body's solve, once per worker (from solve_cache/neutral_<fit2 hash>.pt after the first)."""
    global _NEUTRAL_FIT
    if _NEUTRAL_FIT is None:
        _NEUTRAL_FIT, _ = _load_or_solve(CACHE_DIR / f"neutral_{_FIT_SRC[:16]}.pt", [bodies_mod.NEUTRAL])
    return _NEUTRAL_FIT


def solve_one(snap, adapted):
    """Solve the soul alone, merge the neutral's fit, and write bodies_cache.npz, body_<cid>.glb,
    souls.json, ... into GB through the batch baker."""
    soul = dict(adapted["soul"])
    soul["describe"] = snap.get("why", "")
    recs = [soul, bodies_mod.NEUTRAL]
    # the body solve does not see the hair's style or its regrowth book-keeping: a chosen style or
    # a barber's cursor reuses the solved body (bugs/triaged/20261120-220110-...-change-my-hai);
    # hair_length stays in, as it always was (every existing _s.pt key holds it)
    # (nor the hair-way stamp, physique.HAIR_WAY_KEY, 2026-12-10: it picks a style, not a body)
    phys_key = {k: v for k, v in (soul["physique"] or {}).items()
                if k not in ("hair_style", "hair_natural", "hair_way") and not k.startswith("hair_grow_")}
    cache = CACHE_DIR / (hashlib.sha1(json.dumps(
        [_FIT_SRC, soul["cid"], phys_key, soul.get("pheno_override"), soul.get("age"), soul.get("gender"),
         soul.get("physical_traits"), soul.get("pregnant"), soul.get("face_flaws"), mapping_mod.FACE_V2],
        sort_keys=True, default=str).encode()).hexdigest()[:24] + "_s.pt")
    hit = {"v": False}

    def solver(records, resolve=False):
        fs, hit["v"] = _load_or_solve(cache, [records[0]])
        return _REF, _LOD, merge_fits(fs, neutral_fit())

    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):      # the batch baker's per-body chatter
        bake_ship.bake_bodies(resolve=False, records=recs, out_dir=GB, solver=solver)
    if _NEUTRAL_REF is not None:
        a = np.load(GB / "bodies_cache.npz")
        d = float(np.abs(a["V"][list(a["cids"]).index("neutral")] - _NEUTRAL_REF).max())
        if d > 1e-4:
            raise RuntimeError(f"neutral differs from the ship bake's by {d * 1000:.3f} mm: bindings would not fit")
    return hit["v"]


def dress_one(snap, adapted, out_path):
    cid = snap["cid"]
    bds = base.load_bodies()
    neutral = bds["neutral"]
    soul = dict(adapted["soul"])
    spec = [(g["gid"], g["params"], g["extras"]) for g in adapted["spec"] if g["gid"] in REGISTRY]
    s2 = dict(adapted["soul"])
    head_items = dw.head(soul, s2, spec)
    hx = adapted["head_extras"]
    hg = adapted["outfit_values"]["head"].get("g")
    fixed = []
    for g, p, e in head_items:
        if hx and g == hg and e.get("slot") == "head":
            e = dict(e, **hx)
            e["dye"] = adapted["outfit_values"]["head"].get("dye", e.get("dye"))
        fixed.append((g, p, e))
    full = spec + fixed
    items = dw.make_items(full, neutral)
    counts = dw.assemble(cid, bds[cid], neutral, items, out_path,
                         {"wardrobe": [g for g, _, _ in full], "game_map": True}, bake_dir=GB)
    if len(counts) - 1 > 254:                           # COLOR_0.A = part index / 255
        raise RuntimeError(f"{len(counts) - 1} parts: more than the 254 a part index can name")
    return counts


def clean_intermediates(cid):
    for p in list(GB.glob("body_*.glb")) + list(GB.glob("dressed_*.glb")) + [GB / "bodies_cache.npz", GB / "souls.json"]:
        p.unlink(missing_ok=True)
    for p in WORKDIR.glob("*"):
        if p.is_file():
            p.unlink(missing_ok=True)


def run_job(job):
    snap = job["snapshot"]
    out = pathlib.Path(job["out"])
    adapted = adapter.adapt(snap)
    t0 = time.perf_counter()
    hit = solve_one(snap, adapted)
    t1 = time.perf_counter()
    dressed = WORKDIR / f"dressed_{snap['cid']}.glb"
    counts = dress_one(snap, adapted, dressed)
    t2 = time.perf_counter()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    pack.pack_one(dressed, tmp)
    _end_job()                                          # past the memory bound's reach: publish
    os.replace(tmp, out)
    t3 = time.perf_counter()
    return dict(solve=t1 - t0, dress=t2 - t1, pack=t3 - t2, tris=counts["total_triangles"], cache=hit)


# ---- the loop ------------------------------------------------------------------------------
_BAD_READS = {}


def next_job():
    """(path, job) of the lowest priority number then oldest file; None if nothing is readable."""
    cands = []
    for p in JOBS.glob("*.json"):
        try:
            if (CLAIMED / p.name).exists():               # another worker is on it
                continue
            cands.append((p, p.stat().st_mtime))
        except OSError:
            pass
    waiting = len(cands)
    parsed = []
    for p, mt in cands:
        try:
            job = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(job, dict) or not job.get("out") or not isinstance(job.get("snapshot"), dict):
                raise ValueError("not a job")
            _BAD_READS.pop(p.name, None)
            parsed.append((int(job.get("priority", 2)), mt, p, job))
        except Exception as ex:
            n = _BAD_READS.get(p.name, 0) + 1
            _BAD_READS[p.name] = n
            if n >= 40:                                   # ~20 s of the same unreadable file: give up on it
                write_failed(p.stem, "", f"unreadable job file: {type(ex).__name__}: {ex}")
                p.unlink(missing_ok=True)
                _BAD_READS.pop(p.name, None)
    if not parsed:
        return None, waiting
    parsed.sort(key=lambda t: (t[0], t[1]))
    for pr, _, p, job in parsed:                          # best first; a lost race falls to the next
        mine = CLAIMED / p.name
        try:
            fd = os.open(mine, os.O_CREAT | os.O_EXCL | os.O_WRONLY)   # the atomic claim
        except OSError:
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        if not p.exists():                                # finished by another worker since we listed it
            mine.unlink(missing_ok=True)
            continue
        return (mine, p, job), waiting - 1
    return None, waiting


def write_failed(key, cid, error):
    try:
        FAILED.mkdir(parents=True, exist_ok=True)
        tmp = FAILED / f"{key}.json.tmp"
        tmp.write_text(json.dumps({"cid": cid, "key": key, "error": error}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, FAILED / f"{key}.json")
    except Exception as ex:
        log(f"could not write _failed/{key}.json: {ex}")


def main():
    sweep_dead_workers()
    neutral_fit()
    threading.Thread(target=_mem_guard, name="mem_guard", daemon=True).start()
    log(f"worker ready: loaded in {time.perf_counter() - _T0:.1f} s (pid {os.getpid()}, bodies {BODIES})")
    while True:
        if should_exit():
            break
        got, waiting = next_job()
        if got is None:
            time.sleep(0.5)
            continue
        mine, path, job = got
        key = path.stem
        cid = str(job.get("cid") or job["snapshot"].get("cid") or "")
        out = pathlib.Path(job["out"])
        too_big = False
        try:
            if BODIES not in out.resolve().parents:
                raise ValueError(f"out is outside the bodies folder: {out}")
            if out.exists():
                log(f"skip {cid} key {key}: already baked ({waiting} waiting)")
                continue
            with _LOCK:
                _ACTIVE.update(key=key, cid=cid, path=str(path), claim=str(mine), out=str(out))
            try:
                r = run_job(job)
            finally:
                _end_job()
            log(f"{cid} {job['snapshot'].get('name', '')!r} key {key} p{job.get('priority')} "
                f"solve {r['solve']:.1f}s{' (cached)' if r['cache'] else ''} dress {r['dress']:.1f}s "
                f"pack {r['pack']:.1f}s tris {r['tris']} waiting {waiting}")
        except (Exception, JobTooBig) as ex:
            _end_job()
            too_big = isinstance(ex, JobTooBig)
            tb = traceback.format_exc().strip().splitlines()
            what = _TRIPPED.pop("msg", "") if too_big else f"{type(ex).__name__}: {ex}"
            err = f"{what} | " + " / ".join(x.strip() for x in tb[-6:])
            if out.exists():                              # published before the failure: it stands
                log(f"{cid} key {key}: baked, then {what}")
            else:
                write_failed(key, cid, err[:4000])
                log(f"FAILED {cid} key {key}: {what}")
            try:
                tmp = out.with_name(out.name + ".tmp")
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
        finally:
            path.unlink(missing_ok=True)                  # the job first, then the claim: no gap to re-claim in
            mine.unlink(missing_ok=True)
            try:
                clean_intermediates(cid)
            except Exception:
                pass
        if too_big:
            import gc
            gc.collect()
            gb = private_gb()
            if gb > 0.85 * MEM_LIMIT_GB:                  # the memory did not come back: do not fail the next
                log(f"worker exiting: still {gb:.1f} GB private after the job that passed the memory bound")
                break
    log("worker exiting (stop file, parent gone or memory bound)")
    shutil.rmtree(WORKDIR, ignore_errors=True)


if __name__ == "__main__":
    main()
