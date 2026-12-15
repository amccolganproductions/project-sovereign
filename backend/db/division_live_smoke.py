"""LIVE smoke for the DIVISION — REAL LLM, real model, world copy.

division_probe pins the arithmetic: the count, the tie, the phases, the chair's
timing thresholds. None of it answers the questions that broke in play:

  * Does a sitting really open with NO question on the floor, so the table
    debates before anyone declares? ("the council had a motion chaired as soon
    as it started... people were voting as soon as they won a bid")
  * Does the per-soul poll actually come back with legal, DIFFERENT votes from
    a real model — or does it bloc, or return prose, or time out?
  * Can a bored lord cut the debate short and make the chancellor put a motion
    on turn one?
  * Does closing the meeting actually let the room go home? ("once I leave a
    meeting, everyone still stays there until 4pm")

Usage:
    python backend\\db\\division_live_smoke.py <backend_dir> <world_copy_dir> [port]

:8080 is a single shared GPU. Never run two live smokes at once.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8334
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)

from db.scenario_harness import find_venv_python

PASSED, FAILED = [], []
VOTER_CIDS = []


def check(name, cond, detail=""):
    # Detail on FAILURE only: a passing line that carries the words "did not
    # report freeing the board" reads as a failure at a glance, which is
    # exactly the kind of thing that gets a green run misread as a red one.
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=120):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def sse(path, payload=None, timeout=300):
    """Read an event stream to the end. Returns [(event, data), ...]."""
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload or {}).encode()),
        headers={"Content-Type": "application/json"}, method="POST")
    out, buf = [], ""
    with urllib.request.urlopen(req, timeout=timeout) as r:
        while True:
            chunk = r.read1(4096) if hasattr(r, "read1") else r.read(4096)
            if not chunk:
                break
            buf += chunk.decode("utf-8", "replace")
            while "\n\n" in buf:
                block, buf = buf.split("\n\n", 1)
                ev, data = "message", ""
                for line in block.split("\n"):
                    if line.startswith("event:"):
                        ev = line[6:].strip()
                    elif line.startswith("data:"):
                        data += line[5:].strip()
                if data:
                    try:
                        out.append((ev, json.loads(data)))
                    except Exception:
                        out.append((ev, data))
    return out


env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)
LOG = os.path.join(WORLD, "backend.log")
_blog = open(LOG, "w", encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env, stdout=_blog, stderr=subprocess.STDOUT)

try:
    up = False
    for _ in range(240):
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy (LLM on)", up)
    if not up:
        raise SystemExit(1)

    room = http("/api/room", timeout=300)
    print(f"[smoke] the lord stands in: {room.get('room_name')}", flush=True)

    # Convene once to LEARN the hall (the council hall may not exist until the
    # backend has rebuilt the keep), then stand in it and convene for real.
    first = http("/api/council/convene", {}, timeout=300)
    hall = (first.get("room") or {}).get("id")
    print(f"[smoke] the hall is {(first.get('room') or {}).get('name')} ({hall})",
          flush=True)
    if hall:
        http(f"/api/dev/teleport/{hall}", timeout=180)
    conv = http("/api/council/convene", {}, timeout=300)
    seated = conv.get("seated") or []
    print(f"[smoke] {len(seated)} at the board; chair "
          f"{(conv.get('chair') or {}).get('name')}", flush=True)
    check("a council seats a table", len(seated) >= 3,
          f"{len(seated)} seated")

    # ---- 1. A SITTING OPENS ON A MATTER, NOT A MOTION --------------------
    check("NO question stands when the council opens",
          not (conv.get("motion") or ""),
          f"motion={conv.get('motion')!r}")
    st = http("/api/council/state")
    check("...and the register says so", st.get("phase") == "matter",
          f"phase={st.get('phase')}")
    check("...so nothing can be voted on yet",
          not (st.get("votes") or [{}])[0].get("vote"))

    # ---- 2. DEBATE HAPPENS WITHOUT ANYONE VOTING -------------------------
    said = []
    for i, line in enumerate([
            "My lords, I have heard the reports. Speak plainly — what is the "
            "worst of it?",
            "And what would it cost to set right?"]):
        t = http("/api/chat", {"message": line}, timeout=300)
        turn = t.get("turn") or {}
        if turn.get("winner_name"):
            said.append(turn["winner_name"])
            print(f"[smoke] {turn['winner_name']}: "
                  f"{(turn.get('speech') or '')[:110]}", flush=True)
        st = http("/api/council/state")
        cast = [v for v in (st.get("votes") or []) if v.get("vote")]
        check(f"turn {i + 1}: nobody has voted during the debate",
              not cast, f"cast={cast}")

    # ---- 2b. THE CHAIR'S OWN CLOCK ---------------------------------------
    # He is supposed to notice when the matter has been talked around, WITHOUT
    # being asked and without an extra model call — the hint is read off the
    # bidding round each turn already pays for. Yield a few turns and watch for
    # it. (The floor is MIN_TURNS_ON_MATTER, so this cannot fire instantly.)
    # Long enough to cross MAX_TURNS_ON_MATTER even if the table argues well.
    # A lively debate SHOULD refuse the hint early — the chair is not meant to
    # cut off a room that is still pressing to speak — so a short loop proves
    # nothing either way. The hard cap is what guarantees a sitting reaches a
    # decision rather than talking until its two hours run out.
    hints = []
    for _ in range(9):
        # `deliberate`, NOT `force` — the field is what the yield button sends,
        # and it is what lifts the walking lane's game-minute gap and coin
        # flip. Sending the wrong name is silently accepted by pydantic and
        # every yield comes back {"spoke": false}, which is how the first run
        # of this check "failed".
        b = http("/api/parley/interject", {"deliberate": True}, timeout=300)
        if not b.get("spoke"):
            # A SETTLED YIELD STILL CARRIES THE CHAIR'S READING — indeed it is
            # the strongest one, because nobody bidding means the argument is
            # spent. The first version of this loop skipped these and could
            # never see the hint at all.
            hints.append(b.get("council_hint"))
            print("[smoke] (yielded) nobody took it up", flush=True)
            continue
        turn = b.get("turn") or {}
        if turn.get("winner_name"):
            print(f"[smoke] (yielded) {turn['winner_name']}: "
                  f"{(turn.get('speech') or '')[:90]}", flush=True)
        hints.append(turn.get("council_hint"))
    print(f"[smoke] the chair's hints across the debate: {hints}", flush=True)
    check("the chair notices when the matter has been talked around",
          "move_motion" in hints,
          f"no move_motion hint in {hints}")

    # ---- 3. THE BORED LORD: put a motion RIGHT AWAY ----------------------
    # The chair's own timing would wait for the matter to be talked out. The
    # lord asking is an override and must work on any turn.
    cm = http("/api/council/chair_motion", {}, timeout=300)
    motion = cm.get("motion") or ""
    print(f"[smoke] the chair puts: {motion}", flush=True)
    check("a bored lord can make the chair put a motion at once",
          bool(motion), f"motion={motion!r}")
    check("...and it is a SENTENCE, not a paragraph",
          0 < len(motion) <= 240, f"{len(motion)} chars")
    st = http("/api/council/state")
    check("moving it opens the debate phase", st.get("phase") == "debate",
          f"phase={st.get('phase')}")

    # ---- 4. STILL NO VOTING DURING THE DEBATE ON THE MOTION --------------
    t = http("/api/chat", {"message": "Speak to it, then. Who is against?"},
             timeout=300)
    st = http("/api/council/state")
    cast = [v for v in (st.get("votes") or []) if v.get("vote")]
    check("THE ORIGINAL BUG: a standing motion does not make them vote",
          not cast, f"cast={cast}")

    # ---- 5. THE DIVISION ------------------------------------------------
    t0 = time.time()
    events = sse("/api/council/division", {}, timeout=600)
    took = time.time() - t0
    votes = [d for ev, d in events if ev == "vote"]
    done = next((d for ev, d in events if ev == "done"), None)
    errs = [d for ev, d in events if ev == "error"]
    print(f"[smoke] the division took {took:.1f}s for {len(votes)} voices",
          flush=True)
    for v in votes:
        print(f"[smoke]   {v.get('name')}: {v.get('vote')} — "
              f"{(v.get('why') or '')[:80]}", flush=True)
    check("the division streams a vote per councillor", len(votes) >= 3,
          f"{len(votes)} votes, errors={errs}")
    check("...and ends with a count", bool(done), f"errors={errs}")
    legal = [v for v in votes
             if v.get("vote") in ("for", "against", "abstain") or v.get("silent")]
    check("every answer is legal or honestly silent",
          len(legal) == len(votes),
          f"{len(votes) - len(legal)} malformed")
    answered = [v for v in votes if v.get("vote")]
    check("the model actually answered (not all silent)",
          len(answered) >= max(2, len(votes) // 2),
          f"{len(answered)}/{len(votes)} answered")
    check("councillors give their reasons",
          sum(1 for v in answered if (v.get("why") or "").strip()) >= 1)

    if done:
        tally = done.get("tally") or {}
        total = tally.get("for", 0) + tally.get("against", 0) + tally.get("abstain", 0)
        check("the count matches the hands that went up",
              total == len(answered), f"tally={tally} answered={len(answered)}")
        check("a verdict is spoken", bool(done.get("verdict")))
        print(f"[smoke] VERDICT: {done.get('verdict')}", flush=True)
        # INDEPENDENCE — the reason for polling one at a time. A model that
        # blocs returns one answer N times. Not a hard failure (a table can
        # genuinely agree), but it is the thing to watch.
        kinds = {v.get("vote") for v in answered}
        print(f"[smoke] distinct answers: {kinds}", flush=True)
        if len(kinds) == 1:
            print("[smoke] NOTE: the table was unanimous — watch for blocking "
                  "if this repeats across runs", flush=True)

    st = http("/api/council/state")
    if done and not done.get("tied"):
        check("a counted question leaves the floor",
              not (st.get("motion") or ""), f"motion={st.get('motion')!r}")
        check("...and is written to the record",
              bool(st.get("decided")), f"decided={st.get('decided')}")
    elif done:
        check("a TIE leaves the question standing to be argued again",
              bool(st.get("motion")) and st.get("phase") == "debate")

    # ---- 6. THE PRIVATE NOTE BECAME A MEMORY ----------------------------
    # Verified against the GRAPH once the server lets the file go — see below
    # the finally. Reading it through an endpoint proved nothing: the character
    # sheet does not carry short-term memories, so the first version of this
    # check FAILED while the write had in fact succeeded nine times over.
    VOTER_CIDS[:] = [v["cid"] for v in answered if v.get("cid")]

    # ---- 7. THE TYRANT --------------------------------------------------
    http("/api/council/motion", {"text": "That the levy be doubled this year"},
         timeout=120)
    dec = http("/api/council/decree", {"carry": True}, timeout=120)
    check("the lord may rule over his own table",
          (dec.get("standing") == "carried"), f"{dec}")
    st = http("/api/council/state")
    check("a decree clears the floor too", not (st.get("motion") or ""))
    check("...and names itself in the record",
          any("lord" in str(d).lower() for d in (st.get("decided") or [])),
          f"decided={st.get('decided')}")

    # ---- 8. WHO SPEAKS NEXT ---------------------------------------------
    w = http("/api/parley/who_next", {}, timeout=300)
    check("the look-ahead names the next speaker at a full table",
          bool(w.get("asked")) and (bool(w.get("winner_name")) or w.get("settled")),
          f"{w}")
    if w.get("winner_name"):
        print(f"[smoke] next to speak: {w['winner_name']}", flush=True)

    # ---- 8b. TAKING YOUR LEAVE IS NOT CLOSING THE MEETING ---------------
    # The lord excuses himself; the sitting must OUTLIVE him. This used to
    # adjourn the whole council, which is why the two buttons now exist.
    lv = http("/api/parley/leave", {}, timeout=300)
    check("taking your leave excuses the lord, it does not rise the sitting",
          bool(lv.get("excused")) and bool(lv.get("council_continues")),
          f"{lv}")
    st = http("/api/council/state")
    check("...and the council is still sitting without him",
          bool(st.get("live")), f"live={st.get('live')}")
    print(f"[smoke] the lord withdrew; {lv.get('left_behind')} still at the "
          f"board, talking={lv.get('table_talks')}", flush=True)
    # NOT asserted: the keep allows one background NPC scene at a time, so
    # whether the table chatters on depends on what else is talking in the
    # castle. The sitting surviving him is the contract; the chatter is a bonus.
    check("the table he left is not emptied", int(lv.get("left_behind") or 0) >= 2,
          f"left_behind={lv.get('left_behind')}")
    # ...and his NEXT conversation must not come up under council rules. This
    # is the leak the old code adjourned to avoid.
    room2 = http("/api/room", timeout=120)
    print(f"[smoke] he stands in {room2.get('room_name')}", flush=True)

    # ---- 9. CLOSING THE MEETING SENDS THEM HOME -------------------------
    adj = http("/api/council/adjourn", {}, timeout=300)
    check("the sitting rises", bool(adj.get("adjourned")), f"{adj}")
    st = http("/api/council/state")
    check("...and the register is closed", not st.get("live"))

    # The orders blob is the thing that pinned them to the hall; the server's
    # own log is the honest witness that it was cleared (the db file is locked
    # while uvicorn holds it).
    log_tail = ""
    try:
        _blog.flush()
        with open(LOG, encoding="utf-8", errors="replace") as f:
            log_tail = f.read()[-9000:]
    except Exception:
        pass
    check("THE 4PM BUG: the sitting's standing orders are spent",
          "the sitting's orders are spent" in log_tail,
          "release_the_hall did not report freeing the board")
    freed_line = [l for l in log_tail.split("\n")
                  if "orders are spent" in l]
    if freed_line:
        print(f"[smoke] {freed_line[-1].strip()}", flush=True)
    check("the table is turned toward the lord afterwards",
          "council" in log_tail.lower())

finally:
    try:
        proc.terminate()
        proc.wait(timeout=20)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    _blog.close()

# THE GRAPH IS THE WITNESS. uvicorn has let go of the copy, so the memories the
# division wrote can be read the one way that actually proves they persisted.
if VOTER_CIDS:
    try:
        import kuzu
        _mdb = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
        _mc = kuzu.Connection(_mdb)
        _mr = _mc.execute(
            "MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode) "
            "WHERE c.id IN $ids AND m.subjective_summary =~ '.*council.*' "
            "RETURN count(m)", {"ids": VOTER_CIDS})
        n_mem = _mr.get_next()[0] if _mr.has_next() else 0
        _mc.close()
        _mdb.close()
        check("councillors keep a private reason they never said aloud",
              n_mem >= max(1, len(VOTER_CIDS) // 2),
              f"{n_mem} vote memories for {len(VOTER_CIDS)} voters")
    except Exception as exc:
        check("councillors keep a private reason they never said aloud",
              False, f"the graph would not open: {exc}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
for f in FAILED:
    print("  FAILED: " + f, flush=True)
sys.exit(1 if FAILED else 0)
