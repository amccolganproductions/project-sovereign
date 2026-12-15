"""LIVE smoke: a soul crosses the room to speak with someone who has NO SHEET.

THE INCIDENT THIS PINS
----------------------
A lady sought out her own lady-in-waiting to have it out with her. The monitor
read: scene:open, one spoken line, scene:close — "one of them is gone". The
quarry was standing right there. Common staff live as LOD placeholders, and
every turn of a scene goes through `fetch_characters`, which filters them out:
she was not in the cast when the second line came due. So the talk died in the
same breath it began, with no reckoning and no memory of it on either side.

WHAT THIS RUNS, FOR REAL
------------------------
The real backend on a world COPY, the real model:
  * a thin household soul is picked from the fort roster (no sheet, by the
    ledger's own word — the smoke never dev/brings her, because dev/bring
    flips the placeholder flag and would fake the very thing under test),
  * the lord is teleported to HER room and an enriched soul is brought in,
  * that soul is nudged to seek her out — which must MINT HER A SHEET at the
    door and then hold a real conversation,
  * the pulse must carry the talk to the client (`scene_talk`: the lines, each
    with its speaker, for the speech bubbles and their Join button) - a talk at
    the lord's elbow stages no arrival and moves nobody, so nothing else would
    ever tell the client it is happening. (Conductor phase 3, 2026-10-06: this
    used to check the room payload's ambient channel and the pulse's `refresh`,
    and drove the talk with /api/scene/listen on the lord's clock.)

Usage (the game server may be running elsewhere; llama on :8080 is SHARED):
    python backend\\db\\scene_thin_live_smoke.py <backend_dir> <world_copy_dir> <port>
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8124
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# --- Phase 0: pre-read the copy, then RELEASE it for the server ------------
import kuzu  # noqa: E402

db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import schema  # noqa: E402
schema.ensure_migrations(conn)
from db import drama_engine as de  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402
from db.scenario_harness import find_venv_python  # noqa: E402

fort, _staff = pick_fort(conn)
assert fort, "no staffed fort with plan rooms found"
roster = de._load_roster(conn, fort)

# The quarry: on the roster (the league can see her), thin (no sheet), and
# preferably one of the attendant stations — the incident's own cast.
_pref = ("lady_in_waiting", "handmaid", "page", "maid")
thin = next((m for m in roster
             if m["is_placeholder"] and m.get("role_key") in _pref), None) \
    or next((m for m in roster if m["is_placeholder"]), None)
assert thin, f"no thin soul on the roster of {fort}"
# The seeker: enriched, so only ONE side needs building.
seeker = next((m for m in roster
               if not m["is_placeholder"] and m["cid"] != thin["cid"]), None)
assert seeker, "no enriched soul on the roster"

sheet_before = rows(
    "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_placeholder, false), "
    "coalesce(c.personality_description, ''), "
    "coalesce(c.physical_description, '')", {"id": thin["cid"]})[0]
print(f"[smoke] fort {fort}", flush=True)
print(f"[smoke] quarry (NO SHEET): {thin['name']} [{thin.get('role_key')}] "
      f"{thin['cid']}", flush=True)
print(f"[smoke] seeker: {seeker['name']} {seeker['cid']}", flush=True)
check("the quarry really has no sheet to start with",
      bool(sheet_before[0]) and not sheet_before[1].strip(),
      f"placeholder={sheet_before[0]}, pers={sheet_before[1][:40]!r}")
conn.close()
db.close()

# --- Phase 1: boot the real server on the copy -----------------------------
env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"             # the nudge lever
env.pop("SOVEREIGN_NO_LLM", None)        # the model IS the point
proc = subprocess.Popen(
    [find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

scene_open = None
closed = None
lines = []
her_lines = []
saw_talk = None
try:
    up = False
    for _ in range(120):
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy", up)
    if not up:
        raise SystemExit(1)

    # --- Phase 2: put the lord in HER room, and the seeker beside her ------
    http("/api/room", timeout=180)        # let the world place everyone once
    her_room = None
    for _ in range(3):
        who = http(f"/api/dev/who?q="
                   f"{urllib.parse.quote(thin['name'].split()[0].lower())}",
                   timeout=60)
        her_room = next((s["room"] for s in who.get("souls") or []
                         if s["cid"] == thin["cid"]), None)
        if her_room:
            break
        http("/api/room", timeout=180)
        time.sleep(2)
    check("the world stood her somewhere real", bool(her_room),
          f"room={her_room}")
    tp = http(f"/api/dev/teleport/{her_room}", timeout=60) if her_room else {}
    check("the lord stands in her room", bool(tp.get("ok")), f"{tp}")
    br = http(f"/api/dev/bring/{seeker['cid']}", timeout=180)
    check("the seeker is brought to the same room", bool(br.get("ok")),
          f"{br}")
    r0 = http("/api/room", timeout=180)
    masked = [n for n in (r0.get("npcs") or [])
              if n.get("id") == thin["cid"]]
    check("she stands there as a MASKED presence — livery, no name",
          bool(masked) and not masked[0].get("met")
          and thin["name"] not in (masked[0].get("name") or ""),
          f"payload={masked[:1]}")

    # --- Phase 3: wait for the model itself -------------------------------
    llama_up = False
    for _ in range(150):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                        timeout=3) as r:
                if r.status == 200:
                    llama_up = True
                    break
        except Exception:
            pass
        time.sleep(2)
    check("the model itself is up (llama /v1/models)", llama_up)

    # --- Phase 4: seek her out — the sheet must be minted at the door ------
    since = 0
    nudges = 0
    deadline = time.monotonic() + 480
    while time.monotonic() < deadline and (len(lines) < 3 or not closed):
        try:
            if scene_open is None:
                nudges += 1
                p = http("/api/idle/pulse",
                         {"nudge_cid": seeker["cid"],
                          "nudge_intent": "seek_person",
                          "nudge_target_cid": thin["cid"]}, timeout=300)
            else:
                # EXACTLY WHAT REAL PLAY DOES with the lord standing still:
                # the ordinary pulse speaks every line of the scene, in front of
                # him or not. (RE-POINTED 2026-10-06, conductor phase 3: a talk
                # in front of the lord used to hold on HIS clock and this loop
                # drove it with /api/scene/listen, "Let them talk on". The gate
                # is gone and listen is an inert no-op; the pulse alone runs
                # the talk and carries each line to the client as a bubble.)
                p = http("/api/idle/pulse", {}, timeout=300)
            _st = p.get("scene_talk") or {}
            if _st.get("lines") and saw_talk is None:
                saw_talk = _st
        except Exception as exc:
            print(f"[smoke] drive step failed: {exc}", flush=True)
            time.sleep(4)
        try:
            log = http(f"/api/idle/log?since={since}", timeout=60)
        except Exception:
            time.sleep(3)
            continue
        since = log.get("seq", since)
        for e in log.get("entries", []):
            k, ap = e.get("kind"), e.get("applied") or ""
            if k != "scene":
                continue
            if ap == "scene:open" and scene_open is None:
                scene_open = e
                print(f"[smoke] scene opens: {e.get('name')} -> "
                      f"{e.get('target')}", flush=True)
            elif ap == "scene:line":
                lines.append(e)
                if e.get("name") == thin["name"]:
                    her_lines.append(e)
                print(f"[smoke]   {e.get('name')}: {e.get('doing')}",
                      flush=True)
            elif ap == "scene:close":
                closed = e
                print(f"[smoke] scene closes: {e.get('doing')}", flush=True)
        time.sleep(6)          # the pulse's own courtesy gap

    check("a soul with no sheet can now be sought out and SPOKEN to",
          scene_open is not None and scene_open.get("target") == thin["name"],
          f"{nudges} nudges, open={scene_open}")
    check("...and the talk does NOT die with 'one of them is gone'",
          closed is None or "one of them is gone" not in (closed.get("doing")
                                                          or ""),
          f"close={closed.get('doing') if closed else None}")
    check("...and SHE speaks — she is truly in the cast now",
          bool(her_lines), f"{len(lines)} lines, none hers")
    check("the pulse carries the talk to the client as bubbles while it "
          "stands still (scene_talk: the speaker, the text, a Join)",
          saw_talk is not None and bool(saw_talk.get("key"))
          and all({"cid", "name", "text", "whisper"} <= set(ln)
                  for ln in saw_talk["lines"]),
          f"scene_talk={saw_talk}")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=25)
    except Exception:
        proc.kill()
    time.sleep(3)

# --- Phase 5: the sheet really landed, and it is hers ----------------------
db2 = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn2 = kuzu.Connection(db2)
res = conn2.execute(
    "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_placeholder, false), "
    "coalesce(c.personality_description, ''), "
    "coalesce(c.physical_description, '')", {"id": thin["cid"]})
after = res.get_next() if res.has_next() else (True, "", "")
check("the scene minted her a real sheet on the way in",
      not bool(after[0]) and len(str(after[1]).strip()) > 20
      and len(str(after[2]).strip()) > 20,
      f"placeholder={after[0]}, pers={str(after[1])[:60]!r}")
print(f"[smoke] her new sheet: {str(after[1])[:160]}", flush=True)
conn2.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
