"""Do the pages, handmaids and servants actually STAY outside for the sitting?

The convene-time clear was easy to verify (one log line). The real question is
whether the hall is still clear an hour later, once the castle pass has re-picked
every soul's room from the rota a hundred times over.

Usage: hall_clear_smoke.py <backend_dir> <world_copy_dir> <port>
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3])
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)
from db import scenario_harness as sh  # noqa: E402  (find_venv_python)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=240):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# THE LORD'S OWN ATTENDANTS, read from the data before the server takes the
# file (2026-10-05). A page attends his lord, so once the lord stands in the
# hall his attendant stands there too — by the engine's own law, not a servant
# who slipped the sweep. They are identified by `serves_cid = the lord`, never
# by name (a name changes with the world, and /api/room masks the unmet).
import kuzu  # noqa: E402

_db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
_conn = kuzu.Connection(_db)
_r = _conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles "
                   "RETURN c.id, c.name ORDER BY c.id")
LORD_ID, LORD_NAME = _r.get_next() if _r.has_next() else (None, None)
ATTENDANTS = {}
if LORD_ID:
    _r = _conn.execute(
        "MATCH (p:Character) WHERE p.serves_cid = $c "
        "AND coalesce(p.is_dead, false) = false RETURN p.id, p.name "
        "ORDER BY p.id", {"c": LORD_ID})
    while _r.has_next():
        _aid, _anm = _r.get_next()
        ATTENDANTS[_aid] = _anm
_conn.close()
_db.close()
print(f"[hall] lord {LORD_NAME}; his attendant(s): "
      f"{', '.join(ATTENDANTS.values()) or 'none'}", flush=True)

env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env["SOVEREIGN_NO_LLM"] = "1"      # geometry and rota only; no model needed
log = open(os.path.join(WORLD, "hall_clear.log"), "w",
           encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [sh.find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT)


try:
    for _ in range(180):
        try:
            http("/api/health", timeout=5)
            break
        except Exception:
            time.sleep(1)
    check("the realm answers", True)

    # READ THE ROOM FIRST — as play does. `character_locations` is populated
    # by the room read, and the council only ever convenes because the lord
    # WALKED IN, which reads it. Convening on a cold boot before any room has
    # been looked at leaves the position map sparse, and the clear then has
    # nothing to see; that is an artefact of the harness, not of the game.
    # One minute of the world first: the position map is filled by the castle
    # pass, and on a cold boot it is simply empty (a real player has walked in,
    # which is a dozen ticks and a dozen room reads).
    # The FIRST read of a room is what materialises its people into the
    # position map; the second is the first one that can see them. A player
    # who has walked in has done this many times over.
    http("/api/tick", {"minutes": 1, "skip_idle": True})
    http("/api/room")
    http("/api/tick", {"minutes": 1, "skip_idle": True})
    pre = http("/api/room")
    print(f"[hall] before convening: {len(pre.get('npcs') or [])} in the room",
          flush=True)

    conv = http("/api/council/convene", {"force": True})
    check("the council convenes", bool(conv.get("convened")),
          json.dumps(conv)[:300])
    hall = (conv.get("room") or {}).get("id")
    seated = {s["cid"] for s in (conv.get("seated") or [])}
    seated |= {w["cid"] for w in (conv.get("walking") or [])}
    turned_out = conv.get("waiting_outside") or 0
    print(f"[hall] {hall} — {len(seated)} seated, {turned_out} turned out",
          flush=True)
    check("bodies without a seat were turned out at convene", turned_out > 0,
          f"waiting_outside={turned_out}")

    # /api/room reports who is standing where the PLAYER stands. Convening
    # moves nobody — the lord stays wherever he was (main.py council_convene,
    # commit e47ce14) — so until he walks in, /api/room is HIS room, not the
    # hall, and every "the hall holds..." reading below would be of his solar.
    # 2026-10-05: stand him in the hall through the dev teleport (the move
    # engine, both stores agree) so the roll-call is the hall's own.
    tp = http(f"/api/dev/teleport/{hall}")
    check("the lord takes his place in the hall", bool(tp.get("ok")),
          json.dumps(tp)[:200])

    def unseated(npcs):
        """Everyone in the hall who is not at the table. The lord's own
        attendant(s) are not strangers: a page attends his lord, so he
        crosses the keep to stand beside him (2026-10-05)."""
        return [n for n in (npcs or [])
                if n.get("id") not in seated and n.get("id") not in ATTENDANTS]

    room = http("/api/room")
    strangers = unseated(room.get("npcs"))
    print(f"[hall] at convene: {len(room.get('npcs') or [])} in the room, "
          f"{len(strangers)} of them unseated", flush=True)
    # NOT an empty room in the same instant, and deliberately so: they are
    # given legs, not a teleport ("a servant who blinks out of the hall is
    # worse than one who was never asked to leave"). Every unseated body is
    # ordered out here; crossing the floor is the next few game minutes.
    check("everyone unseated is ordered out at convene",
          turned_out >= len(strangers),
          f"{turned_out} ordered out, {len(strangers)} still in the room")

    # AN HOUR OF THE WORLD. The castle pass re-picks every soul's room from
    # the rota on every one of these minutes; if the 'avoid' order did not
    # hold, somebody's duty walks them back in during this.
    settled = []
    extra = []
    for step in range(6):
        http("/api/tick", {"minutes": 10, "skip_idle": True})
        room = http("/api/room")
        here = room.get("npcs") or []
        extra = unseated(here)
        print(f"[hall] +{(step + 1) * 10}m: {len(here)} in the room, "
              f"{len(extra)} unseated"
              + (f" ({', '.join(n.get('name', '?') for n in extra[:6])})"
                 if extra else ""), flush=True)
        if step >= 1:
            settled.append(len(extra))
    # From twenty minutes in — once they have had time to walk — the hall must
    # hold the council and nobody else, for the rest of the sitting. This is
    # the assertion that catches a latecomer the rota walks back in: the
    # per-tick sweep exists precisely because the convene-time clear cannot
    # see someone who is not there yet.
    check("the hall then holds ONLY the council, tick after tick",
          settled and max(settled) == 0,
          f"unseated per reading from +20m: {settled}")
    check("...and is clear at the end of the hour", not extra,
          ", ".join(n.get("name", "?") for n in extra[:8]))
finally:
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except Exception:
        proc.kill()

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
