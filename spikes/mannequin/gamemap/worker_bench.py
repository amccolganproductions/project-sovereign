"""Time N bake workers on the same 8 real souls (a hall of met people), from a cold bodies folder.

    <anny python> gamemap/worker_bench.py --workers 4 [--bodies <fresh dir>] [--souls 8]
                                          [--kill-test]

Starts N workers exactly as backend/db/body_bake.start_worker does (2 threads each, below-normal,
no CUDA), waits until all print "worker ready", then queues the jobs and times first-job to last-output.
Samples each worker's working set and CPU time once a second (ctypes, no psutil). Afterwards it writes
<bodies>/bench.json, checks that every job was baked exactly once, nothing is left behind (.tmp, claims),
and measures how fast the workers exit after _stop. --kill-test: after the first job starts, taskkill one
worker, start a replacement, and require every output to arrive.
Compare outputs of two runs with:  worker_bench.py --compare <bodies_a> <bodies_b>
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(HERE))
import worker_selftest as st  # noqa: E402  (key_of, SNAPS)

KEEP = ("cid", "name", "gender", "age", "shown_age", "roles", "is_noble", "physical_traits", "physique",
        "outfit", "station", "band", "religion_id", "titles")
SCRATCH = pathlib.Path(r"C:\Users\afoot\Documents\sovereign-envs\scratch")


class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def proc_stats(pid):
    """(working set MB, peak working set MB, cpu seconds) or None."""
    k = ctypes.windll.kernel32
    ps = ctypes.windll.psapi
    k.OpenProcess.restype = wt.HANDLE
    h = k.OpenProcess(0x1000 | 0x0400, False, pid)
    if not h:
        return None
    try:
        pm = PMC()
        pm.cb = ctypes.sizeof(pm)
        ps.GetProcessMemoryInfo(wt.HANDLE(h), ctypes.byref(pm), pm.cb)
        c, e, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        k.GetProcessTimes(wt.HANDLE(h), ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut))
        cpu = sum(((f.dwHighDateTime << 32) | f.dwLowDateTime) / 1e7 for f in (kt, ut))
        return pm.WorkingSetSize / 2**20, pm.PeakWorkingSetSize / 2**20, cpu
    finally:
        k.CloseHandle(wt.HANDLE(h))


def anny_python():
    return os.path.join(os.environ.get("USERPROFILE", ""), "Documents", "sovereign-envs", "anny", "Scripts", "python.exe")


def start(bodies, i, log):
    env = dict(os.environ, OMP_NUM_THREADS="2", MKL_NUM_THREADS="2", CUDA_VISIBLE_DEVICES="-1",
               SOVEREIGN_WORKER_INDEX=str(i))
    return subprocess.Popen([anny_python(), str(HERE / "bake_worker.py"), "--bodies", str(bodies)], cwd=str(SPIKE),
                            stdout=log, stderr=log, env=env,
                            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))


def make_jobs(n):
    snaps = json.loads(st.SNAPS.read_text(encoding="utf-8"))
    seen, picks = set(), []
    for s in snaps:
        if s["cid"] in seen or "__" in s["cid"]:
            continue
        seen.add(s["cid"])
        picks.append({k: s[k] for k in KEEP if k in s})
        if len(picks) == n:
            break
    return picks


def queue(bodies, snaps, bad=False):
    made = []
    for s in snaps:
        key = st.key_of(s)
        job = {"cid": s["cid"], "key": key, "priority": 2, "out": str(bodies / s["cid"] / f"{key}.glb"), "snapshot": s}
        made.append((key, s["cid"], job["out"]))
        tmp = bodies / "_jobs" / f"{key}.json.tmp"
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(bodies / "_jobs" / f"{key}.json")
    if bad:
        s = dict(snaps[0], cid="ch_brokenbroken", name="Broken", physique={})
        key = "deadbeefdeadbeef"
        job = {"cid": s["cid"], "key": key, "priority": 0, "out": str(bodies / s["cid"] / f"{key}.glb"), "snapshot": s}
        tmp = bodies / "_jobs" / f"{key}.json.tmp"
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(bodies / "_jobs" / f"{key}.json")
    return made


def sha(p):
    return hashlib.sha1(pathlib.Path(p).read_bytes()).hexdigest()


def compare(a, b):
    import numpy as np
    import glb
    ok = True
    for fa in sorted(pathlib.Path(a).glob("*/*.glb")):
        fb = pathlib.Path(b) / fa.parent.name / fa.name
        if not fb.exists():
            print("MISSING in b:", fa.parent.name, fa.name)
            ok = False
            continue
        if sha(fa) == sha(fb):
            print("bit-equal", fa.parent.name[:24])
            continue
        ja, ba = glb.read_glb(fa)
        jb, bb = glb.read_glb(fb)
        same = ja["extras"].get("parts") == jb["extras"].get("parts")
        d = None
        if len(ba) == len(bb):
            fa_, fb_ = np.frombuffer(ba, np.uint8), np.frombuffer(bb, np.uint8)
            d = int((fa_ != fb_).sum())
        print("DIFFERS", fa.parent.name[:24], "parts equal", same, "bytes differing", d)
        ok = False
    print("COMPARE", "PASS" if ok else "FAIL")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--souls", type=int, default=8)
    ap.add_argument("--bodies")
    ap.add_argument("--kill-test", action="store_true")
    ap.add_argument("--bad", action="store_true", help="also queue one broken job")
    ap.add_argument("--compare", nargs=2)
    a = ap.parse_args()
    if a.compare:
        compare(*a.compare)
        return
    bodies = pathlib.Path(a.bodies) if a.bodies else SCRATCH / f"bodies_par{a.workers}"
    for d in ("_jobs", "_failed"):
        (bodies / d).mkdir(parents=True, exist_ok=True)
    (bodies / "_stop").unlink(missing_ok=True)
    logp = bodies / "workers.log"
    log = open(logp, "a", encoding="utf-8")
    procs = [start(bodies, i, log) for i in range(a.workers)]
    t_launch = time.perf_counter()
    while True:
        txt = logp.read_text(encoding="utf-8", errors="replace")
        if txt.count("worker ready") >= a.workers:
            break
        if time.perf_counter() - t_launch > 600 or any(p.poll() is not None for p in procs):
            print("workers did not come up:\n", txt[-2000:])
            sys.exit(2)
        time.sleep(0.5)
    print(f"{a.workers} workers ready after {time.perf_counter() - t_launch:.1f} s")
    snaps = make_jobs(a.souls)
    t0 = time.perf_counter()
    made = queue(bodies, snaps, a.bad)
    targets = [pathlib.Path(o) for _, _, o in made]
    # the venv's python.exe is a launcher: the worker proper is the child whose pid the worker logs
    real = [int(x) for x in re.findall(r"\(pid (\d+),", logp.read_text(encoding="utf-8", errors="replace"))][-a.workers:]
    peak = {pid: [0.0, 0.0] for pid in real}
    cpu0 = {pid: (proc_stats(pid) or (0, 0, 0))[2] for pid in real}
    cpu1 = dict(cpu0)
    total_peak, killed = 0.0, False
    while True:
        tot = 0.0
        for pid in list(peak):
            s = proc_stats(pid)
            if s:
                peak[pid][0] = max(peak[pid][0], s[0])
                peak[pid][1] = max(peak[pid][1], s[1])
                cpu1[pid] = s[2]
                tot += s[0]
        total_peak = max(total_peak, tot)
        if a.kill_test and not killed and list((bodies / "_jobs" / "_claimed").glob("*.json")):
            time.sleep(3)
            victim = real[0]
            subprocess.run(["taskkill", "/F", "/PID", str(victim)], capture_output=True)
            print("killed worker pid", victim, "claims then:", [(c.name, c.read_text()) for c in (bodies / "_jobs" / "_claimed").glob("*.json")])
            killed = True
            procs.append(start(bodies, 9, log))
            while True:                                   # its pid, from its ready line
                ids = [int(x) for x in re.findall(r"\(pid (\d+),", logp.read_text(encoding="utf-8", errors="replace"))]
                if len(ids) > a.workers:
                    break
                time.sleep(0.5)
            peak[ids[-1]] = [0.0, 0.0]
            cpu0[ids[-1]] = 0.0
            cpu1[ids[-1]] = 0.0
        if all(t.exists() for t in targets):
            break
        if time.perf_counter() - t0 > 1800:
            print("TIMEOUT")
            break
        time.sleep(1.0)
    wall = time.perf_counter() - t0
    if a.bad:
        while not (bodies / "_failed" / "deadbeefdeadbeef.json").exists() and time.perf_counter() - t0 < 600:
            time.sleep(0.5)
    # stop
    t_stop = time.perf_counter()
    (bodies / "_stop").write_text("")
    exit_s = []
    for p in procs:
        if p.poll() is None:
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                p.kill()
        exit_s.append(round(time.perf_counter() - t_stop, 2))
    log.close()
    txt = logp.read_text(encoding="utf-8", errors="replace")
    solves = [float(m) for m in re.findall(r"solve ([0-9.]+)s", txt)]
    dresses = [float(m) for m in re.findall(r"dress ([0-9.]+)s", txt)]
    baked = re.findall(r"key ([0-9a-f]{16}) p\d+ solve", txt)
    left = [str(x.relative_to(bodies)) for x in bodies.rglob("*") if x.is_file() and (".tmp" in x.name or x.parent.name == "_claimed")]
    left += [str(x.relative_to(bodies)) for x in (bodies / "_jobs").glob("*.json")]
    res = dict(workers=a.workers, souls=len(snaps), wall_s=round(wall, 1),
               solve_each=solves, solve_mean=round(sum(solves) / max(1, len(solves)), 1),
               dress_mean=round(sum(dresses) / max(1, len(dresses)), 1),
               peak_ws_mb_per_worker=[round(v[0]) for v in peak.values()],
               peak_ws_mb_sum_sampled=round(total_peak), cpu_s_per_worker=[round(cpu1[k] - cpu0[k], 1) for k in cpu1],
               cpu_cores_avg=round(sum(cpu1[k] - cpu0[k] for k in cpu1) / wall, 2),
               baked_count=len(baked), baked_unique=len(set(baked)),
               duplicates=sorted({k for k in baked if baked.count(k) > 1}), left_behind=left,
               exit_seconds_after_stop=exit_s, failed=sorted(p.name for p in (bodies / "_failed").glob("*.json")),
               missing=[str(t) for t in targets if not t.exists()])
    (bodies / "bench.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
