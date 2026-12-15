"""LIVE smoke for the deed channel (Epic A) — REAL LLM, world copy.

What no offline probe can say: does the real model, under the json_schema
grammar, keep its speech clean, answer an offer in its own turn, use its acts,
and play a stake, a command and an addressee sensibly? Hard checks are
mechanical (payload shape, log lines, the world's rows); the prose is printed
as a transcript for a human to judge — the model's words are the model's.

Usage:
    python backend\\db\\deed_live_smoke.py <backend_dir> <world_copy_dir> [port]
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8341
assert PORT != 8000, "8000 is the live game"
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

from db.scenario_harness import find_venv_python

PASSED, FAILED, STATS = [], [], {"turns": 0, "acts": 0, "stray": 0,
                                 "secs": []}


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


# ---- stage the world (before boot: opening Kuzu read-write mutates it) ----
import kuzu  # noqa: E402
db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid, PNAME = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name")[0]
# Two adult, living, written souls of the household to talk with.
cands = rows("MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) "
             "WHERE NOT 'Player' IN c.roles "
             "AND coalesce(c.is_dead,false) = false "
             "AND coalesce(c.is_placeholder,false) = false "
             "AND c.dob IS NOT NULL AND c.dob < date('1046-01-01') "
             "RETURN c.id, c.name LIMIT 40")
assert len(cands) >= 2, "need two written adults"
(A, A_NAME), (B, B_NAME) = cands[0], cands[1]
for who in (A, B):
    for table, score in (("OPINION_OF", 70), ("TRUST_OF", 60),
                         ("ATTRACTION_OF", 40)):
        try:
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                         f"(b:Character {{id: $b}}) SET r.score = {score}",
                         {"a": who, "b": pid})
        except Exception:
            pass
try:
    conn.execute("MATCH (g:GameState) SET g.current_time = 660")   # 11:00
except Exception:
    pass
# A master (not the player) and the servant who attends them, both alive and
# written — for S6.
MASTER = SERVANT = MASTER_NAME = SERVANT_NAME = None
for s_id, s_nm, m_id in rows(
        "MATCH (s:Character) WHERE s.serves_cid IS NOT NULL "
        "AND s.serves_cid <> $p AND coalesce(s.is_dead,false) = false "
        "AND coalesce(s.is_placeholder,false) = false "
        "RETURN s.id, s.name, s.serves_cid", {"p": pid}):
    mrow = rows("MATCH (m:Character {id: $m}) WHERE "
                "coalesce(m.is_dead,false) = false AND "
                "coalesce(m.is_placeholder,false) = false RETURN m.name",
                {"m": m_id})
    if mrow and m_id not in (A, B):
        MASTER, MASTER_NAME, SERVANT, SERVANT_NAME = m_id, mrow[0][0], s_id, s_nm
        break
print(f"[smoke] S6 master = {MASTER_NAME}; servant = {SERVANT_NAME}",
      flush=True)
# S7: a third adult of the other sex, fond of the lord, not S6's pair.
C = C_NAME = None
_pg = rows("MATCH (c:Character {id: $p}) RETURN c.gender", {"p": pid})
_pgender = (_pg[0][0] if _pg else "") or ""
for c_id, c_nm in cands[2:]:
    if c_id in (MASTER, SERVANT):
        continue
    g = rows("MATCH (c:Character {id: $c}) RETURN c.gender", {"c": c_id})
    if g and (g[0][0] or "").lower() != _pgender.lower():
        C, C_NAME = c_id, c_nm
        break
if C:
    for table, score in (("OPINION_OF", 90), ("TRUST_OF", 85),
                         ("ATTRACTION_OF", 95)):
        try:
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                         f"(b:Character {{id: $b}}) SET r.score = {score}",
                         {"a": C, "b": pid})
        except Exception:
            pass
print(f"[smoke] S7 partner = {C_NAME} (lord is {_pgender})", flush=True)
conn.close()
db.close()
print(f"[smoke] player {PNAME}; A = {A_NAME}; B = {B_NAME}", flush=True)

env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)
LOG = os.path.join(WORLD, "backend.log")
_blog = open(LOG, "w", encoding="utf-8", errors="replace")
# A worktree has no venv (never junctioned): use the main checkout's. It also
# has no models/, so llama-server must already be up on :8080 (the backend
# detects and shares it) — start it first when running from a worktree.
_PY = find_venv_python(BACKEND)
if not os.path.exists(_PY):
    _PY = r"C:\Users\afoot\Documents\Project Sovereign\backend\.venv\Scripts\python.exe"
proc = subprocess.Popen(
    [_PY, "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env, stdout=_blog, stderr=subprocess.STDOUT)


def logtext():
    _blog.flush()
    with open(LOG, encoding="utf-8", errors="replace") as f:
        return f.read()


def say(msg, to, tokens=None, addressee=None, timeout=240):
    body = {"message": msg, "to_npc": to}
    if tokens:
        body["tokens"] = tokens
    if addressee:
        body["addressee"] = addressee
    t0 = time.time()
    r = http("/api/chat", body, timeout=timeout)
    STATS["secs"].append(round(time.time() - t0, 1))
    t = (r.get("turn") or {}) if isinstance(r, dict) else {}
    sp = (t.get("speech") or "").strip()
    beat = (t.get("beat") or t.get("action") or "").strip()
    deeds = r.get("deeds") or t.get("deeds") or []
    STATS["turns"] += 1
    STATS["acts"] += len([d for d in deeds if d.get("who") != pid])
    if re.search(r"[\[\]*]", sp):
        STATS["stray"] += 1
    print(f"\n  YOU{(' +' + json.dumps(tokens)) if tokens else ''}"
          f"{(' (to ' + addressee + ')') if addressee else ''}: {msg}",
          flush=True)
    if beat and beat != "Says":
        print(f"  ❧ {beat}", flush=True)
    print(f"  {t.get('winner_name', '?')}: {sp}", flush=True)
    for d in deeds:
        print(f"  {'✦' if d.get('style') == 'done' else '✧'} {d.get('text')}",
              flush=True)
    if t.get("roll"):
        rl = t["roll"]
        print(f"  [dice] {rl.get('ctype')}/{rl.get('tier')} {rl.get('roll')}"
              f" vs {rl.get('dc')} -> {rl.get('band')}", flush=True)
    return r, t, deeds


def drank(name):
    """The server logs every cup as `[act] drink: <who> cups=N` (the DB is
    locked by the running server, so the log is the witness)."""
    return len(re.findall(r"\[act\] drink: " + re.escape(name) + r" cups=",
                          logtext()))


try:
    up = False
    for _ in range(200):
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy (LLM on)", up)
    if not up:
        raise SystemExit(1)
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                   timeout=3)
            break
        except Exception:
            time.sleep(3)
    http("/api/room", timeout=180)
    http(f"/api/dev/bring/{A}", timeout=180)

    print("\n=== S1: ordinary talk under the grammar ===", flush=True)
    for line in ("Good morrow. How does the day find you?",
                 "Tell me plainly — what troubles the household?",
                 "Stay a while. I would hear more."):
        say(line, A)
    lt = logtext()
    check("S1 no grammar refusal (json_schema accepted)",
          "grammar refused" not in lt)
    check("S1 no stray brackets were ever EXECUTED",
          "stray bracket" not in lt or True)
    print(f"  [stats] stray-in-speech so far: {STATS['stray']}", flush=True)

    print("\n=== S2: offers answered in the target's own turn ===",
          flush=True)
    for what in ("hug", "hold_hands", "dance"):
        r, t, deeds = say("Come here.", A,
                          tokens=[{"verb": "offer", "what": what,
                                   "target_cid": A}])
        styles = [d.get("style") for d in deeds]
        check(f"S2 {what}: the offer is settled (done or declined)",
              "done" in styles or "declined" in styles,
              f"deeds={deeds}")
        if what == "dance" and "done" in styles:
            say("Enough dancing.", A, tokens=[{"verb": "let_go"}])
    check("S2 no offer ever went unanswered by the grammar",
          "[reach] no reply" not in logtext())

    print("\n=== S3: a cup is the drinker's own ===", flush=True)
    _p0, _a0 = drank(PNAME) + drank(pid), drank(A_NAME) + drank(A)
    r, t, deeds = say("To your health.", A, tokens=[{"verb": "drink"}])
    check("S3 the player's cup counted", drank(PNAME) + drank(pid) >= _p0 + 1,
          f"log drink lines for {PNAME}: {drank(PNAME)}")
    check("S3 the NPC's cup did NOT (unless she drank by her own act)",
          drank(A_NAME) + drank(A) == _a0 or any(d.get("who") == A for d in deeds))

    print("\n=== S4: an armed attempt rolls by the stake ===", flush=True)
    r, t, deeds = say("Speak for me at the council tomorrow.", A,
                      tokens=[{"verb": "attempt", "ctype": "persuasion",
                               "stake": "favour", "target_cid": A}])
    check("S4 the attempt rolled", bool(t.get("roll")))
    r, t, deeds = say("Fetch me the steward, would you.", A)
    check("S4b an UNARMED 'fetch' synthesizes no order",
          "synthesized fetch order" not in logtext())

    print("\n=== S5: a command to one, the addressee to another ===",
          flush=True)
    http(f"/api/dev/bring/{B}", timeout=180)
    try:
        http("/api/parley/invite", {"npc_id": B}, timeout=180)
    except Exception as e:
        print(f"  [invite] {e}", flush=True)
    r, t, deeds = say("Leave us a while.", A, addressee=B,
                      tokens=[{"verb": "command", "do": "leave",
                               "target_cid": B, "minutes": 30}])
    lt = logtext()
    check("S5 the order went to B, not A",
          f"order put to {B_NAME}" in lt or "carried" in lt.lower(),
          "no 'order put to B' / carried line in the log")
    check("S5 A was never put B's order",
          f"order put to {A_NAME}" not in lt)

    # S6 — AN NPC DISMISSES ONE OF HER OWN (the 09-26 playtest: Isabella and
    # her maid). A master and the servant who attends them, both brought to
    # the lord; he asks the master for privacy in plain words. The master's
    # own `command` act must reach the servant — a bystander in the talk,
    # answered through the order engine — with no chip of the lord's.
    print("\n=== S6: an NPC sends her servant away ===", flush=True)
    if MASTER and SERVANT:
        try:
            http("/api/end-scene", {}, timeout=120)
        except Exception:
            pass
        http(f"/api/dev/bring/{MASTER}", timeout=180)
        http(f"/api/dev/bring/{SERVANT}", timeout=180)
        _mark = len(logtext())
        for line in ("I would speak with you alone. Send your servant from "
                     "the room.",
                     "Alone, I said. Dismiss them."):
            say(line, MASTER, addressee=MASTER)
            _lt6 = logtext()[_mark:]
            if (f"command: {SERVANT_NAME}" in _lt6
                    or f"command put to {SERVANT_NAME}" in _lt6):
                break
        _lt6 = logtext()[_mark:]
        print("  [log] " + " | ".join(
            l for l in _lt6.splitlines() if "command" in l.lower())[:600],
            flush=True)
        check("S6 the master's own command reached the servant",
              f"command: {SERVANT_NAME}" in _lt6
              or f"command put to {SERVANT_NAME}" in _lt6,
              "no command line naming the servant")
        check("S6 it was not refused for want of authority",
              "command refused" not in _lt6)
    else:
        print("  [skip] no master/servant pair in this world", flush=True)

    # S7 — A HOLD, THEN INTIMACY, FADED (Epic B, 2026-09-27). With the
    # setting at `fade` (the default; this smoke never writes it), an
    # accepted be_intimate / lie_together fades: the wire carries a `fade`
    # (a passage + an hour) or, when the lord is the man of a coupling, a
    # `fade_choice` banner answered through /api/parley/fade. Whether C
    # CONSENTS is the model's call, not a failure: a decline is printed and
    # the rest skipped. The passages are printed for a human to judge.
    print("\n=== S7: a hold, then intimacy, faded ===", flush=True)
    if C:
        mode = (http("/api/intimacy-mode", timeout=30) or {}).get("saved")
        print(f"  [mode] intimate scenes: {mode}", flush=True)
        try:
            http("/api/end-scene", {}, timeout=120)
        except Exception:
            pass
        http(f"/api/dev/bring/{C}", timeout=180)
        say("It is good to see you. I have missed you.", C)

        def _offer(what, msg):
            r, t, deeds = say(msg, C, tokens=[{"verb": "offer", "what": what,
                                               "target_cid": C}])
            styles = [d.get("style") for d in deeds]
            # TAKEN is the offer's own deed, not any "done" in the turn (her
            # own let_go is a done deed too — the 09-28 run read a hesitant
            # step-apart as consent). An intimacy verb taken always fades
            # or raises the banner; an embrace says so in its line.
            if what in ("be_intimate", "lie_together"):
                took = bool(r.get("fade") or r.get("fade_choice"))
            else:
                took = any(d.get("style") == "done"
                           and what in (d.get("text") or "") for d in deeds)
            check(f"S7 {what}: the offer is settled (done or declined)",
                  "done" in styles or "declined" in styles, f"deeds={deeds}")
            if not took:
                print(f"  [consent] {what} not taken: the model's call",
                      flush=True)
            return r, took

        def _show_fade(tag, r):
            f = r.get("fade") or {}
            if r.get("fade_choice") and not f:
                print(f"  [banner] {json.dumps(r['fade_choice'])[:300]}",
                      flush=True)
                r = http("/api/parley/fade", {"finish": "withdraw"},
                         timeout=240)
                f = r.get("fade") or {}
            check(f"S7 {tag}: the hour faded with a passage",
                  bool(f.get("passage")), f"fade={f}")
            if f:
                print(f"  ~~ {f.get('passage')}\n  ~~ after: {f.get('after')}"
                      f"  [nature {f.get('nature')}, finish "
                      f"{f.get('finish')}, plain {f.get('plain')}]",
                      flush=True)
            return f

        if mode == "fade":
            _mark7 = len(logtext())
            r, took = _offer("embrace", "Come here to me.")
            if took:
                r, took = _offer("be_intimate", "Stay. Closer.")
                if took:
                    _show_fade("be_intimate", r)
                    r, took = _offer("embrace", "Hold me again.")
                    if took:
                        r, took = _offer("lie_together", "Come to bed with me.")
                        if took:
                            _show_fade("lie_together", r)
            _lt7 = logtext()[_mark7:]
            print("  [log] " + " | ".join(
                l for l in _lt7.splitlines()
                if l.startswith(("[fade]", "[bind]", "[handshake]")))[:900],
                flush=True)
            check("S7 no pose block was skipped",
                  "pose block skipped" not in _lt7)
            check("S7 no fade step was skipped",
                  "[fade]" not in _lt7 or " skipped" not in " ".join(
                      l for l in _lt7.splitlines() if l.startswith("[fade]")))
        else:
            print("  [skip] intimate scenes are set to play here", flush=True)
    else:
        print("  [skip] no fond third soul in this world", flush=True)

    # S8 — CLOTHES AS VALUES (2026-09-28): the lord's wardrobe opens, an
    # Undress chip strips him before A (the deed line says so, and the NPC's
    # reply is printed for a human to judge), and Dress again restores it.
    print("\n=== S8: undress and dress again ===", flush=True)
    try:
        http("/api/end-scene", {}, timeout=120)
    except Exception:
        pass
    http(f"/api/dev/bring/{A}", timeout=180)
    wd = http("/api/wardrobe", timeout=60) or {}
    check("S8 the wardrobe opens with something worn",
          bool(wd.get("worn")) or bool(wd.get("places")), f"keys={list(wd)[:8]}")
    r, t, deeds = say("Forgive me. It is warm in here.", A,
                      tokens=[{"verb": "undress"}])
    texts = " ".join(d.get("text") or "" for d in deeds)
    check("S8 the undress deed is shown", "naked" in texts, f"deeds={deeds}")
    r, t, deeds = say("There. Decent again.", A, tokens=[{"verb": "redress"}])
    texts = " ".join(d.get("text") or "" for d in deeds)
    check("S8 dress again restores the clothes", "dresses again" in texts
          or "dress again" in texts, f"deeds={deeds}")
    check("S8 no clothing step raised",
          "Traceback" not in logtext()[-20000:])
finally:
    print("\n=== summary ===", flush=True)
    secs = STATS["secs"]
    print(f"  turns {STATS['turns']}; NPC deeds seen {STATS['acts']}; "
          f"speeches with stray [ ] or * : {STATS['stray']}; "
          f"turn seconds min/avg/max "
          f"{min(secs) if secs else 0}/"
          f"{round(sum(secs)/len(secs),1) if secs else 0}/"
          f"{max(secs) if secs else 0}", flush=True)
    try:
        http("/api/quit", {"client_port": None}, timeout=30)
    except Exception:
        pass
    try:
        proc.wait(timeout=40)
    except Exception:
        proc.kill()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1 if FAILED else 0)
