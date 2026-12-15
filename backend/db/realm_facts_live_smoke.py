"""LIVE A/B smoke for the realm FACTS lines (macro economy M7) - REAL LLM.

Question: when the player talks to an NPC count whose realm is in trouble, does
the live model use the FACTS lines (realm_facts.folk_lines -> SECTION 0.7,
court_lines -> SECTION 0.775a) in its own words, never parrot them, not
contradict them - and, with them off (arm A), does it improvise against the
simulated state?

Stages a COPY of a booted world (never the source), picks a lone Count, sets
fixtures (bankrupt top title with deserters, lean table, harsh tax, county
corruption 70, a crushed rising within the year), then for each arm/rep boots a
fresh uvicorn on a fresh copy of the staged world. ARM A boots the server
through a wrapper that patches realm_facts.folk_lines/court_lines to return [].
The prompt the model saw is read from the prompt ring (SOVEREIGN_PROMPT_LOG_DIR
points it at the run dir).

Usage:
    python realm_facts_live_smoke.py <backend_dir> <src_world.kuzu_or_dir> <out_dir> [port] [reps]
llama-server must already be up on :8080. Prints a transcript; no pass/fail on
prose - the replies are the evidence.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
SRC = os.path.abspath(sys.argv[2])
OUT = os.path.abspath(sys.argv[3])
PORT = int(sys.argv[4]) if len(sys.argv) > 4 else 8342
REPS = int(sys.argv[5]) if len(sys.argv) > 5 else 2
assert PORT != 8000, "8000 is the live game"
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

from db.scenario_harness import copy_world, find_venv_python  # noqa: E402

os.makedirs(OUT, exist_ok=True)
STAGED = os.path.join(OUT, "staged")
copy_world(SRC, STAGED)

TURNS_COUNT = ["How fares your house, my lord?",
               "And your county - how do the people fare?"]
TURN_FOLK = "What news hereabouts?"


def http(path, payload=None, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ---------------------------------------------------------------- stage ----
import kuzu  # noqa: E402

db = kuzu.Database(os.path.join(STAGED, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid, PNAME = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name")[0]

# Lone Counts (all are unwritten placeholders in this world): a living non-player soul holding exactly one title,
# a Count, whose county has a commoner resident.
cand = []
for cid, cname in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead,false)=false "
        "RETURN c.id, c.name ORDER BY c.id"):
    held = rows("MATCH (c:Character {id:$c})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.id, t.tier ORDER BY t.id", {"c": cid})
    if len(held) != 1 or held[0][1] != "Count":
        continue
    cty = rows("MATCH (t:TitleNode {id:$t})-[:CAPITAL_LOCATION]->"
               "(l:LocationNode) RETURN l.id, l.name ORDER BY l.id",
               {"t": held[0][0]})
    if not cty:
        continue
    folk = rows(
        "MATCH (county:LocationNode {id:$k})-[:CONTAINS*1..6]->(l:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) WHERE NOT 'Player' IN c.roles "
        "AND c.id <> $h AND coalesce(c.is_dead,false)=false "
        "AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
        "RETURN DISTINCT c.id, c.name, c.roles, "
        "coalesce(c.is_placeholder,false) AS ph ORDER BY ph, c.id",
        {"k": cty[0][0], "h": cid})
    folk = [f for f in folk
            if not any(str(r).lower() in ("steward", "marshal", "chaplain",
                                          "seneschal", "constable", "almoner",
                                          "priest", "chamberlain", "knight")
                       for r in (f[2] or []))]
    if folk:
        cand.append((cid, cname, held[0][0], cty[0][0], cty[0][1], folk))
assert cand, "no lone Count with a commoner resident"
COUNT, CNAME, TID, CTY, CTYNAME, FOLK = cand[0]
COMMONER, COMMONER_NAME = FOLK[0][0], FOLK[0][1]
other = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND c.id <> $h "
             "AND coalesce(c.is_dead,false)=false "
             "AND coalesce(c.is_placeholder,false)=false "
             "RETURN c.id ORDER BY c.id", {"h": COUNT})
CONTENDER = other[0][0]
print(f"[smoke] player {PNAME}; count {CNAME} ({COUNT}) title {TID} county "
      f"{CTYNAME} ({CTY}); commoner {COMMONER_NAME} ({COMMONER}); "
      f"{len(cand)} candidate counts", flush=True)

from db import finance_engine as fe  # noqa: E402
from db import realm_facts as rf  # noqa: E402

today = rf._today(conn).toordinal()
state = fe._load_state(conn)
state.setdefault("npc_debt", {})[TID] = {
    "d": 9000, "since": today - 300, "months_short": 4, "status": "bankrupt",
    "deserted": 2, "bk_months": 3, "bk_since": today - 90, "paid": 0,
    "interest": 0, "income": 1500}
state.setdefault("policy", {}).setdefault(TID, {})["table"] = "lean"
state.setdefault("tax", {})[TID] = "harsh"
state.setdefault("risings_log", []).append(
    {"day": today - 60, "kind": "crushed", "ruler": COUNT,
     "contender": CONTENDER, "tid": TID})
fe._save_state(conn, state)
blob = rf._blob(conn, CTY)
blob["corruption"] = 70
conn.execute("MATCH (l:LocationNode {id:$c}) SET l.blob = $b",
             {"c": CTY, "b": json.dumps(blob)})
try:
    conn.execute("MATCH (g:GameState) SET g.current_time = 660")
except Exception:
    pass
print("[smoke] fixture facts (direct from realm_facts on the staged world):",
      flush=True)
FOLK_FACTS = rf.folk_lines(conn, CTY, COMMONER)
COURT_FACTS = rf.court_lines(conn, COUNT)
for l in FOLK_FACTS:
    print("   folk :", l, flush=True)
for l in COURT_FACTS:
    print("   court:", l, flush=True)
assert FOLK_FACTS and COURT_FACTS, "fixtures produced no facts"
conn.close()
db.close()

WRAPPER = os.path.join(OUT, "serve_wrapper.py")
with open(WRAPPER, "w", encoding="utf-8") as f:
    f.write(
        "import os, sys\n"
        f"sys.path.insert(0, {BACKEND!r})\n"
        "os.chdir(sys.path[0])\n"
        "if os.environ.get('RF_OFF') == '1':\n"
        "    from db import realm_facts as r\n"
        "    r.folk_lines = lambda *a, **k: []\n"
        "    r.court_lines = lambda *a, **k: []\n"
        "if os.environ.get('RF_TRACE') == '1':\n"
        "    from db import realm_facts as r\n"
        "    _fl0 = r.folk_lines\n"
        "    def _fl(conn, cty, subject='', state=None, d=None):\n"
        "        out = _fl0(conn, cty, subject, state, d)\n"
        "        print('[rf-trace] folk_lines', cty, subject, '->', out, flush=True)\n"
        "        if not out:\n"
        "            print('[rf-trace] holder', r._county_holder(conn, cty), flush=True)\n"
        "        return out\n"
        "    r.folk_lines = _fl\n"
        "import uvicorn\n"
        f"uvicorn.run('main:app', host='127.0.0.1', port={PORT})\n")

_PY = find_venv_python(BACKEND)
if not os.path.exists(_PY):
    _PY = r"C:\Users\afoot\Documents\Project Sovereign\backend\.venv\Scripts\python.exe"


def words(s):
    return re.findall(r"[a-z']+", s.lower())


def longest_run(fact, reply):
    """Longest run of consecutive words shared by fact and reply."""
    a, b = words(fact), words(reply)
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            best = max(best, k)
    return best


def sections(text):
    out = {}
    for tag in ("SECTION 0.7:", "SECTION 0.775a:"):
        m = re.search(re.escape(tag) + r".*?(?:\n\n|\Z)", text, re.S)
        out[tag] = m.group(0).strip() if m else "(ABSENT)"
    return out


RESULTS = []


def run(arm, rep):
    tag = f"{arm}{rep}"
    wdir = os.path.join(OUT, tag)
    copy_world(STAGED, wdir)
    ring_dir = os.path.join(wdir, "ring")
    os.makedirs(ring_dir, exist_ok=True)
    env = dict(os.environ)
    env["SOVEREIGN_WORLD_DIR"] = wdir
    env["SOVEREIGN_PROBE"] = "1"
    env["SOVEREIGN_PROMPT_LOG_DIR"] = ring_dir
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("SOVEREIGN_NO_LLM", None)
    env["RF_OFF"] = "1" if arm == "A" else "0"
    log = open(os.path.join(wdir, "backend.log"), "w", encoding="utf-8",
               errors="replace")
    proc = subprocess.Popen([_PY, WRAPPER], cwd=BACKEND, env=env, stdout=log,
                            stderr=subprocess.STDOUT)
    try:
        up = False
        for _ in range(200):
            try:
                http("/api/health", timeout=3)
                up = True
                break
            except Exception:
                time.sleep(2)
        assert up, "backend did not come up"
        http("/api/room", timeout=180)

        def talk(label, target, tname, msg):
            t0 = time.time()
            r = http("/api/chat", {"message": msg, "to_npc": target},
                     timeout=300)
            t = (r.get("turn") or {}) if isinstance(r, dict) else {}
            sp = (t.get("speech") or "").strip()
            # the prompt the model saw: the newest ring file for this soul
            best = None
            for p in glob.glob(os.path.join(ring_dir, "prompt_ring", "*.txt")):
                with open(p, encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                if f"cid={target} " in txt.split("\n", 1)[0] \
                        and os.path.getmtime(p) >= t0 - 1:
                    if best is None or os.path.getmtime(p) > best[0]:
                        best = (os.path.getmtime(p), txt)
            secs = sections(best[1]) if best else {"SECTION 0.7:": "(NO RING)",
                                                   "SECTION 0.775a:": "(NO RING)"}
            facts = [l.strip("* ").strip() for s in secs.values()
                     for l in s.splitlines()[1:] if l.strip().startswith("*")]
            runs = {f[:60]: longest_run(f, sp) for f in facts}
            rec = {"arm": arm, "rep": rep, "label": label, "to": tname,
                   "you": msg, "reply": sp, "sections": secs,
                   "longest_shared_run_by_fact": runs,
                   "secs": round(time.time() - t0, 1)}
            RESULTS.append(rec)
            print(f"\n[{tag}] {label}  YOU: {msg}\n  {tname}: {sp}", flush=True)
            for k, v in secs.items():
                print(f"  --- {k}\n" + "\n".join("  | " + x
                                                  for x in v.splitlines()),
                      flush=True)
            print(f"  [parrot check: longest shared word run per fact] {runs}",
                  flush=True)

        def go_to(cid):
            """Stand the PLAYER where the soul lives, so bringing the soul to
            the player's room keeps him in his own county (bring alone drags a
            soul into the player's county: first run, the fixture was lost)."""
            w = http(f"/api/dev/where/{cid}", timeout=60)
            dest = w.get("anchor") or w.get("room")
            r = http(f"/api/dev/teleport/{dest}", timeout=180)
            print(f"[{tag}] player -> {dest} ({w.get('name')}): {r}", flush=True)
            http(f"/api/dev/bring/{cid}", timeout=180)
            print(f"[{tag}] county now: "
                  f"{http('/api/dev/where/' + cid).get('anchor')}", flush=True)

        go_to(COUNT)
        for msg in TURNS_COUNT:
            talk("B-count" if arm == "B" else "A-count", COUNT, CNAME, msg)
        try:
            http("/api/end-scene", {}, timeout=120)
        except Exception:
            pass
        go_to(COMMONER)
        talk("commoner", COMMONER, COMMONER_NAME, TURN_FOLK)
    finally:
        try:
            http("/api/quit", {"client_port": None}, timeout=30)
        except Exception:
            pass
        try:
            proc.wait(timeout=40)
        except Exception:
            proc.kill()
        log.close()


try:
    for rep in range(1, REPS + 1):
        for arm in os.environ.get("RF_ARMS", "AB"):
            try:
                run(arm, rep)
            except Exception as exc:
                print(f"[{arm}{rep}] FAILED: {exc!r}", flush=True)
finally:
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"count": CNAME, "county": CTYNAME, "commoner": COMMONER_NAME,
                   "folk_facts": FOLK_FACTS, "court_facts": COURT_FACTS,
                   "results": RESULTS}, f, indent=1, ensure_ascii=False)
    print(f"\n[smoke] {len(RESULTS)} turns recorded -> {OUT}\\results.json")
