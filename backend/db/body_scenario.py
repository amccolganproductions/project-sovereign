"""Headless HTTP smoke of the body bake chain (People in the Game): server -> worker -> file -> endpoint.

Model-less, no browser. Boots a backend on a COPY of a world with SOVEREIGN_BODIES=1 (forces the
body service on past the NO_LLM / PROBE gates) and checks, end to end: the payload `body` entries,
/api/body/status, the real bake by the real worker, the packed .glb, the route order against
fight_api's /api/body/{cid}/loot, a key change on a change of clothes, the no-rebake property, a
clean worker shutdown, and the default gates (no SOVEREIGN_BODIES -> body null, no bodies/ folder).

It is a SCENARIO, not a probe: needs the Anny env (sovereign-envs/anny) and takes minutes.

Usage:
    <main>\\backend\\.venv\\Scripts\\python.exe backend\\db\\body_scenario.py [world_name] [--keep]
The world copy goes to <sovereign-envs>\\scratch\\body_smoke\\ (outside the repo) and is deleted at the
end unless --keep. Leaves the final server's port in the printout only; the server is shut down.
"""
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import scenario_harness as sh  # noqa: E402

PASSED, FAILED = [], []
REPO = os.path.dirname(_BACKEND)
BODIES_LOG = os.path.join(REPO, "logs", "bodies.log")
SCRATCH = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")),
                       "Documents", "sovereign-envs", "scratch", "body_smoke")


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if detail else ""), flush=True)


def raw_get(server, path, timeout=30.0):
    """(status, content_type, bytes) without raising on 4xx."""
    try:
        with urllib.request.urlopen(server.base_url + path, timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read()


def parse_glb(data):
    magic, ver, _total = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF", "not a glb"
    clen, ctype = struct.unpack_from("<I4s", data, 12)
    assert ctype == b"JSON"
    return json.loads(data[20:20 + clen].decode("utf-8"))


def worker_pids(bodies_dir):
    """PIDs of bake_worker.py processes for this bodies dir (PowerShell CIM query)."""
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*bake_worker.py*' } "
          "| ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                         text=True).stdout
    pids = []
    norm = bodies_dir.lower()
    for line in out.splitlines():
        if "|" in line and norm in line.lower():
            pids.append(int(line.split("|", 1)[0]))
    return pids


def log_size():
    return os.path.getsize(BODIES_LOG) if os.path.exists(BODIES_LOG) else 0


def log_since(off):
    if not os.path.exists(BODIES_LOG):
        return ""
    with open(BODIES_LOG, "r", encoding="utf-8", errors="replace") as f:
        f.seek(off)
        return f.read()


def poll_ready(server, ids, timeout=180.0):
    """Poll status every 3 s; return {cid: seconds-until-ready or None}."""
    t0 = time.monotonic()
    done = {c: None for c in ids}
    while time.monotonic() - t0 < timeout and any(v is None for v in done.values()):
        st = server.get("/api/body/status?ids=" + ",".join(ids))["bodies"]
        for c in ids:
            b = st.get(c)
            if done[c] is None and b and b.get("ready"):
                done[c] = round(time.monotonic() - t0, 1)
        if all(v is not None for v in done.values()):
            break
        time.sleep(3.0)
    return done


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    keep = "--keep" in sys.argv
    world = args[0] if args else "frostholdshire-da6a2f"
    main_root = sh.find_main_checkout(_BACKEND)
    src = os.path.join(main_root, "backend", "worlds", world)
    active = json.load(open(os.path.join(main_root, "backend", "worlds", "active_world.json")))
    assert active.get("world_id") != world, "never copy-test the active world's own name"
    os.makedirs(SCRATCH, exist_ok=True)
    dst = os.path.join(SCRATCH, "w_" + world)
    if os.path.exists(dst):
        shutil.rmtree(dst)
    sh.copy_world(src, dst)
    bodies = os.path.join(dst, "bodies")
    off0 = log_size()

    with sh.ScenarioServer(_BACKEND, dst, no_llm=True, extra_env={"SOVEREIGN_BODIES": "1"}) as s:
        print(f"server on port {s.port}", flush=True)
        # 1. boot
        # the worker prints "worker ready: loaded in N s" only after its ~20 s model load
        t_boot = time.monotonic()
        while time.monotonic() - t_boot < 90 and "worker ready" not in log_since(off0):
            time.sleep(2.0)
        lg = log_since(off0)
        check("1 boot: worker start line + _jobs", os.path.isdir(os.path.join(bodies, "_jobs"))
              and "worker ready" in lg,
              f"after {round(time.monotonic() - t_boot)} s; bodies.log new text: {lg.strip()[:200]!r}")

        # 2. room payload
        t = time.monotonic()
        room = s.room()
        first_ms = round((time.monotonic() - t) * 1000)
        pl = room.get("player") or {}
        pb = pl.get("body")
        pid = pl.get("id")
        ok = bool(pl.get("figure")) and isinstance(pb, dict) and len(pb.get("key", "")) == 16 \
            and "ready" in pb
        npcs = room.get("npcs") or []
        met = [n for n in npcs if n.get("met")]
        unmet = [n for n in npcs if not n.get("met")]
        ok = ok and all(isinstance(n.get("body"), dict) for n in met) \
            and all(not n.get("body") for n in unmet)
        check("2 /api/room body entries", ok,
              f"player body={pb}; npcs={len(npcs)} met={len(met)} unmet={len(unmet)}; "
              f"met bodies={[n.get('body') for n in met][:4]}")
        if not met:
            print("no met npc in the room: scenario cannot go on honestly", flush=True)
            return finish(dst, keep)
        mid = met[0]["id"]
        # an unmet soul from anywhere
        uid = unmet[0]["id"] if unmet else None
        if uid is None:
            for row in (s.get("/api/dev/who") or {}).get("souls", []):
                c = row.get("cid") or row.get("id")
                if c and c != pid and c != mid and len(c) >= 8:
                    st = s.get(f"/api/body/status?ids={c}")["bodies"]
                    if st.get(c) is None:
                        uid = c
                        break

        # 3. status
        ids = [pid, mid] + ([uid] if uid else [])
        st = s.get("/api/body/status?ids=" + ",".join(ids))["bodies"]
        bad_code, _, _ = raw_get(s, "/api/body/status?ids=nope!")
        check("3 /api/body/status", isinstance(st.get(pid), dict) and isinstance(st.get(mid), dict)
              and (uid is None or st.get(uid) is None) and bad_code == 400,
              f"{st}; malformed -> {bad_code}; unmet id used={uid}")

        # 4. real bake
        done = poll_ready(s, [pid, mid])
        tail = "\n".join(log_since(off0).strip().splitlines()[-8:])
        check("4 bodies become ready", all(v is not None for v in done.values()),
              f"seconds until ready (player, met npc): {done}\n--- bodies.log tail ---\n{tail}")
        key = s.get(f"/api/body/status?ids={pid}")["bodies"][pid]["key"]

        # 5. the glb
        code, ctype, data = raw_get(s, f"/api/body/{pid}/{key}")
        g5 = False
        why = f"HTTP {code} {ctype}"
        if code == 200:
            try:
                j = parse_glb(data)
                prims = [p for m in j.get("meshes", []) for p in m.get("primitives", [])]
                ex = j.get("extras") or (j.get("asset") or {}).get("extras") or {}
                nj = [len(sk.get("joints", [])) for sk in j.get("skins", [])]
                gnames = [(p.get("extras") or {}).get("garment") for p in ex.get("parts", [])]
                pal5 = (s.get(f"/api/body/status?ids={pid}")["bodies"][pid] or {}).get("palette")
                # one part per piece, and every palette key is exactly one part's garment string
                g5 = (ctype.startswith("model/gltf-binary") and len(prims) == 1
                      and ex.get("packed") == 1 and bool(ex.get("parts")) and nj and nj[0] in (21, 25, 26)
                      and len(set(gnames)) == len(gnames) and isinstance(pal5, dict) and bool(pal5)
                      and all(k in gnames for k in pal5)
                      and not any("merged" in (p.get("extras") or {}) for p in ex.get("parts", [])))
                why += (f"; primitives={len(prims)} packed={ex.get('packed')} parts={len(ex.get('parts', []))} "
                        f"joints={nj} bytes={len(data)}; palette keys={sorted(pal5 or {})} part garments={gnames}")
            except Exception as e:
                why += f"; parse error {e!r}"
        c404, _, _ = raw_get(s, f"/api/body/{pid}/{'0' * 16}")
        c400, _, _ = raw_get(s, f"/api/body/{pid}/ZZ")
        check("5 GET /api/body/{cid}/{key}", g5 and c404 == 404 and c400 == 400,
              f"{why}; wrong key -> {c404}; bad key -> {c400}")

        # 6. route order
        c6, _, b6 = raw_get(s, f"/api/body/{mid}/loot")
        check("6 /loot not shadowed", not (c6 == 400 and b"bad" in b6.lower()),
              f"answered {c6} {b6[:100]!r}")

        # 7. change of clothes
        wv = s.get("/api/wardrobe")
        worn = wv.get("worn") or {}
        changed = None
        nb = None
        # the key covers SHAPE only: a garment hidden under another (the shirt under the cote) is not in it,
        # so take places off, in turn, until one that is drawn changes the key
        for slot, item in list(worn.items()):
            if not item:
                continue
            try:
                s.post("/api/wardrobe/dress", {"worn": {slot: None}})
            except Exception as e:
                print(f"   (dress {slot} refused: {str(e)[:120]})")
                continue
            nb = s.room()["player"]["body"]
            changed = slot
            if nb and nb["key"] != key:
                break
        t0 = time.monotonic()
        ok7 = changed is not None and nb and nb["key"] != key and nb["ready"] is False
        done2 = poll_ready(s, [pid], 120.0) if ok7 else {}
        check("7 outfit change -> new key, not ready, then ready",
              ok7 and all(v is not None for v in done2.values()),
              f"slot taken off={changed}; old key {key} new {nb}; ready after {done2}")

        # 7b. a DYE-ONLY change through the wardrobe endpoint: same key, ready at once, no job, new palette.
        # The game re-dyes by wearing another item of the same garment in another colour (the wardrobe's
        # alternates); try each such alternate until one keeps the shape (an alternate cut to another
        # length is a different figure, and is rightly a new key).
        before = s.room()["player"]["body"]
        jobs7 = sorted(f for f in os.listdir(os.path.join(bodies, "_jobs")) if f.endswith(".json"))
        wv = s.get("/api/wardrobe")
        byid = {i["item_id"]: i for i in wv["items"]}
        tried, got = [], None
        for slot, iid in list((wv.get("worn") or {}).items()):
            cur = byid.get(iid)
            if not cur:
                continue
            for alt in wv["items"]:
                if (alt["slot"] != slot or alt["item_id"] == iid or alt["gid"] != cur["gid"]
                        or not alt.get("selectable")
                        or (alt["hex"], alt["hex2"], alt["trim"], alt["fabric"])
                        == (cur["hex"], cur["hex2"], cur["trim"], cur["fabric"])):
                    continue
                try:
                    s.post("/api/wardrobe/dress", {"worn": {slot: alt["item_id"]}})
                except Exception as e:
                    tried.append(f"{slot}:{alt['gid']} refused {str(e)[:60]}")
                    continue
                after = s.room()["player"]["body"]          # NO polling: it must be right on the first payload
                tried.append(f"{slot}:{alt['gid']} {cur['hex']}->{alt['hex']} key {after['key']}")
                if after["key"] == before["key"] and after.get("palette") != before.get("palette"):
                    got = (slot, alt, after)
                    break
                # the shape changed (or the garment is not drawn, so no palette moved): put it back, try the next
                s.post("/api/wardrobe/dress", {"worn": {slot: iid}})
                before = s.room()["player"]["body"]
            if got:
                break
        if got:
            slot, alt, after = got
            jobs7b = sorted(f for f in os.listdir(os.path.join(bodies, "_jobs")) if f.endswith(".json"))
            pal_b, pal_a = before.get("palette") or {}, after.get("palette") or {}
            changed_keys = sorted(k for k in set(pal_a) | set(pal_b) if pal_a.get(k) != pal_b.get(k))
            via_status = s.get(f"/api/body/status?ids={pid}")["bodies"][pid]
            check("7b dye-only change -> same key, ready, no job, palette changed",
                  after["key"] == before["key"] and after["ready"] is True and before["ready"] is True
                  and jobs7b == jobs7 and set(pal_a) == set(pal_b) and bool(changed_keys)
                  and via_status.get("palette") == pal_a,
                  f"{slot}: {alt['gid']} -> {alt['hex']}; key {before['key']} -> {after['key']}; "
                  f"ready {after['ready']}; jobs before={jobs7} after={jobs7b}; palette entries changed={changed_keys}")
        else:
            check("7b dye-only change -> same key, ready, no job, palette changed", False,
                  "no same-garment other-colour alternate kept the shape; tried " + "; ".join(tried))

        # 8. no re-bake
        jobs_before = sorted(os.listdir(os.path.join(bodies, "_jobs")))
        t = time.monotonic()
        s.room()
        second_ms = round((time.monotonic() - t) * 1000)
        jobs_after = sorted(os.listdir(os.path.join(bodies, "_jobs")))
        check("8 second room costs no bake", jobs_before == jobs_after,
              f"_jobs before={jobs_before} after={jobs_after}; first /api/room {first_ms} ms, second {second_ms} ms")
        wpids = worker_pids(bodies)

    # 9. shutdown (the with-block called shutdown)
    time.sleep(5.0)
    alive = worker_pids(bodies)
    tmps = glob.glob(os.path.join(bodies, "**", "*.tmp"), recursive=True)
    check("9 clean shutdown", wpids and not alive and not tmps,
          f"worker pids while up={wpids}, alive 5 s after quit={alive}, .tmp left={tmps}")

    # 10. default gates
    shutil.rmtree(bodies, ignore_errors=True)
    with sh.ScenarioServer(_BACKEND, dst, no_llm=True) as s2:
        r2 = s2.room()
        allbody = [(r2.get("player") or {}).get("body")] + [n.get("body") for n in r2.get("npcs") or []]
        s2.get(f"/api/body/status?ids={pid}")
    check("10 default gates hold", all(b is None for b in allbody) and not os.path.exists(bodies),
          f"bodies seen={allbody}; bodies/ exists={os.path.exists(bodies)}")
    return finish(dst, keep)


def finish(dst, keep):
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed: {FAILED}")
    if not keep:
        shutil.rmtree(dst, ignore_errors=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
