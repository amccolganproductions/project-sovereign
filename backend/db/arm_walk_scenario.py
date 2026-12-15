"""ARM / HAND / FOLLOW / LEAD - the live play-test over HTTP (bugs-1130 A).

The player, 2026-11-30: "Follow and arm-in-arm are broken (which probably
means hold hands is broken too)... Play it in game when you think you have
fixed it, using a few different ways of doing it." No browser can drive the
game (navigator.webdriver gates the client pulse), so this is the play: real
uvicorn on a world copy (db/scenario_harness), the REAL local model, and the
exact request shapes the client sent in his session (bug inbox 2026113*/
client.json: /api/chat/stream with tokens, /api/room/travel, /api/idle/pulse).

  W1 the lord offers his ARM ({verb: offer, what: arm}); she answers on her
     turn; on a yes he walks through two doors, pulsing between as the client
     does. After each hop: is she in his room, and is the hold still there?
  W2 W1, and he SPEAKS to her mid-walk between the hops (the Nest case).
  W3 HOLD HANDS ({verb: offer, what: hold_hands}), then as W1.
  W4 the Follow me command ({verb: command, do: follow_me}), then two hops.
  W5 he asks her to take him to a room two doors off; if her turn offers the
     lead (lead_request), he clicks the chip as the client does ({verb:
     follow, room_id, room_name} with his next line) and follows her lead
     leg by leg (room/travel following_lead=true).

A refusal is HER consent, never a failure. A break AFTER a yes is a bug: the
log lines around it are kept as evidence. One world copy (and one boot of the
server + model) per way; three souls per way, each a fresh pick.

Usage (main checkout venv; NEVER port 8000):
    backend\\.venv\\Scripts\\python.exe backend\\db\\arm_walk_scenario.py
        [--ways W1,W2,W3,W4,W5] [--trials 3] [--src <world.kuzu>] [--out <md>]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

EVIDENCE = re.compile(
    r"\[idle\] follow ends|let go|exit by own word|dropped|\[bind\]|takes the|"
    r"declines the|ACCEPTS|REFUSES|\[lead\]|walk_together|walking hold|"
    r"\[travel\]|carry|falls in behind|resolve", re.I)
WAYS = {
    "W1": "offer arm, two hops",
    "W2": "offer arm, speak mid-walk, two hops",
    "W3": "offer hold hands, two hops",
    "W4": "Follow me command, two hops",
    "W5": "ask her to lead, follow her lead",
}


def stream_chat(server, message, to_npc, tokens=None, timeout=240.0):
    """POST /api/chat/stream exactly as the client does; returns the 'done'
    turn dict (or {'error': ...}) once the stream ends."""
    body = json.dumps({"message": message, "whisper_toggle": False,
                       "to_npc": to_npc, "intent": None,
                       "tokens": tokens or [], "addressee": None}).encode()
    req = urllib.request.Request(server.base_url + "/api/chat/stream",
                                 data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    done = {}
    for block in raw.split("\n\n"):
        m = re.match(r"event: (\w+)\ndata: (.*)", block, re.S)
        if m and m.group(1) in ("done", "error"):
            try:
                done = json.loads(m.group(2))
            except Exception:
                done = {"raw": m.group(2)[:400]}
            if m.group(1) == "error":
                done = {"error": done}
    return done


def safe(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as exc:
        return {"_err": str(exc)[:300]}


def her_row(server, cid):
    """Her row in the LORD's room (/api/room npcs), or None if not there."""
    room = safe(server.room) or {}
    return next((n for n in room.get("npcs") or [] if n.get("id") == cid),
                None)


def pulse_like_client(server, n=2):
    for _ in range(n):
        safe(server.post, "/api/idle/pulse", {})
        time.sleep(5.2)


def _llama_up():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                    timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def start_llama(log_dir):
    """The model, launched the way the game launches it (llama_launch.
    build_argv, the one place), from the MAIN checkout's ai/ and models/: a
    worktree has neither, so a worktree backend cannot start its own. Every
    scenario backend then ADOPTS it (main._bring_up_llama_locked shares a
    live :8080, and a shared model is never stopped on that backend's quit).
    Returns the process, or None when one is already up (left alone)."""
    if _llama_up():
        print("[scenario] a model is already on :8080 - sharing it", flush=True)
        return None
    os.environ.setdefault("SOVEREIGN_LLM", "local")
    import llama_launch as ll
    main_backend = os.path.join(sh.find_main_checkout(), "backend")
    argv, notes = ll.build_argv("performance", ll.DEFAULT_MODEL,
                                ll.default_paths(main_backend))
    for n in notes:
        print(f"[scenario] llama: {n}", flush=True)
    log = open(os.path.join(log_dir, "llama_server_log.txt"), "w",
               encoding="utf-8")
    proc = subprocess.Popen(argv, stdout=log, stderr=log,
                            cwd=os.path.dirname(argv[0]))
    t = time.monotonic()
    while time.monotonic() - t < 600:
        if proc.poll() is not None:
            raise SystemExit(f"llama-server exited ({proc.returncode})")
        if _llama_up():
            print(f"[scenario] llama-server up in {time.monotonic() - t:.0f}s",
                  flush=True)
            return proc
        time.sleep(2)
    proc.kill()
    raise SystemExit("llama-server did not answer in 600 s")


def stop_llama(proc):
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=15)
    except Exception:
        proc.kill()


def stage_world(src, work):
    """Copy the world; pick the fort, a three-room chain, and adult souls of
    the lord's fort who have met him. Midday, warm to him (staging only: her
    answer stays the model's)."""
    sh.copy_world(src, work)
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        pid, fort = ph.world_ids(conn)
        chain = ph.fort_room_chain(conn, fort, want=3)
        # Every room of the fort, by name: the route is picked live (below).
        names = {r[0]: r[1] for r in ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  -[:CONTAINS]->(r:LocationNode)
            WHERE b.type = 'Structure' AND r.type = 'Room'
            RETURN r.id, r.name""", {"f": fort})}
        res = {r[0] for r in ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' RETURN c.id""", {"f": fort})}
        cands = []
        for cid, nm, dob, roles in ph.rows(conn, """
                MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $p})
                WHERE coalesce(a.is_placeholder, false) = false
                  AND coalesce(a.is_dead, false) = false
                RETURN DISTINCT a.id, a.name, a.dob, a.roles
                ORDER BY a.id""", {"p": pid}):
            if cid not in res or "Player" in (roles or []):
                continue
            try:
                if int(str(dob)[:4]) > 1048:
                    continue                  # adults only (the year is 1066)
            except Exception:
                continue
            cands.append((cid, nm))
    finally:
        ph.close_world(db, conn)
    stmts = [("MATCH (g:GameState) SET g.current_time = 600", {})]
    for cid, _nm in cands:
        for rel in ("OPINION_OF", "TRUST_OF"):
            stmts.append((f"MATCH (a:Character {{id: $a}})-[r:{rel}]->"
                          f"(b:Character {{id: $b}}) SET r.score = 80",
                          {"a": cid, "b": pid}))
    sh.stage_cypher(work, stmts)
    return pid, chain, names, cands


def reset_trial(server, R0, cid, prev):
    safe(server.post, "/api/parley/leave", {})
    safe(server.get, "/api/dev/hold/release/x")
    for c in [p for p in (prev, cid) if p]:
        safe(server.post, f"/api/follow/release/{c}", None)
    safe(server.get, f"/api/dev/teleport/{R0}")
    safe(server.get, f"/api/dev/bring/{cid}")


def run_trial(server, way, cid, name, pid, chain, names):
    R0, R1, R2 = chain[:3]
    log0 = len(server.log_text())
    rec = {"way": way, "soul": name, "cid": cid, "answer": "no answer",
           "hops": [], "notes": [], "speech": []}

    def said(turn):
        txt = (turn.get("response") or turn.get("text")
               or turn.get("error") or "")
        rec["speech"].append(str(txt)[:160])
        return turn

    if way in ("W1", "W2", "W3"):
        what = "hold_hands" if way == "W3" else "arm"
        line = ("Walk with me a while, away from this noise? Take my arm."
                if what == "arm" else
                "Take my hand, and walk with me a while?")
        said(stream_chat(server, line, cid, [{
            "verb": "offer", "what": what, "target_cid": cid,
            "label": f"Your {'arm' if what == 'arm' else 'hand'} - {name}",
            "rose": False}]))
    elif way == "W4":
        said(stream_chat(server, "This way...", cid, [{
            "verb": "command", "do": "follow_me", "target_cid": cid,
            "label": f"Follow me - {name}"}]))
    else:
        t = said(stream_chat(
            server, f"Will you take me to the {names.get(R2, 'next room')}?",
            cid))
        lr = t.get("lead_request") or {}
        goto = lr.get("goto") or {}
        if not lr:
            rec["notes"].append("no lead offered on her turn")
        else:
            label = (f"[go with {name} to the {goto.get('room_name')}]"
                     if goto else f"[fall in behind {name}]")
            said(stream_chat(server, "Lead on, then.", cid, [{
                "verb": "follow", "target_cid": cid, "label": label,
                "room_id": goto.get("room_id"),
                "room_name": goto.get("room_name")}]))
            rec["lead_dest"] = goto.get("room_id")
    pulse_like_client(server, 2)
    new = server.log_text()[log0:]
    row = her_row(server, cid) or {}
    nm = re.escape(name)
    if way in ("W1", "W2", "W3"):
        verb = "hold_hands" if way == "W3" else "arm"
        if re.search(rf"{nm} takes the {verb}", new) or row.get("hold"):
            rec["answer"] = "accepted"
        elif re.search(rf"{nm} declines the {verb}", new):
            rec["answer"] = "refused"
    elif way == "W4":
        if re.search(rf"{nm} ACCEPTS: follow", new) or row.get("following_you"):
            rec["answer"] = "accepted"
        elif re.search(rf"{nm} REFUSES: follow", new):
            rec["answer"] = "refused"
    else:
        if row.get("leading_you") or rec.get("lead_dest"):
            rec["answer"] = "accepted"
        elif rec["notes"]:
            rec["answer"] = "refused" if row else "no answer"
    rec["after_answer"] = {k: row.get(k) for k in
                           ("hold", "following_you", "leading_you", "abreast")}
    rec["after_answer"]["here"] = bool(row)
    if rec["answer"] != "accepted":
        rec["evidence"] = [ln for ln in new.splitlines() if EVIDENCE.search(ln)
                           and (name in ln or cid in ln)][:12]
        return rec

    if way == "W5":
        dest = rec.get("lead_dest") or R2
        pc = safe(server.get, f"/api/room/path_check/{dest}") or {}
        legs = (pc.get("path") or [R0, dest])[1:]
    else:
        legs = [R1, R2]
    for i, room in enumerate(legs):
        if way == "W2" and i == 1:
            said(stream_chat(server, "Mind the step here, it is dark.", cid))
            pulse_like_client(server, 1)
        body = {"room_id": room}
        if way == "W5":
            body["following_lead"] = True
        tr = safe(server.post, "/api/room/travel", body, timeout=90.0)
        pulse_like_client(server, 1)
        row = her_row(server, cid) or {}
        me = (safe(server.get, f"/api/dev/where/{pid}") or {}).get("room")
        her = (safe(server.get, f"/api/dev/where/{cid}") or {}).get("room")
        hop = {"to": names.get(room, room[:12]), "lord_in": me == room,
               "with_him": bool(row) and her == me,
               "hold": row.get("hold"), "following": row.get("following_you"),
               "leading": row.get("leading_you"),
               "travel": ("ERR " + tr["_err"][:120]) if tr.get("_err")
               else f"parley_kept={tr.get('parley_kept')}"}
        rec["hops"].append(hop)
        if way in ("W1", "W2", "W3"):
            ok = hop["with_him"] and hop["hold"]
        elif way == "W4":
            ok = hop["with_him"] and hop["following"]
        else:
            ok = hop["with_him"]
        if not ok:
            break
    new = server.log_text()[log0:]
    rec["evidence"] = [ln for ln in new.splitlines() if EVIDENCE.search(ln)
                       and (name in ln or cid in ln or "[idle] follow" in ln)
                       ][:20]
    return rec


def verdict(rec):
    if rec["answer"] != "accepted":
        return f"her answer: {rec['answer']}"
    if rec["hops"] and all(h["with_him"] for h in rec["hops"]) \
            and len(rec["hops"]) >= (1 if rec["way"] == "W5" else 2):
        return "HELD"
    return "BROKE"


def pick_route(server, names):
    """A walk through two real doors, as the player walks it: from the Great
    Hall (else any room) to a room whose server path is exactly three rooms
    with three different names and no stair storeys (the BFS chain alone gave
    three storeys of one tower stair). Read off /api/room/path_check."""
    halls = [r for r, n in names.items() if "great hall" in (n or "").lower()]
    for start in (halls + [r for r in names if r not in halls])[:6]:
        if (safe(server.get, f"/api/dev/teleport/{start}") or {}).get("ok") \
                is not True:
            continue
        for dest in names:
            pc = safe(server.get, f"/api/room/path_check/{dest}") or {}
            path = pc.get("path") or []
            nm = [(names.get(r) or "").lower() for r in path]
            if len(path) == 3 and pc.get("reachable") and len(set(nm)) == 3 \
                    and not any("stair" in n for n in nm):
                return path
    return None


def run_way(way, src, trials, base_work, offset):
    work = os.path.join(base_work, way)
    pid, chain, names, cands = stage_world(src, work)
    if not chain or len(chain) < 3 or len(cands) < 1:
        return [{"way": way, "soul": "-", "answer": "SETUP FAILED",
                 "hops": [], "evidence": [f"chain={chain} cands={len(cands)}"]}]
    picks = [cands[(offset + i) % len(cands)] for i in range(trials)]
    out = []
    # A backend that ADOPTS a live :8080 stops it on its own quit ("[perf]
    # stopped the llama-server left on :8080"), so the model is started for
    # each way's boot - not once for the run (that left way 2 waiting on a
    # dead port).
    start_llama(work)
    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=False) as server:
        server.wait_llama(timeout_s=600.0)
        safe(server.room)
        chain = pick_route(server, names) or chain
        print(f"[{way}] route {[names.get(r) for r in chain[:3]]}",
              flush=True)
        prev = None
        for cid, nm in picks:
            reset_trial(server, chain[0], cid, prev)
            prev = cid
            t0 = time.monotonic()
            try:
                rec = run_trial(server, way, cid, nm, pid, chain, names)
            except Exception as exc:
                rec = {"way": way, "soul": nm, "cid": cid,
                       "answer": f"ERROR {exc}"[:200], "hops": [],
                       "evidence": []}
            rec["secs"] = round(time.monotonic() - t0)
            print(f"[{way}] {nm}: {verdict(rec)} "
                  f"{json.dumps(rec.get('hops'))}", flush=True)
            out.append(rec)
    return out


def table(results):
    lines = ["| way | soul | her answer | hops (in his room / hold-follow) "
             "| verdict |", "|---|---|---|---|---|"]
    for r in results:
        hops = "; ".join(
            f"{h['to']}: {'with him' if h['with_him'] else 'NOT with him'}"
            f" / hold={h.get('hold')} follow={h.get('following')}"
            f" lead={h.get('leading')}" for h in r.get("hops") or []) or "-"
        lines.append(f"| {r['way']} | {r['soul']} | {r['answer']} | {hops} "
                     f"| {verdict(r)} |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ways", default="W1,W2,W3,W4,W5")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--src", default=os.environ.get("SOVEREIGN_PROBE_SRC_DB")
                    or ph.resolve_src_db(_BACKEND))
    ap.add_argument("--out", default="")
    ap.add_argument("--keep", action="store_true",
                    help="keep the world copies (default: deleted)")
    a = ap.parse_args()
    base = tempfile.mkdtemp(prefix="arm_walk_")
    print(f"[scenario] source {a.src}; copies under {base}", flush=True)
    results = []
    llama = None    # started per way (run_way); each backend's quit stops it
    try:
        for i, way in enumerate([w.strip() for w in a.ways.split(",") if w]):
            results.extend(run_way(way, a.src, a.trials, base, i * a.trials))
    finally:
        stop_llama(llama)
        if not a.keep:
            shutil.rmtree(base, ignore_errors=True)
    md = ["# Arm / hand / follow / lead - live play-test results", "",
          f"Run {time.strftime('%Y-%m-%d %H:%M')}; real local model; "
          f"one world copy per way.", "",
          "\n".join(f"- {k}: {v}" for k, v in WAYS.items()), "",
          table(results), "", "## Evidence (backend log, per trial)", ""]
    for r in results:
        md.append(f"### {r['way']} - {r['soul']} ({r['answer']}, "
                  f"{verdict(r)}, {r.get('secs', '?')} s)")
        md.append(f"- after her answer: {r.get('after_answer')}")
        for s in r.get("speech") or []:
            md.append(f"- said: {s}")
        for n in r.get("notes") or []:
            md.append(f"- note: {n}")
        md.append("```")
        md.extend(r.get("evidence") or ["(no matching lines)"])
        md.append("```")
    text = "\n".join(md)
    print("\n" + table(results), flush=True)
    if a.out:
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write(text + "\n")
        print(f"[scenario] written {a.out}", flush=True)
    broke = [r for r in results if verdict(r) == "BROKE"]
    sys.exit(1 if broke else 0)


if __name__ == "__main__":
    main()
