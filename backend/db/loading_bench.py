"""loading_bench.py - where does the time go when the lord changes room or enters a keep?

MEASURES (wall ms per HTTP call, plus server-side ms and the Kuzu share per call):
  * GET  /api/character/{player}/room   cold (first call of the session) and warm
  * GET  /api/world/building/{keep}     cold and warm (his home keep)
  * a ~10-room tour of his keep the way the client walks it:
        POST /api/room/travel {room_id}  then  GET /api/room
  * 3 x POST /api/idle/pulse {}
  * entering 2 other keeps: GET /api/world/building/{id} cold, then GET /api/character/{resident}/room
    (the intro-spotlight peek; the lord cannot walk there - "too far")
  The player is saved out in a town (Nether Leawick); the bench stands him in his Great Hall
  on the copy before boot so the keep tour is a real walk.

HOW:
  1. Copies the world (default fenwickmoor-7df20e) out of the MAIN checkout's
     backend/worlds/ into a temp dir (never opens the live world).
  2. Boots the real server on the copy through db/scenario_harness.ScenarioServer, but
     launches it via this file's `--serve` mode: that imports main.app UNCHANGED and wraps
     it in an outer ASGI layer that, per request carrying an `x-bench-tag` header, counts
     kuzu.Connection.execute / prepare calls (and their time) on the request's own context
     and, when `x-bench-profile: 1`, samples the endpoint thread's stack every 2 ms
     (fastapi.routing.run_endpoint_function is wrapped; endpoint behaviour is unchanged).
     Stats go to <copy>/bench_stats.jsonl, stack samples to <copy>/prof_<tag>.json.
  3. Pass A: the sequence timed without profiling. Pass B: a FRESH copy, the same
     sequence, with sampled on every call of the three slowest distinct endpoints
     (so the cold first call is profiled cold too).
  4. Writes the report to <worktree>/logs/sl/bench_baseline.txt and prints a summary.
     The temp copies are deleted at the end.

No llama server is needed (SOVEREIGN_NO_LLM=1); a call that needs it is recorded as failed.

RUN (from Git Bash, anywhere):
  "C:/Users/afoot/Documents/Project Sovereign/backend/.venv/Scripts/python.exe" \
      backend/db/loading_bench.py [--world fenwickmoor-7df20e] [--player <id>] [--no-profile]
Every call has a timeout; the whole bench is capped at ~10 minutes.
"""
import argparse
import contextvars
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
WORKTREE = os.path.dirname(BACKEND)

DEFAULT_WORLD = "fenwickmoor-7df20e"
DEFAULT_PLAYER = "b5330502-e64b-425d-84e4-7e760c8425b8"
CALL_TIMEOUT_S = 120.0
BOOT_TIMEOUT_S = 240.0
BENCH_DEADLINE_S = 9.5 * 60
SAMPLE_S = 0.002     # stack-sampler period (pass B)


# --------------------------------------------------------------------------- server side
def serve(port: int) -> None:
    """Run main.app under the bench's measuring ASGI wrapper (child process, cwd=backend)."""
    import threading
    sys.path.insert(0, BACKEND)
    os.chdir(BACKEND)
    import main  # noqa: E402  (boots the world exactly as uvicorn main:app would)
    import kuzu
    import fastapi.routing as fr
    import uvicorn

    out_dir = os.environ["SOVEREIGN_WORLD_DIR"]
    stats_path = os.path.join(out_dir, "bench_stats.jsonl")
    cur = contextvars.ContextVar("bench_req", default=None)

    # Patched AFTER main imported: wraps kuzu_stmt_cache's execute, so one count = one
    # logical execute the project code issued.
    _exec, _prep = kuzu.Connection.execute, kuzu.Connection.prepare

    def execute(self, *a, **k):
        st = cur.get()
        if st is None:
            return _exec(self, *a, **k)
        t = time.perf_counter()
        try:
            return _exec(self, *a, **k)
        finally:
            st["kuzu_n"] += 1
            st["kuzu_ms"] += (time.perf_counter() - t) * 1000

    def prepare(self, *a, **k):
        st = cur.get()
        if st is not None:
            st["prep_n"] += 1
        return _prep(self, *a, **k)

    kuzu.Connection.execute = execute
    kuzu.Connection.prepare = prepare

    _orig_ref = fr.run_endpoint_function

    async def run_endpoint_function(*, dependant, values, is_coroutine):
        st = cur.get()
        if st is None or not st.get("profile"):
            t = time.perf_counter()
            try:
                return await _orig_ref(dependant=dependant, values=values, is_coroutine=is_coroutine)
            finally:
                if st is not None:
                    st["endpoint_ms"] += (time.perf_counter() - t) * 1000
        call = dependant.call

        def profiled(**kw):
            # A STACK SAMPLER on this worker thread only (cProfile in 3.12+ is global via
            # sys.monitoring and its one call stack is corrupted by the server's other threads).
            tid = threading.get_ident()
            done = threading.Event()
            cum, self_, n, folded = {}, {}, [0], {}

            def sample():
                while not done.wait(SAMPLE_S):
                    f = sys._current_frames().get(tid)
                    if f is None:
                        continue
                    n[0] += 1
                    seen = set()
                    leaf = True
                    chain = []
                    while f is not None:
                        co = f.f_code
                        key = f"{co.co_filename}|{co.co_firstlineno}|{co.co_name}"
                        if "backend" in co.co_filename and "kuzu_stmt_cache" not in co.co_filename:
                            chain.append(f"{os.path.basename(co.co_filename)}:{co.co_name}")
                        if leaf:
                            self_[key] = self_.get(key, 0) + 1
                            leaf = False
                        if key not in seen:
                            seen.add(key)
                            cum[key] = cum.get(key, 0) + 1
                        f = f.f_back
                    fk = ";".join(reversed(chain))
                    folded[fk] = folded.get(fk, 0) + 1
            th = threading.Thread(target=sample, daemon=True)
            t = time.perf_counter()
            th.start()
            try:
                return call(**kw)
            finally:
                done.set()
                th.join(2)
                st["endpoint_ms"] += (time.perf_counter() - t) * 1000
                with open(os.path.join(out_dir, f"prof_{st['tag']}.json"), "w", encoding="utf-8") as fh:
                    json.dump({"n": n[0], "dt_ms": SAMPLE_S * 1000, "cum": cum, "self": self_,
                               "folded": folded}, fh)
        if is_coroutine:
            return await call(**values)
        return await fr.run_in_threadpool(profiled, **values)

    fr.run_endpoint_function = run_endpoint_function

    inner = main.app

    async def app(scope, receive, send):
        if scope.get("type") != "http":
            return await inner(scope, receive, send)
        hdr = dict(scope.get("headers") or [])
        tag = hdr.get(b"x-bench-tag")
        if not tag:
            return await inner(scope, receive, send)
        st = {"tag": tag.decode(), "path": scope.get("path"), "kuzu_n": 0, "kuzu_ms": 0.0,
              "prep_n": 0, "endpoint_ms": 0.0, "profile": hdr.get(b"x-bench-profile") == b"1"}
        token = cur.set(st)
        t = time.perf_counter()
        try:
            return await inner(scope, receive, send)
        finally:
            st["server_ms"] = (time.perf_counter() - t) * 1000
            cur.reset(token)
            with open(stats_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(st) + "\n")

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


# --------------------------------------------------------------------------- client side
def _server_class():
    sys.path.insert(0, HERE)
    import subprocess
    from scenario_harness import ScenarioServer

    class BenchServer(ScenarioServer):
        """ScenarioServer, launched through `loading_bench.py --serve` (same env, log, quit)."""
        def __enter__(self):
            os.makedirs(self.world_dir, exist_ok=True)
            self._log_file = open(self.log_path, "w", encoding="utf-8", errors="replace")
            self.proc = subprocess.Popen(
                [self.python_exe, os.path.abspath(__file__), "--serve", str(self.port)],
                cwd=self.backend_dir, env=self.build_env(),
                stdout=self._log_file, stderr=subprocess.STDOUT)
            try:
                self.wait_healthy(timeout_s=BOOT_TIMEOUT_S)
            except Exception:
                self.shutdown()
                raise
            return self
    return BenchServer


class Runner:
    def __init__(self, srv, profile_paths=()):
        self.srv = srv
        self.rows = []
        self.n = 0
        self.profile_paths = set(profile_paths)

    def call(self, label, verb, path, body=None, key=None):
        self.n += 1
        tag = f"{self.n:02d}"
        key = key or path
        prof = key in self.profile_paths
        data = json.dumps(body).encode() if body is not None else None
        hdrs = {"x-bench-tag": tag}
        if prof:
            hdrs["x-bench-profile"] = "1"
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(self.srv.base_url + path, data=data, headers=hdrs, method=verb)
        t = time.perf_counter()
        status, res, err = 0, None, ""
        try:
            with urllib.request.urlopen(req, timeout=CALL_TIMEOUT_S) as r:
                status = r.status
                txt = r.read().decode("utf-8", "replace")
                res = json.loads(txt) if txt.strip() else {}
        except urllib.error.HTTPError as e:
            status = e.code
            err = e.read().decode("utf-8", "replace")[:200]
        except Exception as e:  # timeout, refused
            err = f"{type(e).__name__}: {e}"[:200]
        ms = (time.perf_counter() - t) * 1000
        self.rows.append({"tag": tag, "label": label, "key": key, "status": status, "ms": ms,
                          "err": err, "profiled": prof})
        print(f"  {tag} {label:<44} {status:>3} {ms:9.0f} ms {err[:80]}", flush=True)
        return res

    def merge_stats(self):
        p = os.path.join(self.srv.world_dir, "bench_stats.jsonl")
        by = {}
        if os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                try:
                    d = json.loads(line)
                    by[d["tag"]] = d
                except Exception:
                    pass
        for r in self.rows:
            r.update({k: by.get(r["tag"], {}).get(k) for k in
                      ("server_ms", "endpoint_ms", "kuzu_n", "kuzu_ms", "prep_n")})


HOME_FORT_NAME = "Thornmoor Keep"
TOUR = ["Screens Passage", "Servery", "Kitchen", "Larder", "Buttery", "Screens Passage",
        "Great Hall", "Great Parlour", "Courtyard", "Gate Passage"]


def setup_world(world_dir, player):
    """On the COPY, before boot: find the home keep (the Structure under the Fortification
    named HOME_FORT_NAME), stand the player in its Great Hall (he is out in a town in the
    saved world, too far to walk in), and pick two other keeps with a resident each."""
    import kuzu
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
    c = kuzu.Connection(db)

    def q(s, p=None):
        r = c.execute(s, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out
    try:
        start = q("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id, l.type, l.name",
                  {"id": player})
        forts = q("MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE f.type = 'Fortification' "
                  "AND s.type = 'Structure' RETURN f.name, s.id, s.name, f.id ORDER BY f.name")
        home = next((s for f, s, n, _ in forts if f == HOME_FORT_NAME), None)
        rooms = {}
        for rid, nm in q("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                         "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.z_level DESC, r.name",
                         {"id": home}):
            rooms.setdefault(nm, rid)
        hall = rooms.get("Great Hall")
        c.execute("MATCH (c:Character {id: $id})-[e:LOCATED_IN]->(:LocationNode) DELETE e", {"id": player})
        c.execute("MATCH (c:Character {id: $id}), (r:LocationNode {id: $r}) CREATE (c)-[:LOCATED_IN]->(r)",
                  {"id": player, "r": hall})
        others = []
        for f, sid, n, fid in forts:
            if sid == home or len(others) >= 2:
                continue
            res = q("MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-"
                    "(ch:Character) WHERE r.type = 'Room' RETURN ch.id ORDER BY ch.id LIMIT 1", {"id": sid}) or \
                q("MATCH (f:LocationNode {id: $id})<-[:LOCATED_IN]-(ch:Character) RETURN ch.id ORDER BY ch.id LIMIT 1",
                  {"id": fid})
            if res:
                others.append((sid, f, res[0][0]))
        return {"start": start, "home": home, "rooms": rooms, "hall": hall, "others": others}
    finally:
        c.close()
        db.close()


def run_sequence(srv, player, w, profile_paths=(), deadline=None):
    run = Runner(srv, profile_paths)
    run.call("character room (cold)", "GET", f"/api/character/{player}/room",
             key="/api/character/{id}/room")
    run.call("character room (warm)", "GET", f"/api/character/{player}/room",
             key="/api/character/{id}/room")
    home = w["home"]
    run.call("building home keep (cold)", "GET", f"/api/world/building/{home}",
             key="/api/world/building/{id}")
    run.call("building home keep (warm)", "GET", f"/api/world/building/{home}",
             key="/api/world/building/{id}")
    run.call("room (in Great Hall)", "GET", "/api/room", key="/api/room")
    for i, nm in enumerate(TOUR):
        rid = w["rooms"].get(nm)
        if not rid or (deadline and time.monotonic() > deadline):
            continue
        run.call(f"travel -> {nm}", "POST", "/api/room/travel", {"room_id": rid},
                 key="/api/room/travel")
        run.call(f"room    ({nm})", "GET", "/api/room", key="/api/room")
    for i in range(3):
        time.sleep(1.7)   # PULSE_MIN_GAP_S throttle is 1.5 s
        run.call(f"idle pulse #{i+1}", "POST", "/api/idle/pulse", {}, key="/api/idle/pulse")
    for sid, fname, resident in w["others"]:
        if deadline and time.monotonic() > deadline:
            break
        run.call(f"building {fname[:30]} (cold)", "GET", f"/api/world/building/{sid}",
                 key="/api/world/building/{id}")
        run.call(f"char room resident of {fname[:20]}", "GET", f"/api/character/{resident}/room",
                 key="/api/character/{id}/room")
    return run


def top_project_entries(prof_files, n=25):
    """Merge sampler dumps; return (rows, samples, kuzu_rows). cum/self in ms = samples x period."""
    cum, self_, tot, dt = {}, {}, 0, SAMPLE_S * 1000
    for p in prof_files:
        if not os.path.exists(p):
            continue
        d = json.load(open(p, encoding="utf-8"))
        tot += d["n"]
        dt = d["dt_ms"]
        for k, v in d["cum"].items():
            cum[k] = cum.get(k, 0) + v
        for k, v in d["self"].items():
            self_[k] = self_.get(k, 0) + v
    rows, kz = [], []
    for k, c in cum.items():
        fn, line, name = k.split("|", 2)
        norm = fn.replace("\\", "/")
        if "/backend/" in norm and "/.venv/" not in norm and "loading_bench" not in norm:
            rows.append((c * dt, self_.get(k, 0) * dt, f"backend/{norm.split('/backend/', 1)[1]}:{line} {name}"))
        elif "/kuzu/" in norm and name in ("execute", "prepare", "get_next", "get_all", "has_next"):
            kz.append((c * dt, f"kuzu/{os.path.basename(norm)}:{line} {name}"))
    rows.sort(reverse=True)
    kz.sort(reverse=True)
    return rows[:n], tot * dt, kz[:4]


def fmt_table(rows):
    out = [f"{'#':>3} {'call':<44} {'st':>3} {'wall ms':>8} {'srv ms':>8} {'kuzu n':>6} "
           f"{'kuzu ms':>8} {'kuzu%':>5} {'prep':>4}"]
    for r in rows:
        srv = r.get("server_ms") or 0
        kms = r.get("kuzu_ms") or 0
        pct = (100 * kms / srv) if srv else 0
        out.append(f"{r['tag']:>3} {r['label'][:44]:<44} {r['status']:>3} {r['ms']:8.0f} "
                   f"{srv:8.0f} {r.get('kuzu_n') or 0:6d} {kms:8.0f} {pct:5.0f} {r.get('prep_n') or 0:4d}"
                   + (f"  ERR {r['err'][:60]}" if r["err"] else ""))
    return "\n".join(out)


def main_cli():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", type=int)
    ap.add_argument("--world", default=DEFAULT_WORLD)
    ap.add_argument("--player", default=DEFAULT_PLAYER)
    ap.add_argument("--no-profile", action="store_true")
    a = ap.parse_args()
    if a.serve:
        return serve(a.serve)

    t0 = time.monotonic()
    deadline = t0 + BENCH_DEADLINE_S
    sys.path.insert(0, HERE)
    from scenario_harness import copy_world, find_main_checkout
    main_co = find_main_checkout(HERE)
    src = os.path.join(main_co, "backend", "worlds", a.world)
    assert os.path.isdir(src), src
    Server = _server_class()
    report = [f"loading_bench  world={a.world}  player={a.player}  {time.strftime('%Y-%m-%d %H:%M')}"]
    tmp_root = tempfile.mkdtemp(prefix="loading_bench_")
    try:
        def fresh(name):
            d = os.path.join(tmp_root, name)
            copy_world(src, d)
            for extra in ("params.json",):
                if os.path.exists(os.path.join(src, extra)):
                    shutil.copyfile(os.path.join(src, extra), os.path.join(d, extra))
            return d

        wa = fresh("A")
        w = setup_world(wa, a.player)
        report.append(f"player saved at: {w['start']}  -> staged into {HOME_FORT_NAME} Great Hall {w['hall']}")
        report.append(f"other keeps: {[(f, s) for s, f, _ in w['others']]}")
        print(f"[bench] pass A (timing) on {wa}", flush=True)
        tb = time.monotonic()
        with Server(BACKEND, wa) as srv:
            boot_s = time.monotonic() - tb
            print(f"[bench] booted in {boot_s:.1f}s", flush=True)
            runA = run_sequence(srv, a.player, w, deadline=deadline - 240)
            runA.merge_stats()
        report.append(f"home keep structure: {w['home']}  tour: {' > '.join(TOUR)}")
        report.append(f"server boot (to /api/health): {boot_s:.1f} s\n")
        report.append("PASS A - timings (wall = client round trip; srv = ASGI total; kuzu = "
                      "execute calls on the request's own context)")
        report.append(fmt_table(runA.rows))

        # per-endpoint aggregate
        agg = {}
        for r in runA.rows:
            if r["status"] and r["status"] < 400:
                g = agg.setdefault(r["key"], [])
                g.append(r)
        report.append("\nPER ENDPOINT (pass A, successful calls)")
        for k, g in sorted(agg.items(), key=lambda kv: -max(x["ms"] for x in kv[1])):
            ms = [x["ms"] for x in g]
            kn = [x.get("kuzu_n") or 0 for x in g]
            report.append(f"  {k:<32} n={len(g):2d} avg {sum(ms)/len(ms):7.0f} ms  max {max(ms):7.0f}"
                          f"  kuzu calls avg {sum(kn)/len(kn):6.0f}")
        slow = [k for k, g in sorted(agg.items(), key=lambda kv: -max(x["ms"] for x in kv[1]))][:4]

        if not a.no_profile and time.monotonic() < deadline - 200:
            wb = fresh("B")
            setup_world(wb, a.player)
            print(f"[bench] pass B (sampled on {slow})", flush=True)
            with Server(BACKEND, wb) as srv:
                runB = run_sequence(srv, a.player, w, profile_paths=slow,
                                          deadline=deadline - 60)
                runB.merge_stats()
            report.append("\n\nPASS B - same sequence on a fresh copy, sampled on: " + ", ".join(slow))
            report.append(fmt_table(runB.rows))
            for key in slow:
                g = [r for r in runB.rows if r["key"] == key and r["profiled"]]
                if not g:
                    continue
                cold = g[0]
                groups = [("FIRST call (cold) " + cold["label"], [cold])]
                if len(g) > 1:
                    groups.append((f"remaining {len(g)-1} calls, summed", g[1:]))
                for title, rows in groups:
                    files = [os.path.join(wb, f"prof_{r['tag']}.json") for r in rows]
                    top, sampled, kz = top_project_entries(files)
                    ep = sum(r.get("endpoint_ms") or 0 for r in rows)
                    report.append(f"\n--- {key} :: {title}  (endpoint {ep:.0f} ms, sampled {sampled:.0f} ms; "
                                  f"kuzu execute {sum(r.get('kuzu_n') or 0 for r in rows)} calls / "
                                  f"{sum(r.get('kuzu_ms') or 0 for r in rows):.0f} ms, "
                                  f"prepare {sum(r.get('prep_n') or 0 for r in rows)})")
                    report.append(f"   {'cum ms':>8} {'self ms':>8}  function (project code, by inclusive time)")
                    for ct, tt, name in top:
                        report.append(f"   {ct:8.0f} {tt:8.0f}  {name}")
                    for ct, name in kz:
                        report.append(f"   {ct:8.0f}           {name}")
    finally:
        # Keep the servers' own stdout (the [perf] / [town_layout] / [lodging]
        # prints) beside the report before the copies go.
        try:
            _keep = os.path.join(WORKTREE, "logs", "sl")
            os.makedirs(_keep, exist_ok=True)
            for _i, (_dp, _dn, _fn) in enumerate(os.walk(tmp_root)):
                if "backend.log" in _fn:
                    shutil.copyfile(os.path.join(_dp, "backend.log"),
                                    os.path.join(_keep, f"bench_server_{_i}.log"))
                for _pf in _fn:
                    if _pf.startswith("prof_") and _pf.endswith(".json"):
                        os.makedirs(os.path.join(_keep, "prof"), exist_ok=True)
                        shutil.copyfile(os.path.join(_dp, _pf),
                                        os.path.join(_keep, "prof", _pf))
        except Exception as _kx:
            print(f"[bench] server log not kept: {_kx}")
        shutil.rmtree(tmp_root, ignore_errors=True)
    report.append(f"\nbench wall time: {time.monotonic() - t0:.0f} s")
    out_dir = os.path.join(WORKTREE, "logs", "sl")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "bench_baseline.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(report) + "\n")
    print("\n".join(report[:3]))
    print(f"[bench] report -> {path}")


if __name__ == "__main__":
    main_cli()
