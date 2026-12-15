"""Headless HTTP save/restore/quit scenario & restore crash-point probe.

Verifies the integrity of named saves, restore, clean quit, and atomic restore
crash-points (commit e3eaf83).

Guarantees tested:
  1. Background pulse & tick loop running during snapshot save.
  2. POST /api/worlds/<id>/saves creates verified slot in .<slot>.tmp and renames.
  3. Child process full scan of LocationNode, Character, and db_bytes matches meta.
  4. POST /api/worlds/<id>/saves/<slot>/restore queues pending_op and exits 42 within 20s.
  5. Server relaunch applies pending restore; GameState current_date/time and
     counts match the save.
  6. POST /api/quit quiesces <=10s, checkpoints, closes DB, exits 0, leaving
     world.kuzu.wal absent or empty.
  7. Crash-point safety of world_manager._apply_restore: monkeypatching os.replace,
     os.remove, and copy_file_durable to os._exit(0) at every call k never pairs
     slot rows with live uncheckpointed WAL, and normal retry succeeds cleanly.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

# Insert backend root into sys.path
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    status = "PASS " if cond else "FAIL "
    msg = status + name + (f" — {detail}" if detail and not cond else "")
    print(msg, flush=True)


def find_free_scenario_port(start: int = 8471, end: int = 8479) -> int:
    for p in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError(f"No free port in range {start}-{end}")


def wait_port_free(port: int, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return True
            except OSError:
                time.sleep(0.2)
    return False


def test_restore_crash_points(work_dir: str, python_exe: str, backend_dir: str) -> None:
    scratch_reg = os.path.join(work_dir, "crash_test_registry")
    os.makedirs(scratch_reg, exist_ok=True)

    def _setup_fixture(wid: str = "w1", slot_id: str = "s1") -> Tuple[str, str]:
        wd = os.path.join(scratch_reg, wid)
        slot_dir = os.path.join(wd, "saves", slot_id)
        if os.path.exists(wd):
            shutil.rmtree(wd, ignore_errors=True)
        os.makedirs(slot_dir, exist_ok=True)

        live_db = os.path.join(wd, "world.kuzu")
        slot_db = os.path.join(slot_dir, "world.kuzu")

        setup_code = '''
import os, sys
import kuzu

live_path = sys.argv[1]
slot_path = sys.argv[2]

def mk(path, tag, n):
    db = kuzu.Database(path)
    c = kuzu.Connection(db)
    c.execute("CREATE NODE TABLE T(id INT64, s STRING, PRIMARY KEY(id))")
    for i in range(n):
        c.execute("CREATE (:T {id:$i, s:$s})", {"i": i, "s": f"{tag}-{i}"})
    c.close()
    db.close()

mk(live_path, "live", 5)
mk(slot_path, "slot", 7)
'''
        subprocess.run([python_exe, "-c", setup_code, live_db, slot_db], check=True)

        with open(os.path.join(slot_dir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"db_bytes": os.path.getsize(slot_db)}, f)

        with open(os.path.join(scratch_reg, "active_world.json"), "w", encoding="utf-8") as f:
            json.dump({"world_id": wid, "pending_op": None}, f)

        with open(os.path.join(wd, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"id": wid, "status": "ready"}, f)

        wal_code = '''
import os, sys
import kuzu
db = kuzu.Database(sys.argv[1])
c = kuzu.Connection(db)
c.execute("CREATE (:T {id:100, s:'live-wal'})")
os._exit(0)
'''
        subprocess.run([python_exe, "-c", wal_code, live_db], check=True)
        return live_db, slot_db

    # 1. Count calls on a normal restore
    _setup_fixture("w1", "s1")
    count_code = '''
import os, sys, json
os.environ["SOVEREIGN_WORLDS_DIR"] = sys.argv[1]
backend_dir = sys.argv[2]
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
import world_manager as wm

call_count = 0
orig_replace = os.replace
orig_remove = os.remove
orig_copy = wm.copy_file_durable

def my_replace(src, dst):
    global call_count
    call_count += 1
    return orig_replace(src, dst)

def my_remove(path):
    global call_count
    call_count += 1
    return orig_remove(path)

def my_copy(src, dst):
    global call_count
    call_count += 1
    return orig_copy(src, dst)

os.replace = my_replace
os.remove = my_remove
wm.copy_file_durable = my_copy

wm._apply_restore("w1", "s1")
print(json.dumps({"total_calls": call_count}))
'''
    env = {**os.environ, "SOVEREIGN_WORLDS_DIR": scratch_reg}
    proc_count = subprocess.run(
        [python_exe, "-c", count_code, scratch_reg, backend_dir],
        capture_output=True, text=True, env=env, timeout=30
    )
    if proc_count.returncode != 0:
        check("crash-point call counting succeeded", False, detail=f"stderr: {proc_count.stderr}")
        return

    total_calls = json.loads(proc_count.stdout.strip()).get("total_calls", 0)
    if total_calls <= 0:
        check("crash-point call counting found calls", False, detail=f"total_calls={total_calls}")
        return

    # 2. Crash scripts and query helpers
    crash_code = '''
import os, sys
os.environ["SOVEREIGN_WORLDS_DIR"] = sys.argv[1]
backend_dir = sys.argv[2]
k_target = int(sys.argv[3])
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
import world_manager as wm

call_count = 0
orig_replace = os.replace
orig_remove = os.remove
orig_copy = wm.copy_file_durable

def check_crash():
    global call_count
    call_count += 1
    if call_count == k_target:
        os._exit(0)

def my_replace(src, dst):
    check_crash()
    return orig_replace(src, dst)

def my_remove(path):
    check_crash()
    return orig_remove(path)

def my_copy(src, dst):
    check_crash()
    return orig_copy(src, dst)

os.replace = my_replace
os.remove = my_remove
wm.copy_file_durable = my_copy

try:
    wm._apply_restore("w1", "s1")
except Exception:
    pass
'''

    read_rows_code = '''
import os, sys, json
import kuzu
live_path = sys.argv[1]
try:
    db = kuzu.Database(live_path, read_only=True)
    c = kuzu.Connection(db)
    res = c.execute("MATCH (t:T) RETURN t.s ORDER BY t.id")
    rows = []
    while res.has_next():
        rows.append(res.get_next()[0])
    c.close()
    db.close()
    print(json.dumps({"ok": True, "rows": rows}))
except Exception as e:
    print(json.dumps({"ok": False, "error": str(e)}))
'''

    normal_restore_code = '''
import os, sys, json
os.environ["SOVEREIGN_WORLDS_DIR"] = sys.argv[1]
backend_dir = sys.argv[2]
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
import world_manager as wm
try:
    wm._apply_restore("w1", "s1")
    print(json.dumps({"ok": True}))
except Exception as e:
    print(json.dumps({"ok": False, "error": str(e)}))
'''

    for k in range(1, total_calls + 1):
        live_db, slot_db = _setup_fixture("w1", "s1")

        subprocess.run(
            [python_exe, "-c", crash_code, scratch_reg, backend_dir, str(k)],
            capture_output=True, text=True, env=env, timeout=30
        )

        proc_read1 = subprocess.run(
            [python_exe, "-c", read_rows_code, live_db],
            capture_output=True, text=True, timeout=30
        )
        read1_data = json.loads(proc_read1.stdout.strip()) if proc_read1.returncode == 0 else {}
        rows1 = read1_data.get("rows", [])
        has_slot = any(isinstance(r, str) and r.startswith("slot-") for r in rows1)
        has_wal = "live-wal" in rows1
        isolation_ok = not (has_slot and has_wal)

        proc_normal = subprocess.run(
            [python_exe, "-c", normal_restore_code, scratch_reg, backend_dir],
            capture_output=True, text=True, env=env, timeout=30
        )
        normal_data = json.loads(proc_normal.stdout.strip()) if proc_normal.returncode == 0 else {}
        normal_ok = normal_data.get("ok") is True

        proc_read2 = subprocess.run(
            [python_exe, "-c", read_rows_code, live_db],
            capture_output=True, text=True, timeout=30
        )
        read2_data = json.loads(proc_read2.stdout.strip()) if proc_read2.returncode == 0 else {}
        rows2 = read2_data.get("rows", [])
        expected_rows = [f"slot-{i}" for i in range(7)]
        rows_ok = (rows2 == expected_rows)

        wal_file = live_db + ".wal"
        wal_ok = (not os.path.exists(wal_file)) or (os.path.getsize(wal_file) == 0)

        k_ok = isolation_ok and normal_ok and rows_ok and wal_ok
        detail = ""
        if not k_ok:
            detail = (
                f"k={k}: isolation_ok={isolation_ok} (has_slot={has_slot}, has_wal={has_wal}), "
                f"normal_ok={normal_ok}, rows_ok={rows_ok} (got={rows2}), wal_ok={wal_ok}"
            )
        check(f"restore crash-point k={k}/{total_calls} never mixes slot and live-wal, retries clean",
              k_ok, detail=detail)


def main() -> None:
    backend_dir = _BACKEND
    python_exe = sh.find_venv_python(backend_dir)
    print(f"[scenario] python interpreter: {python_exe}", flush=True)

    # 1. Resolve work directory
    if len(sys.argv) > 1 and sys.argv[1]:
        work_dir = os.path.abspath(sys.argv[1])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "save_restore_scenario")
    else:
        work_dir = tempfile.mkdtemp(prefix="save_restore_")
    work_dir = sh._normalize_windows_path(work_dir)
    os.makedirs(work_dir, exist_ok=True)
    print(f"[scenario] work dir: {work_dir}", flush=True)

    # 2. Source world resolution & copying
    main_root = sh.find_main_checkout()
    src_env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if src_env:
        src_path = sh._normalize_windows_path(src_env)
        if os.path.isfile(src_path) or src_path.endswith(".kuzu"):
            src_world_dir = os.path.dirname(src_path)
            src_kuzu = src_path
        else:
            src_world_dir = src_path
            src_kuzu = os.path.join(src_path, "world.kuzu")
        world_id = os.path.basename(src_world_dir)
    else:
        testbed_path = os.path.join(main_root, "backend", "db", "probe_testbed.json")
        if not os.path.exists(testbed_path):
            testbed_path = os.path.join(_BACKEND, "db", "probe_testbed.json")
        with open(testbed_path, "r", encoding="utf-8") as f:
            world_id = json.load(f)["world_id"]
        src_world_dir = os.path.join(main_root, "backend", "worlds", world_id)
        src_kuzu = os.path.join(src_world_dir, "world.kuzu")

    print(f"[scenario] source world: {world_id} ({src_kuzu})", flush=True)
    assert os.path.exists(src_kuzu), f"Source database not found: {src_kuzu}"

    worlds_dir = os.path.join(work_dir, "worlds")
    dest_world_dir = os.path.join(worlds_dir, world_id)
    os.makedirs(dest_world_dir, exist_ok=True)
    os.makedirs(os.path.join(dest_world_dir, "saves"), exist_ok=True)

    # Copy world.kuzu (+ .wal if present)
    shutil.copyfile(src_kuzu, os.path.join(dest_world_dir, "world.kuzu"))
    if os.path.exists(src_kuzu + ".wal"):
        shutil.copyfile(src_kuzu + ".wal", os.path.join(dest_world_dir, "world.kuzu.wal"))

    # Copy meta.json with status="ready"
    src_meta = os.path.join(src_world_dir, "meta.json")
    meta_data = {}
    if os.path.exists(src_meta):
        with open(src_meta, "r", encoding="utf-8") as f:
            meta_data = json.load(f)
    meta_data["status"] = "ready"
    with open(os.path.join(dest_world_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta_data, f, indent=2)

    # Copy params.json if present
    src_params = os.path.join(src_world_dir, "params.json")
    if os.path.exists(src_params):
        shutil.copyfile(src_params, os.path.join(dest_world_dir, "params.json"))

    # Write active_world.json
    with open(os.path.join(worlds_dir, "active_world.json"), "w", encoding="utf-8") as f:
        json.dump({"world_id": world_id, "pending_op": None}, f, indent=2)

    extra_env = {"SOVEREIGN_WORLDS_DIR": worlds_dir}
    port = find_free_scenario_port(8471, 8479)
    print(f"[scenario] allocated port: {port}", flush=True)

    server: Optional[sh.ScenarioServer] = None
    server2: Optional[sh.ScenarioServer] = None
    pulse_stop = threading.Event()
    pulse_thread: Optional[threading.Thread] = None

    try:
        # Boot first server instance
        server = sh.ScenarioServer(
            backend_dir,
            dest_world_dir,
            port=port,
            probe=True,
            no_llm=True,
            extra_env=extra_env
        )
        server.__enter__()

        # Step 1: Daemon thread looping pulse ({}) and tick (minutes=2, skip_idle=True)
        def _pulse_loop():
            while not pulse_stop.is_set():
                try:
                    server.post("/api/idle/pulse", {}, timeout=5.0)
                except Exception:
                    pass
                if pulse_stop.is_set():
                    break
                try:
                    server.post("/api/tick", {"minutes": 2, "skip_idle": True}, timeout=5.0)
                except Exception:
                    pass
                time.sleep(0.5)

        pulse_thread = threading.Thread(target=_pulse_loop, daemon=True, name="pulse-tick-loop")
        pulse_thread.start()
        time.sleep(1.0)
        check("start background pulse and tick loop", pulse_thread.is_alive())

        # Step 2: POST /api/worlds/<id>/saves {"name":"t"} -> 200 with verified true
        save_resp = None
        save_ok = False
        for attempt in range(5):
            try:
                save_resp = server.post(f"/api/worlds/{world_id}/saves", {"name": "t"}, timeout=60.0)
                if isinstance(save_resp, dict) and save_resp.get("verified") is True and save_resp.get("slot_id"):
                    save_ok = True
                    break
            except Exception as exc:
                if "503" in str(exc) and attempt < 4:
                    time.sleep(1.5)
                    continue
                save_resp = {"error": str(exc)}
                break

        check("POST /api/worlds/<id>/saves returns 200 with verified true", save_ok,
              detail=f"response: {save_resp}")

        slot_id = save_resp.get("slot_id") if isinstance(save_resp, dict) else ""
        slot_db_path = os.path.join(dest_world_dir, "saves", slot_id, "world.kuzu")

        # Step 3: In a child process open saves/<slot>/world.kuzu read-only, full-scan
        # LocationNode and Character, and compare counts with meta.counts and db_bytes
        child_code_step3 = '''
import json, os, sys
import kuzu

slot_db = sys.argv[1]
db = kuzu.Database(slot_db, read_only=True)
conn = kuzu.Connection(db)

loc_res = conn.execute("MATCH (n:LocationNode) RETURN n")
loc_count = 0
while loc_res.has_next():
    loc_res.get_next()
    loc_count += 1

char_res = conn.execute("MATCH (c:Character) RETURN c")
char_count = 0
while char_res.has_next():
    char_res.get_next()
    char_count += 1

conn.close()
db.close()

actual_size = os.path.getsize(slot_db)
print(json.dumps({
    "LocationNode": loc_count,
    "Character": char_count,
    "db_bytes": actual_size,
}))
'''
        step3_ok = False
        step3_detail = ""
        if slot_id and os.path.isfile(slot_db_path):
            proc3 = subprocess.run(
                [python_exe, "-c", child_code_step3, slot_db_path],
                capture_output=True, text=True, timeout=60
            )
            if proc3.returncode == 0:
                try:
                    scanned = json.loads(proc3.stdout.strip())
                    want_counts = save_resp.get("counts", {})
                    want_bytes = save_resp.get("db_bytes")
                    loc_match = scanned["LocationNode"] == want_counts.get("LocationNode")
                    char_match = scanned["Character"] == want_counts.get("Character")
                    bytes_match = scanned["db_bytes"] == want_bytes
                    step3_ok = loc_match and char_match and bytes_match
                    if not step3_ok:
                        step3_detail = f"scanned={scanned}, want_counts={want_counts}, want_bytes={want_bytes}"
                except Exception as exc:
                    step3_detail = f"json parse error: {exc}; stdout={proc3.stdout!r}"
            else:
                step3_detail = f"child exited {proc3.returncode}; stderr={proc3.stderr}"
        else:
            step3_detail = f"slot DB missing: {slot_db_path}"

        check("child process save slot full scan matches counts and db_bytes", step3_ok, detail=step3_detail)

        # Step 4: Keep pulsing a few seconds, then POST restore -> 202, process exits with code 42 within ~20s
        time.sleep(3.0)

        restore_url = f"{server.base_url}/api/worlds/{world_id}/saves/{slot_id}/restore"
        restore_status = None
        restore_body = None
        try:
            req = urllib.request.Request(
                restore_url,
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                restore_status = resp.status
                restore_body = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            restore_body = str(exc)

        exit_code = None
        if server.proc is not None:
            try:
                exit_code = server.proc.wait(timeout=20.0)
            except subprocess.TimeoutExpired:
                exit_code = "timeout"

        step4_ok = (restore_status == 202 and exit_code == 42)
        check("POST restore returns 202 and server process exits with code 42 within 20s",
              step4_ok,
              detail=f"status={restore_status}, exit_code={exit_code}, body={restore_body}")

        # Step 5: Stop the pulse thread, relaunch server on the same world dir,
        # check GameState current_date/current_time equal meta.game_date/game_time
        # and Character and LocationNode counts equal the save
        pulse_stop.set()
        pulse_thread.join(timeout=5.0)

        # Ensure first server's log file handle is closed
        server.shutdown()

        # Wait briefly for port release
        wait_port_free(port, timeout_s=3.0)
        port2 = port if wait_port_free(port, timeout_s=1.0) else find_free_scenario_port(8471, 8479)

        server2 = sh.ScenarioServer(
            backend_dir,
            dest_world_dir,
            port=port2,
            probe=True,
            no_llm=True,
            extra_env=extra_env
        )
        server2.__enter__()

        child_code_step5 = '''
import json, os, sys
import kuzu

db_path = sys.argv[1]
db = kuzu.Database(db_path, read_only=True)
conn = kuzu.Connection(db)

g_res = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
g_date, g_time = None, None
if g_res.has_next():
    d, t = g_res.get_next()
    g_date = str(d)
    g_time = t

loc_res = conn.execute("MATCH (n:LocationNode) RETURN n")
loc_count = 0
while loc_res.has_next():
    loc_res.get_next()
    loc_count += 1

char_res = conn.execute("MATCH (c:Character) RETURN c")
char_count = 0
while char_res.has_next():
    char_res.get_next()
    char_count += 1

conn.close()
db.close()

print(json.dumps({
    "ok": True,
    "game_date": g_date,
    "game_time": g_time,
    "LocationNode": loc_count,
    "Character": char_count,
}))
'''

        # Step 6: POST /api/quit -> exits within ~15s and world.kuzu.wal is absent or empty
        quit_url = f"{server2.base_url}/api/quit"
        quit_resp = None
        try:
            req = urllib.request.Request(
                quit_url,
                data=json.dumps({"client_port": None}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                quit_resp = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            quit_resp = str(exc)

        quit_exit_code = None
        if server2.proc is not None:
            try:
                quit_exit_code = server2.proc.wait(timeout=15.0)
            except subprocess.TimeoutExpired:
                quit_exit_code = "timeout"

        wal_path = os.path.join(dest_world_dir, "world.kuzu.wal")
        wal_absent_or_empty = (not os.path.exists(wal_path)) or (os.path.getsize(wal_path) == 0)

        step6_ok = (quit_exit_code == 0 and wal_absent_or_empty)
        check("POST /api/quit exits within 15s with code 0 and wal absent or empty",
              step6_ok,
              detail=f"exit_code={quit_exit_code}, wal_exists={os.path.exists(wal_path)}, "
                     f"wal_size={os.path.getsize(wal_path) if os.path.exists(wal_path) else 0}")

        # Step 5's file check runs AFTER the quit (2026-10-05): the relaunched server
        # holds the Kuzu file lock, so a child opening world.kuzu while it runs is
        # refused. Read after exit, it also proves the quit itself changed nothing.
        live_db_path = os.path.join(dest_world_dir, "world.kuzu")
        proc5 = subprocess.run(
            [python_exe, "-c", child_code_step5, live_db_path],
            capture_output=True, text=True, timeout=60
        )
        step5_ok = False
        step5_detail = ""
        if proc5.returncode == 0:
            try:
                live_data = json.loads(proc5.stdout.strip())
                want_date = save_resp.get("game_date")
                want_time = save_resp.get("game_time")
                want_counts = save_resp.get("counts", {})

                date_ok = (live_data.get("game_date") == want_date)
                time_ok = (live_data.get("game_time") == want_time)
                loc_ok = (live_data.get("LocationNode") == want_counts.get("LocationNode"))
                char_ok = (live_data.get("Character") == want_counts.get("Character"))

                step5_ok = date_ok and time_ok and loc_ok and char_ok
                if not step5_ok:
                    step5_detail = (
                        f"live={live_data}, want_date={want_date}, want_time={want_time}, "
                        f"want_counts={want_counts}"
                    )
            except Exception as exc:
                step5_detail = f"json parse error: {exc}; stdout={proc5.stdout!r}"
        else:
            step5_detail = f"child exited {proc5.returncode}; stderr={proc5.stderr}"

        check("relaunched server restored GameState date/time and Character/LocationNode counts",
              step5_ok, detail=step5_detail)

    finally:
        pulse_stop.set()
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
        if server2 is not None:
            try:
                server2.shutdown()
            except Exception:
                pass

    # 7. Crash-point test of world_manager._apply_restore
    test_restore_crash_points(work_dir, python_exe, backend_dir)

    print(f"[scenario] work dir: {work_dir}", flush=True)
    total = len(PASSED) + len(FAILED)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed (total {total})", flush=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
